"""Figures of the sensitivity analyses, from the JSON files of scenarios.py.

Usage:
    python plots.py          -> results/figures/*.png

Nothing is solved here: run scenarios.py first.
"""
import json

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt                                   # noqa: E402
from matplotlib.ticker import FuncFormatter, MaxNLocator, FixedLocator   # noqa: E402

from src.loader import PROJECT_ROOT, load_settings                # noqa: E402

RESULTS = PROJECT_ROOT / load_settings()["paths"]["results_dir"]
SCENARIOS = RESULTS / "scenarios"
FIGURES = RESULTS / "figures"

# Colours (fixed order, one colour per entity in every figure)
SURFACE, INK, INK_2, GRID = "#fcfcfb", "#0b0b0b", "#52514e", "#e4e3df"
NEUTRAL = "#b9b8b2"
PLAN_COLOURS = {"on_demand": "#2a78d6", "reserved_1y": "#eb6834",
                "reserved_3y": "#1baf7a", "spot": "#eda100"}
PLAN_LABELS = {"on_demand": "On demand", "reserved_1y": "Reserved 1 year",
               "reserved_3y": "Reserved 3 years", "spot": "Spot (interruptible)"}
SERIES = ["#2a78d6", "#eb6834", "#1baf7a"]
STACK_LABELS = {"startup_web": "Startup web", "ml_team": "ML team", "data_pipeline": "Data pipeline"}

plt.rcParams.update({
    "figure.facecolor": SURFACE, "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE,
    "axes.edgecolor": GRID, "axes.labelcolor": INK_2, "axes.titlecolor": INK,
    "axes.titlesize": 12, "axes.titleweight": "bold", "axes.labelsize": 10,
    "xtick.color": INK_2, "ytick.color": INK_2, "xtick.labelsize": 9, "ytick.labelsize": 9,
    "axes.spines.top": False, "axes.spines.right": False,
    "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.8,
    "legend.frameon": False, "legend.fontsize": 9, "font.size": 10,
    "lines.linewidth": 2, "lines.markersize": 6,
})

EUR = FuncFormatter(lambda v, _: f"{v:,.0f} €")
# Compact euros for crowded axes: 12,000 -> "12k €"
EUR_K = FuncFormatter(lambda v, _: f"{v / 1000:,.4g}k €" if abs(v) >= 1000 else f"{v:,.0f} €")
PERCENT = FuncFormatter(lambda v, _: f"{v:+.0%}" if v else "0%")


def _load(name):
    path = SCENARIOS / f"{name}.json"
    if not path.exists():
        print(f"  {name}: no results (run: python scenarios.py {name})")
        return None
    return json.loads(path.read_text(encoding="utf-8"))["results"]


def _solved(results):
    """Stacks without errors, in the usual order."""
    return [s for s in STACK_LABELS if s in results and "error" not in results[s]]


def _save(fig, name):
    FIGURES.mkdir(parents=True, exist_ok=True)
    path = FIGURES / f"{name}.png"
    fig.savefig(path, dpi=200, bbox_inches="tight")
    plt.close(fig)
    print(f"  saved {path.relative_to(PROJECT_ROOT)}")


def _caption(fig, text):
    fig.text(0.0, -0.02, text, ha="left", va="top", fontsize=8.5, color=INK_2, wrap=True)


# ----------------------------------------------------------------------

