"""Shared helpers for the tests.

Every test builds a tiny catalog and project whose correct answer can be
worked out by hand, writes them as JSON (so the loader is tested too) and
checks that the code returns exactly that answer.
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.loader import load_catalog, load_stack, load_options, load_settings   # noqa: E402
from src.preprocess import preprocess_project                                    # noqa: E402
from src.model import build_model, make_solver, solve_model, extract_solution   # noqa: E402

PLANS = {
    "on_demand":   {"type": "on_demand"},
    "reserved_1y": {"type": "reserved", "months": 12},
    "reserved_3y": {"type": "reserved", "months": 36},
    "spot":        {"type": "interruptible"},
}


def machine(mid, cpu, ram_gb, prices, gpu=0, vram_gb=0, cpu_speed=1.0, gpu_speed=None, rate=0.0003):
    """One catalog machine. `prices` maps plan -> price per hour."""
    m = {"id": mid, "cpu": cpu, "ram_gb": ram_gb, "gpu": gpu, "vram_gb": vram_gb,
         "cpu_speed": cpu_speed, "gpu_speed": gpu_speed, "price_per_h": prices}
    if "spot" in prices:
        m["interruption_rate_per_h"] = rate
    return m


def service(name, cpu, ram_gb, **extra):
    return {"name": name, "type": "service", "cpu": cpu, "ram_gb": ram_gb, **extra}


def job(name, cpu, ram_gb, duration_h, times, deadline_h, every_months=12, **extra):
    runs = {"times": times, "every_months": every_months} if every_months else {"times": times}
    return {"name": name, "type": "job", "cpu": cpu, "ram_gb": ram_gb, "duration_h": duration_h,
            "runs": runs, "deadline_h": deadline_h, **extra}


@pytest.fixture
def build(tmp_path):
    """Return a function that writes the JSON files and loads them back."""
    def _build(machines, programs, horizon_months=12, keep_apart=(), place_with=()):
        catalog = {"provider": "test", "region": "test", "currency": "EUR", "source": "test",
                   "illustrative_prices": True, "speed_reference": {"cpu": "ref", "gpu": "ref"},
                   "plans": PLANS, "default_wait_h": {k: 0.0 for k in PLANS},
                   "machines": machines}
        stack = {"name": "test", "projects": [{
            "name": "P", "horizon_months": horizon_months, "programs": programs,
            "keep_apart": [list(p) for p in keep_apart],
            "place_with": [list(p) for p in place_with]}]}
        (tmp_path / "catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
        (tmp_path / "stack.json").write_text(json.dumps(stack), encoding="utf-8")
        return (load_catalog(tmp_path / "catalog.json"),
                load_stack(tmp_path / "stack.json")["projects"][0])
    return _build


@pytest.fixture(scope="session")
def options():
    return load_options()


@pytest.fixture(scope="session")
def settings():
    return load_settings()


@pytest.fixture(scope="session")
def solver(settings):
    return make_solver(settings)


@pytest.fixture
def solve(options, settings, solver):
    """Preprocess, build and solve. Returns (ProjectData, model, solution)."""
    def _solve(catalog, project, budget=None):
        pd = preprocess_project(project, catalog)
        model = build_model(pd, options)
        if budget is not None:
            model.c11_budget.activate()
            model.B_R = budget
        ok, status = solve_model(model, solver, settings)
        assert ok, f"solver status: {status}"
        return pd, model, extract_solution(model, pd, options)
    return _solve


def plans_used(sol, program):
    """{plan: copies} of one program in the solution."""
    out = {}
    for a in sol["assignment"]:
        if a["program"] == program:
            out[a["plan"]] = out.get(a["plan"], 0) + a["copies"]
    return out


def reserved_count(sol, plan=None):
    return sum(r["count"] for r in sol["reservations"] if plan is None or r["plan"] == plan)
