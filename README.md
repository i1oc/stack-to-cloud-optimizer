# Cloud payment plans for a software stack

Optimization model that decides, for every program of a software stack
(APIs, databases, batch jobs, AI models...), **which cloud machine to use,
with which payment plan (on demand, 1-year or 3-year reservation, spot) and
which programs share a machine**, minimising the total cost over the planning
horizon. It also gives the **cost-commitment curve**: how much total cost can
be saved for each amount of money committed in reservations.

It is a mixed-integer linear program (MILP) written in Pyomo and solved with
Gurobi. The code uses the same names and constraint numbers as the model
document.

## Where to find what

| You want... | Look at |
|---|---|
| The report: the problem, the model built level by level, the results and the conclusions | `docs/report.pdf` |
| The mathematical model (sets, parameters, variables, objectives, constraints explained in words, assumptions, limitations) | `docs/mathematical_model.txt` |
| Where every number comes from (prices, machine specs, speeds, interruption rates, waits, stack sizes) and its source | `data/ASSUMPTIONS.md` |
| The meaning, unit, default and model symbol of every field of the input files | `FORMAT.md` |
| The assumptions written next to the data | `notes` field of `data/catalogs/azure_westeurope.json` and `data/catalogs/specs/azure_westeurope_specs.json` |
| What each stack represents | `description` field of each file in `data/stacks/` |
| The raw prices downloaded from Azure (source of the catalog) | `data/catalogs/raw/` |

## Project structure

```
app.py                   web interface (Streamlit)
run.py                   solves one stack and prints / saves the results
scenarios.py             sensitivity analyses
plots.py                 figures of the sensitivity analyses
fetch_prices.py          builds a catalog from the Azure Retail Prices API
config/
  settings.json          how to run: solver, time limit, gap, paths, default catalog
  options.json           modelling options: cost-commitment curve
data/
  catalogs/              catalogs (machines and prices); azure_westeurope.json is the default
    specs/               machine specs and assumptions, input of fetch_prices.py
    raw/                 raw answers of the Azure API
  stacks/                stacks to solve: startup_web, ml_team, data_pipeline, example_stack
  ASSUMPTIONS.md         sources and assumptions
docs/
  mathematical_model.txt model document (formulation, assumptions, limitations)
  report.pdf             project report (problem, model built in levels, results)
src/
  loader.py              loads and validates the input files
  preprocess.py          derived parameters, filters (3)-(5), feasibility checks
  model.py               the Pyomo model and the reading of the solution
  curve.py               cost-commitment curve
  baselines.py           reference solutions (what a user would do without the model)
tests/                   verification cases with known answers
results/                 everything the scripts produce (created when they run)
FORMAT.md                format of the input files
requirements.txt
```

## 1. Installation

Requirements: Python 3.10 or newer (tested with 3.14) and a Gurobi license.

```
python -m venv .venv
.venv\Scripts\activate                 (Windows)
source .venv/bin/activate              (Linux / macOS)
pip install -r requirements.txt
```

**Gurobi license.** `gurobipy` installed with pip includes a size-limited
license (2,000 variables and 2,000 constraints). The tests and the `ml_team`,
`data_pipeline` and `example_stack` stacks fit in it; `startup_web` needs a
full license, for example the free Gurobi academic license (it is activated
once with `grbgetkey` from a university network). Check which license is used:

```
python -c "import gurobipy; gurobipy.Model()"
```

It prints `Academic license` with a full license and `Restricted license`
with the limited one.

**Windows.** If importing `gurobipy` fails with *"An Application Control
policy has blocked this file"*, Windows Smart App Control is blocking the
Gurobi library: allow it in Windows Security (protection history) or turn
Smart App Control off.

## 2. Check that everything works

```
python -m pytest tests
```

The tests solve small problems whose answer is known by hand (exact packing,
placement rules, reservation terms, cost-commitment curve, references,
effective duration with interruptions...). All of them must pass.

## 3. Web interface

```
streamlit run app.py
```

It opens in the browser and has three tabs:

1. **Catalog.** Choose a catalog of `data/catalogs/`. The table shows every
   machine with its size and its price in each plan; prices and sizes can be
   edited (leave a price empty if the machine does not offer that plan).
   *Save catalog* writes the edited version as a new file.
