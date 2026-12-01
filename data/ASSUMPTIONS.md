# Data, sources and assumptions

Where every number of the catalog and of the stacks comes from. Values marked
**Assumption** have no exact public source; the sensitivity analysis or the
model structure shows how much they matter.

Catalog: `data/catalogs/azure_westeurope.json` (Azure, region West Europe, EUR, Linux).
Prices queried on **2026-11-09**.

## 1. Prices C[i,k]

| Item | Value | Source |
|---|---|---|
| On demand, spot and reserved prices | per machine, see catalog | Azure Retail Prices API, `https://prices.azure.com/api/retail/prices`, queried 2026-11-09. Raw answer kept in `data/catalogs/raw/azure_westeurope_2026-11-09.json` |
| Operating system | Linux | Windows prices discarded (they include the license) |
| Reserved price per hour | total of the term / (730 · months) | The API gives reservations as the total of the term (e.g. D2s_v5, 1 year: 558.37 EUR → 0.0637 EUR/h) |
| Hours per month | 730 | Azure pricing calculator: "a virtual machine configuration defaults to run for one month (730 hours)" [1] |
| Monthly payment of reservations | same total as paying up front | "The total cost of up-front and monthly reservations is the same and you don't pay any extra fees when you choose to pay monthly" [2] |
| F16s_v2 without reservations | — | The API offers no reservation for this size in West Europe (only on demand, spot and low priority) |
| Spot price | price of the query date | Spot prices change over time [3]; the model uses the value on the query date |

## 2. Machines: CPU[i], RAM[i], GPU[i], VRAM[i]

| Machine | vCPU | RAM (GiB) | GPU | VRAM (GB) | Source |
|---|---|---|---|---|---|
| D2s_v5 / D4s_v5 / D8s_v5 | 2 / 4 / 8 | 8 / 16 / 32 | — | — | Dv5 and Dsv5-series [4] |
| E4s_v5 / E8s_v5 | 4 / 8 | 32 / 64 | — | — | Ev5 and Esv5-series [5] |
| F16s_v2 | 16 | 32 | — | — | Fsv2-series [6] |
| NC4as_T4_v3 | 4 | 28 | 1 × T4 | 16 | NCasT4_v3-series |
| NV36ads_A10_v5 | 36 | 440 | 1 × A10 | 24 | NVadsA10 v5-series [7] |
| NC24ads_A100_v4 | 24 | 220 | 1 × A100 | 80 | NC A100 v4 [8] |

## 3. Speed factors Vc[i], Vg[i]

| Item | Value | Justification |
|---|---|---|
| CPU speed, all machines | 1.0 | Dsv5/Esv5: all-core turbo 3.5 GHz [4][5]; Fsv2: all-core turbo 3.4 GHz, possibly older processor generations [6]. No machine is clearly faster per vCPU |
| GPU reference | NVIDIA A10 = 1.0 | |
| T4 | 0.5 | FP16 tensor 65 vs 125 TFLOPS (0.52); memory bandwidth 320 vs 600 GB/s (0.53) [9][10] |
| A100 80 GB | 3.0 | FP16 tensor 312 vs 125 TFLOPS (2.5); memory bandwidth 2,039 vs 600 GB/s (3.4) [9][10]. 3.0 lies between the compute-bound and the memory-bound ratio |

## 4. Interruptions rho[i,k]

| Item | Value | Justification |
|---|---|---|
| What Azure publishes | probability p of eviction in the next hour, in bands 0-5 %, 5-10 %, 10-15 %, 15-20 %, 20+ % | "Eviction rates are quoted per hour. For example, an eviction rate of 10% means a VM has a 10% chance of being evicted within the next hour" [3]; bands [11] |
| Conversion to a rate | rho = -ln(1 - p) | constant rate (Poisson process), section 12 of the model document |
| Value used | p = 2.5 % per hour → rho = 0.0253 per hour, every machine | **Assumption.** Middle of the lowest band. 95 % of the 849 instance types of West Europe are in the lowest band (DevZero, data of 2026-11-09) [12]. The exact band of each size is only visible with an Azure subscription (portal or Azure Resource Graph, table `SpotResources`) |
| GPU machines | same value | **Assumption.** No public data for these sizes; GPUs are scarcer and may be in higher bands. The sensitivity analysis covers p from 0.1 % to 30 % |
| Eviction notice | 30 s | [3]. Not modelled: the work since the last checkpoint is lost |

## 5. Waits W[i,k]

| Plan | Value | Justification |
|---|---|---|
| On demand | 0.05 h (3 min) | **Assumption**: start-up time of a VM |
| Reserved | 0 | The machine is already running |
| Spot | 0.25 h (15 min); A100: 1 h | **Assumption**: time to obtain spare capacity, longer for scarce GPUs |

W only enters the deadline check (constraint (4)). In the stacks of the
report no deadline is close enough for these values to change a decision.

## 6. Stacks

| Item | Value | Justification |
|---|---|---|
| LLM 8B serving | 1 GPU with 24 GB | 8B parameters in 16-bit precision take about 16 GB of weights [13], plus memory for the context |
| Fine-tuning of the 8B model | 1 GPU with 80 GB | LoRA needs about 18 GB and full fine-tuning about 69 GB [13] |
| Durations of GPU jobs | on the reference GPU (A10) | Fine-tuning: 40 h on an A100 = 120 h on the reference |
| Other sizes and frequencies | see each stack's description | **Assumption**: representative values for each kind of workload |

## Sources

1. Microsoft Learn, Estimate costs with the Azure pricing calculator. https://learn.microsoft.com/azure/cost-management-billing/costs/pricing-calculator
2. Microsoft Learn, Buy a reservation. https://learn.microsoft.com/en-us/azure/cost-management-billing/reservations/prepare-buy-reservation
3. Microsoft Learn, Use Azure Spot Virtual Machines. https://learn.microsoft.com/azure/virtual-machines/spot-vms
4. Microsoft Learn, Dv5 and Dsv5-series. https://learn.microsoft.com/en-us/azure/virtual-machines/dv5-dsv5-series
5. Microsoft Learn, Ev5 and Esv5-series. https://learn.microsoft.com/en-us/azure/virtual-machines/ev5-esv5-series
6. Microsoft Learn, Fsv2-series. https://learn.microsoft.com/azure/virtual-machines/fsv2-series
7. Azure documentation, NVadsA10 v5-series. https://docs.azure.cn/en-us/virtual-machines/sizes/gpu-accelerated/nvadsa10v5-series
8. Microsoft Azure Blog, Accelerate your AI applications with Azure NC A100 v4 virtual machines. https://azure.microsoft.com/blog/accelerate-your-ai-applications-with-azure-nc-a100-v4-virtual-machines/
9. NVIDIA, A10 Tensor Core GPU. https://www.nvidia.com/en-in/data-center/products/a10-gpu/
10. GPU specifications compared, T4 vs A100. https://www.gpuperhour.com/compare/t4-vs-a100
11. Microsoft Learn, How to build workloads on spot virtual machines. https://learn.microsoft.com/en-us/azure/architecture/guide/spot/spot-eviction
12. DevZero, Spot instances, Azure West Europe. https://www.devzero.io/spot-instances/azure/West%20Europe
13. Lyceum, LoRA vs full fine-tuning memory cost. https://lyceum.technology/magazine/lora-vs-full-fine-tuning-memory-cost/
