"""Web interface: edit the catalog and the stack, solve, read the results.

    streamlit run app.py

The interface only edits the input files and shows the results; every
calculation is done by the same code as run.py (src/).
"""
import json
import math
import tempfile
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from src.loader import (PROJECT_ROOT, load_catalog, load_stack, load_options, load_settings,
                        InputError)
from src.preprocess import preprocess_project, InfeasibleError
from src.model import build_model, make_solver, solve_model, extract_solution
from src.curve import commitment_curve
from src.baselines import compute_baselines, DESCRIPTIONS

st.set_page_config(page_title="Cloud plan optimizer", layout="wide")

CATALOGS = PROJECT_ROOT / "data" / "catalogs"
STACKS = PROJECT_ROOT / "data" / "stacks"
PLAN_COLOURS = {"on_demand": "#2a78d6", "reserved_1y": "#eb6834",
                "reserved_3y": "#1baf7a", "spot": "#eda100"}
PLAN_LABELS = {"on_demand": "On demand", "reserved_1y": "Reserved 1 year",
               "reserved_3y": "Reserved 3 years", "spot": "Spot"}
PROGRAM_COLUMNS = ["name", "type", "cpu", "ram_gb", "gpu", "vram_gb", "copies", "divisible",
                   "separate_copies", "duration_h", "runs_times", "runs_every_months",
                   "deadline_h", "interruptible", "checkpoint_h", "simultaneous",
                   "min_reliable_copies"]

st.markdown("""
<style>
  .block-container {padding-top: 2rem; max-width: 1200px;}
  h1 {font-weight: 600; letter-spacing: -0.01em;}
  h2, h3 {font-weight: 600;}
  div[data-testid="stMetricValue"] {font-size: 1.6rem;}
  .note {color: #52514e; font-size: 0.9rem;}
</style>
""", unsafe_allow_html=True)


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------

