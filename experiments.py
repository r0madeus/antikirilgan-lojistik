"""Multi-seed benchmark of the engine's feature presets.

For every seed in ``--start-seed .. --start-seed + --seeds - 1`` this script
runs all five presets from ``engine.py`` on identical shocks and demand, then
writes three CSV files.  ``--allocation`` selects how the demands of one day
share capacity (``sequential`` or ``interleaved``); ``--shock-timing``
selects when a day's shocks are revealed (``known`` or ``in_transit``).  Both
modes are applied to every preset and recorded in their own column of each CSV.

* ``runs.csv``    - one row per (seed, config) simulation
* ``summary.csv`` - mean and 95% CI per config
* ``paired.csv``  - per-seed paired relative reductions against reference configs

Only the standard library and networkx (via ``engine``) are used.  The data
files are loaded with the relative paths ``data/...`` used by ``engine.py``,
so this script must be run from the project root.
"""

import argparse
import csv
import json
import math
import multiprocessing as mp
import os
import statistics
import sys
from dataclasses import replace

from engine import (
    ALLOCATION_MODES,
    BASELINE,
    CAPACITY_ONLY,
    FULL,
    ROUTING,
    ROUTING_CAPACITY,
    ROUTING_LEARNING,
    SHOCK_TIMINGS,
    generate_demand,
    generate_shocks,
    run_simulation,
)


CONFIGS = [
    BASELINE, ROUTING, ROUTING_LEARNING, CAPACITY_ONLY, ROUTING_CAPACITY, FULL,
]

# (reference, candidate) pairs compared per seed.  Positive relative reduction
# means the candidate had less backlog than the reference.
PAIRS = [
    (BASELINE, ROUTING),
    (BASELINE, ROUTING_LEARNING),
    (BASELINE, CAPACITY_ONLY),
    (BASELINE, FULL),
    (ROUTING, ROUTING_LEARNING),
    (CAPACITY_ONLY, FULL),
    (CAPACITY_ONLY, ROUTING_CAPACITY),
    (ROUTING_CAPACITY, FULL),
]

# Worker-local cache for the immutable input files.  Each spawned worker
# process loads them once and reuses them for all of its jobs.
_WORKER_DATA = {}


def _load_worker_data():
    """Load nodes, demand model and baseline edge capacity for a worker."""
    if not _WORKER_DATA:
        with open(os.path.join("data", "nodes.json"), "r", encoding="utf-8") as f:
            nodes = json.load(f)
        with open(os.path.join("data", "demand.json"), "r", encoding="utf-8") as f:
            demand_model = json.load(f)
        with open(os.path.join("data", "edges.json"), "r", encoding="utf-8") as f:
            edges = json.load(f)
        _WORKER_DATA["node_ids"] = [node["id"] for node in nodes]
        _WORKER_DATA["demand_model"] = demand_model
        # base_total is the sum of the nominal capacities in data/edges.json;
        # every extra-capacity metric is measured against this constant.
        _WORKER_DATA["base_total"] = sum(edge["kapasite_ton"] for edge in edges)
    return (
        _WORKER_DATA["node_ids"],
        _WORKER_DATA["demand_model"],
        _WORKER_DATA["base_total"],
    )


def _mean_ci(values):
    """Return (mean, ci95_low, ci95_high) using the normal approximation.

    The CI is ``mean +- 1.96 * stdev / sqrt(n)`` with the sample standard
    deviation from the statistics module.  With fewer than two values the CI
    collapses to the mean (no dispersion can be estimated).
    """
    n = len(values)
    if n == 0:
        return 0.0, 0.0, 0.0
    mean = statistics.mean(values)
    if n < 2:
        return mean, mean, mean
    margin = 1.96 * statistics.stdev(values) / math.sqrt(n)
    return mean, mean - margin, mean + margin


