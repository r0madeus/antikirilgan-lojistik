"""One-at-a-time sensitivity analysis of the engine's main findings.

For every scenario in a fixed grid this script changes exactly one input
scale (shock rate, shock duration or demand level) or one feature parameter
(mobilization factor or capacity growth rate), then runs all feature presets
from ``engine.py`` over the same seeds.  Shocks and demand are regenerated
from the seed inside each job, so every preset within a scenario sees exactly
the same inputs -- only the hand-picked model parameter under test changes.

The four paired comparisons that carry the paper's findings are reported per
scenario:

* CAPACITY_ONLY      vs BASELINE
* ROUTING_CAPACITY   vs CAPACITY_ONLY
* FULL               vs ROUTING_CAPACITY   (what risk learning adds)
* ROUTING_LEARNING   vs ROUTING

Outputs (all under ``--out``):

* ``runs.csv``   - every run row plus a ``scenario`` column
* ``paired.csv`` - scenario, reference, config, mean relative reduction %,
                    95% CI low/high and wins/n

All scenarios share ONE multiprocessing pool, so the process count is fixed
for the whole sweep.  Only the standard library and networkx (via ``engine``)
are used; run this script from the project root.
"""

import argparse
import multiprocessing as mp
import os
import sys
from dataclasses import replace

import experiments


# The findings under test, in the order the compact table reports them.
# Positive relative reduction means the candidate has less backlog than the
# reference.  Names are used so the pairs stay valid after dataclasses.replace.
SENSITIVITY_PAIRS = [
    ("BASELINE", "CAPACITY_ONLY"),
    ("CAPACITY_ONLY", "ROUTING_CAPACITY"),
    ("ROUTING_CAPACITY", "FULL"),
    ("ROUTING", "ROUTING_LEARNING"),
]

PAIR_HEADERS = [
    "CAPACITY_ONLY vs BASELINE",
    "ROUTING_CAPACITY vs CAPACITY_ONLY",
    "FULL vs ROUTING_CAPACITY",
    "ROUTING_LEARNING vs ROUTING",
]

# One-at-a-time grid: (scenario name, input-scale dict, feature overrides).
# The input-scale dict is forwarded to experiments._run_job as the scenario's
# rate_scale / duration_scale / demand_scale; the feature overrides are applied
# to every config with dataclasses.replace.  The "base" row changes nothing and
# is the reference for how much the other scenarios move the findings.
SCENARIOS = [
    ("base", {}, {}),
    ("shocks_x0.5", {"rate_scale": 0.5}, {}),
    ("shocks_x1.5", {"rate_scale": 1.5}, {}),
    ("shocks_x2", {"rate_scale": 2.0}, {}),
    ("duration_x0.5", {"duration_scale": 0.5}, {}),
    ("duration_x1.5", {"duration_scale": 1.5}, {}),
    ("demand_x0.8", {"demand_scale": 0.8}, {}),
    ("demand_x1.2", {"demand_scale": 1.2}, {}),
    ("mobilization_1.25", {}, {"mobilization_factor": 1.25}),
    ("growth_1.01", {}, {"growth_rate": 1.01}),
]


def _parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description=(
            "One-at-a-time sensitivity sweep: re-run the paired preset "
            "comparisons while changing one model parameter at a time."
        )
    )
    parser.add_argument("--seeds", type=int, default=20,
                        help="number of seeds per scenario (default: 20)")
    parser.add_argument("--start-seed", type=int, default=1000,
                        help="first seed; seeds are start..start+n-1 "
                             "(default: 1000)")
    parser.add_argument("--days", type=int, default=7300,
                        help="simulated days per run (default: 7300)")
    parser.add_argument(
        "--workers", type=int,
        default=max(1, (os.cpu_count() or 1) - 1),
        help="parallel worker processes shared by all scenarios "
             "(default: cpu_count - 1)",
    )
    parser.add_argument(
        "--allocation",
        choices=experiments.ALLOCATION_MODES,
        default="interleaved",
        help="demand allocation mode applied to every config (default: "
             "interleaved)",
    )
    parser.add_argument(
        "--shock-timing",
        choices=experiments.SHOCK_TIMINGS,
        default="in_transit",
        help="when a day's shocks are revealed, applied to every config "
             "(default: in_transit)",
    )
    parser.add_argument("--out", default="results_sensitivity",
                        help="output directory (default: results_sensitivity)")
    args = parser.parse_args(argv)
    if args.seeds < 1:
        parser.error("--seeds must be at least 1")
    if args.days < 1:
        parser.error("--days must be at least 1")
    if args.workers < 1:
        parser.error("--workers must be at least 1")
    return args


def _scenario_configs(allocation, shock_timing, feature_overrides):
    """Apply the mode and feature overrides to every preset config."""
    return [
        replace(
            config,
            allocation=allocation,
            shock_timing=shock_timing,
            **feature_overrides,
        )
        for config in experiments.CONFIGS
    ]


def _build_tasks(seeds, days, allocation, shock_timing):
    """Build one shared task list for every (scenario, seed, config) triple."""
    tasks = []
    for name, input_scale, feature_overrides in SCENARIOS:
        # The scenario label is added to the scale dict so _run_job can echo
        # it in the run row; it is not an input scale and is ignored there.
        scenario = dict(input_scale)
        scenario["name"] = name
        configs = _scenario_configs(
            allocation, shock_timing, feature_overrides
        )
        for seed in seeds:
            for config in configs:
                tasks.append((seed, config, days, scenario))
    return tasks


def _format_runs_rows(rows):
    """Format run rows for runs.csv, adding the scenario column.

    Formatting is delegated to experiments._format_runs_rows so the run
    columns keep exactly the same representation as experiments.py.
    """
    formatted = experiments._format_runs_rows(rows)
    for formatted_row, row in zip(formatted, rows):
        formatted_row["scenario"] = row["scenario"]
    return formatted


