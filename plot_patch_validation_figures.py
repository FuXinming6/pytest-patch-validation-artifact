"""Plot the verified urllib3 results directly from writing-bundle.tar."""

import argparse
from collections import defaultdict
import json
from math import sqrt
from pathlib import Path
import re
import sys
import tarfile

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.ticker import PercentFormatter, StrMethodFormatter


BLUE = "#0072B2"
INK = "#172B3A"
GRAY = "#526573"
GRID = "#DAE2E8"
POOL = 2640


def read_results(bundle):
    tiers = defaultdict(lambda: defaultdict(list))
    with tarfile.open(bundle) as archive:
        for member in archive:
            if "/urllib3-scan/" not in member.name or not member.name.endswith("/result.json"):
                continue
            row = json.load(archive.extractfile(member))
            match = re.match(r"(\d+)-(\d+)pct-", row["label"])
            if match:
                if row["status"] != "valid":
                    raise ValueError(f"Invalid observation: {row['label']}")
                tiers[int(match[2])][match[1]].append(row)
        selected = json.load(archive.extractfile("writing-bundle/DATA/results/urllib3-selection.json"))
    return tiers, selected


def wilson(hits, total):
    z = 1.95996398454
    p = hits / total
    scale = 1 + z**2 / total
    center = (p + z**2 / (2 * total)) / scale
    radius = z * sqrt(p * (1 - p) / total + z**2 / (4 * total**2)) / scale
    return max(0, center - radius), min(1, center + radius)


def budget_figure(tiers, extra=None):
    extra = extra or {}
    fig, (rate_ax, count_ax) = plt.subplots(
        2, 1, figsize=(6.7, 5.5), sharex=True, layout="constrained", height_ratios=(1.15, 1)
    )
    for x, (budget, groups) in enumerate(sorted(tiers.items())):
        draws = [rows for _, rows in sorted(groups.items())]
        if any(len(rows) != 6 or len({r["selected_nodes"] for r in rows}) != 1 for rows in draws):
            raise ValueError(f"Inconsistent groups at budget {budget}")
        detections = [all(row["detected"] for row in rows) for rows in draws]
        counts = [rows[0]["selected_nodes"] for rows in draws]
        for row in extra.get(str(budget), {}).get("draws", []):
            detections.append(row["detected"])
            counts.append(row["nodes"])
        n = len(detections)
        hits = sum(detections)
        rate = hits / n
        if budget == 100:
            rate_ax.plot(x, rate, "D", ms=5, mfc="white", mec=GRAY, zorder=3)
            rate_ax.annotate(f"{hits}/{n} by design", (x, rate), xytext=(0, -16),
                             textcoords="offset points", ha="center", color=GRAY, fontsize=8)
        else:
            low, high = wilson(hits, n)
            rate_ax.errorbar(x, rate, yerr=[[max(0, rate - low)], [max(0, high - rate)]],
                             fmt="o", color=BLUE, ms=5.5, capsize=4, zorder=3)
            rate_ax.annotate(f"{hits}/{n}", (x, high), xytext=(0, 6),
                             textcoords="offset points", ha="center", fontsize=9)
        offsets = [x + .38 * (i / (n - 1) - .5) for i in range(n)]
        count_ax.scatter(offsets, counts,
                         s=13, color=GRAY if budget == 100 else BLUE, alpha=.75, zorder=3)
    rate_ax.set(title="(a)   Detection of all six mutations", ylabel="Groups detecting all six",
                ylim=(-.035, 1.12), yticks=[0, .25, .50, .75, 1])
    rate_ax.yaxis.set_major_formatter(PercentFormatter(xmax=1))
    rate_ax.text(.02, .95, "Bars show 95% Wilson intervals", transform=rate_ax.transAxes,
                 va="top", color=GRAY, fontsize=8)
    count_ax.set(title="(b)   Actual subset sizes", ylabel="Selected test nodes",
                 xlabel="Nominal file-level budget", ylim=(-85, 2840), yticks=[0, 660, 1320, 1980, 2640])
    count_ax.set_xticks(range(len(tiers)), [f"{b}%" for b in sorted(tiers)])
    count_ax.yaxis.set_major_formatter(StrMethodFormatter("{x:,.0f}"))
    count_ax.axhline(POOL, color=GRAY, lw=.7, ls="--")
    count_ax.text(.02, .87, "One dot per group", transform=count_ax.transAxes,
                  va="top", color=GRAY, fontsize=8)
    for ax in (rate_ax, count_ax):
        ax.set_xlim(-.55, len(tiers) - .45)
        ax.grid(axis="y", color=GRID, lw=.65)
    rate_ax.tick_params(axis="x", bottom=False)
    return fig


