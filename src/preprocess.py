"""Preprocessing: compute every derived parameter before building the model.

For one project and one catalog this module builds the sets and parameters
of sections 3 and 4.4 of the model document (H, tau, CR, A, d, d_ef, Bmax),
applies the parameter-only constraints (3), (4) and (5) as filters on the
admissible (program, machine, plan) combinations, and runs the
infeasibility checks of section 7 before any solver is called.

Names follow the model document so the code can be read next to it.
"""
import math
from dataclasses import dataclass, field

HOURS_PER_MONTH = 730          # 8760 h / 12 months


class InfeasibleError(Exception):
    """The project cannot be solved. `problems` explains why, program by program."""

    def __init__(self, project, problems):
        self.project = project
        self.problems = problems
        super().__init__(f"project '{project}' is infeasible:\n  - " + "\n  - ".join(problems))


@dataclass
class ProjectData:
    """Everything the model needs for one project (sets and parameters)."""
    name: str
    P: int                      # horizon [months]
    H: float                    # horizon [h]

    # Sets
    J: list                     # programs
    J_S: list                   # services
    J_T: list                   # jobs
    I: list                     # machine types
    K: list                     # plans
    K_R: list                   # reserved plans
    K_S: list                   # interruptible plans
    K_F: list                   # reliable plans
    E: list                     # pairs that cannot share a machine
    G: list                     # ordered pairs (j, j2): j must be placed with j2
    J_V: list                   # services that need the presence variable v
    ADM: list                   # admissible (j, i, k) after filters (3), (4), (5)
    IK: list                    # (i, k) pairs the catalog offers (machine has a price for the plan)
    BINS: list                  # candidate service machines (i, k, b), k in K_F
    Y_IDX: list                 # (j, i, k, b) indices of y
    V_IDX: list                 # (j, i, k, b) indices of v

    # Machine parameters
    CPU: dict; RAM: dict; GPU: dict; VRAM: dict
    C: dict                     # price [currency/h], key (i, k)
    W: dict                     # wait [h], key (i, k)
    rho: dict                   # interruption rate [1/h], key (i, k)
    M: dict                     # commitment months of reserved plans
    tau: dict                   # number of terms bought, key k
    CR: dict                    # cost of one reserved machine over the horizon, key (i, k)
    Bmax: dict                  # candidate machines per (i, k)

    # Program parameters
    cpu: dict; ram: dict; gpu: dict; vram: dict
    Q: dict; D: dict; aa: dict
    T: dict; R: dict; L: dict; interruptible: dict; c: dict; sim: dict; Qmin: dict
    A: dict                     # hardware compatibility, key (j, i)
    d: dict                     # duration of one run, key (j, i)
    d_ef: dict                  # effective duration, key (j, i, k)

    warnings: list = field(default_factory=list)

    def describe(self):
        """Short text summary of the size of the project."""
        return (f"Project '{self.name}': P = {self.P} months, H = {self.H:.0f} h | "
                f"{len(self.J_S)} services, {len(self.J_T)} jobs | "
                f"{len(self.I)} machine types, {len(self.K)} plans | "
                f"{len(self.ADM)} admissible (j,i,k), {len(self.BINS)} candidate machines, "
                f"{len(self.Y_IDX)} y, {len(self.V_IDX)} v")


# ----------------------------------------------------------------------
# Effective duration with interruptions (section 4.4)
# ----------------------------------------------------------------------

def expected_segment_time(t, rho):
    """Expected time to finish a segment of length t when interruptions arrive
    at rate rho and each one sends the work back to the start of the segment:
    f(t, rho) = (exp(rho t) - 1) / rho, and f(t, 0) = t."""
    if t <= 0:
        return 0.0
    if rho == 0:
        return t
    return math.expm1(rho * t) / rho


def effective_duration(d, checkpoint, rho):
    """d_ef = ns * f(cc) + f(rs): ns full segments of length cc plus a last,
    shorter segment rs. checkpoint = None means no checkpoints (cc = d)."""
    cc = d if checkpoint is None else min(checkpoint, d)
    ns = math.floor(d / cc + 1e-9)
    rs = max(d - ns * cc, 0.0)
    return ns * expected_segment_time(cc, rho) + expected_segment_time(rs, rho)