def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def validate(kind, data):
    """Run the same loader as the command line on in-memory data."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / f"{kind}.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return load_catalog(path) if kind == "catalog" else load_stack(path)


def blank(value):
    return value is None or (isinstance(value, float) and math.isnan(value)) or value == ""


def euros(value):
    return f"{value:,.0f} €"


# ---- catalog <-> table -------------------------------------------------

def catalog_to_frame(catalog):
    plans = list(catalog["plans"])
    rows = []
    for m in catalog["machines"]:
        row = {"id": m["id"], "family": m.get("family", ""), "cpu": m["cpu"],
               "ram_gb": m["ram_gb"], "gpu": m.get("gpu", 0), "vram_gb": m.get("vram_gb", 0)}
        for p in plans:
            row[p] = m["price_per_h"].get(p)
        rows.append(row)
    return pd.DataFrame(rows)


def frame_to_catalog(catalog, frame):
    """Prices and sizes from the table; everything else kept from the file."""
    new = json.loads(json.dumps(catalog))
    by_id = {m["id"]: m for m in catalog["machines"]}
    machines = []
    for _, row in frame.iterrows():
        if blank(row["id"]):
            continue
        m = dict(by_id.get(row["id"], {"cpu_speed": 1.0, "interruption_rate_per_h": 0.0253}))
        m.update({"id": row["id"], "family": row["family"], "cpu": row["cpu"],
                  "ram_gb": row["ram_gb"], "gpu": int(row["gpu"] or 0),
                  "vram_gb": row["vram_gb"] or 0})
        m["price_per_h"] = {p: float(row[p]) for p in catalog["plans"] if not blank(row[p])}
        machines.append(m)
    new["machines"] = machines
    return new


# ---- stack <-> tables --------------------------------------------------

def programs_to_frame(programs):
    defaults = {"gpu": 0, "vram_gb": 0, "copies": 1, "divisible": True, "separate_copies": False,
                "interruptible": False, "simultaneous": False, "min_reliable_copies": 0}
    rows = []
    for p in programs:
        runs = p.get("runs", {})
        row = {c: p.get(c, defaults.get(c)) for c in PROGRAM_COLUMNS}
        row.update({"runs_times": runs.get("times"), "runs_every_months": runs.get("every_months")})
        rows.append(row)
    return pd.DataFrame(rows, columns=PROGRAM_COLUMNS)


def frame_to_programs(frame):
    programs = []
    for _, row in frame.iterrows():
        if blank(row["name"]):
            continue
        p = {"name": row["name"], "type": row["type"] or "service", "cpu": row["cpu"],
             "ram_gb": row["ram_gb"], "gpu": int(row["gpu"] or 0), "vram_gb": row["vram_gb"] or 0,
             "copies": int(row["copies"] or 1), "divisible": bool(row["divisible"])}
        if p["type"] == "service":
            p["separate_copies"] = bool(row["separate_copies"])
        else:
            runs = {"times": row["runs_times"]}
            if not blank(row["runs_every_months"]):
                runs["every_months"] = row["runs_every_months"]
            p.update({"duration_h": row["duration_h"], "runs": runs, "deadline_h": row["deadline_h"],
                      "interruptible": bool(row["interruptible"]),
                      "checkpoint_h": None if blank(row["checkpoint_h"]) else row["checkpoint_h"],
                      "simultaneous": bool(row["simultaneous"]),
                      "min_reliable_copies": int(row["min_reliable_copies"] or 0)})
        programs.append({k: (None if blank(v) and k != "checkpoint_h" else v) for k, v in p.items()})
    return programs


def pairs_frame(pairs):
    return pd.DataFrame(pairs or [], columns=["first", "second"])


def frame_to_pairs(frame):
    return [[r["first"], r["second"]] for _, r in frame.iterrows()
            if not blank(r["first"]) and not blank(r["second"])]


# ----------------------------------------------------------------------
# State
# ----------------------------------------------------------------------

settings = load_settings()
options = load_options()

if "catalog_file" not in st.session_state:
    st.session_state.catalog_file = settings["paths"]["default_catalog"]
if "stack_raw" not in st.session_state:
    st.session_state.stack_raw = read_json(STACKS / "example_stack.json")
    st.session_state.stack_file = "example_stack.json"
if "results" not in st.session_state:
    st.session_state.results = None

st.title("Cloud plan optimizer")
st.markdown('<p class="note">Chooses the machine and the payment plan of every program of a '
            'software stack (on demand, 1-year or 3-year reservation, spot), decides which programs '
            'share a machine and shows how much each euro committed in reservations saves.</p>',
            unsafe_allow_html=True)

tab_catalog, tab_stack, tab_results = st.tabs(["1. Catalog", "2. Stack", "3. Results"])


# ----------------------------------------------------------------------
# 1. Catalog
# ----------------------------------------------------------------------

with tab_catalog:
    files = sorted(p.name for p in CATALOGS.glob("*.json"))
    current = Path(st.session_state.catalog_file).name
    chosen = st.selectbox("Catalog", files, index=files.index(current) if current in files else 0)
    st.session_state.catalog_file = str(CATALOGS / chosen)
    catalog_raw = read_json(CATALOGS / chosen)

    meta = (f"{catalog_raw['provider']}, {catalog_raw['region']}, prices in "
            f"{catalog_raw['currency']} per hour")
    if catalog_raw.get("query_date"):
        meta += f", queried on {catalog_raw['query_date']}"
    st.markdown(f'<p class="note">{meta}.</p>', unsafe_allow_html=True)
    if catalog_raw.get("illustrative_prices"):
        st.warning("This catalog has illustrative prices, not real ones.")

    st.markdown("Reserved prices are the hourly equivalent of the term. "
                "Leave a price empty if the machine does not offer that plan.")
    short = {"on_demand": "On demand", "reserved_1y": "1-year", "reserved_3y": "3-year",
             "spot": "Spot"}
    price_cols = {p: st.column_config.NumberColumn(f"{short.get(p, p)} €/h", min_value=0,
                                                   format="%.4f")
                  for p in catalog_raw["plans"]}
    edited = st.data_editor(
        catalog_to_frame(catalog_raw), num_rows="dynamic", width="stretch", hide_index=True,
        key=f"cat_{chosen}",
        column_config={"id": st.column_config.TextColumn("Machine", required=True),
                       "family": st.column_config.TextColumn("Family"),
                       "cpu": st.column_config.NumberColumn("vCPU", min_value=0),
                       "ram_gb": st.column_config.NumberColumn("RAM (GB)", min_value=0),
                       "gpu": st.column_config.NumberColumn("GPUs", min_value=0, step=1),
                       "vram_gb": st.column_config.NumberColumn("VRAM (GB)", min_value=0),
                       **price_cols})
    catalog_edited = frame_to_catalog(catalog_raw, edited)

    col_a, col_b = st.columns([3, 1])
    new_name = col_a.text_input("Save the edited catalog as", value="", placeholder="my_catalog.json")
    if col_b.button("Save catalog", width="stretch") and new_name:
        name = new_name if new_name.endswith(".json") else new_name + ".json"
        try:
            validate("catalog", catalog_edited)
            (CATALOGS / name).write_text(json.dumps(catalog_edited, indent=2, ensure_ascii=False),
                                         encoding="utf-8")
            st.success(f"Saved data/catalogs/{name}")
        except InputError as err:
            st.error("The catalog has errors:\n\n- " + "\n- ".join(err.problems))


# ----------------------------------------------------------------------
# 2. Stack
# ----------------------------------------------------------------------

with tab_stack:
    files = sorted(p.name for p in STACKS.glob("*.json"))
    col_a, col_b = st.columns([3, 1])
    chosen = col_a.selectbox("Open a stack", files,
                             index=files.index(st.session_state.stack_file)
                             if st.session_state.stack_file in files else 0)
    if col_b.button("Open", width="stretch"):
        st.session_state.stack_raw = read_json(STACKS / chosen)
        st.session_state.stack_file = chosen
        st.session_state.results = None
        st.rerun()

    stack = st.session_state.stack_raw
    stack["name"] = st.text_input("Stack name", value=stack.get("name", ""))
    stack["description"] = st.text_area("Description", value=stack.get("description", ""), height=80)

    names = [p["name"] for p in stack["projects"]]
    col_a, col_b, col_c = st.columns([3, 1, 1])
    selected = col_a.selectbox("Project", range(len(names)), format_func=lambda i: names[i])
    if col_b.button("Add project", width="stretch"):
        stack["projects"].append({"name": f"Project {len(names) + 1}", "horizon_months": 12,
                                  "programs": [], "keep_apart": [], "place_with": []})
        st.rerun()
    if col_c.button("Remove project", width="stretch", disabled=len(names) == 1):
        stack["projects"].pop(selected)
        st.rerun()

    project = stack["projects"][selected]
    col_a, col_b = st.columns([3, 1])
    project["name"] = col_a.text_input("Project name", value=project["name"], key=f"pname_{selected}")
    project["horizon_months"] = col_b.number_input("Horizon (months)", min_value=1, step=1,
                                                   value=int(project["horizon_months"]),
                                                   key=f"P_{selected}")

    st.subheader("Programs")
    st.markdown('<p class="note">Services run all the time; jobs run a number of times. '
                'Job columns (duration, runs, deadline...) are ignored for services. '
                'Runs: times every so many months (leave the months empty for a total in the '
                'horizon). Durations are measured on the reference machine. '
                'Empty checkpoint: the job does not save its progress.</p>', unsafe_allow_html=True)
    programs = st.data_editor(
        programs_to_frame(project["programs"]), num_rows="dynamic", width="stretch",
        hide_index=True, key=f"programs_{st.session_state.stack_file}_{selected}",
        column_config={
            "name": st.column_config.TextColumn("Name", required=True),
            "type": st.column_config.SelectboxColumn("Type", options=["service", "job"], required=True),
            "cpu": st.column_config.NumberColumn("vCPU", min_value=0),
            "ram_gb": st.column_config.NumberColumn("RAM (GB)", min_value=0),
            "gpu": st.column_config.NumberColumn("GPUs", min_value=0, step=1),
            "vram_gb": st.column_config.NumberColumn("VRAM (GB)", min_value=0),
            "copies": st.column_config.NumberColumn("Copies", min_value=1, step=1),
            "divisible": st.column_config.CheckboxColumn("Divisible"),
            "separate_copies": st.column_config.CheckboxColumn("Separate copies"),
            "duration_h": st.column_config.NumberColumn("Duration (h)", min_value=0),
            "runs_times": st.column_config.NumberColumn("Runs", min_value=0),
            "runs_every_months": st.column_config.NumberColumn("Every (months)", min_value=0),
            "deadline_h": st.column_config.NumberColumn("Deadline (h)", min_value=0),
            "interruptible": st.column_config.CheckboxColumn("Interruptible"),
            "checkpoint_h": st.column_config.NumberColumn("Checkpoint (h)", min_value=0),
            "simultaneous": st.column_config.CheckboxColumn("Simultaneous"),
            "min_reliable_copies": st.column_config.NumberColumn("Min. reliable", min_value=0, step=1),
        })
    project["programs"] = frame_to_programs(programs)

    services = [p["name"] for p in project["programs"] if p["type"] == "service"]
    pair_config = {"first": st.column_config.SelectboxColumn("Service", options=services),
                   "second": st.column_config.SelectboxColumn("Service", options=services)}
    col_a, col_b = st.columns(2)
    with col_a:
        st.subheader("Keep apart")
        st.markdown('<p class="note">The two services never share a machine.</p>',
                    unsafe_allow_html=True)
        apart = st.data_editor(pairs_frame(project.get("keep_apart")), num_rows="dynamic",
                               hide_index=True, width="stretch", column_config=pair_config,
                               key=f"apart_{st.session_state.stack_file}_{selected}")
        project["keep_apart"] = frame_to_pairs(apart)
    with col_b:
        st.subheader("Place with")
        st.markdown('<p class="note">Every machine with the first service also has the second.</p>',
                    unsafe_allow_html=True)
        together = st.data_editor(pairs_frame(project.get("place_with")), num_rows="dynamic",
                                  hide_index=True, width="stretch",
                                  column_config=pair_config,
                                  key=f"with_{st.session_state.stack_file}_{selected}")
        project["place_with"] = frame_to_pairs(together)

    st.divider()
    col_a, col_b = st.columns([3, 1])
    save_name = col_a.text_input("Save the stack as", value=st.session_state.stack_file)
    if col_b.button("Save stack", width="stretch"):
        name = save_name if save_name.endswith(".json") else save_name + ".json"
        try:
            validate("stack", stack)
            (STACKS / name).write_text(json.dumps(stack, indent=2, ensure_ascii=False),
                                       encoding="utf-8")
            st.session_state.stack_file = name
            st.success(f"Saved data/stacks/{name}")
        except InputError as err:
            st.error("The stack has errors:\n\n- " + "\n- ".join(err.problems))


# ----------------------------------------------------------------------
# 3. Results
# ----------------------------------------------------------------------

def solve_all(stack_raw, catalog_raw):
    catalog = validate("catalog", catalog_raw)
    stack = validate("stack", stack_raw)
    solver = make_solver(settings)
    out = {"warnings": stack["warnings"], "currency": catalog["meta"]["currency"],
           "illustrative": catalog["meta"]["illustrative_prices"], "projects": []}
    for project in stack["projects"]:
        entry = {"name": project["name"]}
        try:
            pd_ = preprocess_project(project, catalog)
            model = build_model(pd_, options)
            ok, status = solve_model(model, solver, settings)
            if not ok:
                entry["error"] = f"No solution found (solver status: {status})."
            else:
                entry["solution"] = extract_solution(model, pd_, options)
                entry["baselines"] = compute_baselines(project, catalog, options, solver, settings)
                if options["commitment_curve"]["compute"]:
                    entry["curve"] = commitment_curve(model, pd_, options, solver, settings)
        except InfeasibleError as err:
            entry["error"] = "The project cannot be solved:\n\n- " + "\n- ".join(err.problems)
        except Exception as err:
            entry["error"] = f"The solver failed: {err}"
        out["projects"].append(entry)
    return out


def plan_chart(cost_by_plan):
    data = pd.DataFrame({"plan": [PLAN_LABELS.get(k, k) for k in cost_by_plan],
                         "cost": list(cost_by_plan.values())})
    domain = [PLAN_LABELS[k] for k in PLAN_COLOURS]
    bars = (alt.Chart(data)
            .mark_bar(cornerRadiusEnd=4)
            .encode(y=alt.Y("plan:N", title=None, sort="-x",
                            scale=alt.Scale(paddingInner=0.35), axis=alt.Axis(labelLimit=200)),
                    x=alt.X("cost:Q", title="Cost over the horizon (€)", axis=alt.Axis(format=",.0f")),
                    color=alt.Color("plan:N", legend=None,
                                    scale=alt.Scale(domain=domain, range=list(PLAN_COLOURS.values()))),
                    tooltip=[alt.Tooltip("plan:N", title="Plan"),
                             alt.Tooltip("cost:Q", title="Cost (€)", format=",.0f")]))
    labels = bars.mark_text(align="left", dx=4, color="#0b0b0b").encode(
        text=alt.Text("cost:Q", format=",.0f"), color=alt.value("#0b0b0b"))
    return (bars + labels).properties(height=alt.Step(34))


def curve_chart(points):
    data = pd.DataFrame([{"committed": p["Z2"], "cost": p["Z1"], "point": i + 1}
                         for i, p in enumerate(sorted(points, key=lambda p: p["Z2"]))])
    base = alt.Chart(data).encode(
        x=alt.X("committed:Q", title="Money committed in reservations (€)"),
        y=alt.Y("cost:Q", title="Total cost (€)", scale=alt.Scale(zero=False)))
    line = base.mark_line(interpolate="step-after", strokeWidth=2, color="#2a78d6")
    dots = base.mark_circle(size=90, color="#2a78d6", stroke="#fcfcfb", strokeWidth=2).encode(
        tooltip=[alt.Tooltip("point:O", title="Point"),
                 alt.Tooltip("committed:Q", title="Committed (€)", format=",.0f"),
                 alt.Tooltip("cost:Q", title="Total cost (€)", format=",.0f")])
    return (line + dots).properties(height=320)


def show_project(entry, currency):
    st.header(entry["name"])
    if "error" in entry:
        st.error(entry["error"])
        return
    sol = entry["solution"]
    base = entry["baselines"]
    naive = base["naive"]["Z1"]
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Total cost", euros(sol["Z1"]), help=f"Over {sol['P']} months")
    c2.metric("Annualised", euros(sol["Z1"] * 12 / sol["P"]))
    c3.metric("Committed in reservations", euros(sol["Z2"]))
    if naive:
        c4.metric("Saving", f"{1 - sol['Z1'] / naive:.0%}",
                  help="Against one machine per copy, on demand")

    left, right = st.columns([3, 2])
    with left:
        st.subheader("Where each program runs")
        rows = [{"Program": a["program"], "Machine": a["machine"],
                 "Plan": PLAN_LABELS.get(a["plan"], a["plan"]), "Copies": a["copies"]}
                for a in sol["assignment"]]
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        if sol["service_machines"]:
            st.subheader("Machines for services")
            rows = [{"Machine": m["machine"], "Plan": PLAN_LABELS.get(m["plan"], m["plan"]),
                     "#": m["index"],
                     "Programs": ", ".join(f"{j} x{q}" for j, q in m["programs"].items()),
                     "vCPU used": f"{m['cpu_used']:g} / {m['cpu']:g}",
                     "RAM used (GB)": f"{m['ram_used']:g} / {m['ram']:g}"}
                    for m in sol["service_machines"]]
            st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    with right:
        st.subheader("Reservations to buy")
        if sol["reservations"]:
            rows = [{"Machine": r["machine"], "Plan": PLAN_LABELS.get(r["plan"], r["plan"]),
                     "Count": r["count"],
                     "Terms": r["terms"], "Cost": euros(r["cost"])} for r in sol["reservations"]]
            st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        else:
            st.markdown("No reservations.")
        st.subheader("Cost by plan")
        st.altair_chart(plan_chart(sol["cost_by_plan"]), width="stretch")

    st.subheader("Against what you would do without the model")
    rows = [{"Solution": "Optimum (this model)", "Total cost": euros(sol["Z1"]), "Extra cost": "-"}]
    for name, b in base.items():
        if b["Z1"] is None:
            rows.append({"Solution": DESCRIPTIONS[name], "Total cost": "n/a", "Extra cost": b["error"]})
        else:
            rows.append({"Solution": DESCRIPTIONS[name], "Total cost": euros(b["Z1"]),
                         "Extra cost": f"+{b['Z1'] / sol['Z1'] - 1:.0%}"})
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")

    curve = entry.get("curve")
    if curve and curve["points"]:
        st.subheader("Cost-commitment curve")
        st.markdown('<p class="note">Every point is an optimal solution for a limit on the money '
                    'committed in reservations. Choose a point to see what to reserve.</p>',
                    unsafe_allow_html=True)
        st.altair_chart(curve_chart(curve["points"]), width="stretch")
        points = sorted(curve["points"], key=lambda p: p["Z2"])
        i = st.select_slider(
            "Point", options=list(range(len(points))), value=len(points) - 1,
            format_func=lambda k: f"{euros(points[k]['Z2'])} committed",
            key=f"point_{entry['name']}")
        p = points[i]
        st.markdown(f"Total cost **{euros(p['Z1'])}**, committed **{euros(p['Z2'])}**.")
        if p["reservations"]:
            st.dataframe(pd.DataFrame([{"Machine": r["machine"],
                                        "Plan": PLAN_LABELS.get(r["plan"], r["plan"]),
                                        "Count": r["count"]} for r in p["reservations"]]),
                         hide_index=True, width="stretch")
        else:
            st.markdown("No reservations: everything on demand or spot.")


with tab_results:
    st.markdown(f'<p class="note">Catalog: {Path(st.session_state.catalog_file).name}. '
                f'Stack: {st.session_state.stack_raw.get("name", "")}. '
                f'Solver: Gurobi, time limit {settings["solver"]["time_limit_s"]} s per solve.</p>',
                unsafe_allow_html=True)
    if st.button("Solve", type="primary"):
        with st.spinner("Solving..."):
            try:
                st.session_state.results = solve_all(st.session_state.stack_raw, catalog_edited)
            except InputError as err:
                st.session_state.results = None
                st.error("The data have errors:\n\n- " + "\n- ".join(err.problems))
    res = st.session_state.results
    if res:
        if res["illustrative"]:
            st.warning("Results with illustrative prices, not real ones.")
        for w in res["warnings"]:
            st.info(w)
        for entry in res["projects"]:
            show_project(entry, res["currency"])
            st.divider()