def _run_job(job):
    """Run one (seed, config, days, scenario) simulation and return its row.

    ``scenario`` is a dict with the optional input-scale keys
    ``rate_scale``, ``duration_scale`` and ``demand_scale`` (all default
    1.0).  An empty dict therefore reproduces the historical behaviour
    exactly.  This is a top-level function so that Windows' spawn start
    method can import and call it in a child process.
    """
    seed, config, days, scenario = job
    node_ids, demand_model, base_total = _load_worker_data()

    rate_scale = scenario.get("rate_scale", 1.0)
    duration_scale = scenario.get("duration_scale", 1.0)
    demand_scale = scenario.get("demand_scale", 1.0)

    # Each job regenerates the inputs from the seed so every config with the
    # same seed and scenario sees exactly the same shocks and demand.
    shocks = generate_shocks(
        seed, days, node_ids,
        rate_scale=rate_scale, duration_scale=duration_scale,
    )
    demand = generate_demand(seed, days, demand_model, scale=demand_scale)
    result = run_simulation(config, shocks, demand, days=days)

    backlog = result["backlog"]
    capacity = result["total_capacity"]
    mobilized = result["mobilized"]
    in_transit_lost = result["in_transit_lost"]

    half = days // 2
    backlog_ton_days = sum(backlog)
    mobilized_days = sum(1 for flag in mobilized if flag)

    # On mobilized days the engine allocates
    # kapasite_ton * 1.15 * mobilization_factor * (1 - shock_reduction) per
    # edge.  Compared with the 1.0 factor, the released extra capacity is
    # (mobilization_factor - 1) * 1.15 * kapasite_ton * (1 - shock_reduction)
    # per edge, i.e. (mobilization_factor - 1) * 1.15 * total_capacity times
    # (1 - shock_reduction) over the network.  Ignoring the
    # (1 - shock_reduction) term yields the upper bound of the extra capacity
    # the factor released on that day; the engine-reported total_capacity is
    # used as specified.
    extra_factor = config.mobilization_factor - 1.0
    mobilization_extra_ton_days = sum(
        extra_factor * 1.15 * cap
        for cap, flag in zip(capacity, mobilized)
        if flag
    )

    return {
        "seed": seed,
        "config": config.name,
        # Scenario label used by sensitivity.py; empty for the normal CLI.
        "scenario": scenario.get("name", ""),
        "allocation": config.allocation,
        "shock_timing": config.shock_timing,
        "backlog_ton_days": backlog_ton_days,
        "peak_backlog": max(backlog) if backlog else 0,
        "days_with_backlog": sum(1 for value in backlog if value > 0),
        "backlog_first_half": sum(backlog[:half]),
        "backlog_second_half": sum(backlog[half:]),
        "mean_total_capacity": statistics.mean(capacity) if capacity else 0.0,
        "extra_capacity_ton_days": sum(cap - base_total for cap in capacity),
        "mobilized_days": mobilized_days,
        "mobilization_extra_ton_days": mobilization_extra_ton_days,
        "in_transit_lost_tons": sum(in_transit_lost),
    }


def _write_csv(path, fieldnames, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({name: row[name] for name in fieldnames})


def _print_table(headers, rows, right_align=()):
    """Print a plain fixed-width table (no third-party formatting library)."""
    widths = [len(header) for header in headers]
    for row in rows:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], len(str(cell)))

    def render(cells, pad=" "):
        parts = []
        for index, cell in enumerate(cells):
            text = str(cell)
            parts.append(text.rjust(widths[index]) if index in right_align
                         else text.ljust(widths[index], pad))
        return "  ".join(parts)

    header_line = render(headers)
    print(header_line)
    print("-" * len(header_line))
    for row in rows:
        print(render(row))
    print()