def extended_selection_figure(controls):
    fig, ax = plt.subplots(figsize=(6.7, 3.35), layout="constrained")
    for y, row in enumerate(controls.values()):
        rate = row["hits"] / row["runs"]
        low, high = row["wilson"]
        ax.errorbar(rate, y, xerr=[[max(0, rate - low)], [max(0, high - rate)]],
                    fmt="o", color=BLUE, ms=5, capsize=3, zorder=3)
        ax.plot(row["exact"], y, marker="|", ms=11, mew=1.5, color="#A54200", zorder=4)
        ax.text(1.03, y, f"{row['hits']}/{row['runs']}", transform=ax.get_yaxis_transform(),
                va="center", ha="left", clip_on=False)
    ax.set(yticks=range(len(controls)), yticklabels=[f"{name} ({row['selected']} nodes)"
                                                   for name, row in controls.items()],
           xlim=(-.02, max(row["wilson"][1] for row in controls.values()) + .04),
           xlabel="Random detection rate")
    ax.invert_yaxis()
    ax.xaxis.set_major_formatter(PercentFormatter(xmax=1))
    ax.grid(axis="x", color=GRID, lw=.65)
    ax.legend(handles=[
        Line2D([], [], marker="o", color=BLUE, label="Observed and 95% Wilson interval"),
        Line2D([], [], marker="|", ls="none", ms=9, mew=1.5, color="#A54200", label="Exact overlap"),
    ], loc="lower left", bbox_to_anchor=(0, 1), ncols=2, frameon=False, fontsize=8)
    return fig


def selection_figure(results):
    variants = defaultdict(list)
    for row in results:
        variants[row["variant"]].append(row)
    fig, ax = plt.subplots(figsize=(6.7, 3.65))
    fig.subplots_adjust(left=.325, right=.985, top=.82, bottom=.19)
    groups = list(variants.items())
    for y, (_, rows) in enumerate(groups):
        coverage = [r for r in rows if r["label"].startswith("sel-")]
        random = sorted((r for r in rows if r["label"].startswith("rand-")), key=lambda r: r["label"])
        if len(coverage) != 1 or len(random) != 5 or len({r["nodes"] for r in rows}) != 1:
            raise ValueError("Expected one coverage selection and five size-matched draws")
        for x, row in enumerate(coverage + random):
            if row["detected"] is True:
                ax.plot(x, y, "o", color=BLUE, ms=6, zorder=3)
            elif row["detected"] is False:
                ax.plot(x, y, "x", color=GRAY, ms=6, mew=1.3, zorder=3)
            else:
                raise ValueError(f"Missing outcome: {row['label']}")
    ax.set_xlim(-.6, 5.6)
    ax.set_ylim(len(groups) - .5, -.5)
    ax.set_yticks(range(len(groups)), [f"{name}  ({rows[0]['nodes']} tests)" for name, rows in groups])
    ax.set_xticks(range(6), ["Coverage", "1", "2", "3", "4", "5"])
    ax.tick_params(top=False, labeltop=True, bottom=False, labelbottom=False, left=False, pad=5)
    ax.grid(axis="y", color=GRID, lw=.7)
    ax.axvline(.5, color=GRID)
    ax.text(3, 1.13, "Random draw", ha="center", transform=ax.get_xaxis_transform())
    for spine in ax.spines.values():
        spine.set_visible(False)
    fig.legend(handles=[
        Line2D([], [], marker="o", ls="none", color=BLUE, label="Detected"),
        Line2D([], [], marker="x", ls="none", color=GRAY, label="Missed"),
    ], loc="lower left", bbox_to_anchor=(.313, .025), ncols=2, frameon=False)
    return fig


