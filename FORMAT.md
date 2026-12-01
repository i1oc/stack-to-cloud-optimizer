# Input file format (version 1)

Four kinds of JSON file, each with one job:

| File | Folder | What it holds | Who changes it |
|---|---|---|---|
| **Catalog** | `data/catalogs/` | Machines and prices of ONE provider and ONE region | Price script, once per provider |
| **Stack** | `data/stacks/` | The user's projects: horizon, programs and placement rules | The user (Streamlit app) |
| **Options** | `config/options.json` | Modelling choices (which version of the model to solve) | Sensitivity analyses |
| **Settings** | `config/settings.json` | Solver and paths (how to run it) | Rarely |

A run combines one stack + one catalog + options + settings. The stack does not point to a
catalog, so the same stack can be solved with another provider by changing only the catalog.

Projects in a stack are solved **independently** (model doc, section 11). The pairs in
`keep_apart` and `place_with` only refer to programs of the same project.

The "Symbol" column links each field to the notation of the model document.

## Catalog

| Field | Symbol | Unit | Required | Notes |
|---|---|---|---|---|
| `provider`, `region`, `currency` | | | yes | |
| `query_date` | | YYYY-MM-DD | yes (real data) | `null` only with illustrative prices |
| `source` | | | yes | URL or description |
| `illustrative_prices` | | bool | no (false) | `true` = test data, never used in the report |
| `speed_reference.cpu`, `.gpu` | | | yes | machine / GPU with speed 1.0 |
| `plans.<id>.type` | K, K^R, K^S | | yes | `on_demand`, `reserved` or `interruptible` |
| `plans.<id>.months` | M[k] | months | reserved only | |
| `default_wait_h.<plan>` | W[i,k] | h | yes | same value for every machine unless overridden |
| `machines[].id` | i | | yes | unique |
| `machines[].family` | | | no | informative only |
| `machines[].cpu`, `ram_gb` | CPU[i], RAM[i] | vCPU, GB | yes | |
| `machines[].gpu`, `vram_gb` | GPU[i], VRAM[i] | GPUs, GB per GPU | no (0) | |
| `machines[].cpu_speed` | Vc[i] | - | no (1.0) | relative to `speed_reference.cpu` |
| `machines[].gpu_speed` | Vg[i] | - | if gpu > 0 | relative to `speed_reference.gpu` |
| `machines[].price_per_h.<plan>` | C[i,k] | currency/h | yes | reserved: hourly equivalent (term total / (730 · M)). Omit a plan the machine does not offer |
| `machines[].interruption_rate_per_h` | rho[i,k], k interruptible | 1/h | if it has an interruptible plan | rho = 0 in every other plan |
| `machines[].wait_h.<plan>` | W[i,k] | h | no | overrides `default_wait_h` for this machine |

## Stack

| Field | Symbol | Unit | Required | Notes |
|---|---|---|---|---|
| `name`, `description` | | | yes / no | |
| `projects[].name` | | | yes | unique |
| `projects[].horizon_months` | P | months | yes | integer > 0 |
| `projects[].keep_apart` | E | pairs | no ([]) | `[["A","B"]]`: A and B never on the same machine |
| `projects[].place_with` | G | ordered pairs | no ([]) | `[["A","B"]]`: every machine with A also has B |

### Program (`projects[].programs[]`)

| Field | Symbol | Unit | For | Default |
|---|---|---|---|---|
| `name` | j | | all | required, unique within the project |
| `type` | S[j] | | all | required: `service` or `job` |
| `cpu`, `ram_gb` | cpu[j], ram[j] | vCPU, GB | all | required |
| `gpu`, `vram_gb` | gpu[j], vram[j] | GPUs, GB per GPU | all | 0 |
| `copies` | Q[j] | copies | all | 1 |
| `divisible` | D[j] | bool | all | true |
| `separate_copies` | aa[j] | bool | services | false |
| `duration_h` | T[j] | h (reference machine) | jobs | required |
| `runs` | R[j] | | jobs | required, see below |
| `deadline_h` | L[j] | h | jobs | required |
| `interruptible` | int[j] | bool | jobs | false |
| `checkpoint_h` | c[j] | h | interruptible jobs | `null` = no checkpoints (infinite) |
| `simultaneous` | sim[j] | bool | jobs | false |
| `min_reliable_copies` | Qmin[j] | copies | jobs | 0 |

**Runs.** To keep R[j] consistent with P, the file stores a frequency, not R:

- `{"times": 365, "every_months": 12}`: periodic job, R = times · P / every_months
  (nightly ETL: R = 365 with P = 12, R = 182.5 with P = 6).
- `{"times": 1}` (no `every_months`): total number of runs in the horizon, independent of P.

So the horizon sensitivity analysis only needs to change `horizon_months`.

**Simultaneous.** `true`: all the copies of the job run at the same time, at a fixed
moment (e.g. the copies of a peak). On a reserved machine type every copy then needs
its own machine, and the copies of all simultaneous jobs on the same machine and plan
are added up, because in the worst case they coincide (constraint 8b). `false`: flexible
job, it only uses free hours of the reservations (constraint 8).

## Options (`config/options.json`)

Reserved plans are always charged for full terms (CR, model doc sec. 4.4); there is no option for it.

| Field | Values | Default | Model doc |
|---|---|---|---|
| `commitment_curve.compute` | bool | true | cost-commitment curve (sec. 6) |
| `commitment_curve.step_eur` | currency | 1.0 | how much the budget B_R drops between points (point by point, finds every point of the curve) |

## Settings (`config/settings.json`)

| Field | Default | Notes |
|---|---|---|
| `solver.name` | `gurobi_direct` | always Gurobi |
| `solver.time_limit_s` | 300 | per solve |
| `solver.mip_gap` | 0.0001 | relative gap (Gurobi `MIPGap`) |
| `solver.threads` | 0 | 0 = Gurobi decides |
| `solver.show_log` | false | `tee` in `solver.solve(...)` |
| `paths.*` | see file | relative to the project root |

## Checks when loading (before preprocessing)

- Required fields present, with the right type and sign.
- Unique names (machines in the catalog; programs within each project).
- Every plan in `price_per_h` exists in `plans`; reserved plans have `months`.
- Services carry no job fields and vice versa (warning, not error).
- `separate_copies` only on services; `interruptible` only on jobs.
- Names in `keep_apart` and `place_with` exist in the project and are services; no pair is in both.
- `min_reliable_copies` <= `copies`.
