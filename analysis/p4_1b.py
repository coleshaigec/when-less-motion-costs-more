"""Reconstruct P4.1b calibration outcomes and produce exploratory exhibits."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
from matplotlib import pyplot as plt

sys.path.insert(0, str(Path(__file__).resolve().parent))
from experiment1 import pairing, reconstruct

from autonomy_at_scale.centralized_scenario import RATE_HIGH, RATE_LOW
from autonomy_at_scale.facility import build_facility
from autonomy_at_scale.production_economics import Economics
from autonomy_at_scale.random_streams import make_rng
from autonomy_at_scale.render_run import RunFigure, overview_geometry
from autonomy_at_scale.route_catalogue import RouteCatalogue
from autonomy_at_scale.visual_replay import load_run
from autonomy_at_scale.workload import offered_workload


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    parser.add_argument("catalogue", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--blockage-run", type=Path)
    args = parser.parse_args()
    batch = json.loads(args.batch.read_text())
    args.output.mkdir(parents=True, exist_ok=True)
    catalogue = RouteCatalogue.load(args.catalogue, build_facility())
    rows = []
    workload_rows = []
    failures = []
    rush_rows = []
    for record in batch["runs"]:
        spec = record["spec"]
        condition = spec["condition"]
        if record["status"] != "complete":
            failures.append(
                {
                    "run_id": record["run_id"],
                    "status": record["status"],
                    "error": record.get("error"),
                }
            )
            continue
        row = reconstruct(record)
        row.update(
            operation_mean_multiplier=condition.get("operation_mean_multiplier", 1.0),
            rush_fraction=condition.get("rush_fraction", 0.0),
            rush_compression=condition.get("rush_compression", 1.0),
            persistent_cycles=record["result"]["fleet"]["deadlocks"],
            resource_admission_denials=record["result"]["fleet"]["denied"],
            route_continuation_candidates=record["result"]["optimizer"].get(
                "continuation_candidates", 0
            ),
            selected_terminal_continuations=record["result"]["optimizer"].get(
                "selected_continuation", 0
            ),
            forecast_fallbacks=record["result"]["optimizer"].get("fallback", 0),
            pedestrian_contact_episodes=record["result"]["diagnostics"][
                "robot_pedestrian_contact_episodes"
            ],
            protective_margin_episodes=record["result"]["diagnostics"][
                "passage_violation_episodes"
            ],
        )
        offered = offered_workload(
            0.4 * RATE_LOW + 0.6 * RATE_HIGH,
            catalogue=catalogue,
            robot_count=5,
            robot_speed=build_facility().physical.robot_speed,
            operation_mean=12 * row["operation_mean_multiplier"],
        )
        alpha = spec["condition"]["arrival_multiplier"]
        offered = dict(offered)
        offered["arrival_multiplier"] = alpha
        offered["stationary_arrival_rate_per_s"] = (
            float(offered["stationary_arrival_rate_per_s"]) * alpha
        )
        offered["stationary_arrivals_per_hour"] = (
            float(offered["stationary_arrivals_per_hour"]) * alpha
        )
        for name, station in offered["stations"].items():
            offered[f"station_{name}_offered_load"] = station["offered_load"] * alpha
        offered.pop("stations")
        offered["offered_robot_load_per_robot"] = (
            float(offered["offered_robot_load_per_robot"]) * alpha
        )
        offered["maximum_station_offered_load"] = (
            float(offered["maximum_station_offered_load"]) * alpha
        )
        row["offered_robot_load_per_robot"] = offered["offered_robot_load_per_robot"]
        row["offered_station_load"] = offered["maximum_station_offered_load"]
        row["condition"] = condition
        row["runtime_seconds"] = record["runtime_seconds"]
        row["run_id"] = record["run_id"]
        row["output"] = record["output"]
        rows.append(row)
        workload_rows.append(offered)
        if row["rush_fraction"] > 0:
            rush_rows.extend(rush_outcomes(record, catalogue))

    if rows:
        fields = sorted(
            {
                key
                for row in rows
                for key, value in row.items()
                if not isinstance(value, (dict, list))
            }
        )
        with (args.output / "runs.csv").open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            for row in rows:
                writer.writerow({key: row.get(key) for key in fields})
        with (args.output / "offered-workload.csv").open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=sorted(workload_rows[0]))
            writer.writeheader()
            writer.writerows(workload_rows)
    (args.output / "failures.json").write_text(json.dumps(failures, indent=2) + "\n")
    (args.output / "pairing.json").write_text(json.dumps(pairing(batch), indent=2) + "\n")
    make_figures(rows, args.output)
    if args.blockage_run is not None:
        render_blockage_still(args.blockage_run, args.output / "buffer-entrance-blockage.png")
    if rush_rows:
        with (args.output / "rush-jobs.csv").open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=sorted(rush_rows[0]))
            writer.writeheader()
            writer.writerows(rush_rows)
        make_rush_figure(rush_rows, args.output)
    print(json.dumps({"complete": len(rows), "failures": len(failures), "plots": 5}))


def make_figures(rows: list[dict], output: Path) -> None:
    colors = {"centralized": "#14656b", "decentralized": "#9d492f"}
    nominal = [
        row for row in rows if row["operation_mean_multiplier"] == 1 and row["rush_fraction"] == 0
    ]
    fig, axes = plt.subplots(1, 2, figsize=(10, 4))
    for architecture in colors:
        selected = [row for row in nominal if row["architecture"] == architecture]
        axes[0].scatter(
            [row["offered_robot_load_per_robot"] for row in selected],
            [
                row["loaded_moving_s"] + row["unloaded_moving_s"] + row["handling_s"]
                for row in selected
            ],
            c=colors[architecture],
            label=architecture.upper(),
        )
        axes[1].scatter(
            [row["offered_station_load"] for row in selected],
            [row["processing_s"] / (6 * 28800) for row in selected],
            c=colors[architecture],
            label=architecture.upper(),
        )
    axes[0].set(
        xlabel="Offered robot load lower bound per robot",
        ylabel="Realized motion + handling (robot-s)",
    )
    axes[1].set(
        xlabel="Offered station load",
        ylabel="Mean station processing occupancy fraction",
    )
    axes[0].legend()
    axes[1].legend()
    fig.suptitle("Exploratory offered versus realized workload")
    fig.tight_layout()
    fig.savefig(output / "offered-vs-realized.png", dpi=160)
    plt.close(fig)

    fig, axes = plt.subplots(2, 1, figsize=(14, 8), sharex=True)
    groups: dict[tuple[float, float, float, str], list[dict]] = defaultdict(list)
    for row in rows:
        groups[
            (
                row["condition"]["arrival_multiplier"],
                row["operation_mean_multiplier"],
                row["rush_fraction"],
                row["condition"].get("pedestrian", "nominal"),
            )
        ].append(row)
    historical_path = (
        Path(__file__).resolve().parents[1] / "outputs/p4.1/evidence-final/metrics.json"
    )
    if historical_path.is_file():
        historical = json.loads(historical_path.read_text())["metrics"]
        for old in historical:
            if old["replication"] != 0 or old["multiplier"] not in (0.5, 1.5):
                continue
            groups[(old["multiplier"], 1.0, 0.0, "nominal")].append(
                {
                    **old,
                    "condition": {
                        "arrival_multiplier": old["multiplier"],
                        "pedestrian": "nominal",
                    },
                    "operation_mean_multiplier": 1.0,
                    "rush_fraction": 0.0,
                    "source": "P4.1 pre-fix",
                }
            )
    colors_by_arrival = {
        alpha: plt.get_cmap("viridis")(index / max(1, len({k[0] for k in groups}) - 1))
        for index, alpha in enumerate(sorted({k[0] for k in groups}))
    }
    for factor, group in sorted(groups.items()):
        if not group or factor[1] != 1 or factor[2] != 0:
            continue
        pedestrian = factor[3]
        for row in group:
            label = f"α={factor[0]:g}, {pedestrian}, {row['architecture'][0].upper()}"
            pre_fix = row.get("source") == "P4.1 pre-fix" or factor[0] in (
                1.25,
                1.75,
            )
            if pre_fix:
                style = ":" if row["architecture"] == "centralized" else "-."
                label += " (pre-fix)"
            else:
                style = "-" if row["architecture"] == "centralized" else "--"
            for axis, name in ((axes[0], "wip"), (axes[1], "backlog")):
                axis.step(
                    [p["time"] / 3600 for p in row["series"]],
                    [p[name] for p in row["series"]],
                    where="post",
                    label=label,
                    color=colors_by_arrival[factor[0]],
                    linestyle=style,
                    linewidth=1.4,
                )
    axes[0].set_ylabel("Production WIP (C)")
    axes[1].set_ylabel("Transport backlog (C)")
    axes[1].set_xlabel("Simulated hours")
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="center left", bbox_to_anchor=(0.78, 0.5), fontsize=8)
    fig.suptitle(
        "Production and transport backlogs; representative rep 0, mixed source versions"
    )
    fig.tight_layout(rect=(0, 0, 0.77, 0.96))
    fig.savefig(output / "backlog-regimes.png", dpi=160)
    plt.close(fig)

    make_paired_cost_figure(rows, output)

    fig, axes = plt.subplots(1, 3, figsize=(13, 4))
    factors = sorted(
        {
            (
                r["condition"]["arrival_multiplier"],
                r["operation_mean_multiplier"],
                r["rush_fraction"],
                r["condition"].get("pedestrian", "nominal"),
            )
            for r in rows
        }
    )
    for ax, component in zip(axes, ("holding", "lateness", "motion"), strict=True):
        for architecture in colors:
            selected = []
            for factor in factors:
                cell = [
                    r
                    for r in rows
                    if (
                        r["condition"]["arrival_multiplier"],
                        r["operation_mean_multiplier"],
                        r["rush_fraction"],
                        r["condition"].get("pedestrian", "nominal"),
                    )
                    == factor
                    and r["architecture"] == architecture
                ]
                selected.extend(
                    (
                        index + (0.06 if architecture == "decentralized" else -0.06),
                        row[component],
                    )
                    for index, row in enumerate(cell)
                )
            ax.scatter(
                [x for x, _ in selected],
                [y for _, y in selected],
                color=colors[architecture],
                label=architecture[0].upper(),
            )
        ax.set_ylabel(f"Accrued {component} cost")
        ax.set_xticks(
            range(len(factors)),
            [f"α={a:g}, {p}\ns={s:g}, rush={r:g}" for a, s, r, p in factors],
            rotation=45,
            ha="right",
        )
    axes[0].legend()
    fig.suptitle("Exploratory economic cost components; individual runs retained")
    fig.tight_layout()
    fig.savefig(output / "economic-regimes.png", dpi=160)
    plt.close(fig)


def make_paired_cost_figure(rows: list[dict], output: Path) -> None:
    paired: dict[tuple[float, float, float, str, int], dict[str, dict]] = defaultdict(dict)
    for row in rows:
        key = (
            row["condition"]["arrival_multiplier"],
            row["operation_mean_multiplier"],
            row["rush_fraction"],
            row["condition"].get("pedestrian", "nominal"),
            row["replication"],
        )
        paired[key][row["architecture"]] = row
    points = []
    for key, pair in sorted(paired.items()):
        if set(pair) != {"centralized", "decentralized"}:
            continue
        source = (
            "P4.1b pre-fix exploratory"
            if key[0] in (1.25, 1.75)
            else "P4.1b corrected-source"
        )
        points.append(
            {
                "source": source,
                "arrival_multiplier": key[0],
                "operation_mean_multiplier": key[1],
                "rush_fraction": key[2],
                "pedestrian": key[3],
                "replication": key[4],
                "offered_robot_load_per_robot": key[0] * 0.05361587504252269,
                "centralized_cost": pair["centralized"]["total"],
                "decentralized_cost": pair["decentralized"]["total"],
                "difference_D_minus_C": pair["decentralized"]["total"]
                - pair["centralized"]["total"],
            }
        )
    baseline_path = Path(__file__).resolve().parents[1] / "outputs/p4.1/evidence-final/runs.csv"
    if baseline_path.is_file():
        import csv

        baseline = list(csv.DictReader(baseline_path.open()))
        baseline_pairs: dict[tuple[float, int], dict[str, dict]] = defaultdict(dict)
        for row in baseline:
            baseline_pairs[(float(row["multiplier"]), int(row["replication"]))][
                row["architecture"]
            ] = row
        for (alpha, replication), pair in sorted(baseline_pairs.items()):
            if set(pair) != {"centralized", "decentralized"}:
                continue
            points.append(
                {
                    "source": "P4.1 pre-fix pilot",
                    "arrival_multiplier": alpha,
                    "operation_mean_multiplier": 1.0,
                    "rush_fraction": 0.0,
                    "pedestrian": "nominal",
                    "replication": replication,
                    "offered_robot_load_per_robot": alpha * 0.05361587504252269,
                    "centralized_cost": float(pair["centralized"]["total"]),
                    "decentralized_cost": float(pair["decentralized"]["total"]),
                    "difference_D_minus_C": float(pair["decentralized"]["total"])
                    - float(pair["centralized"]["total"]),
                }
            )
    import csv

    with (output / "paired-costs.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(points[0]))
        writer.writeheader()
        writer.writerows(points)
    fig, ax = plt.subplots(figsize=(9, 4.8))
    styles = {
        "P4.1 pre-fix pilot": {"marker": "o", "color": "#737373", "alpha": 0.7},
        "P4.1b pre-fix exploratory": {
            "marker": "s",
            "color": "#d28e2c",
            "alpha": 0.8,
        },
        "P4.1b corrected-source": {"marker": "D", "color": "#14656b", "alpha": 0.85},
    }
    for name, style in styles.items():
        selected = [row for row in points if row["source"] == name]
        ax.scatter(
            [row["offered_robot_load_per_robot"] for row in selected],
            [row["difference_D_minus_C"] for row in selected],
            label=name,
            **style,
        )
    ax.axhline(0, color="black", linewidth=0.8)
    ax.set_yscale("symlog", linthresh=10_000)
    ax.set(
        xlabel="Offered transport lower-bound load per robot",
        ylabel="Paired accrued cost difference D − C (cost units; symlog)",
        title="Exploratory paired observations (each point is one replication)",
    )
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(output / "paired-cost-difference.png", dpi=160)
    plt.close(fig)


def rush_outcomes(record: dict, catalogue: RouteCatalogue) -> list[dict]:
    import pyarrow.parquet as pq

    output = Path(record["output"])
    production = pq.read_table(output / "production.parquet").to_pylist()
    config = json.loads((output / "central-summary.json").read_text())["configuration"]
    condition = config["condition"]
    job_offset = 3 if condition["initial_state"] == "balanced-wip-v1" else 0
    service = config["operation"]
    remaining_service = service["shape"] / service["rate"]
    economics = Economics(
        config["economics"]["beta"],
        config["economics"]["multiplier"],
        config["economics"]["eta"],
    )
    releases = {row["job"]: row for row in production if row["outcome"] == "release"}
    completed = {row["job"]: row["time"] for row in production if row["outcome"] == "completion"}
    final = {
        row["job"]: row for row in production if row["outcome"] in ("completion", "unfinished")
    }
    result = []
    for job, row in releases.items():
        ordinal = job - job_offset
        if ordinal < 0:
            continue
        is_rush = (
            make_rng(record["scenario_seed"], "experiment.order.rush", (ordinal,)).random()
            < condition["rush_fraction"]
        )
        loaded = catalogue.distance(row["origin"], row["destination"]) / 1.5
        nominal_work = loaded + remaining_service + 4.0
        priority = economics.projected_priority(
            row["holding_rate"],
            row["lateness_weight"],
            row["time"],
            row["deadline"],
            nominal_work,
        )[2]
        end = completed.get(job)
        terminal = final.get(job, {})
        result.append(
            {
                "architecture": record["spec"]["architecture"],
                "job": job,
                "rush": is_rush,
                "deadline_allowance_s": row["deadline"] - row["time"],
                "nominal_work_s": nominal_work,
                "anticipatory_priority_at_release": priority,
                "completed": end is not None,
                "flow_time_s": None if end is None else end - row["time"],
                "holding_cost": terminal.get("holding", 0.0),
                "lateness_cost": terminal.get("lateness", 0.0),
            }
        )
    return result


def make_rush_figure(rows: list[dict], output: Path) -> None:
    colors = {"centralized": "#14656b", "decentralized": "#9d492f"}
    fig, axes = plt.subplots(1, 2, figsize=(9, 4))
    for architecture, color in colors.items():
        for rush, marker in ((False, "o"), (True, "^")):
            group = [
                row for row in rows if row["architecture"] == architecture and row["rush"] is rush
            ]
            for ax, value, ylabel in (
                (axes[0], "flow_time_s", "Completed order flow time (s)"),
                (axes[1], "lateness_cost", "Accrued lateness cost (cost units)"),
            ):
                selected = [row[value] for row in group if row[value] is not None]
                ax.scatter(
                    ["Rush" if rush else "Ordinary"] * len(selected),
                    selected,
                    color=color,
                    marker=marker,
                    alpha=0.72,
                    label=f"{architecture[0].upper()} {'rush' if rush else 'ordinary'}",
                )
                ax.set_ylabel(ylabel)
    for ax in axes:
        ax.legend(fontsize=7)
    fig.suptitle("Provisional rush pilot; individual job outcomes")
    fig.tight_layout()
    fig.savefig(output / "rush-outcomes.png", dpi=160)
    plt.close(fig)


def render_blockage_still(directory: Path, output: Path) -> None:
    replay, export = load_run(directory)
    view = RunFigure(replay, overview_geometry(export), identifiers=True)
    view.draw(1101.7951596076248)
    view.axes.annotate(
        "R3 completes protected buffer-bound edge\nat B1 entrance after new assignment",
        xy=(17.3, 76.4),
        xytext=(30, 91),
        arrowprops={"arrowstyle": "->", "color": "#b80021"},
        color="#b80021",
        fontsize=9,
        bbox={"facecolor": "white", "alpha": 0.85},
    )
    view.figure.savefig(output, dpi=150)


if __name__ == "__main__":
    main()