def cost_figure():
    fig, (ax, wide_ax) = plt.subplots(
        1, 2, figsize=(6.7, 3.1), layout="constrained", sharey=True
    )
    candidates = range(1, 21)
    models = [
        (ax, 204.87, 8.405, 63.60, BLUE, "o", "-", "urllib3"),
        (ax, 197.42, 10.35, 40.88, "#A54200", "s", "--", "Click showdefault"),
        (wide_ax, 197.42, 80.14, 40.88, GRAY, "^", "-.", "Click splitopt"),
    ]
    for panel, build, selected, full, color, marker, style, label in models:
        ratio = [(build + k * selected) / (k * full) for k in candidates]
        panel.plot(candidates, ratio, linestyle=style, marker=marker, markevery=[0, 3, 6, 9, 19],
                   color=color, label=label, ms=3.4)
    for panel in (ax, wide_ax):
        panel.axhline(1, ls=":", color=INK, lw=.9)
        panel.set(xlabel="Candidates sharing a map", xticks=[1, 4, 7, 10, 15, 20], ylim=(0, 7.2))
        panel.grid(axis="y", color=GRID, lw=.65)
        panel.legend(loc="upper right", frameon=False, fontsize=8)
    ax.set(title="(a)   Break-even reached", ylabel="Modeled cost / full-suite cost")
    wide_ax.set(title="(b)   No break-even")
    return fig


