from __future__ import annotations

import os
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_MPL_CACHE = _ROOT / ".tmp_mpl_cache"
_MPL_CACHE.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("MPLCONFIGDIR", str(_MPL_CACHE))

import matplotlib as mpl
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch


mpl.rcParams.update(
    {
        "font.family": "sans-serif",
        "font.sans-serif": ["Arial", "Helvetica", "DejaVu Sans", "sans-serif"],
        "svg.fonttype": "none",
        "pdf.fonttype": 42,
        "font.size": 7,
        "axes.spines.right": False,
        "axes.spines.top": False,
        "axes.linewidth": 0.8,
        "legend.frameon": False,
    }
)


COLORS = {
    "blue": "#0F4D92",
    "blue_soft": "#DCE8F5",
    "green": "#2E9E44",
    "green_soft": "#DDF3DE",
    "rose": "#B64342",
    "rose_soft": "#F6D9D5",
    "violet": "#9A4D8E",
    "violet_soft": "#EEDFED",
    "gold": "#C59B2A",
    "gold_soft": "#F7EBC5",
    "ink": "#222222",
    "gray": "#6E6E6E",
    "line": "#B9C2CF",
    "panel": "#F7F9FC",
}


def add_round_box(ax, x, y, w, h, title, body, face, edge, title_color="white", body_color=None):
    body_color = body_color or COLORS["ink"]
    box = FancyBboxPatch(
        (x, y),
        w,
        h,
        boxstyle="round,pad=0.012,rounding_size=0.02",
        linewidth=1.0,
        edgecolor=edge,
        facecolor=face,
        zorder=2,
    )
    ax.add_patch(box)
    title_h = min(0.14, h * 0.34)
    header = FancyBboxPatch(
        (x, y + h - title_h),
        w,
        title_h,
        boxstyle="round,pad=0.012,rounding_size=0.02",
        linewidth=0,
        facecolor=edge,
        zorder=3,
    )
    ax.add_patch(header)
    ax.text(
        x + 0.016,
        y + h - title_h / 2,
        title,
        ha="left",
        va="center",
        fontsize=7.2,
        fontweight="bold",
        color=title_color,
        zorder=4,
    )
    ax.text(
        x + 0.016,
        y + h - title_h - 0.018,
        body,
        ha="left",
        va="top",
        fontsize=6.3,
        color=body_color,
        linespacing=1.35,
        zorder=4,
    )
    return box


def add_pill(ax, x, y, w, h, text, face, edge):
    pill = FancyBboxPatch(
        (x, y),
        w,
        h,
        boxstyle="round,pad=0.008,rounding_size=0.03",
        linewidth=0.9,
        edgecolor=edge,
        facecolor=face,
        zorder=2,
    )
    ax.add_patch(pill)
    ax.text(x + w / 2, y + h / 2, text, ha="center", va="center", fontsize=6.1, color=COLORS["ink"])


def add_arrow(ax, start, end, color=COLORS["line"], lw=1.4, style="-|>", connectionstyle="arc3"):
    arr = FancyArrowPatch(
        start,
        end,
        arrowstyle=style,
        mutation_scale=10,
        linewidth=lw,
        color=color,
        connectionstyle=connectionstyle,
        zorder=1,
    )
    ax.add_patch(arr)
    return arr


def add_panel_label(ax, x, y, label, title):
    ax.text(x, y, label, ha="left", va="bottom", fontsize=8, fontweight="bold", color=COLORS["ink"])
    ax.text(x + 0.03, y, title, ha="left", va="bottom", fontsize=7.1, fontweight="bold", color=COLORS["ink"])