2. **Stack.** Open a stack of `data/stacks/`, edit its name and description,
   add or remove projects and set the horizon of each project (months).
   Programs are edited in a table: services run all the time; jobs have a
   duration, a number of runs (times every so many months, or a total if the
   months are left empty), a deadline, and can be interruptible, save
   checkpoints or run their copies at the same time. Below, *Keep apart*
   (two services never on the same machine) and *Place with* (every machine
   with the first service also has the second). *Save stack* validates the
   stack and writes it to `data/stacks/`.
3. **Results.** *Solve* solves every project of the stack with the catalog of
   the first tab. For each project: total, annualised and committed cost,
   saving; where each program runs; which services share each machine and how
   full it is; reservations to buy; cost by plan; comparison with the
   references; and the cost-commitment curve, with a selector to see what to
   reserve at each point.

The interface does not compute anything itself: it uses the same code as
`run.py`. Errors in the data, or a project that cannot be solved, are
explained in plain words.

## 4. Command line

### Solve a stack

```
python run.py data/stacks/ml_team.json
python run.py data/stacks/ml_team.json --catalog data/catalogs/catalog_example.json
python run.py data/stacks/ml_team.json --options config/options.json --settings config/settings.json
```

For each project it prints the solution (assignment, machines for services,
reservations, cost by plan), the comparison with the references and the
cost-commitment curve, and saves everything in `results/<stack name>.json`.

### Write your own stack

Copy one of the files of `data/stacks/` (or use the web interface) and
describe your programs. Every field is explained in `FORMAT.md`. A stack can
have several projects, each with its own horizon; they are solved separately.
If the data have errors, or a program cannot be placed (it fits in no
machine, its deadline cannot be met, a *place with* rule is impossible...),
the program says which one before calling the solver.

### Sensitivity analyses and figures

```
python scenarios.py                       all analyses
python scenarios.py horizon interruption  only some of them
python plots.py                           figures from the saved results
```

| Analysis | Question it answers | Output |
|---|---|---|
| `value` | How much does the model save against what a user would do without it? | `results/scenarios/value.json`, `results/figures/value.png` |
| `curve` | How much does each euro committed in reservations save? | `curve.json`, `curve.png` |
| `horizon` | Which plan and which cost for each project length (3 to 48 months)? | `horizon.json`, `horizon_<stack>.png` |
| `interruption` | How robust is the spot plan if it is interrupted more often, with and without checkpoints? | `interruption.json`, `interruption.png` |

The stacks and the values each analysis uses (horizons, eviction
probabilities) are defined at the top of `scenarios.py`. A stack that cannot
be solved (for example, too large for a limited Gurobi license) is recorded
with its error and the other stacks go on. `plots.py` does not solve anything:
it only reads the JSON files, so figures can be regenerated in seconds.

### Update the prices

```
python fetch_prices.py data/catalogs/specs/azure_westeurope_specs.json
```

It downloads the current Linux prices of every machine of the specs file from
the public Azure Retail Prices API (no account needed, internet connection
needed) and writes `data/catalogs/azure_westeurope.json` and the raw answer
in `data/catalogs/raw/`, with the date. Reservation prices come from the API
as the total of the term and are converted to the hourly equivalent.

- **Add a machine:** add it to the specs file (size, speed, interruption
  rate) and run the script again.
- **Another region:** copy the specs file, change `region` (for example
  `northeurope`) and run the script with the new file. Then use the new
  catalog with `--catalog` or choose it in the web interface.

The catalog used for the results of the report was downloaded on 2026-11-09;
downloading again may change them slightly.

## 5. Configuration

`config/settings.json` (how to run):

| Field | Meaning |
|---|---|
| `solver.name` | `gurobi_direct` |
| `solver.time_limit_s`, `solver.mip_gap`, `solver.threads` | Gurobi parameters for every solve |
| `solver.show_log` | show the Gurobi log |
| `paths.default_catalog` | catalog used when none is given |
| `paths.results_dir` | where results and figures are written |

`config/options.json` (modelling):

| Field | Meaning |
|---|---|
| `commitment_curve.compute` | compute the cost-commitment curve |
| `commitment_curve.step_eur` | how much the commitment budget drops between two points of the curve |

## 6. Reproducing the results of the report

```
python -m pytest tests
python scenarios.py
python plots.py
```

With the catalog and stacks of the repository, these three commands produce
all the numbers and figures of the report.