def matched_cost_figure(click):
    fig, (urllib3_ax, click_ax) = plt.subplots(1, 2, figsize=(6.7, 3.1), layout="constrained")
    thresholds = [row["threshold"] for row in click["variants"].values() if row["threshold"]]
    max_click = max(40, 20 * ((max(thresholds, default=1) + 19) // 20))
    models = [(urllib3_ax, 20, 204.87, 63.60, 63.60 - 8.405, 4, BLUE, "o", "-", "urllib3")]
    styles = [("#A54200", "s", "--"), (GRAY, "^", "-.")]
    for (name, row), (color, marker, style) in zip(click["variants"].items(), styles, strict=True):
        models.append((click_ax, max_click, click["build_seconds"], row["full"], row["gain"],
                       row["threshold"], color, marker, style, name))
    for panel, count, build, full, gain, threshold, color, marker, style, name in models:
        candidates = range(1, count + 1)
        ratios = [1 + (build / k - gain) / full for k in candidates]
        entry = f"{name} ({threshold} candidates)" if threshold else f"{name} (no crossover)"
        panel.plot(candidates, ratios, color=color, linestyle=style, label=entry)
        if threshold:
            panel.plot(threshold, ratios[threshold - 1], color=color, marker=marker, ms=4)
    for panel, ticks, upper in ((urllib3_ax, (1, 4, 10, 20), 20), (click_ax, (1, 4, 10, 20, max_click), max_click)):
        panel.set(xscale="log", yscale="log", xlim=(.95, upper * 1.05), ylim=(.22, 15),
                  xlabel="Candidates sharing a map")
        panel.set_xticks(ticks, [str(k) for k in ticks])
        panel.set_yticks((.25, .5, 1, 2, 4, 8), ["0.25", "0.5", "1", "2", "4", "8"])
        panel.axhline(1, ls=":", color=INK, lw=.9)
        panel.grid(axis="y", color=GRID, lw=.65)
        panel.legend(loc="upper right", frameon=False, fontsize=8)
    urllib3_ax.set(title="(a) urllib3, first host", ylabel="Modeled cost / full-suite cost")
    click_ax.set(title="(b) Click, second host")
    return fig


def screen_confirm_figure(direct, two_stage):
    fig, ax = plt.subplots(figsize=(6.3, 2.85))
    fig.subplots_adjust(left=.14, right=.975, bottom=.19, top=.79)
    orange = "#A14A00"
    rounds = range(1, len(direct) + 1)
    for y, first, second in zip(rounds, direct, two_stage, strict=True):
        ax.plot([first, second], [y, y], color=GRAY, linewidth=1.2, zorder=2)
        ax.annotate(f"{second - first:+.2f} s", ((first + second) / 2, y),
                    xytext=(0, 6), textcoords="offset points", ha="center", va="bottom",
                    color=INK, fontsize=9)
    ax.scatter(direct, rounds, marker="o", s=34, color=BLUE, zorder=3)
    ax.scatter(two_stage, rounds, marker="s", s=34, color=orange, zorder=3)
    ax.set_yticks(rounds, [str(y) for y in rounds])
    ax.set(ylim=(len(direct) + .35, .55), xlabel="Serial queue wall time (s)", ylabel="Paired round")
    ax.set_xlim(min(*direct, *two_stage) - 2.5, max(*direct, *two_stage) + 2.5)
    ax.grid(axis="x", color=GRID, linewidth=.7)
    fig.legend(
        [Line2D([], [], marker="o", color=BLUE, linestyle="none"),
         Line2D([], [], marker="s", color=orange, linestyle="none")],
        ["Direct full-suite early stopping", "Screening then full confirmation"],
        loc="upper center", bbox_to_anchor=(.56, .97), ncol=2, frameon=False,
    )
    return fig


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--output", type=Path, default=Path(__file__).parent / "figures")
    parser.add_argument("--extension", type=Path, help="Summary of additional executed observations")
    parser.add_argument("--screen-confirm", type=Path, help="Measured paired screening and confirmation results")
    parser.add_argument("--click-paired", type=Path, help="Measured paired Click completion results")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    tiers, selected = read_results(args.bundle)
    extension = json.loads(args.extension.read_text(encoding="utf-8")) if args.extension else None
    sys.path.insert(0, str(Path(__file__).resolve().parent / "patch-reproduction"))
    from review_artifact import click_paired_metrics, screen_confirm_pairs

    click = click_paired_metrics(json.loads(args.click_paired.read_text(encoding="utf-8"))) if args.click_paired else None
    with plt.rc_context({
        "font.family": "DejaVu Sans", "font.size": 9, "text.color": INK,
        "axes.labelcolor": INK, "xtick.color": INK, "ytick.color": INK,
        "axes.spines.top": False, "axes.spines.right": False,
        "axes.axisbelow": True, "axes.titlelocation": "left", "axes.titlesize": 10,
        "svg.fonttype": "none", "figure.facecolor": "white",
    }):
        for name, fig in [
            ("patch_validation_budget", budget_figure(tiers, extension["additional_budget_groups"] if extension else None)),
            ("patch_validation_selection", extended_selection_figure(extension["controls"]) if extension else selection_figure(selected)),
            ("patch_validation_cost", matched_cost_figure(click) if click else cost_figure()),
        ]:
            sources = f"{args.bundle.name} and {args.extension.name}" if extension else args.bundle.name
            if name == "patch_validation_cost" and args.click_paired:
                sources += " and extension-click/summary.json"
            metadata = {"Description": f"Recomputed from data records in {sources}."}
            fig.savefig(args.output / f"{name}.png", dpi=600, metadata=metadata)
            fig.savefig(args.output / f"{name}.svg", metadata=metadata)
            plt.close(fig)
        if args.screen_confirm:
            runs = json.loads(args.screen_confirm.read_text(encoding="utf-8"))["runs"]
            with plt.rc_context({"font.size": 10, "ps.fonttype": 42}):
                fig = screen_confirm_figure(*screen_confirm_pairs(runs))
                fig.savefig(args.output / "patch_validation_screen_confirm.png", dpi=600,
                            metadata={"Description": "Measured pairs from screen-confirm-queue/summary.json"})
                fig.savefig(args.output / "Fig5.eps")
                plt.close(fig)


if __name__ == "__main__":
    main()