def draw_framework(output_stem: Path) -> None:
    fig = plt.figure(figsize=(7.3, 4.9), facecolor="white")
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")

    ax.text(
        0.04,
        0.965,
        "GuidedExploration workflow for LLM-driven DBMS fuzzing",
        ha="left",
        va="top",
        fontsize=9.2,
        fontweight="bold",
        color=COLORS["ink"],
    )
    ax.text(
        0.04,
        0.934,
        "Initialization is omitted; the figure starts from the deployed guided generation and mutation workflow.",
        ha="left",
        va="top",
        fontsize=6.4,
        color=COLORS["gray"],
    )

    add_pill(ax, 0.05, 0.865, 0.18, 0.045, "Partition taxonomy", COLORS["blue_soft"], COLORS["blue"])
    add_pill(ax, 0.26, 0.865, 0.16, 0.045, "Error memory", COLORS["rose_soft"], COLORS["rose"])
    add_pill(ax, 0.45, 0.865, 0.17, 0.045, "Coverage tracker", COLORS["green_soft"], COLORS["green"])
    add_pill(ax, 0.65, 0.865, 0.18, 0.045, "Mutation rules", COLORS["gold_soft"], COLORS["gold"])

    panel_left = FancyBboxPatch(
        (0.04, 0.18),
        0.43,
        0.63,
        boxstyle="round,pad=0.01,rounding_size=0.02",
        linewidth=0.8,
        edgecolor="#D7DEE8",
        facecolor=COLORS["panel"],
        zorder=0,
    )
    panel_right = FancyBboxPatch(
        (0.51, 0.18),
        0.45,
        0.63,
        boxstyle="round,pad=0.01,rounding_size=0.02",
        linewidth=0.8,
        edgecolor="#D7DEE8",
        facecolor=COLORS["panel"],
        zorder=0,
    )
    ax.add_patch(panel_left)
    ax.add_patch(panel_right)

    add_panel_label(ax, 0.055, 0.792, "a", "Constraint-guided generation")
    add_panel_label(ax, 0.525, 0.792, "b", "Direction-guided mutation")

    add_round_box(
        ax,
        0.07,
        0.60,
        0.16,
        0.14,
        "Partition selector",
        "Pick one functional region,\nthen traverse weighted\nsubregions and composite hints.",
        COLORS["blue_soft"],
        COLORS["blue"],
    )
    add_round_box(
        ax,
        0.27,
        0.60,
        0.16,
        0.14,
        "Prompt assembly",
        "Fuse syntax path,\nreference SQL, DBMS cues,\nand error constraints.",
        COLORS["violet_soft"],
        COLORS["violet"],
    )
    add_round_box(
        ax,
        0.17,
        0.37,
        0.16,
        0.15,
        "LLM SQL candidate",
        "Generate executable SQL\nfor the selected partition\nand feature mix.",
        "#F4F6FB",
        "#707A8A",
        title_color="white",
    )
    add_round_box(
        ax,
        0.17,
        0.16,
        0.16,
        0.14,
        "Execution feedback",
        "Execute on the DBMS,\nclassify outcomes, and track\ncoverage growth.",
        COLORS["green_soft"],
        COLORS["green"],
    )
    add_round_box(
        ax,
        0.35,
        0.18,
        0.095,
        0.12,
        "Anchor seeds",
        "Keep SAFE cases\nwith strong gain.",
        COLORS["gold_soft"],
        COLORS["gold"],
    )

    add_arrow(ax, (0.23, 0.67), (0.27, 0.67))
    add_arrow(ax, (0.35, 0.60), (0.28, 0.52))
    add_arrow(ax, (0.25, 0.37), (0.25, 0.30))
    add_arrow(ax, (0.33, 0.23), (0.35, 0.23))
    add_arrow(ax, (0.17, 0.23), (0.11, 0.23), color=COLORS["green"], connectionstyle="arc3,rad=0.0")
    add_arrow(ax, (0.11, 0.23), (0.11, 0.67), color=COLORS["green"], connectionstyle="arc3,rad=0.0")
    add_arrow(ax, (0.11, 0.67), (0.07, 0.67), color=COLORS["green"], connectionstyle="arc3,rad=0.0")
    ax.text(0.055, 0.43, "selection feedback", rotation=90, fontsize=5.9, color=COLORS["green"], va="center")
    ax.text(0.355, 0.315, "high-value seeds", fontsize=5.9, color=COLORS["gold"], ha="left")

    add_round_box(
        ax,
        0.54,
        0.60,
        0.15,
        0.14,
        "Seed scheduler",
        "Rank seeds by gain,\nstructural richness,\nand covered subsystems.",
        COLORS["gold_soft"],
        COLORS["gold"],
    )
    add_round_box(
        ax,
        0.73,
        0.60,
        0.18,
        0.14,
        "Rule scheduler",
        "Select one or more mutation\nrules from the 45-rule pool with\nexploration-aware prioritization.",
        COLORS["blue_soft"],
        COLORS["blue"],
    )
    add_round_box(
        ax,
        0.54,
        0.37,
        0.18,
        0.15,
        "LLM mutation",
        "Rewrite the chosen seed with\nexplicit rule directions while\nkeeping it executable.",
        "#F4F6FB",
        "#707A8A",
        title_color="white",
    )
    add_round_box(
        ax,
        0.76,
        0.37,
        0.15,
        0.15,
        "Mutant execution",
        "Execute the mutant, assign\ncoverage credit at checkpoints,\nand retain productive descendants.",
        COLORS["green_soft"],
        COLORS["green"],
    )
    add_round_box(
        ax,
        0.62,
        0.18,
        0.22,
        0.12,
        "Active seed queue",
        "Successful mutants re-enter the queue;\nfailed attempts update recovery context.",
        COLORS["rose_soft"],
        COLORS["rose"],
    )

    add_arrow(ax, (0.69, 0.67), (0.73, 0.67))
    add_arrow(ax, (0.82, 0.60), (0.71, 0.52))
    add_arrow(ax, (0.81, 0.45), (0.76, 0.45))
    add_arrow(ax, (0.76, 0.37), (0.73, 0.30))
    add_arrow(ax, (0.62, 0.24), (0.59, 0.24))
    add_arrow(ax, (0.59, 0.24), (0.59, 0.60), color=COLORS["rose"], connectionstyle="arc3,rad=0.0")
    add_arrow(ax, (0.59, 0.60), (0.54, 0.60), color=COLORS["rose"], connectionstyle="arc3,rad=0.0")

    add_arrow(ax, (0.445, 0.24), (0.54, 0.67), color=COLORS["gold"], connectionstyle="arc3,rad=0.16")

    controller = FancyBboxPatch(
        (0.10, 0.055),
        0.80,
        0.08,
        boxstyle="round,pad=0.01,rounding_size=0.018",
        linewidth=0.9,
        edgecolor=COLORS["green"],
        facecolor="#EEF8F1",
        zorder=0,
    )
    ax.add_patch(controller)
    ax.text(
        0.12,
        0.108,
        "Adaptive controller",
        ha="left",
        va="center",
        fontsize=7.0,
        fontweight="bold",
        color=COLORS["green"],
    )
    ax.text(
        0.12,
        0.076,
        "Coverage checkpoints drive partition feedback, seed promotion, saturation detection, and stagnation-triggered schedule changes across both phases.",
        ha="left",
        va="center",
        fontsize=6.2,
        color=COLORS["ink"],
    )

    outputs = FancyBboxPatch(
        (0.865, 0.18),
        0.09,
        0.12,
        boxstyle="round,pad=0.01,rounding_size=0.018",
        linewidth=0.9,
        edgecolor="#58677A",
        facecolor="white",
        zorder=2,
    )
    ax.add_patch(outputs)
    ax.text(0.91, 0.265, "Outputs", ha="center", va="center", fontsize=6.8, fontweight="bold", color=COLORS["ink"])
    ax.text(
        0.91,
        0.21,
        "Initial set\nMutated set\nCoverage",
        ha="center",
        va="center",
        fontsize=6.0,
        color=COLORS["gray"],
        linespacing=1.35,
    )
    add_arrow(ax, (0.84, 0.24), (0.865, 0.24), color="#58677A")

    fig.savefig(output_stem.with_suffix(".svg"), bbox_inches="tight")
    fig.savefig(output_stem.with_suffix(".pdf"), bbox_inches="tight")
    fig.savefig(output_stem.with_suffix(".png"), dpi=300, bbox_inches="tight")
    plt.close(fig)


def main() -> None:
    out_dir = _ROOT / "figures"
    out_dir.mkdir(parents=True, exist_ok=True)
    draw_framework(out_dir / "guided_exploration_method_framework")


if __name__ == "__main__":
    main()
