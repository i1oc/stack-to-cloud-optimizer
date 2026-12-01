"""Verification cases: tiny problems solved with Gurobi whose
correct answer is known by hand."""
import pytest

from conftest import machine, service, job, plans_used, reserved_count

OD_ONLY = {"on_demand": 1.0}


# --- Choice of plan --------------------------------------------------

@pytest.mark.parametrize("hours, expected_plan", [(5000, "on_demand"), (5500, "reserved_1y")])
def test_single_job_break_even(build, solve, hours, expected_plan):
    # Reservation: 730 * 12 * 0.6 = 5256 EUR. On demand: hours * 1 EUR.
    # Below 5256 h on demand is cheaper; above, the reservation.
    catalog, project = build([machine("m", 8, 32, {"on_demand": 1.0, "reserved_1y": 0.6})],
                             [job("batch", 4, 8, duration_h=1, times=hours, deadline_h=10)])
    _, _, sol = solve(catalog, project)
    assert plans_used(sol, "batch") == {expected_plan: 1}
    assert sol["Z1"] == pytest.approx(min(hours, 5256))


PRICES = {"on_demand": 1.0, "reserved_1y": 0.6, "reserved_3y": 0.4}


@pytest.mark.parametrize("P, expected_plan", [(12, "reserved_1y"), (36, "reserved_3y")])
def test_reservation_length_follows_the_horizon(build, solve, P, expected_plan):
    # P = 12: 3 years would cost 26280 * 0.4 = 10512 > 1 year 8760 * 0.6 = 5256
    catalog, project = build([machine("m", 4, 16, PRICES)], [service("api", 1, 2)], horizon_months=P)
    _, _, sol = solve(catalog, project)
    assert plans_used(sol, "api") == {expected_plan: 1}


def test_horizon_multiple_of_all_terms_scales_cost(build, solve):
    machines = [machine("m", 8, 32, {**PRICES, "spot": 0.2})]
    programs = [service("api", 2, 4, copies=2, separate_copies=True),
                job("etl", 4, 8, duration_h=2, times=365, deadline_h=6, interruptible=True)]
    _, _, sol36 = solve(*build(machines, programs, horizon_months=36))
    _, _, sol72 = solve(*build(machines, programs, horizon_months=72))
    assert sol72["Z1"] == pytest.approx(2 * sol36["Z1"])
    key = lambda s: sorted((a["program"], a["machine"], a["plan"], a["copies"]) for a in s["assignment"])
    assert key(sol36) == key(sol72)


def test_services_never_on_interruptible_even_if_cheap(build, solve):
    catalog, project = build([machine("m", 4, 16, {"on_demand": 1.0, "spot": 0.01})], [service("db", 2, 8)])
    _, _, sol = solve(catalog, project)
    assert plans_used(sol, "db") == {"on_demand": 1}


def test_non_divisible_copies_stay_together(build, solve):
    # Mixing the two machines would be cheaper, but D = 0 forces one (machine, plan)
    catalog, project = build([machine("a", 8, 32, {"on_demand": 1.0}), machine("b", 8, 32, {"on_demand": 1.1})],
                             [service("llm", 8, 32, copies=3, divisible=False),
                              service("other", 8, 32, copies=2)])
    _, _, sol = solve(catalog, project)
    combos = {(a["machine"], a["plan"]) for a in sol["assignment"] if a["program"] == "llm"}
    assert len(combos) == 1


# --- Exact packing (6a)-(6d) and placement rules (7)-(7d) ------------

def test_two_small_services_share_one_machine(build, solve):
    catalog, project = build([machine("m", 4, 16, OD_ONLY)], [service("a", 1, 4), service("b", 2, 8)])
    _, _, sol = solve(catalog, project)
    assert len(sol["service_machines"]) == 1
    assert sol["service_machines"][0]["programs"] == {"a": 1, "b": 1}


def test_separated_copies_share_with_other_services(build, solve):
    # 2 DB copies kept apart + 1 API, all 4 GB, machines of 8 GB -> [DB + API] and [DB]
    catalog, project = build([machine("m8", 4, 8, OD_ONLY)],
                             [service("db", 1, 4, copies=2, separate_copies=True), service("api", 1, 4)])
    _, _, sol = solve(catalog, project)
    contents = sorted(tuple(sorted(s["programs"].items())) for s in sol["service_machines"])
    assert contents == [(("api", 1), ("db", 1)), (("db", 1),)]


def test_exact_packing_counts_machines_correctly(build, solve):
    # 3 API copies kept apart (2 vCPU) + DB (4 vCPU) on 4 vCPU machines.
    # Totals would fit in 3 machines, but the DB fills one machine: 4 are needed.
    catalog, project = build([machine("e4", 4, 32, OD_ONLY)],
                             [service("api", 2, 4, copies=3, separate_copies=True), service("db", 4, 32)])
    _, _, sol = solve(catalog, project)
    assert len(sol["service_machines"]) == 4
    assert sol["Z1"] == pytest.approx(4 * 8760)


