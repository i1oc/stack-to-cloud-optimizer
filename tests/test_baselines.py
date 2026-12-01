"""Verification of the references used to measure the value of the model."""
import pytest

from conftest import machine, service
from src.baselines import compute_baselines, on_demand_catalog

PRICES = {"on_demand": 1.0, "reserved_1y": 0.6, "spot": 0.2}


def test_on_demand_catalog_keeps_only_on_demand(build):
    catalog, _ = build([machine("m", 4, 16, PRICES), machine("r", 4, 16, {"reserved_1y": 0.5})],
                       [service("a", 1, 2)])
    cat = on_demand_catalog(catalog)
    assert list(cat["plans"]) == ["on_demand"]
    assert list(cat["machines"]) == ["m"]


def test_known_values(build, solve, options, solver, settings):
    # Two services of 2 vCPU, machines of 4 vCPU, P = 12 (8760 h):
    #   naive: 2 machines on demand            = 2 * 8760 * 1.0 = 17520
    #   all on demand: 1 shared machine        = 8760
    #   per program: 2 reserved machines       = 2 * 8760 * 0.6 = 10512
    #   optimum: 1 shared reserved machine     = 5256
    catalog, project = build([machine("m", 4, 16, PRICES)], [service("a", 2, 4), service("b", 2, 4)])
    base = compute_baselines(project, catalog, options, solver, settings)
    _, _, opt = solve(catalog, project)
    assert base["naive"]["Z1"] == pytest.approx(17520)
    assert base["all_on_demand"]["Z1"] == pytest.approx(8760)
    assert base["per_program"]["Z1"] == pytest.approx(10512)
    assert opt["Z1"] == pytest.approx(5256)


def test_optimum_never_worse_than_references(build, solve, options, solver, settings):
    catalog, project = build([machine("s", 2, 8, PRICES), machine("m", 8, 32, PRICES)],
                             [service("api", 2, 4, copies=3, separate_copies=True), service("db", 4, 16),
                              service("cache", 1, 4)], keep_apart=[("db", "api")])
    base = compute_baselines(project, catalog, options, solver, settings)
    _, _, opt = solve(catalog, project)
    for b in base.values():
        assert opt["Z1"] <= b["Z1"] + 1e-6
    assert base["all_on_demand"]["Z1"] <= base["naive"]["Z1"] + 1e-6
