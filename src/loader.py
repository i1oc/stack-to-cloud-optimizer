"""Load and validate the input files: catalog, stack, options and settings.

The format of every file is described in FORMAT.md. Each loader returns a
normalized dictionary (defaults filled in) or raises InputError with the full
list of problems found, so the user can fix them all at once.
"""
import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]

PLAN_TYPES = {"on_demand", "reserved", "interruptible"}
PROGRAM_TYPES = {"service", "job"}
JOB_FIELDS = {"duration_h", "runs", "deadline_h", "interruptible", "checkpoint_h",
              "simultaneous", "min_reliable_copies"}


class InputError(Exception):
    """An input file is invalid. `problems` lists every problem found."""

    def __init__(self, source, problems):
        self.source = str(source)
        self.problems = problems
        super().__init__(f"{source}:\n  - " + "\n  - ".join(problems))


def project_path(path):
    """Path relative to the project root when the file is inside it, so the
    results do not carry the folders of the computer where they were run."""
    path = Path(path)
    try:
        return path.resolve().relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return str(path)


def read_json(path):
    path = Path(path)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    with open(path, encoding="utf-8") as f:
        return json.load(f), path


# ----------------------------------------------------------------------
# Small validation helpers: they append a message to `problems` and return
# True if the value is valid.
# ----------------------------------------------------------------------

def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _check_number(value, label, problems, minimum=0.0, strict=False, integer=False):
    valid = _is_number(value)
    if valid and integer:
        valid = float(value).is_integer()
    if valid:
        valid = value > minimum if strict else value >= minimum
    if not valid:
        kind = "an integer" if integer else "a number"
        sign = ">" if strict else ">="
        problems.append(f"{label} must be {kind} {sign} {minimum} (got {value!r})")
    return valid


def _check_bool(value, label, problems):
    if not isinstance(value, bool):
        problems.append(f"{label} must be true or false (got {value!r})")
        return False
    return True


def _require(data, keys, label, problems):
    missing = [k for k in keys if k not in data]
    for k in missing:
        problems.append(f"{label}: missing required field '{k}'")
    return not missing


# ----------------------------------------------------------------------
# Catalog
# ----------------------------------------------------------------------

def load_catalog(path):
    """Return {'meta', 'plans', 'machines'} with defaults filled in."""
    data, path = read_json(path)
    problems = []
    _require(data, ["provider", "region", "currency", "source", "speed_reference",
                    "plans", "default_wait_h", "machines"], "catalog", problems)
    if problems:
        raise InputError(path, problems)

    illustrative = data.get("illustrative_prices", False)
    _check_bool(illustrative, "illustrative_prices", problems)
    if not illustrative and not data.get("query_date"):
        problems.append("query_date is required when prices are not illustrative")

    # Plans
    plans = {}
    for plan_id, plan in data["plans"].items():
        ptype = plan.get("type")
        if ptype not in PLAN_TYPES:
            problems.append(f"plan '{plan_id}': type must be one of {sorted(PLAN_TYPES)}")
            continue
        months = None
        if ptype == "reserved":
            if _check_number(plan.get("months"), f"plan '{plan_id}' months", problems,
                             strict=True, integer=True):
                months = int(plan["months"])
        plans[plan_id] = {"type": ptype, "months": months}

    default_wait = {}
    for plan_id in plans:
        value = data["default_wait_h"].get(plan_id)
        if _check_number(value, f"default_wait_h.{plan_id}", problems):
            default_wait[plan_id] = float(value)

    # Machines
    machines = {}
    for m in data["machines"]:
        mid = m.get("id", "?")
        label = f"machine '{mid}'"
        if not _require(m, ["id", "cpu", "ram_gb", "price_per_h"], label, problems):
            continue
        if mid in machines:
            problems.append(f"{label}: duplicated id")
            continue
        _check_number(m["cpu"], f"{label} cpu", problems, strict=True)
        _check_number(m["ram_gb"], f"{label} ram_gb", problems, strict=True)
        gpu = m.get("gpu", 0)
        vram = m.get("vram_gb", 0)
        _check_number(gpu, f"{label} gpu", problems, integer=True)
        _check_number(vram, f"{label} vram_gb", problems)
        cpu_speed = m.get("cpu_speed", 1.0)
        _check_number(cpu_speed, f"{label} cpu_speed", problems, strict=True)
        gpu_speed = m.get("gpu_speed")
        if _is_number(gpu) and gpu > 0:
            _check_number(gpu_speed, f"{label} gpu_speed", problems, strict=True)

        price, wait, rho = {}, {}, {}
        if not m["price_per_h"]:
            problems.append(f"{label}: price_per_h needs at least one plan")
        for plan_id, value in m["price_per_h"].items():
            if plan_id not in plans:
                problems.append(f"{label}: price for unknown plan '{plan_id}'")
                continue
            if not _check_number(value, f"{label} price_per_h.{plan_id}", problems):
                continue
            price[plan_id] = float(value)
            wait[plan_id] = float(m.get("wait_h", {}).get(plan_id, default_wait.get(plan_id, 0.0)))
            if plans[plan_id]["type"] == "interruptible":
                rate = m.get("interruption_rate_per_h")
                if _check_number(rate, f"{label} interruption_rate_per_h", problems):
                    rho[plan_id] = float(rate)
            else:
                rho[plan_id] = 0.0
        for plan_id in m.get("wait_h", {}):
            if plan_id not in price:
                problems.append(f"{label}: wait_h for plan '{plan_id}' without a price")

        machines[mid] = {
            "family": m.get("family"),
            "cpu": m["cpu"], "ram_gb": m["ram_gb"], "gpu": gpu, "vram_gb": vram,
            "cpu_speed": cpu_speed, "gpu_speed": gpu_speed,
            "price": price, "wait": wait, "rho": rho,
        }

    if problems:
        raise InputError(path, problems)

    meta = {k: data.get(k) for k in ["provider", "region", "currency", "query_date",
                                     "source", "speed_reference"]}
    meta["illustrative_prices"] = illustrative
    meta["path"] = project_path(path)
    return {"meta": meta, "plans": plans, "machines": machines}