def number_of_runs(runs, P):
    """R[j]: runs within the horizon. Periodic jobs scale with P."""
    if runs.get("every_months"):
        return runs["times"] * P / runs["every_months"]
    return float(runs["times"])


# ----------------------------------------------------------------------
# Main function
# ----------------------------------------------------------------------

def preprocess_project(project, catalog):
    """Build ProjectData for one project. Raises InfeasibleError if a check fails."""
    P = int(project["horizon_months"])
    H = HOURS_PER_MONTH * P
    progs = project["programs"]
    plans = catalog["plans"]
    machines = catalog["machines"]

    # --- Sets ---------------------------------------------------------
    J = list(progs)
    J_S = [j for j in J if progs[j]["type"] == "service"]
    J_T = [j for j in J if progs[j]["type"] == "job"]
    I = list(machines)
    K = list(plans)
    K_R = [k for k in K if plans[k]["type"] == "reserved"]
    K_S = [k for k in K if plans[k]["type"] == "interruptible"]
    K_F = [k for k in K if k not in K_S]
    E = list(project["keep_apart"])
    G = list(project["place_with"])
    J_V = [j for j in J_S if any(j in pair for pair in E + G)]
    IK = [(i, k) for i in I for k in K if k in machines[i]["price"]]

    # --- Machine parameters ------------------------------------------
    CPU = {i: machines[i]["cpu"] for i in I}
    RAM = {i: machines[i]["ram_gb"] for i in I}
    GPU = {i: machines[i]["gpu"] for i in I}
    VRAM = {i: machines[i]["vram_gb"] for i in I}
    C = {(i, k): machines[i]["price"][k] for (i, k) in IK}
    W = {(i, k): machines[i]["wait"][k] for (i, k) in IK}
    rho = {(i, k): machines[i]["rho"][k] for (i, k) in IK}

    # Reserved plans are always charged for full terms (section 4.4)
    M = {k: plans[k]["months"] for k in K_R}
    tau = {k: math.ceil(P / M[k]) for k in K_R}
    CR = {(i, k): HOURS_PER_MONTH * M[k] * tau[k] * C[i, k] for (i, k) in IK if k in K_R}

    # --- Program parameters ------------------------------------------
    cpu = {j: progs[j]["cpu"] for j in J}
    ram = {j: progs[j]["ram_gb"] for j in J}
    gpu = {j: progs[j]["gpu"] for j in J}
    vram = {j: progs[j]["vram_gb"] for j in J}
    Q = {j: int(progs[j]["copies"]) for j in J}
    D = {j: progs[j]["divisible"] for j in J}
    aa = {j: progs[j]["separate_copies"] for j in J_S}
    T = {j: progs[j]["duration_h"] for j in J_T}
    R = {j: number_of_runs(progs[j]["runs"], P) for j in J_T}
    L = {j: progs[j]["deadline_h"] for j in J_T}
    interruptible = {j: progs[j]["interruptible"] for j in J_T}
    c = {j: progs[j]["checkpoint_h"] for j in J_T}
    sim = {j: progs[j]["simultaneous"] for j in J_T}
    Qmin = {j: int(progs[j]["min_reliable_copies"]) for j in J_T}

    # --- Hardware compatibility A[j,i] -------------------------------
    A = {(j, i): int(CPU[i] >= cpu[j] and RAM[i] >= ram[j]
                     and GPU[i] >= gpu[j] and VRAM[i] >= vram[j])
         for j in J for i in I}

    # --- Durations d[j,i] and d_ef[j,i,k] (jobs only) ----------------
    d, d_ef = {}, {}
    for j in J_T:
        for i in I:
            if not A[j, i]:
                continue
            speed = machines[i]["gpu_speed"] if gpu[j] > 0 else machines[i]["cpu_speed"]
            d[j, i] = T[j] / speed
            for k in K:
                if (i, k) in C:
                    d_ef[j, i, k] = effective_duration(d[j, i], c[j], rho[i, k])

    # --- Admissible combinations: filters (3), (4), (5) --------------
    ADM = []
    for j in J:
        for (i, k) in IK:
            if not A[j, i]:                                        # (3) hardware
                continue
            if j in J_S:
                if k in K_S:                                       # (5) services never interruptible
                    continue
            else:
                if k in K_S and not interruptible[j]:              # (5) jobs only if they tolerate it
                    continue
                if W[i, k] + d_ef[j, i, k] > L[j]:                 # (4) deadline
                    continue
            ADM.append((j, i, k))

    # --- Candidate service machines (section 4.4) --------------------
    adm_set = set(ADM)
    Bmax = {}
    for (i, k) in IK:
        if k in K_F:
            Bmax[i, k] = sum(Q[j] for j in J_S if (j, i, k) in adm_set)
    BINS = [(i, k, b) for (i, k), n in Bmax.items() for b in range(1, n + 1)]
    Y_IDX = [(j, i, k, b) for (i, k, b) in BINS for j in J_S if (j, i, k) in adm_set]
    J_V_set = set(J_V)
    V_IDX = [idx for idx in Y_IDX if idx[0] in J_V_set]

    # --- Infeasibility checks (section 7) ----------------------------
    problems = _check_feasibility(locals())
    if problems:
        raise InfeasibleError(project["name"], problems)

    return ProjectData(
        name=project["name"], P=P, H=H,
        J=J, J_S=J_S, J_T=J_T, I=I, K=K, K_R=K_R, K_S=K_S, K_F=K_F,
        E=E, G=G, J_V=J_V, ADM=ADM, IK=IK, BINS=BINS, Y_IDX=Y_IDX, V_IDX=V_IDX,
        CPU=CPU, RAM=RAM, GPU=GPU, VRAM=VRAM, C=C, W=W, rho=rho,
        M=M, tau=tau, CR=CR, Bmax=Bmax,
        cpu=cpu, ram=ram, gpu=gpu, vram=vram, Q=Q, D=D, aa=aa,
        T=T, R=R, L=L, interruptible=interruptible, c=c, sim=sim, Qmin=Qmin,
        A=A, d=d, d_ef=d_ef,
    )