def _format_runs_rows(rows):
    formatted = []
    for row in rows:
        formatted.append({
            "seed": str(row["seed"]),
            "config": row["config"],
            "allocation": row["allocation"],
            "shock_timing": row["shock_timing"],
            "backlog_ton_days": f"{row['backlog_ton_days']:.6f}",
            "peak_backlog": str(row["peak_backlog"]),
            "days_with_backlog": str(row["days_with_backlog"]),
            "backlog_first_half": str(row["backlog_first_half"]),
            "backlog_second_half": str(row["backlog_second_half"]),
            "mean_total_capacity": f"{row['mean_total_capacity']:.6f}",
            "extra_capacity_ton_days": f"{row['extra_capacity_ton_days']:.6f}",
            "mobilized_days": str(row["mobilized_days"]),
            "mobilization_extra_ton_days": (
                f"{row['mobilization_extra_ton_days']:.6f}"
            ),
            "in_transit_lost_tons": str(row["in_transit_lost_tons"]),
        })
    return formatted


def _summarise(rows, configs=CONFIGS):
    """Aggregate per-run rows into one summary row per config."""
    summary = []
    for config in configs:
        selected = [row for row in rows if row["config"] == config.name]
        backlog_values = [row["backlog_ton_days"] for row in selected]
        extra_values = [row["extra_capacity_ton_days"] for row in selected]
        mobilized_values = [row["mobilized_days"] for row in selected]

        backlog_mean, backlog_low, backlog_high = _mean_ci(backlog_values)
        extra_mean, extra_low, extra_high = _mean_ci(extra_values)
        mob_mean, mob_low, mob_high = _mean_ci(mobilized_values)

        summary.append({
            "config": config.name,
            "allocation": selected[0]["allocation"] if selected else "",
            "shock_timing": selected[0]["shock_timing"] if selected else "",
            "n": len(selected),
            "mean_backlog_ton_days": backlog_mean,
            "ci95_low_backlog_ton_days": backlog_low,
            "ci95_high_backlog_ton_days": backlog_high,
            "mean_extra_capacity_ton_days": extra_mean,
            "ci95_low_extra_capacity_ton_days": extra_low,
            "ci95_high_extra_capacity_ton_days": extra_high,
            "mean_mobilized_days": mob_mean,
            "ci95_low_mobilized_days": mob_low,
            "ci95_high_mobilized_days": mob_high,
        })
    return summary


def _config_name(config_or_name):
    """Return a config name whether given a SimConfig or a plain string."""
    return getattr(config_or_name, "name", config_or_name)


def _paired_comparisons(rows, pairs=PAIRS):
    """Per-seed relative reductions, then mean/CI and win counts.

    ``rows`` is a list of run rows as returned by ``_run_job``; every row of
    a comparison set shares the same allocation/shock-timing modes, so the
    first one labels the results.  ``pairs`` holds ``(reference, candidate)``
    entries, either SimConfig presets or plain config names.
    """
    comparisons = []
    rows_by_key = {(row["seed"], row["config"]): row for row in rows}
    seeds = sorted({row["seed"] for row in rows})
    allocation = rows[0]["allocation"] if rows else ""
    shock_timing = rows[0]["shock_timing"] if rows else ""
    for reference, candidate in pairs:
        reference_name = _config_name(reference)
        candidate_name = _config_name(candidate)
        relative = []
        wins = 0
        n_total = len(seeds)
        for seed in seeds:
            ref_row = rows_by_key.get((seed, reference_name))
            cfg_row = rows_by_key.get((seed, candidate_name))
            if ref_row is None or cfg_row is None:
                continue
            ref_backlog = ref_row["backlog_ton_days"]
            cfg_backlog = cfg_row["backlog_ton_days"]
            # Wins are counted over all seeds; a seed with a zero reference
            # can never be a win because a backlog cannot be negative.
            if cfg_backlog < ref_backlog:
                wins += 1
            # A zero reference gives no meaningful percentage change, so the
            # seed is excluded from the relative-reduction statistics.
            if ref_backlog == 0:
                continue
            relative.append(100.0 * (ref_backlog - cfg_backlog) / ref_backlog)

        mean, low, high = _mean_ci(relative)
        comparisons.append({
            "reference": reference_name,
            "config": candidate_name,
            "allocation": allocation,
            "shock_timing": shock_timing,
            "n": n_total,
            "n_compared": len(relative),
            "n_skipped_zero_ref": n_total - len(relative),
            "mean_relative_reduction_pct": mean,
            "ci95_low": low,
            "ci95_high": high,
            "wins": wins,
        })
    return comparisons