# ----------------------------------------------------------------------
# Stack
# ----------------------------------------------------------------------

def _load_program(p, label, problems, warnings):
    """Validate one program and return it with defaults filled in."""
    if not _require(p, ["name", "type", "cpu", "ram_gb"], label, problems):
        return None
    if p["type"] not in PROGRAM_TYPES:
        problems.append(f"{label}: type must be 'service' or 'job'")
        return None

    prog = {
        "name": p["name"],
        "type": p["type"],
        "cpu": p["cpu"], "ram_gb": p["ram_gb"],
        "gpu": p.get("gpu", 0), "vram_gb": p.get("vram_gb", 0),
        "copies": p.get("copies", 1),
        "divisible": p.get("divisible", True),
        "separate_copies": p.get("separate_copies", False),
    }
    _check_number(prog["cpu"], f"{label} cpu", problems, strict=True)
    _check_number(prog["ram_gb"], f"{label} ram_gb", problems, strict=True)
    _check_number(prog["gpu"], f"{label} gpu", problems, integer=True)
    _check_number(prog["vram_gb"], f"{label} vram_gb", problems)
    _check_number(prog["copies"], f"{label} copies", problems, minimum=1, integer=True)
    _check_bool(prog["divisible"], f"{label} divisible", problems)
    _check_bool(prog["separate_copies"], f"{label} separate_copies", problems)

    if prog["type"] == "service":
        extra = sorted(JOB_FIELDS & set(p))
        if extra:
            warnings.append(f"{label}: job fields ignored for a service: {extra}")
        return prog

    # Jobs
    if prog["separate_copies"]:
        problems.append(f"{label}: separate_copies only applies to services")
    if not _require(p, ["duration_h", "runs", "deadline_h"], label, problems):
        return None
    prog.update({
        "duration_h": p["duration_h"],
        "deadline_h": p["deadline_h"],
        "interruptible": p.get("interruptible", False),
        "checkpoint_h": p.get("checkpoint_h"),
        "simultaneous": p.get("simultaneous", False),
        "min_reliable_copies": p.get("min_reliable_copies", 0),
    })
    _check_number(prog["duration_h"], f"{label} duration_h", problems, strict=True)
    _check_number(prog["deadline_h"], f"{label} deadline_h", problems, strict=True)
    _check_bool(prog["interruptible"], f"{label} interruptible", problems)
    _check_bool(prog["simultaneous"], f"{label} simultaneous", problems)
    if prog["checkpoint_h"] is not None:
        _check_number(prog["checkpoint_h"], f"{label} checkpoint_h", problems, strict=True)
    if _check_number(prog["min_reliable_copies"], f"{label} min_reliable_copies",
                     problems, integer=True):
        if _is_number(prog["copies"]) and prog["min_reliable_copies"] > prog["copies"]:
            problems.append(f"{label}: min_reliable_copies cannot exceed copies")

    runs = p["runs"]
    if not isinstance(runs, dict) or "times" not in runs:
        problems.append(f"{label}: runs must be {{\"times\": n}} or {{\"times\": n, \"every_months\": m}}")
    else:
        _check_number(runs["times"], f"{label} runs.times", problems, strict=True)
        if runs.get("every_months") is not None:
            _check_number(runs["every_months"], f"{label} runs.every_months", problems, strict=True)
        prog["runs"] = {"times": runs["times"], "every_months": runs.get("every_months")}
    return prog


