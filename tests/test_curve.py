"""Verification of the cost-commitment curve (section 6)."""
import pytest

from conftest import machine, service, job
from src.preprocess import preprocess_project
from src.model import build_model
from src.curve import commitment_curve, solve_point

PRICES = {"on_demand": 1.0, "reserved_1y": 0.6, "reserved_3y": 0.4, "spot": 0.2}


@pytest.fixture
def curve_of(build, options, solver, settings):
    def _curve(machines, programs, horizon_months=12):
        catalog, project = build(machines, programs, horizon_months)
        pd = preprocess_project(project, catalog)
        model = build_model(pd, options)
        return pd, model, commitment_curve(model, pd, options, solver, settings)
    return _curve


MACHINES = [machine("s", 2, 8, {k: 0.5 * v for k, v in PRICES.items()}), machine("m", 8, 32, PRICES)]
PROGRAMS = [service("api", 2, 4, copies=3, separate_copies=True), service("db", 4, 16),
            job("etl", 4, 8, duration_h=2, times=365, deadline_h=6, interruptible=True)]


def test_curve_goes_from_cheapest_to_no_reservations(curve_of, solve, build):
    _, _, curve = curve_of(MACHINES, PROGRAMS)
    first, last = curve["points"][0], curve["points"][-1]
    _, _, cheapest = solve(*build(MACHINES, PROGRAMS))
    _, _, no_commit = solve(*build(MACHINES, PROGRAMS), budget=0)
    assert first["Z1"] == pytest.approx(cheapest["Z1"])
    assert last["Z2"] == pytest.approx(0) and last["Z1"] == pytest.approx(no_commit["Z1"])
    assert curve["complete"]


def test_curve_points_are_pareto_optimal(curve_of):
    _, _, curve = curve_of(MACHINES, PROGRAMS)
    pts = curve["points"]
    assert len(pts) >= 3
    for a, b in zip(pts, pts[1:]):
        assert b["Z2"] < a["Z2"]          # each point commits less money...
        assert b["Z1"] > a["Z1"]          # ...and costs more (otherwise a would be dominated)
        assert b["flexibility_price"] > 0


def test_no_point_is_missed(curve_of, options, solver, settings):
    # Between two consecutive points, any budget gives one of the two costs
    pd, model, curve = curve_of(MACHINES, PROGRAMS)
    pts = curve["points"]
    for a, b in zip(pts, pts[1:]):
        middle = (a["Z2"] + b["Z2"]) / 2
        sol = solve_point(model, pd, options, solver, settings, middle)
        assert sol["Z1"] == pytest.approx(b["Z1"])


def test_second_pass_removes_useless_commitment(build, options, solver, settings):
    # Spot (without interruptions) costs exactly the same as the reservation, so min Z1 alone could
    # return a solution that reserves for nothing; the second pass must not.
    catalog, project = build([machine("m", 4, 16, {"on_demand": 1.0, "reserved_1y": 0.5, "spot": 0.5}, rate=0.0)],
                             [job("batch", 2, 4, duration_h=1, times=8760, deadline_h=10, interruptible=True)])
    pd = preprocess_project(project, catalog)
    model = build_model(pd, options)
    sol = solve_point(model, pd, options, solver, settings, budget=None)
    assert sol["Z2"] == pytest.approx(0)
