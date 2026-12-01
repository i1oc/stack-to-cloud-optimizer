"""Sensitivity analyses. Each analysis solves the final model on the stacks of
data/stacks with some data changed, and saves the results as JSON in
results/scenarios/. plots.py turns them into figures.

Usage:
    python scenarios.py                      all analyses
    python scenarios.py horizon interruption only these

Analyses:
  value          optimum against the three references (what the model is worth)
  curve          cost-commitment curve of every stack
  horizon        the same stack planned for different horizons P
  interruption   hourly eviction probability of the spot plan (the measure Azure
                 publishes), with the checkpoints of the stack and without checkpoints

A stack that cannot be solved (e.g. a model too large for a size-limited
Gurobi license) is recorded with its error and the analysis goes on.
"""
import copy
import json
import math
import sys
from datetime import datetime

from src.loader import PROJECT_ROOT, load_catalog, load_stack, load_options, load_settings
from src.preprocess import preprocess_project, InfeasibleError
from src.model import build_model, make_solver, solve_model, extract_solution
from src.curve import commitment_curve
from src.baselines import compute_baselines

# ----------------------------------------------------------------------
# Which stacks and values each analysis uses
# ----------------------------------------------------------------------
STACKS = ["startup_web", "ml_team", "data_pipeline"]

VALUE_STACKS = STACKS
CURVE_STACKS = STACKS
HORIZON_STACKS = ["startup_web", "ml_team"]
HORIZON_MONTHS = [3, 6, 9, 12, 15, 18, 21, 24, 30, 36, 42, 48]
INTERRUPTION_STACKS = ["data_pipeline", "ml_team"]
# Probability of eviction in the next hour, the measure Azure publishes in bands
# 0-5%, 5-10%, 10-15%, 15-20%, 20+%. The catalog uses 2.5% (middle of the lowest band).
INTERRUPTION_PROBABILITIES = [0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.075, 0.10, 0.15, 0.20, 0.30]


class Context:
    """Inputs shared by every analysis."""

    def __init__(self):
        self.settings = load_settings()
        self.options = load_options()
        self.catalog = load_catalog(self.settings["paths"]["default_catalog"])
        self.solver = make_solver(self.settings)

    def project(self, stack_name):
        """First (and only) project of a stack file."""
        stack = load_stack(f"data/stacks/{stack_name}.json")
        return stack["projects"][0]

    def solve(self, project, catalog=None):
        """Solve one project. Returns (ProjectData, model, solution) or raises."""
        pd = preprocess_project(project, catalog or self.catalog)
        model = build_model(pd, self.options)
        ok, status = solve_model(model, self.solver, self.settings)
        if not ok:
            raise RuntimeError(f"solver status {status}")
        return pd, model, extract_solution(model, pd, self.options)


def _safe(fn):
    """Run fn(); turn any error into {'error': message} so the analysis continues."""
    try:
        return fn()
    except InfeasibleError as err:
        return {"error": "infeasible: " + "; ".join(err.problems)}
    except Exception as err:                       # e.g. Gurobi license limits
        return {"error": f"{type(err).__name__}: {err}"}


def _summary(sol):
    """The part of a solution the figures need."""
    return {
        "Z1": sol["Z1"], "Z2": sol["Z2"],
        "annualised": sol["Z1"] * 12 / sol["P"],
        "cost_by_plan": sol["cost_by_plan"],
        "reservations": [{k: r[k] for k in ("machine", "plan", "count")} for r in sol["reservations"]],
        "assignment": sol["assignment"],
    }


# ----------------------------------------------------------------------
# Analyses
# ----------------------------------------------------------------------

def run_value(ctx):
    out = {}
    for name in VALUE_STACKS:
        def one():
            project = ctx.project(name)
            _, _, sol = ctx.solve(project)
            base = compute_baselines(project, ctx.catalog, ctx.options, ctx.solver, ctx.settings)
            return {"P": project["horizon_months"], "optimum": _summary(sol), "baselines": base}
        out[name] = _safe(one)
        print(f"  value  {name}: {'error' if 'error' in out[name] else 'ok'}")
    return out


def run_curve(ctx):
    out = {}
    for name in CURVE_STACKS:
        def one():
            project = ctx.project(name)
            pd, model, _ = ctx.solve(project)
            curve = commitment_curve(model, pd, ctx.options, ctx.solver, ctx.settings)
            points = [{"Z1": p["Z1"], "Z2": p["Z2"], "flexibility_price": p["flexibility_price"],
                       "reservations": [{k: r[k] for k in ("machine", "plan", "count")}
                                        for r in p["reservations"]]}
                      for p in curve["points"]]
            return {"P": project["horizon_months"], "complete": curve["complete"], "points": points}
        out[name] = _safe(one)
        n = len(out[name].get("points", []))
        print(f"  curve  {name}: {'error' if 'error' in out[name] else f'{n} points'}")
    return out


def run_horizon(ctx):
    out = {}
    for name in HORIZON_STACKS:
        rows = []
        for P in HORIZON_MONTHS:
            def one():
                project = copy.deepcopy(ctx.project(name))
                project["horizon_months"] = P           # runs per month scale R automatically
                _, _, sol = ctx.solve(project)
                return _summary(sol)
            row = _safe(one)
            row["P"] = P
            rows.append(row)
        out[name] = rows
        errors = sum("error" in r for r in rows)
        print(f"  horizon {name}: {len(rows) - errors} solved, {errors} errors")
    return out


def _set_interruptions(catalog, probability):
    """Same hourly eviction probability p for every spot machine: rho = -ln(1 - p)."""
    cat = copy.deepcopy(catalog)
    rho = -math.log(1 - probability)
    for mach in cat["machines"].values():
        for plan in mach["rho"]:
            if cat["plans"][plan]["type"] == "interruptible":
                mach["rho"][plan] = rho
    return cat


def run_interruption(ctx):
    out = {}
    for name in INTERRUPTION_STACKS:
        rows = []
        for checkpoints in ("as_given", "none"):
            for prob in INTERRUPTION_PROBABILITIES:
                def one():
                    project = copy.deepcopy(ctx.project(name))
                    if checkpoints == "none":
                        for prog in project["programs"].values():
                            if prog["type"] == "job":
                                prog["checkpoint_h"] = None
                    _, _, sol = ctx.solve(project, _set_interruptions(ctx.catalog, prob))
                    return _summary(sol)
                row = _safe(one)
                row.update({"probability": prob, "checkpoints": checkpoints})
                rows.append(row)
        out[name] = rows
        errors = sum("error" in r for r in rows)
        print(f"  interruption {name}: {len(rows) - errors} solved, {errors} errors")
    return out


ANALYSES = {"value": run_value, "curve": run_curve,
            "horizon": run_horizon, "interruption": run_interruption}


def main():
    names = sys.argv[1:] or list(ANALYSES)
    unknown = [n for n in names if n not in ANALYSES]
    if unknown:
        raise SystemExit(f"Unknown analysis {unknown}. Choose from {list(ANALYSES)}")

    ctx = Context()
    out_dir = PROJECT_ROOT / ctx.settings["paths"]["results_dir"] / "scenarios"
    out_dir.mkdir(parents=True, exist_ok=True)
    for name in names:
        print(f"Running {name}...")
        result = {"analysis": name, "run_at": datetime.now().isoformat(timespec="seconds"),
                  "catalog": ctx.catalog["meta"], "results": ANALYSES[name](ctx)}
        path = out_dir / f"{name}.json"
        path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"  saved {path.relative_to(PROJECT_ROOT)}")


if __name__ == "__main__":
    main()
