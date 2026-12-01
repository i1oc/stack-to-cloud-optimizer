"""Solve a stack from the command line and save the results.

Usage:
    python run.py data/stacks/example_stack.json
    python run.py data/stacks/example_stack.json --catalog data/catalogs/other.json

For each project of the stack: optimal solution, cost-commitment curve and
comparison with the references. Results are printed and saved as JSON in the
results folder of config/settings.json.
"""
import argparse
import json
from datetime import datetime
from pathlib import Path

from src.loader import PROJECT_ROOT, load_catalog, load_stack, load_options, load_settings, InputError
from src.preprocess import preprocess_stack, InfeasibleError
from src.model import build_model, make_solver, solve_model, extract_solution, print_solution
from src.curve import commitment_curve, print_curve
from src.baselines import compute_baselines, print_baselines


def main():
    parser = argparse.ArgumentParser(description="Choose cloud machines and payment plans for a stack.")
    parser.add_argument("stack", help="stack JSON file")
    parser.add_argument("--catalog", help="catalog JSON file (default: the one in config/settings.json)")
    parser.add_argument("--options", default="config/options.json")
    parser.add_argument("--settings", default="config/settings.json")
    args = parser.parse_args()

    try:
        settings = load_settings(args.settings)
        options = load_options(args.options)
        catalog = load_catalog(args.catalog or settings["paths"]["default_catalog"])
        stack = load_stack(args.stack)
        projects = preprocess_stack(stack, catalog)
    except (InputError, InfeasibleError) as err:
        raise SystemExit(f"Cannot solve:\n{err}")

    currency = catalog["meta"]["currency"]
    if catalog["meta"]["illustrative_prices"]:
        print("WARNING: the catalog has illustrative prices, not real ones.")
    for w in stack["warnings"]:
        print("WARNING:", w)

    solver = make_solver(settings)
    results = {
        "stack": stack["name"], "stack_file": stack["path"],
        "catalog": catalog["meta"], "options": options, "solver": settings["solver"],
        "run_at": datetime.now().isoformat(timespec="seconds"),
        "projects": [],
    }

    for pd in projects:
        model = build_model(pd, options)
        ok, status = solve_model(model, solver, settings)
        if not ok:
            print(f"\nProject {pd.name}: no solution ({status})")
            results["projects"].append({"project": pd.name, "status": status})
            continue
        optimum = extract_solution(model, pd, options)
        optimum["status"] = status
        print_solution(optimum, currency)

        project = next(p for p in stack["projects"] if p["name"] == pd.name)
        baselines = compute_baselines(project, catalog, options, solver, settings)
        print_baselines(optimum, baselines, currency)

        curve = None
        if options["commitment_curve"]["compute"]:
            curve = commitment_curve(model, pd, options, solver, settings)
            print_curve(curve, currency)

        results["projects"].append({"project": pd.name, "optimum": optimum,
                                    "baselines": baselines, "curve": curve})

    out_dir = PROJECT_ROOT / settings["paths"]["results_dir"]
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / f"{Path(args.stack).stem}.json"
    out_file.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nResults saved in {out_file.relative_to(PROJECT_ROOT)}")


if __name__ == "__main__":
    main()