def test_separated_copies_need_one_machine_each(build, solve):
    catalog, project = build([machine("big", 16, 64, OD_ONLY)],
                             [service("api", 1, 2, copies=3, separate_copies=True)])
    _, _, sol = solve(catalog, project)
    assert len(sol["service_machines"]) == 3


@pytest.mark.parametrize("apart, machines_expected", [(False, 1), (True, 2)])
def test_keep_apart(build, solve, apart, machines_expected):
    catalog, project = build([machine("e8", 8, 64, OD_ONLY)], [service("api", 2, 4), service("db", 4, 32)],
                             keep_apart=[("db", "api")] if apart else [])
    _, _, sol = solve(catalog, project)
    assert len(sol["service_machines"]) == machines_expected
    together = any({"db", "api"} <= set(s["programs"]) for s in sol["service_machines"])
    assert together == (not apart)


def test_place_with(build, solve):
    # Without the rule the cache would go to the cheaper big machine on its own;
    # with it, it must share a machine with an API copy.
    catalog, project = build([machine("s4", 4, 16, {"on_demand": 0.2}), machine("e8", 8, 64, {"on_demand": 0.5})],
                             [service("api", 2, 4, copies=3, separate_copies=True), service("cache", 1, 8)],
                             place_with=[("cache", "api")])
    _, _, sol = solve(catalog, project)
    for s in sol["service_machines"]:
        if "cache" in s["programs"]:
            assert "api" in s["programs"]


# --- Reservations: hour pool (8) and simultaneous jobs (8b) ----------

@pytest.mark.parametrize("simultaneous, reserved_expected", [(False, 2), (True, 4)])
def test_simultaneous_copies_need_simultaneous_machines(build, solve, simultaneous, reserved_expected):
    # 4 peak copies of 8 h a day: 4 * 8 * 365 = 11680 h fit in 2 reservations (17520 h),
    # but if they run at the same time 4 machines are needed.
    catalog, project = build([machine("m", 4, 16, {"on_demand": 1.0, "reserved_1y": 0.3})],
                             [job("peak", 2, 4, duration_h=8, times=365, deadline_h=24, copies=4,
                                  simultaneous=simultaneous)])
    _, _, sol = solve(catalog, project)
    assert reserved_count(sol) == reserved_expected


@pytest.mark.parametrize("both_simultaneous, reserved_expected", [(False, 2), (True, 4)])
def test_different_simultaneous_jobs_add_up(build, solve, both_simultaneous, reserved_expected):
    # Two jobs of 2 copies, 8 h a day: 2 * 2 * 8 * 365 = 11680 h fit in 2 reservations.
    # If both are simultaneous they may coincide, so 2 + 2 = 4 machines are needed
    # (one constraint per job would only ask for 2). Each reservation: 8760 * 0.3 = 2628.
    catalog, project = build([machine("m", 4, 16, {"on_demand": 1.0, "reserved_1y": 0.3})],
                             [job("api_peak", 2, 4, duration_h=8, times=365, deadline_h=24, copies=2,
                                  simultaneous=True),
                              job("report", 2, 4, duration_h=8, times=365, deadline_h=24, copies=2,
                                  simultaneous=both_simultaneous)])
    _, _, sol = solve(catalog, project)
    assert reserved_count(sol) == reserved_expected
    assert sol["Z1"] == pytest.approx(reserved_expected * 2628)


def test_reservation_shared_by_service_and_jobs(build, solve):
    # One reserved machine: the service uses it all the time, so the job needs another one
    catalog, project = build([machine("m", 4, 16, {"on_demand": 1.0, "reserved_1y": 0.5})],
                             [service("db", 4, 16), job("batch", 4, 16, duration_h=1, times=8000, deadline_h=5)])
    _, _, sol = solve(catalog, project)
    assert reserved_count(sol, "reserved_1y") == 2


# --- Commitment budget (11) ------------------------------------------

def test_zero_budget_means_no_reservations(build, solve):
    machines = [machine("m", 8, 32, {**PRICES, "spot": 0.2})]
    programs = [service("api", 2, 4, copies=2, separate_copies=True),
                job("etl", 4, 8, duration_h=2, times=365, deadline_h=6, interruptible=True)]
    _, _, sol0 = solve(*build(machines, programs), budget=0)
    assert sol0["Z2"] == pytest.approx(0)
    assert reserved_count(sol0) == 0
    # Same cost as a catalog without reserved plans
    no_reserved = [machine("m", 8, 32, {"on_demand": 1.0, "spot": 0.2})]
    _, _, sol_nr = solve(*build(no_reserved, programs))
    assert sol0["Z1"] == pytest.approx(sol_nr["Z1"])


def test_more_budget_never_increases_cost(build, solve):
    machines = [machine("m", 8, 32, {**PRICES, "spot": 0.2})]
    programs = [service("api", 2, 4, copies=3, separate_copies=True), service("db", 4, 16)]
    costs = [solve(*build(machines, programs), budget=b)[2]["Z1"] for b in (0, 6000, 12000, 1e9)]
    assert all(a >= b - 1e-6 for a, b in zip(costs, costs[1:]))