def _learning_scores(rows):
    """Per-seed first-half vs second-half reduction (old dashboard score)."""
    scores = []
    for config in CONFIGS:
        selected = [row for row in rows if row["config"] == config.name]
        values = []
        skipped = 0
        for row in selected:
            first = row["backlog_first_half"]
            second = row["backlog_second_half"]
            if first == 0:
                skipped += 1
                continue
            values.append(100.0 * (first - second) / first)
        mean, low, high = _mean_ci(values)
        scores.append({
            "config": config.name,
            "n": len(values),
            "skipped_zero_first_half": skipped,
            "mean_score_pct": mean,
            "ci95_low": low,
            "ci95_high": high,
        })
    return scores


def _parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description=(
            "Run every engine preset over multiple seeds and report which "
            "feature actually reduces backlog."
        )
    )
    parser.add_argument("--seeds", type=int, default=30,
                        help="number of seeds to simulate (default: 30)")
    parser.add_argument("--start-seed", type=int, default=1000,
                        help="first seed; seeds are start..start+n-1 "
                             "(default: 1000)")
    parser.add_argument("--days", type=int, default=7300,
                        help="simulated days per run (default: 7300)")
    parser.add_argument(
        "--workers", type=int,
        default=max(1, (os.cpu_count() or 1) - 1),
        help="parallel worker processes (default: cpu_count - 1)",
    )
    parser.add_argument("--out", default="results",
                        help="output directory (default: results)")
    parser.add_argument(
        "--allocation",
        choices=ALLOCATION_MODES,
        default="sequential",
        help="demand allocation mode applied to every config: sequential "
             "ships each demand in full, interleaved lets all demands of a "
             "day compete for capacity in chunks (default: sequential)",
    )
    parser.add_argument(
        "--shock-timing",
        choices=SHOCK_TIMINGS,
        default="known",
        help="when a day's shocks are revealed, applied to every config: "
             "known before routing, in_transit after routing so they hit "
             "shipments already on the road (default: known)",
    )
    args = parser.parse_args(argv)
    if args.seeds < 1:
        parser.error("--seeds must be at least 1")
    if args.days < 1:
        parser.error("--days must be at least 1")
    if args.workers < 1:
        parser.error("--workers must be at least 1")
    return args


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
    # The allocation and shock-timing modes are applied to a copy of every
    # preset; names stay unchanged, so the CSVs keep their config labels and
    # only gain columns.
    configs = [
        replace(
            config,
            allocation=args.allocation,
            shock_timing=args.shock_timing,
        )
        for config in CONFIGS
    ]
    tasks = [
        (seed, config, args.days, {}) for seed in seeds for config in configs
    ]
    total = len(tasks)

    print(f"Configs: {', '.join(config.name for config in configs)}")
    print(
        f"Seeds: {seeds[0]}..{seeds[-1]} ({len(seeds)}) | Days: {args.days} | "
        f"Allocation: {args.allocation} | Shock timing: {args.shock_timing} | "
        f"Workers: {args.workers} | Jobs: {total}"
    )
    print(f"Output directory: {os.path.abspath(args.out)}")
    print()

    # Spawn keeps behaviour identical to Windows on every platform and keeps
    # each worker's engine/networkx state isolated.
    context = mp.get_context("spawn")
    rows = []
    with context.Pool(processes=args.workers) as pool:
        completed = 0
        for row in pool.imap_unordered(_run_job, tasks):
            completed += 1
            rows.append(row)
            print(
                f"[{completed:>4}/{total}] seed={row['seed']} "
                f"config={row['config']:<17} "
                f"backlog_ton_days={row['backlog_ton_days']:,.0f}",
                flush=True,
            )
    print()

    # Keep output deterministic regardless of completion order.
    config_order = {config.name: index for index, config in enumerate(CONFIGS)}
    rows.sort(key=lambda row: (row["seed"], config_order[row["config"]]))
    os.makedirs(args.out, exist_ok=True)

    runs_path = os.path.join(args.out, "runs.csv")
    _write_csv(
        runs_path,
        [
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

    summary = _summarise(rows)
    summary_path = os.path.join(args.out, "summary.csv")
    _write_csv(summary_path, list(summary[0].keys()), [
        {key: (f"{value:.6f}" if isinstance(value, float) else value)
         for key, value in row.items()}
        for row in summary
    ])

    comparisons = _paired_comparisons(rows)
    paired_path = os.path.join(args.out, "paired.csv")
    _write_csv(paired_path, list(comparisons[0].keys()), [
        {key: (f"{value:.6f}" if isinstance(value, float) else value)
         for key, value in row.items()}
        for row in comparisons
    ])

    # --- Printed tables -----------------------------------------------------
    print("Summary per config (backlog in ton-days, mean and 95% CI)")
    _print_table(
        ["config", "n", "backlog mean", "95% CI low", "95% CI high",
         "extra capacity mean", "extra capacity 95% CI", "mobilized days mean"],
        [
            [
                row["config"],
                row["n"],
                f"{row['mean_backlog_ton_days']:,.1f}",
                f"{row['ci95_low_backlog_ton_days']:,.1f}",
                f"{row['ci95_high_backlog_ton_days']:,.1f}",
                f"{row['mean_extra_capacity_ton_days']:,.1f}",
                (f"{row['ci95_low_extra_capacity_ton_days']:,.1f} .. "
                 f"{row['ci95_high_extra_capacity_ton_days']:,.1f}"),
                f"{row['mean_mobilized_days']:,.1f}",
            ]
            for row in summary
        ],
        right_align=(1, 2, 3, 4, 5, 6, 7),
    )

    print("Paired per-seed comparisons (positive reduction = candidate has less backlog)")
    _print_table(
        ["reference", "config", "n", "skipped (ref=0)", "mean reduction %",
         "95% CI low", "95% CI high", "wins"],
        [
            [
                f"{row['reference']}",
                f"{row['config']}",
                f"{row['n_compared']}/{row['n']}",
                row["n_skipped_zero_ref"],
                f"{row['mean_relative_reduction_pct']:+.2f}",
                f"{row['ci95_low']:+.2f}",
                f"{row['ci95_high']:+.2f}",
                f"{row['wins']}/{row['n']}",
            ]
            for row in comparisons
        ],
        right_align=(2, 3, 4, 5, 6, 7),
    )
    print("(wins are counted over all seeds, including those where the reference was 0)")

    significant = [
        row for row in comparisons
        if row["n_compared"] > 1 and row["ci95_low"] > 0
    ]
    if significant:
        print(
            "Pairs whose 95% CI excludes zero (candidate reliably reduces backlog): "
            + ", ".join(
                f"{row['config']} vs {row['reference']}" for row in significant
            )
        )
    else:
        print("No pair has a 95% CI entirely above zero.")
    print()

    learning = _learning_scores(rows)
    print(
        "Learning score per config, for reference only "
        "(100 * (first half - second half) / first half)"
    )
    _print_table(
        ["config", "n", "skipped (first half=0)", "mean %", "95% CI low",
         "95% CI high"],
        [
            [
                row["config"],
                row["n"],
                row["skipped_zero_first_half"],
                f"{row['mean_score_pct']:+.2f}",
                f"{row['ci95_low']:+.2f}",
                f"{row['ci95_high']:+.2f}",
            ]
            for row in learning
        ],
        right_align=(1, 2, 3, 4, 5),
    )

    print(f"Wrote {runs_path}")
    print(f"Wrote {summary_path}")
    print(f"Wrote {paired_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
