"""Pyomo model of section 7 of the model document, for one project.

Structure (same order as the class exercises):
    SETS -> PARAMS -> VARS -> OBJECTIVES -> CONSTRAINTS
Constraint names carry the number they have in the document
(c1_copies, c6b_cpu, c7c_keep_apart, ...).

Constraints (3), (4) and (5) do not appear here: they only depend on
parameters and were applied in preprocess.py, so the variables x only
exist for admissible (program, machine, plan) combinations (set ADM).
"""
import pyomo.environ as pe
import pyomo.opt as po


def build_model(pd, options):
    """Build the model for one project (ProjectData from preprocess.py)."""
    model = pe.ConcreteModel(name=pd.name)

    # ------------------------------------------------------------------
    # SETS
    # ------------------------------------------------------------------
    model.J = pe.Set(initialize=pd.J)
    model.J_S = pe.Set(within=model.J, initialize=pd.J_S)
    model.J_T = pe.Set(within=model.J, initialize=pd.J_T)
    model.I = pe.Set(initialize=pd.I)
    model.K = pe.Set(initialize=pd.K)
    model.K_R = pe.Set(within=model.K, initialize=pd.K_R)
    model.K_S = pe.Set(within=model.K, initialize=pd.K_S)
    model.K_F = pe.Set(within=model.K, initialize=pd.K_F)
    K_OD = [k for k in pd.K_F if k not in pd.K_R]                   # on-demand plan(s)

    # Admissible combinations (program, machine, plan), like the arcs of a network
    model.ADM = pe.Set(dimen=3, initialize=pd.ADM)
    # (machine, plan) pairs offered by the catalog: all, reliable and reserved
    model.IK = pe.Set(dimen=2, initialize=pd.IK)
    model.IK_F = pe.Set(dimen=2, initialize=[(i, k) for (i, k) in pd.IK if k in pd.K_F])
    model.IK_R = pe.Set(dimen=2, initialize=[(i, k) for (i, k) in pd.IK if k in pd.K_R])
    # Programs that must keep all copies together (D[j] = 0)
    model.J_ND = pe.Set(within=model.J, initialize=[j for j in pd.J if not pd.D[j]])
    model.ADM_ND = pe.Set(dimen=3, initialize=[a for a in pd.ADM if not pd.D[a[0]]])
    # Service combinations on reliable plans (they are packed into machines)
    ADM_SF = [(j, i, k) for (j, i, k) in pd.ADM if j in pd.J_S and k in pd.K_F]
    model.ADM_SF = pe.Set(dimen=3, initialize=ADM_SF)
    # Job combinations
    model.ADM_T = pe.Set(dimen=3, initialize=[a for a in pd.ADM if a[0] in pd.J_T])

    model.BINS = pe.Set(dimen=3, initialize=pd.BINS)            # candidate machines (i, k, b)
    model.Y_IDX = pe.Set(dimen=4, initialize=pd.Y_IDX)
    model.V_IDX = pe.Set(dimen=4, initialize=pd.V_IDX)
    model.E = pe.Set(dimen=2, initialize=pd.E)                  # keep apart
    model.G = pe.Set(dimen=2, initialize=pd.G)                  # place with

    # ------------------------------------------------------------------
    # PARAMS
    # ------------------------------------------------------------------
    model.H = pe.Param(initialize=pd.H)
    model.CPU = pe.Param(model.I, initialize=pd.CPU)
    model.RAM = pe.Param(model.I, initialize=pd.RAM)
    model.GPU = pe.Param(model.I, initialize=pd.GPU)
    model.C = pe.Param(model.IK, initialize=pd.C)
    model.CR = pe.Param(model.IK_R, initialize=pd.CR)
    model.cpu = pe.Param(model.J, initialize=pd.cpu)
    model.ram = pe.Param(model.J, initialize=pd.ram)
    model.gpu = pe.Param(model.J, initialize=pd.gpu)
    model.Q = pe.Param(model.J, initialize=pd.Q)
    model.R = pe.Param(model.J_T, initialize=pd.R)
    model.d_ef = pe.Param(model.ADM_T, initialize={a: pd.d_ef[a] for a in pd.ADM if a[0] in pd.J_T})
    model.Qmin = pe.Param(model.J_T, initialize=pd.Qmin)

    # Mutable parameters, changed between solves without rebuilding the model
    model.B_R = pe.Param(initialize=0.0, mutable=True)      # commitment budget (11)
    model.Z1_fix = pe.Param(initialize=0.0, mutable=True)   # cost fixed in the second pass

    # ------------------------------------------------------------------
    # VARS
    # ------------------------------------------------------------------
    model.x = pe.Var(model.ADM, within=pe.NonNegativeIntegers)       # copies of j on (i, k)
    model.u = pe.Var(model.ADM_ND, within=pe.Binary)                 # non-divisible j goes to (i, k)
    model.m = pe.Var(model.IK_F, within=pe.NonNegativeIntegers)      # service machines of (i, k)
    model.n = pe.Var(model.IK_R, within=pe.NonNegativeIntegers)      # reserved machines bought
    model.y = pe.Var(model.Y_IDX, within=pe.NonNegativeIntegers)  # copies of j on machine b
    model.z = pe.Var(model.BINS, within=pe.Binary)                # machine b is used
    model.v = pe.Var(model.V_IDX, within=pe.Binary)               # j is present on machine b

    # ------------------------------------------------------------------
    # OBJECTIVES (section 6)
    # ------------------------------------------------------------------
    def Z1_rule(model):
        reserved = sum(model.CR[i, k] * model.n[i, k] for (i, k) in model.IK_R)
        on_demand_services = sum(model.H * model.C[i, k] * model.m[i, k]
                                 for (i, k) in model.IK_F if k in K_OD)
        jobs_pay_per_use = sum(model.R[j] * model.d_ef[j, i, k] * model.C[i, k] * model.x[j, i, k]
                               for (j, i, k) in model.ADM_T if k not in model.K_R)
        return reserved + on_demand_services + jobs_pay_per_use

    def Z2_rule(model):
        return sum(model.CR[i, k] * model.n[i, k] for (i, k) in model.IK_R)

    model.Z1 = pe.Expression(rule=Z1_rule)      # total cost over the horizon
    model.Z2 = pe.Expression(rule=Z2_rule)      # money committed in reservations

    # Main objective: minimum total cost
    model.obj_cost = pe.Objective(expr=model.Z1, sense=pe.minimize)
    # Second pass of the commitment curve: min Z2 with Z1 fixed (deactivated by default)
    model.obj_commitment = pe.Objective(expr=model.Z2, sense=pe.minimize)
    model.obj_commitment.deactivate()

    # ------------------------------------------------------------------
    # CONSTRAINTS (section 7)
    # ------------------------------------------------------------------

    # (1) All copies assigned
    def c1_copies_rule(model, j):
        return sum(model.x[jj, i, k] for (jj, i, k) in model.ADM if jj == j) == model.Q[j]
    model.c1_copies = pe.Constraint(model.J, rule=c1_copies_rule)

    # (2) Non-divisible programs: all copies on the same (i, k)
    def c2a_together_rule(model, j, i, k):
        return model.x[j, i, k] == model.Q[j] * model.u[j, i, k]
    model.c2a_together = pe.Constraint(model.ADM_ND, rule=c2a_together_rule)

    def c2b_one_combination_rule(model, j):
        return sum(model.u[jj, i, k] for (jj, i, k) in model.ADM_ND if jj == j) == 1
    model.c2b_one_combination = pe.Constraint(model.J_ND, rule=c2b_one_combination_rule)

    # (3), (4), (5): applied in preprocess.py (set ADM)

    # (6a) Copies split among concrete machines
    def c6a_split_rule(model, j, i, k):
        return sum(model.y[j, i, k, b] for b in range(1, pd.Bmax[i, k] + 1)) == model.x[j, i, k]
    model.c6a_split = pe.Constraint(model.ADM_SF, rule=c6a_split_rule)

    # (6b) Capacity of each machine (CPU, RAM, GPU)
    def _load(model, i, k, b, need):
        return sum(need[j] * model.y[j, i, k, b] for j in model.J_S if (j, i, k, b) in model.Y_IDX)

    def c6b_cpu_rule(model, i, k, b):
        return _load(model, i, k, b, model.cpu) <= model.CPU[i] * model.z[i, k, b]

    def c6b_ram_rule(model, i, k, b):
        return _load(model, i, k, b, model.ram) <= model.RAM[i] * model.z[i, k, b]

    def c6b_gpu_rule(model, i, k, b):
        if model.GPU[i] == 0:
            return pe.Constraint.Skip       # services that need a GPU are not admissible here
        return _load(model, i, k, b, model.gpu) <= model.GPU[i] * model.z[i, k, b]

    model.c6b_cpu = pe.Constraint(model.BINS, rule=c6b_cpu_rule)
    model.c6b_ram = pe.Constraint(model.BINS, rule=c6b_ram_rule)
    model.c6b_gpu = pe.Constraint(model.BINS, rule=c6b_gpu_rule)

    # (6c) Number of open machines
    def c6c_count_rule(model, i, k):
        return model.m[i, k] == sum(model.z[i, k, b] for b in range(1, pd.Bmax[i, k] + 1))
    model.c6c_count = pe.Constraint(model.IK_F, rule=c6c_count_rule)

    # (6d) Symmetry breaking: use machine b before machine b+1
    def c6d_symmetry_rule(model, i, k, b):
        if b == pd.Bmax[i, k]:
            return pe.Constraint.Skip
        return model.z[i, k, b] >= model.z[i, k, b + 1]
    model.c6d_symmetry = pe.Constraint(model.BINS, rule=c6d_symmetry_rule)

    # (7) Anti-affinity: at most one copy of j per machine
    def c7_anti_affinity_rule(model, j, i, k, b):
        if not pd.aa[j]:
            return pe.Constraint.Skip
        return model.y[j, i, k, b] <= model.z[i, k, b]
    model.c7_anti_affinity = pe.Constraint(model.Y_IDX, rule=c7_anti_affinity_rule)

    # (7b) Presence: v = 1 exactly when there is at least one copy of j on b
    def c7b_presence_low_rule(model, j, i, k, b):
        return model.v[j, i, k, b] <= model.y[j, i, k, b]

    def c7b_presence_high_rule(model, j, i, k, b):
        return model.y[j, i, k, b] <= model.Q[j] * model.v[j, i, k, b]

    model.c7b_presence_low = pe.Constraint(model.V_IDX, rule=c7b_presence_low_rule)
    model.c7b_presence_high = pe.Constraint(model.V_IDX, rule=c7b_presence_high_rule)

    # (7c) Keep apart: j and j2 never on the same machine
    def c7c_keep_apart_rule(model, j, j2, i, k, b):
        if (j, i, k, b) not in model.V_IDX or (j2, i, k, b) not in model.V_IDX:
            return pe.Constraint.Skip
        return model.v[j, i, k, b] + model.v[j2, i, k, b] <= model.z[i, k, b]
    model.c7c_keep_apart = pe.Constraint(model.E, model.BINS, rule=c7c_keep_apart_rule)

    # (7d) Place with: every machine with j also has j2
    def c7d_place_with_rule(model, j, j2, i, k, b):
        if (j, i, k, b) not in model.V_IDX:
            return pe.Constraint.Skip
        if (j2, i, k, b) not in model.V_IDX:
            return model.v[j, i, k, b] == 0          # j2 cannot go on this machine
        return model.v[j, i, k, b] <= model.v[j2, i, k, b]
    model.c7d_place_with = pe.Constraint(model.G, model.BINS, rule=c7d_place_with_rule)

    # (8) Capacity of reservations: service machines + hours of jobs
    def c8_reserved_capacity_rule(model, i, k):
        job_hours = sum(model.R[j] * model.d_ef[j, ii, kk] * model.x[j, ii, kk]
                        for (j, ii, kk) in model.ADM_T if ii == i and kk == k)
        return model.H * model.m[i, k] + job_hours <= model.H * model.n[i, k]
    model.c8_reserved_capacity = pe.Constraint(model.IK_R, rule=c8_reserved_capacity_rule)

    # (8b) Simultaneous jobs: all their copies run at the same time and, in the
    #      worst case, at the same time as the other simultaneous jobs, so every
    #      copy needs its own reserved machine besides the service machines
    def c8b_simultaneous_rule(model, i, k):
        copies = [model.x[j, ii, kk] for (j, ii, kk) in model.ADM_T
                  if ii == i and kk == k and pd.sim[j]]
        if not copies:
            return pe.Constraint.Skip
        return model.n[i, k] >= model.m[i, k] + sum(copies)
    model.c8b_simultaneous = pe.Constraint(model.IK_R, rule=c8b_simultaneous_rule)

    # (9) Minimum number of reliable copies of a job
    def c9_min_reliable_rule(model, j):
        if model.Qmin[j] == 0:
            return pe.Constraint.Skip
        return sum(model.x[jj, i, k] for (jj, i, k) in model.ADM_T
                   if jj == j and k in model.K_F) >= model.Qmin[j]
    model.c9_min_reliable = pe.Constraint(model.J_T, rule=c9_min_reliable_rule)

    # (11) Commitment budget (deactivated: activated by the commitment curve)
    model.c11_budget = pe.Constraint(expr=model.Z2 <= model.B_R)
    model.c11_budget.deactivate()

    # Second pass of the commitment curve: keep the cost found (deactivated by default)
    model.c_fix_cost = pe.Constraint(expr=model.Z1 <= model.Z1_fix)
    model.c_fix_cost.deactivate()

    return model