def _paired_rows(rows_by_scenario):
    """Run the four paired comparisons for every scenario.

    ``rows_by_scenario`` maps scenario name to the list of its run rows, so
    experiments._paired_comparisons (which already accepts a plain list of
    run rows) can be reused unchanged.
    """
    paired = []
    for name, _input_scale, _feature_overrides in SCENARIOS:
        rows = rows_by_scenario.get(name, [])
        comparisons = experiments._paired_comparisons(
            rows, pairs=SENSITIVITY_PAIRS
        )
        for comparison in comparisons:
            comparison["scenario"] = name
        paired.extend(comparisons)
    return paired


def _format_cell(comparison):
    """Compact cell text: ``mean% [low, high]`` (or ``n/a`` if missing)."""
    if comparison is None:
        return "n/a"
    return (
        f"{comparison['mean_relative_reduction_pct']:+.2f}% "
        f"[{comparison['ci95_low']:+.2f}, {comparison['ci95_high']:+.2f}]"
    )


def _print_compact_table(paired):
    """Rows = scenarios, columns = the four paired findings."""
    lookup = {
        (row["scenario"], row["reference"], row["config"]): row
        for row in paired
    }
    headers = ["scenario"] + PAIR_HEADERS
    rows = []
    for name, _input_scale, _feature_overrides in SCENARIOS:
        cells = [name]
        for reference, candidate in SENSITIVITY_PAIRS:
            comparison = lookup.get((name, reference, candidate))
            cells.append(_format_cell(comparison))
        rows.append(cells)
    experiments._print_table(headers, rows)


def main(argv=None):
    args = _parse_args(argv)

    # engine.LogisticsNetwork opens data/... with relative paths, and the
    # spawned workers inherit this process's working directory.
    for relative_path in ("data/nodes.json", "data/demand.json", "data/edges.json"):
        if not os.path.isfile(relative_path):
            print(
                f"error: cannot find {relative_path!r}; run this script from "
                "the project root",
                file=sys.stderr,
            )
            return 1

    seeds = list(range(args.start_seed, args.start_seed + args.seeds))
    tasks = _build_tasks(
        seeds, args.days, args.allocation, args.shock_timing
    )
    total = len(tasks)

    print(f"Scenarios: {', '.join(name for name, _, _ in SCENARIOS)}")
    print(
        f"Seeds: {seeds[0]}..{seeds[-1]} ({len(seeds)}) | Days: {args.days} | "
        f"Allocation: {args.allocation} | Shock timing: {args.shock_timing} | "
        f"Workers: {args.workers} | Jobs: {total}"
    )
    print(f"Output directory: {os.path.abspath(args.out)}")
    print()

    # One pool for the whole sweep: the process count stays fixed instead of
    # paying the spawn cost once per scenario.  Spawn is used so behaviour is
    # identical on Windows and so each worker's engine state is isolated.
    context = mp.get_context("spawn")
    rows = []
    with context.Pool(processes=args.workers) as pool:
        completed = 0
        for row in pool.imap_unordered(experiments._run_job, tasks):
            completed += 1
            rows.append(row)
            print(
                f"[{completed:>5}/{total}] scenario={row['scenario']:<18} "
                f"seed={row['seed']} config={row['config']:<17} "
                f"backlog_ton_days={row['backlog_ton_days']:,.0f}",
                flush=True,
            )
    print()

    # Keep output deterministic regardless of completion order.
    scenario_order = {
        name: index for index, (name, _, _) in enumerate(SCENARIOS)
    }
    config_order = {
        config.name: index for index, config in enumerate(experiments.CONFIGS)
    }
    rows.sort(
        key=lambda row: (
            scenario_order[row["scenario"]],
            row["seed"],
            config_order[row["config"]],
        )
    )

    rows_by_scenario = {name: [] for name, _, _ in SCENARIOS}
    for row in rows:
        rows_by_scenario[row["scenario"]].append(row)

    os.makedirs(args.out, exist_ok=True)

    runs_path = os.path.join(args.out, "runs.csv")
    experiments._write_csv(
        runs_path,
        [
            "scenario",
            "seed",
            "config",
            "allocation",
            "shock_timing",
            "backlog_ton_days",
            "peak_backlog",
            "days_with_backlog",
            "backlog_first_half",
            "backlog_second_half",
            "mean_total_capacity",
            "extra_capacity_ton_days",
            "mobilized_days",
            "mobilization_extra_ton_days",
            "in_transit_lost_tons",
        ],
        _format_runs_rows(rows),
    )

    paired = _paired_rows(rows_by_scenario)
    paired_path = os.path.join(args.out, "paired.csv")
    experiments._write_csv(
        paired_path,
        [
            "scenario",
            "reference",
            "config",
            "mean_relative_reduction_pct",
            "ci95_low",
            "ci95_high",
            "wins",
            "n",
        ],
        [
            {
                "scenario": row["scenario"],
                "reference": row["reference"],
                "config": row["config"],
                "mean_relative_reduction_pct": (
                    f"{row['mean_relative_reduction_pct']:.6f}"
                ),
                "ci95_low": f"{row['ci95_low']:.6f}",
                "ci95_high": f"{row['ci95_high']:.6f}",
                "wins": str(row["wins"]),
                "n": str(row["n"]),
            }
            for row in paired
        ],
    )

    # --- Printed tables -----------------------------------------------------
    print(
        "Paired per-seed comparisons (positive reduction = candidate has "
        "less backlog), mean % [95% CI low, high]"
    )
    _print_compact_table(paired)
    print(f"Wrote {runs_path}")
    print(f"Wrote {paired_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