def _check_feasibility(v):
    """Necessary conditions for a solution. Returns a list of readable problems."""
    problems = []
    adm_by_prog = {j: [(i, k) for (jj, i, k) in v["ADM"] if jj == j] for j in v["J"]}

    for j in v["J"]:
        if adm_by_prog[j]:
            continue
        fits = [i for i in v["I"] if v["A"][j, i]]
        if not fits:
            problems.append(f"'{j}' does not fit in any machine of the catalog "
                            f"(needs {v['cpu'][j]} vCPU, {v['ram'][j]} GB RAM, "
                            f"{v['gpu'][j]} GPU, {v['vram'][j]} GB VRAM)")
        elif j in v["J_T"]:
            best = min(v["W"][i, k] + v["d_ef"][j, i, k]
                       for i in fits for k in v["K"] if (i, k) in v["C"])
            problems.append(f"'{j}' cannot meet its deadline: the fastest option needs "
                            f"{best:.1f} h (wait + run) and the deadline is {v['L'][j]} h")
        else:
            problems.append(f"'{j}' has no reliable plan on the machines where it fits")

    for j in v["J_T"]:
        if v["Qmin"][j] > 0 and not any(k in v["K_F"] for (_, k) in adm_by_prog[j]):
            problems.append(f"'{j}' needs {v['Qmin'][j]} reliable copies but no reliable "
                            f"plan meets its deadline")

    for (j, j2) in v["G"]:
        if v["aa"][j] and v["Q"][j2] < v["Q"][j]:
            problems.append(f"'{j}' must be placed with '{j2}' and its {v['Q'][j]} copies go on "
                            f"different machines, but '{j2}' only has {v['Q'][j2]} copies")
        together = [
            (i, k) for (i, k) in adm_by_prog[j] if (i, k) in adm_by_prog[j2]
            and v["cpu"][j] + v["cpu"][j2] <= v["CPU"][i]
            and v["ram"][j] + v["ram"][j2] <= v["RAM"][i]
            and v["gpu"][j] + v["gpu"][j2] <= v["GPU"][i]
        ]
        if not together:
            problems.append(f"'{j}' must be placed with '{j2}' but no machine and plan "
                            f"can hold one copy of each")
    return problems


def preprocess_stack(stack, catalog):
    """Preprocess every project of a stack. Collects the problems of all projects
    before raising, so the user sees everything at once."""
    results, errors = [], []
    for project in stack["projects"]:
        try:
            results.append(preprocess_project(project, catalog))
        except InfeasibleError as err:
            errors.append(err)
    if errors:
        raise InfeasibleError(", ".join(e.project for e in errors),
                              [p for e in errors for p in e.problems])
    return results