# ----------------------------------------------------------------------
# SOLVE
# ----------------------------------------------------------------------

def make_solver(settings):
    s = settings["solver"]
    solver = po.SolverFactory(s["name"])
    solver.options["TimeLimit"] = s["time_limit_s"]
    solver.options["MIPGap"] = s["mip_gap"]
    if s["threads"]:
        solver.options["Threads"] = s["threads"]
    return solver


def solve_model(model, solver, settings):
    """Solve and return (ok, termination condition as text)."""
    results = solver.solve(model, tee=settings["solver"]["show_log"], load_solutions=False)
    tc = results.solver.termination_condition
    ok = tc in (po.TerminationCondition.optimal, po.TerminationCondition.maxTimeLimit) \
        and len(results.solution) > 0
    if ok:
        model.solutions.load_from(results)
    return ok, str(tc)


# ----------------------------------------------------------------------
# READ THE SOLUTION
# ----------------------------------------------------------------------

def _val(var):
    return int(round(pe.value(var)))


def extract_solution(model, pd, options):
    """Turn the solved model into plain Python data (used by reports and the app)."""
    K_OD = [k for k in pd.K_F if k not in pd.K_R]
    sol = {"project": pd.name, "P": pd.P, "H": pd.H,
           "Z1": pe.value(model.Z1), "Z2": pe.value(model.Z2)}

    sol["assignment"] = [{"program": j, "machine": i, "plan": k, "copies": _val(model.x[j, i, k])}
                         for (j, i, k) in pd.ADM if _val(model.x[j, i, k]) > 0]

    sol["reservations"] = [{"machine": i, "plan": k, "count": _val(model.n[i, k]),
                            "terms": pd.tau[k], "cost": pd.CR[i, k] * _val(model.n[i, k])}
                           for (i, k) in model.IK_R if _val(model.n[i, k]) > 0]

    machines = []
    for (i, k, b) in pd.BINS:
        if _val(model.z[i, k, b]) == 0:
            continue
        content = {j: _val(model.y[j, i, k, b]) for j in pd.J_S
                   if (j, i, k, b) in model.Y_IDX and _val(model.y[j, i, k, b]) > 0}
        machines.append({
            "machine": i, "plan": k, "index": b, "programs": content,
            "cpu_used": sum(pd.cpu[j] * q for j, q in content.items()), "cpu": pd.CPU[i],
            "ram_used": sum(pd.ram[j] * q for j, q in content.items()), "ram": pd.RAM[i],
        })
    sol["service_machines"] = machines
    sol["service_machine_count"] = {f"{i} | {k}": _val(model.m[i, k])
                                    for (i, k) in model.IK_F if _val(model.m[i, k]) > 0}

    # Cost by plan
    by_plan = {k: 0.0 for k in pd.K}
    for r in sol["reservations"]:
        by_plan[r["plan"]] += r["cost"]
    for (i, k) in model.IK_F:
        if k in K_OD:
            by_plan[k] += pd.H * pd.C[i, k] * _val(model.m[i, k])
    for (j, i, k) in pd.ADM:
        if j in pd.J_T and k not in pd.K_R:
            by_plan[k] += pd.R[j] * pd.d_ef[j, i, k] * pd.C[i, k] * _val(model.x[j, i, k])
    sol["cost_by_plan"] = {k: c for k, c in by_plan.items() if c > 0}
    return sol