def plot_value():
    res = _load("value")
    if not res:
        return
    stacks = _solved(res)
    fig, axes = plt.subplots(1, len(stacks), figsize=(4.6 * len(stacks), 3.2), squeeze=False)
    names = [("optimum", "Optimum (model)"), ("per_program", "Best plan per program"),
             ("all_on_demand", "Shared, on demand only"), ("naive", "Own machine, on demand")]
    for ax, s in zip(axes[0], stacks):
        r = res[s]
        values = [r["optimum"]["Z1"]] + [r["baselines"][k]["Z1"] for k, _ in names[1:]]
        colours = [SERIES[0]] + [NEUTRAL] * 3
        y = range(len(values))[::-1]
        ax.barh(list(y), values, color=colours, height=0.6)
        for yi, v in zip(y, values):
            saving = "" if v is values[0] else f"  (+{v / values[0] - 1:.0%})"
            ax.text(v, yi, f" {v:,.0f} €{saving}", va="center", fontsize=8.5, color=INK)
        ax.set_yticks(list(y), [lab for _, lab in names])
        ax.set_title(f"{STACK_LABELS[s]} (P = {r['P']} months)", loc="left")
        ax.xaxis.set_major_formatter(EUR_K)
        ax.xaxis.set_major_locator(MaxNLocator(4))
        ax.set_xlim(0, max(values) * 1.45)
        ax.grid(axis="y", visible=False)
    for ax in axes[0][1:]:
        ax.set_yticklabels([])
    fig.suptitle("Total cost over the horizon: optimum against the references", x=0.0, ha="left",
                 fontsize=13, fontweight="bold", color=INK, y=1.04)
    _caption(fig, "Percentages: how much more each reference costs than the optimum.")
    _save(fig, "value")


def plot_curve():
    res = _load("curve")
    if not res:
        return
    stacks = _solved(res)
    fig, axes = plt.subplots(1, len(stacks), figsize=(4.6 * len(stacks), 3.6), squeeze=False)
    for ax, s in zip(axes[0], stacks):
        pts = sorted(res[s]["points"], key=lambda p: p["Z2"])
        x = [p["Z2"] for p in pts]
        y = [p["Z1"] for p in pts]
        ax.plot(x, y, color=SERIES[0], marker="o", drawstyle="steps-post", markevery=None,
                markeredgecolor=SURFACE, markeredgewidth=1.5)
        ax.annotate("no reservations", (x[0], y[0]), xytext=(6, 4), textcoords="offset points",
                    fontsize=8.5, color=INK_2)
        ax.annotate("cheapest", (x[-1], y[-1]), xytext=(-6, 8), textcoords="offset points",
                    fontsize=8.5, color=INK_2, ha="right")
        ax.set_title(f"{STACK_LABELS[s]} (P = {res[s]['P']} months)", loc="left")
        ax.set_xlabel("Money committed in reservations (Z2)")
        ax.xaxis.set_major_formatter(EUR_K)
        ax.yaxis.set_major_formatter(EUR_K)
        ax.xaxis.set_major_locator(MaxNLocator(5))
    axes[0][0].set_ylabel("Total cost (Z1)")
    fig.suptitle("Cost-commitment curve: every efficient option", x=0.0, ha="left",
                 fontsize=13, fontweight="bold", color=INK, y=1.04)
    _caption(fig, "Each point is an optimal solution for a commitment budget. Moving right commits more "
                  "money and lowers the total cost.")
    _save(fig, "curve")


def plot_horizon():
    res = _load("horizon")
    if not res:
        return
    for s, rows in res.items():
        rows = [r for r in rows if "error" not in r]
        if not rows:
            print(f"  horizon {s}: nothing solved")
            continue
        P = [r["P"] for r in rows]
        fig, (top, bottom) = plt.subplots(2, 1, figsize=(8, 6), sharex=True,
                                          gridspec_kw={"height_ratios": [3, 2], "hspace": 0.12})
        top.plot(P, [r["annualised"] for r in rows], color=INK, marker="o",
                 markeredgecolor=SURFACE, markeredgewidth=1.5)
        top.yaxis.set_major_formatter(EUR)
        top.set_ylabel("Annualised cost")
        top.set_title(f"{STACK_LABELS.get(s, s)}: annualised cost and plans chosen for each horizon",
                      loc="left")
        top.set_ylim(0, max(r["annualised"] for r in rows) * 1.15)

        bottoms = [0.0] * len(rows)
        for plan in PLAN_COLOURS:
            share = [r["cost_by_plan"].get(plan, 0) / r["Z1"] for r in rows]
            if not any(share):
                continue
            bottom.bar(P, share, bottom=bottoms, width=2.2, color=PLAN_COLOURS[plan],
                       label=PLAN_LABELS[plan], edgecolor=SURFACE, linewidth=1)
            bottoms = [b + v for b, v in zip(bottoms, share)]
        bottom.set_ylabel("Share of cost")
        bottom.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:.0%}"))
        bottom.set_ylim(0, 1)
        bottom.set_xlabel("Horizon P (months)")
        bottom.set_xticks(P)
        bottom.grid(axis="x", visible=False)
        bottom.legend(ncol=4, loc="upper left", bbox_to_anchor=(0, -0.28))
        _save(fig, f"horizon_{s}")


