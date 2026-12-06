"""Aggregate-only CSV/PNG reports; no traces, answer rows or private paths."""

import csv
from pathlib import Path


def comparison_rows(reports: list[dict]) -> list[dict]:
    if any(not r["reconciliation"]["complete"] for r in reports):
        raise ValueError("cannot compare incomplete prediction sets")
    if len({r["method"] for r in reports}) != len(reports):
        raise ValueError("comparison needs distinct methods")
    rows = []
    for report in reports:
        metrics = report["metrics"]
        rows.append({
            "method": report["method"], "episodes": metrics["episodes"],
            "eligible_regressions": metrics["fqr"]["denominator"],
            "false_quarantines": metrics["fqr"]["numerator"],
            "fqr": metrics["fqr"]["value"],
            "unknowns": metrics["unknown_rate"]["numerator"],
            "escalations": metrics["escalation_rate"]["numerator"],
            "escalation_rate": metrics["escalation_rate"]["value"],
            "regression_recall": metrics["regression_recall"]["value"],
            "flake_recall": metrics["flake_recall"]["value"],
            "reruns_per_100": report["cost"]["reruns"]["per_100"],
            "worker_compute_s_per_100": report["cost"]["worker_compute_s"]["per_100"],
            "inr_per_100": report["cost"]["spend_inr"]["per_100"],
            "cost_modes": ",".join(sorted(report["cost_modes"])),
        })
    return rows


def write_report(reports: list[dict], output: Path, *, toy: bool = False) -> None:
    kinds = {r.get("data_kind", "pilot") for r in reports}
    if len(kinds) > 1:
        raise ValueError("toy and pilot reports cannot be compared")
    toy = toy or "toy" in kinds
    rows = comparison_rows(reports)
    if not rows:
        raise ValueError("at least one scored method required")
    # Create a new directory so published runs are not accidentally overwritten.
    output.mkdir(parents=True, exist_ok=False)
    with (output / "comparison.csv").open("x", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    # Never require a reader to infer the natural/constructed split from the
    # aggregate headline. This second table is mandatory, even with empty strata.
    strata = []
    for report in reports:
        for origin, metrics in report["by_origin"].items():
            strata.append({"method": report["method"], "origin": origin,
                           "episodes": metrics["episodes"],
                           "eligible_regressions": metrics["fqr"]["denominator"],
                           "false_quarantines": metrics["fqr"]["numerator"],
                           "fqr": metrics["fqr"]["value"],
                           "independent_groups": metrics["independent_groups"]})
    with (output / "by-origin.csv").open("x", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(strata[0]))
        writer.writeheader()
        writer.writerows(strata)
    if toy:
        title = "TOY / arithmetic check — not benchmark results"
    elif all(r["by_origin"]["natural"]["episodes"] == 0 for r in reports):
        title = "Constructed development pilot\nCorrelated controls; not a held-out benchmark"
    elif all(r["metrics"]["verified_causes"] == 0 for r in reports):
        title = "Pipeline integration check\nNo independently verified cause denominator"
    else:
        title = "Witness pilot evaluation"
    lines = [title, "", "Counts and rates: comparison.csv. Empty fields mean N/A.",
             "Natural and constructed strata and uncertainty: score JSON files.",
             "No raw logs, labels or private evidence are copied into this report.", ""]
    for report in reports:
        lines.append(report["method"] + ": " + " ".join(report["limitations"]))
    (output / "limitations.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        (output / "charts-unavailable.txt").write_text(
            "Install eval/requirements.txt to render PNG charts. CSV is complete.\n", encoding="utf-8")
        return
    with plt.rc_context({"figure.dpi": 150, "font.size": 9}):
        fig, axis = plt.subplots(figsize=(7, 4.5), layout="constrained")
        annotated = set()
        markers = ("o", "s", "^", "D", "x")
        for index, row in enumerate(rows):
            if row["fqr"] is not None and row["escalation_rate"] is not None:
                x, y = row["escalation_rate"]*100, row["fqr"]*100
                axis.scatter(x, y, label=row["method"], marker=markers[index % len(markers)])
                if (x, y) not in annotated:
                    offset, alignment = ((-4, 7), "right") if x > 90 else ((5, 7), "left")
                    axis.annotate(f"N={row['eligible_regressions']}", (x, y), xytext=offset,
                                  ha=alignment, textcoords="offset points")
                    annotated.add((x, y))
        axis.set(xlabel="Episodes escalated (%)", ylabel="False-quarantine rate (%)",
                 xlim=(-5, 105), ylim=(-5, 105), title=title)
        handles, _ = axis.get_legend_handles_labels()
        if handles:
            axis.legend(loc="upper right", fontsize=7)
        else:
            axis.text(.5, .5, "N/A: no eligible regression denominator", ha="center",
                      transform=axis.transAxes)
        fig.savefig(output / "risk-versus-escalation.png")
        plt.close(fig)
        for report in reports:
            matrix = report["metrics"]["confusion"]
            values = [list(row.values()) for row in matrix.values()]
            fig, axis = plt.subplots(figsize=(6, 4), layout="constrained")
            axis.imshow(values, cmap="Blues", vmin=0, vmax=max(1, max(map(max, values))))
            axis.set(xticks=range(4), xticklabels=["flake", "regression", "infra", "unknown"],
                     yticks=range(3), yticklabels=list(matrix), xlabel="Predicted verdict",
                     ylabel="Verified cause", title=f"{title}\n{report['method']}")
            for i, row in enumerate(values):
                for j, value in enumerate(row):
                    axis.text(j, i, str(value), ha="center", va="center",
                              color="white" if value > max(1, max(map(max, values)))/2 else "black")
            # Method names originate in external prediction files, never use
            # them as paths. A deterministic index is sufficient for the viewer.
            index = reports.index(report)
            fig.savefig(output / f"confusion-{index+1:02d}.png")
            plt.close(fig)