def print_solution(sol, currency="EUR"):
    """Text tables, in the style of the class exercises."""
    print(f"\nProject {sol['project']}  (P = {sol['P']} months)")
    print(f"Total cost Z1: {sol['Z1']:,.0f} {currency}   |   committed Z2: {sol['Z2']:,.0f} {currency}")
    print(f"Annualised cost: {sol['Z1'] * 12 / sol['P']:,.0f} {currency}/year\n")

    print(f"{'Program':<18}{'Machine':<18}{'Plan':<14}{'Copies':>7}")
    print("-" * 57)
    for a in sol["assignment"]:
        print(f"{a['program']:<18}{a['machine']:<18}{a['plan']:<14}{a['copies']:>7}")

    if sol["service_machines"]:
        print(f"\n{'Machine':<18}{'Plan':<14}{'#':>3}  {'CPU':>9}  {'RAM (GB)':>10}  Programs")
        print("-" * 80)
        for s in sol["service_machines"]:
            progs = ", ".join(f"{j} x{q}" for j, q in s["programs"].items())
            print(f"{s['machine']:<18}{s['plan']:<14}{s['index']:>3}  "
                  f"{s['cpu_used']:>4}/{s['cpu']:<4}  {s['ram_used']:>5}/{s['ram']:<4}  {progs}")

    if sol["reservations"]:
        print(f"\n{'Reserve':<18}{'Plan':<14}{'Count':>6}{'Terms':>7}{'Cost':>12}")
        print("-" * 57)
        for r in sol["reservations"]:
            print(f"{r['machine']:<18}{r['plan']:<14}{r['count']:>6}{r['terms']:>7}{r['cost']:>12,.0f}")

    print("\nCost by plan: " + ", ".join(f"{k} {c:,.0f}" for k, c in sol["cost_by_plan"].items()))