def _load_pairs(raw, field, label, programs, problems):
    pairs = []
    for pair in raw:
        if not (isinstance(pair, list) and len(pair) == 2):
            problems.append(f"{label} {field}: each entry must be a pair [\"A\", \"B\"]")
            continue
        a, b = pair
        if a == b:
            problems.append(f"{label} {field}: pair with the same program twice ({a})")
            continue
        for name in (a, b):
            if name not in programs:
                problems.append(f"{label} {field}: unknown program '{name}'")
            elif programs[name]["type"] != "service":
                problems.append(f"{label} {field}: '{name}' is a job; rules only apply to services")
        pairs.append((a, b))
    return pairs


def load_stack(path):
    """Return {'name', 'description', 'projects', 'warnings'} with defaults filled in."""
    data, path = read_json(path)
    problems, warnings = [], []
    _require(data, ["name", "projects"], "stack", problems)
    if problems:
        raise InputError(path, problems)
    if not data["projects"]:
        raise InputError(path, ["stack has no projects"])

    projects, seen = [], set()
    for proj in data["projects"]:
        pname = proj.get("name", "?")
        label = f"project '{pname}'"
        if not _require(proj, ["name", "horizon_months", "programs"], label, problems):
            continue
        if pname in seen:
            problems.append(f"{label}: duplicated name")
        seen.add(pname)
        _check_number(proj["horizon_months"], f"{label} horizon_months", problems,
                      strict=True, integer=True)
        if not proj["programs"]:
            problems.append(f"{label}: no programs")

        programs = {}
        for p in proj["programs"]:
            plabel = f"{label} program '{p.get('name', '?')}'"
            prog = _load_program(p, plabel, problems, warnings)
            if prog is None:
                continue
            if prog["name"] in programs:
                problems.append(f"{plabel}: duplicated name")
                continue
            programs[prog["name"]] = prog

        keep_apart = _load_pairs(proj.get("keep_apart", []), "keep_apart", label, programs, problems)
        place_with = _load_pairs(proj.get("place_with", []), "place_with", label, programs, problems)
        apart_set = {frozenset(pair) for pair in keep_apart}
        for a, b in place_with:
            if frozenset((a, b)) in apart_set:
                problems.append(f"{label}: ({a}, {b}) is both in keep_apart and place_with")

        projects.append({"name": pname, "horizon_months": proj["horizon_months"],
                         "programs": programs, "keep_apart": keep_apart,
                         "place_with": place_with})

    if problems:
        raise InputError(path, problems)
    return {"name": data["name"], "description": data.get("description", ""),
            "projects": projects, "warnings": warnings, "path": project_path(path)}


# ----------------------------------------------------------------------
# Options and settings
# ----------------------------------------------------------------------

DEFAULT_OPTIONS = {
    "commitment_curve": {"compute": True, "step_eur": 1.0},
}

DEFAULT_SETTINGS = {
    "solver": {"name": "gurobi_direct", "time_limit_s": 300, "mip_gap": 1e-4,
               "threads": 0, "show_log": False},
    "paths": {"catalogs_dir": "data/catalogs", "stacks_dir": "data/stacks",
              "results_dir": "results",
              "default_catalog": "data/catalogs/catalog_example.json"},
}


def _merge(defaults, data):
    out = {}
    for key, value in defaults.items():
        if isinstance(value, dict):
            out[key] = _merge(value, data.get(key, {}))
        else:
            out[key] = data.get(key, value)
    return out


def load_options(path="config/options.json"):
    data, path = read_json(path)
    opts = _merge(DEFAULT_OPTIONS, data)
    problems = []
    curve = opts["commitment_curve"]
    _check_bool(curve["compute"], "commitment_curve.compute", problems)
    _check_number(curve["step_eur"], "commitment_curve.step_eur", problems, strict=True)
    if problems:
        raise InputError(path, problems)
    return opts


def load_settings(path="config/settings.json"):
    data, path = read_json(path)
    settings = _merge(DEFAULT_SETTINGS, data)
    problems = []
    s = settings["solver"]
    _check_number(s["time_limit_s"], "solver.time_limit_s", problems, strict=True)
    _check_number(s["mip_gap"], "solver.mip_gap", problems)
    _check_number(s["threads"], "solver.threads", problems, integer=True)
    _check_bool(s["show_log"], "solver.show_log", problems)
    if problems:
        raise InputError(path, problems)
    return settings