def plot_interruption():
    res = _load("interruption")
    if not res:
        return
    stacks = [s for s in res if any("error" not in r for r in res[s])]
    fig, axes = plt.subplots(1, len(stacks), figsize=(4.8 * len(stacks), 3.8), squeeze=False,
                             sharey=True)
    lines = []
    for ax, s in zip(axes[0], stacks):
        base = next(r["Z1"] for r in res[s] if r["checkpoints"] == "as_given"
                    and abs(r["probability"] - 0.025) < 1e-9)
        # Azure eviction bands (per hour): light shading on alternate bands
        for lo, hi in [(0.05, 0.10), (0.15, 0.20)]:
            ax.axvspan(lo, hi, color=GRID, alpha=0.5, linewidth=0)
        for colour, mode, label in [(SERIES[0], "as_given", "With the stack's checkpoints"),
                                    (SERIES[1], "none", "Without checkpoints")]:
            rows = [r for r in res[s] if r["checkpoints"] == mode and "error" not in r]
            line, = ax.plot([r["probability"] for r in rows], [r["Z1"] / base - 1 for r in rows],
                            color=colour, marker="o", label=label,
                            markeredgecolor=SURFACE, markeredgewidth=1.5)
            lines.append(line)
        ax.axvline(0.025, color=INK_2, linewidth=1, linestyle="--")
        ax.text(0.027, 0.97, "assumed\n(2.5%)", transform=ax.get_xaxis_transform(),
                fontsize=8.5, color=INK_2, va="top")
        ax.set_xscale("log")
        ticks = [0.001, 0.0025, 0.01, 0.025, 0.05, 0.10, 0.30]
        ax.xaxis.set_major_locator(FixedLocator(ticks))
        ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v * 100:g}%"))
        ax.xaxis.set_minor_locator(FixedLocator([]))
        ax.set_xlabel("Probability of eviction in the next hour")
        ax.yaxis.set_major_formatter(PERCENT)
        ax.set_title(STACK_LABELS.get(s, s), loc="left")
    axes[0][0].set_ylabel("Extra total cost")
    fig.legend(lines[:2], [l.get_label() for l in lines[:2]], loc="lower left", ncol=2,
               bbox_to_anchor=(0.0, 0.98))
    fig.suptitle("Extra cost when the spot plan is interrupted more often", x=0.0, ha="left",
                 fontsize=13, fontweight="bold", color=INK, y=1.10)
    _caption(fig, "Extra cost relative to the assumed eviction probability (2.5% per hour, middle of "
                  "Azure's lowest band 0-5%). Shaded: Azure bands 5-10% and 15-20%. A jump means a job "
                  "leaves the spot plan: the time lost to interruptions makes it more expensive "
                  "than a reliable plan, or too slow to meet its deadline.")
    _save(fig, "interruption")


def main():
    print("Figures:")
    for fn in (plot_value, plot_curve, plot_horizon, plot_interruption):
        fn()


if __name__ == "__main__":
    main()
