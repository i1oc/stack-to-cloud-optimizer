"""Reference solutions to measure the value of the model.

Each reference is what a user would do without the model. They all reuse the
same final model and only change the data it receives:

  naive          every copy on its own machine (the cheapest one where it
                 fits), always on demand: no plan choice and no sharing.
  all_on_demand  the full model, but only the on-demand plan exists:
                 machines are shared, plans are not chosen.
  per_program    the full model solved for each program on its own: plans
                 are chosen, but programs never share machines or reservations.

The gap between a reference and the optimum is the value of what the
reference leaves out.
"""
import copy

from src.preprocess import preprocess_project, InfeasibleError
from src.model import build_model, solve_model, extract_solution

DESCRIPTIONS = {
    "naive": "Each copy on its own machine, on demand",
    "all_on_demand": "Shared machines, on demand only",
    "per_program": "Best plan for each program, no sharing between programs",
}


def on_demand_catalog(catalog):
    """Copy of the catalog with only the on-demand plan(s)."""
    cat = copy.deepcopy(catalog)
    keep = {k for k, p in cat["plans"].items() if p["type"] == "on_demand"}
    cat["plans"] = {k: p for k, p in cat["plans"].items() if k in keep}
    for mach in cat["machines"].values():
        for field in ("price", "wait", "rho"):
            mach[field] = {k: v for k, v in mach[field].items() if k in keep}
    cat["machines"] = {i: m for i, m in cat["machines"].items() if m["price"]}
    return cat


def _solve(project, catalog, options, solver, settings):
    pd = preprocess_project(project, catalog)
    model = build_model(pd, options)
    ok, status = solve_model(model, solver, settings)
    if not ok:
        raise InfeasibleError(project["name"], [f"solver status {status}"])
    return extract_solution(model, pd, options)


def naive(project, catalog):
    """Cheapest on-demand machine for each copy, nothing shared (no solver needed)."""
    pd = preprocess_project(project, on_demand_catalog(catalog))
    total = 0.0
    for j in pd.J:
        options = [(i, k) for (jj, i, k) in pd.ADM if jj == j]
        if j in pd.J_S:
            total += pd.Q[j] * min(pd.H * pd.C[i, k] for (i, k) in options)
        else:
            total += pd.Q[j] * min(pd.R[j] * pd.d_ef[j, i, k] * pd.C[i, k] for (i, k) in options)
    return {"Z1": total, "Z2": 0.0}


def all_on_demand(project, catalog, options, solver, settings):
    sol = _solve(project, on_demand_catalog(catalog), options, solver, settings)
    return {"Z1": sol["Z1"], "Z2": sol["Z2"]}


def per_program(project, catalog, options, solver, settings):
    """Solve each program alone. Rules between programs (keep_apart, place_with)
    do not apply when they are on their own."""
    z1 = z2 = 0.0
    for name, prog in project["programs"].items():
        alone = {"name": f"{project['name']} / {name}", "horizon_months": project["horizon_months"],
                 "programs": {name: prog}, "keep_apart": [], "place_with": []}
        sol = _solve(alone, catalog, options, solver, settings)
        z1 += sol["Z1"]
        z2 += sol["Z2"]
    return {"Z1": z1, "Z2": z2}


def compute_baselines(project, catalog, options, solver, settings):
    """All references for one project. A reference that cannot be computed
    (e.g. a program with no on-demand option) is reported with its reason."""
    runners = {
        "naive": lambda: naive(project, catalog),
        "all_on_demand": lambda: all_on_demand(project, catalog, options, solver, settings),
        "per_program": lambda: per_program(project, catalog, options, solver, settings),
    }
    out = {}
    for name, run in runners.items():
        try:
            out[name] = run()
        except InfeasibleError as err:
            out[name] = {"Z1": None, "Z2": None, "error": "; ".join(err.problems)}
        out[name]["description"] = DESCRIPTIONS[name]
    return out


def print_baselines(optimum, baselines, currency="EUR"):
    """Comparison table: optimum against each reference."""
    print(f"\n{'Solution':<58}{'Cost Z1':>12}{'Saving':>10}")
    print("-" * 80)
    print(f"{'Optimum (this model)':<58}{optimum['Z1']:>12,.0f}{'':>10}")
    for name, b in baselines.items():
        if b["Z1"] is None:
            print(f"{b['description']:<58}{'n/a':>12}   ({b['error']})")
            continue
        saving = 1 - optimum["Z1"] / b["Z1"] if b["Z1"] > 0 else 0.0
        print(f"{b['description']:<58}{b['Z1']:>12,.0f}{saving:>9.1%}")
