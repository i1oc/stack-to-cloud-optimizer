"""Verification of the derived parameters, filters and checks (no solver needed)."""
import json

import pytest

from conftest import machine, service, job
from src.loader import load_stack, InputError
from src.preprocess import (preprocess_project, InfeasibleError, effective_duration,
                            number_of_runs, HOURS_PER_MONTH)

ONE = {"on_demand": 1.0, "reserved_1y": 0.6, "reserved_3y": 0.4, "spot": 0.2}


# --- Effective duration d_ef (section 4.4) -----------------------------

def test_effective_duration_examples_of_the_document():
    # d = 40 h: realistic rate, high rate without checkpoints, high rate with checkpoint every 4 h
    assert effective_duration(40, None, 0.0003) == pytest.approx(40.24, abs=0.01)
    assert effective_duration(40, None, 0.05) == pytest.approx(127.78, abs=0.01)
    assert effective_duration(40, 4, 0.05) == pytest.approx(44.28, abs=0.01)


def test_effective_duration_without_interruptions_is_the_duration():
    assert effective_duration(40, None, 0.0) == 40
    assert effective_duration(40, 3, 0.0) == pytest.approx(40)
    assert effective_duration(40, None, 1e-9) == pytest.approx(40)


def test_effective_duration_small_rate_matches_first_order_formula():
    # rho * cc small: d_ef ~ d (1 + rho cc / 2), on average half a segment is lost per interruption
    d, rho = 10, 0.001
    assert effective_duration(d, None, rho) == pytest.approx(d * (1 + rho * d / 2), rel=1e-4)


def test_effective_duration_last_shorter_segment():
    # 10 h with checkpoint every 4 h: two segments of 4 h and one of 2 h
    rho = 0.1
    f = lambda t: (2.718281828459045 ** (rho * t) - 1) / rho
    assert effective_duration(10, 4, rho) == pytest.approx(2 * f(4) + f(2), rel=1e-9)


# --- Runs R[j] consistent with the horizon ----------------------------

def test_periodic_runs_scale_with_horizon():
    nightly = {"times": 365, "every_months": 12}
    assert number_of_runs(nightly, 12) == 365
    assert number_of_runs(nightly, 6) == 182.5
    assert number_of_runs(nightly, 24) == 730


def test_total_runs_do_not_depend_on_horizon():
    assert number_of_runs({"times": 1}, 6) == number_of_runs({"times": 1}, 36) == 1


# --- Reservations charged for full terms (CR, tau) -------------------

@pytest.mark.parametrize("P, tau_1y, tau_3y", [(12, 1, 1), (18, 2, 1), (24, 2, 1), (36, 3, 1), (48, 4, 2)])
def test_terms_and_cost_of_reservations(build, P, tau_1y, tau_3y):
    catalog, project = build([machine("m", 4, 16, ONE)], [service("s", 1, 1)], horizon_months=P)
    pd = preprocess_project(project, catalog)
    assert pd.H == HOURS_PER_MONTH * P
    assert pd.tau == {"reserved_1y": tau_1y, "reserved_3y": tau_3y}
    assert pd.CR["m", "reserved_1y"] == pytest.approx(730 * 12 * tau_1y * 0.6)
    assert pd.CR["m", "reserved_3y"] == pytest.approx(730 * 36 * tau_3y * 0.4)


# --- Filters (3), (4), (5) -------------------------------------------

def test_filter_3_hardware(build):
    catalog, project = build([machine("small", 2, 4, ONE), machine("big", 8, 32, ONE)],
                             [service("db", 4, 16)])
    pd = preprocess_project(project, catalog)
    assert {i for (_, i, _) in pd.ADM} == {"big"}


def test_filter_4_deadline_uses_machine_speed(build):
    # 3 h on the reference machine, deadline 4 h: the slow machine (speed 0.5) needs 6 h
    catalog, project = build([machine("fast", 4, 16, ONE, cpu_speed=1.0),
                              machine("slow", 4, 16, ONE, cpu_speed=0.5)],
                             [job("etl", 2, 4, duration_h=3, times=12, deadline_h=4)])
    pd = preprocess_project(project, catalog)
    assert pd.d["etl", "slow"] == 6
    assert {i for (_, i, _) in pd.ADM} == {"fast"}


def test_filter_5_services_never_interruptible(build):
    catalog, project = build([machine("m", 4, 16, ONE)], [service("api", 1, 2)])
    pd = preprocess_project(project, catalog)
    assert all(k != "spot" for (_, _, k) in pd.ADM)


def test_filter_5_jobs_interruptible_only_if_they_tolerate_it(build):
    catalog, project = build([machine("m", 4, 16, ONE)],
                             [job("strict", 1, 2, 1, 10, 24, interruptible=False),
                              job("flexible", 1, 2, 1, 10, 24, interruptible=True)])
    pd = preprocess_project(project, catalog)
    assert ("strict", "m", "spot") not in pd.ADM
    assert ("flexible", "m", "spot") in pd.ADM


# --- Infeasibility checks before solving -----------------------------

def test_check_program_that_fits_nowhere(build):
    catalog, project = build([machine("m", 4, 16, ONE)], [service("huge", 64, 512)])
    with pytest.raises(InfeasibleError, match="does not fit in any machine"):
        preprocess_project(project, catalog)


def test_check_deadline_impossible(build):
    catalog, project = build([machine("m", 4, 16, ONE)],
                             [job("long", 1, 2, duration_h=10, times=1, deadline_h=5, every_months=None)])
    with pytest.raises(InfeasibleError, match="cannot meet its deadline"):
        preprocess_project(project, catalog)


def test_check_place_with_needs_enough_copies(build):
    # Every separated copy of the API needs its own cache, but there is only 1 cache
    catalog, project = build([machine("m", 4, 16, ONE)],
                             [service("api", 1, 2, copies=3, separate_copies=True), service("cache", 1, 2)],
                             place_with=[("api", "cache")])
    with pytest.raises(InfeasibleError, match="only has 1 copies"):
        preprocess_project(project, catalog)


def test_check_place_with_no_machine_holds_both(build):
    catalog, project = build([machine("m", 4, 16, ONE)],
                             [service("a", 3, 8), service("b", 3, 8)], place_with=[("a", "b")])
    with pytest.raises(InfeasibleError, match="no machine and plan can hold one copy of each"):
        preprocess_project(project, catalog)


# --- Loader: every problem reported at once --------------------------

def test_loader_collects_all_problems(tmp_path):
    stack = {"name": "bad", "projects": [{
        "name": "P", "horizon_months": 0,
        "programs": [service("a", 1, 2, copies=0), service("b", 1, 2)],
        "keep_apart": [["a", "ghost"]], "place_with": [["a", "b"], ["b", "a"]]}]}
    stack["projects"][0]["keep_apart"].append(["a", "b"])
    path = tmp_path / "stack.json"
    path.write_text(json.dumps(stack), encoding="utf-8")
    with pytest.raises(InputError) as err:
        load_stack(path)
    text = "\n".join(err.value.problems)
    assert "horizon_months" in text
    assert "copies" in text
    assert "unknown program 'ghost'" in text
    assert "both in keep_apart and place_with" in text
