"""Cost-commitment curve (section 6 of the model document).

Two objectives: Z1 = total cost, Z2 = money committed in reservations.
The money committed is turned into a budget, like the budget of the knapsack
problem: min Z1 subject to (1)-(10) and (11) Z2 <= B_R.

Point by point:
  a) solve without budget: cheapest solution (most committed money);
  b) set B_R = (Z2 of the last point) - step and solve again, so the next
     point must commit less money;
  c) repeat until a point commits nothing (Z2 = 0).
Each point is solved in two passes: first min Z1, then min Z2 keeping that
cost, so that among solutions with the same cost the one that commits less
money is kept (otherwise a point could be weakly dominated).

Because there is a finite number of reservation combinations, this finds
every point of the curve.
"""
import pyomo.environ as pe

from src.model import solve_model, extract_solution

MAX_POINTS = 1000          # safety limit for the loop
ZERO_EUR = 1e-6            # amounts below this are treated as 0


def _set_mode(model, budget, second_pass):
    """Activate the constraints and objective of the requested pass."""
    if budget is None:
        model.c11_budget.deactivate()
    else:
        model.B_R = budget
        model.c11_budget.activate()
    if second_pass:
        model.obj_cost.deactivate()
        model.obj_commitment.activate()
        model.c_fix_cost.activate()
    else:
        model.obj_commitment.deactivate()
        model.obj_cost.activate()
        model.c_fix_cost.deactivate()


def solve_point(model, pd, options, solver, settings, budget=None):
    """One point of the curve: min Z1 with Z2 <= budget, then min Z2 keeping Z1.
    Returns the solution, or None if no solution exists with that budget."""
    _set_mode(model, budget, second_pass=False)
    ok, status = solve_model(model, solver, settings)
    if not ok:
        _set_mode(model, None, second_pass=False)
        return None

    cost = pe.value(model.Z1)
    model.Z1_fix = cost + max(ZERO_EUR, 1e-9 * abs(cost))
    _set_mode(model, budget, second_pass=True)
    ok, status = solve_model(model, solver, settings)
    if not ok:
        raise RuntimeError(f"second pass failed ({status}) with budget {budget}")

    sol = extract_solution(model, pd, options)
    sol["budget"] = budget
    _set_mode(model, None, second_pass=False)          # leave the model as it was
    return sol


def commitment_curve(model, pd, options, solver, settings):
    """Every point of the cost-commitment curve, from the cheapest solution
    (most committed) to the solution without reservations."""
    step = options["commitment_curve"]["step_eur"]
    points, budget = [], None

    while len(points) < MAX_POINTS:
        sol = solve_point(model, pd, options, solver, settings, budget)
        if sol is None:
            break                       # no solution commits this little money
        points.append(sol)
        if sol["Z2"] <= ZERO_EUR:
            break                       # reached the point without reservations
        budget = max(sol["Z2"] - step, 0.0)

    # Price of flexibility: extra cost per unit of money no longer committed,
    # compared with the previous (cheaper, more committed) point.
    for prev, cur in zip(points, points[1:]):
        released = prev["Z2"] - cur["Z2"]
        cur["flexibility_price"] = (cur["Z1"] - prev["Z1"]) / released if released > ZERO_EUR else None
    if points:
        points[0]["flexibility_price"] = None

    return {"project": pd.name, "P": pd.P, "points": points,
            "complete": bool(points) and points[-1]["Z2"] <= ZERO_EUR}


def print_curve(curve, currency="EUR"):
    """Text table of the curve, in the style of the class exercises."""
    print(f"\nCost-commitment curve, project {curve['project']} (P = {curve['P']} months)")
    print(f"{'#':>3}{'Committed Z2':>15}{'Total cost Z1':>16}{'Price flex.':>13}  Reservations")
    print("-" * 90)
    for n, p in enumerate(curve["points"], 1):
        res = ", ".join(f"{r['count']}x {r['machine']} {r['plan']}" for r in p["reservations"]) or "none"
        price = f"{p['flexibility_price']:.2f}" if p["flexibility_price"] is not None else "-"
        print(f"{n:>3}{p['Z2']:>15,.0f}{p['Z1']:>16,.0f}{price:>13}  {res}")
    if not curve["complete"]:
        print("(the curve stops before Z2 = 0: some program cannot run without a reservation)")
