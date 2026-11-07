# Antifragile Logistics — Shadow Twin Simulation

A 20-year (7,300-day) simulation of a seven-city freight network in southern Türkiye
(Mersin, İskenderun, Adana, Kahramanmaraş, Gaziantep, Kayseri, Konya). Identical copies of the
network receive the same random shocks (snow, flood, fire, earthquake) and the same demand, so the
effect of each "antifragile" feature can be measured in isolation.

The full method and findings (in Turkish) are in [RAPOR.md](RAPOR.md).

## Files

| File | Purpose |
|---|---|
| `engine.py` | Simulation engine, feature flags (`SimConfig`), seeded input generation, DB writer |
| `experiments.py` | Runs every preset over many seeds; paired comparisons with 95% CIs |
| `sensitivity.py` | One-at-a-time parameter sensitivity analysis |
| `dashboard.py` | Streamlit jury dashboard (Turkish UI) |
| `data/` | Network nodes, edges and base demand |
| `results*/` | Experiment outputs (CSV) used by the dashboard and the report |
| `lojistik_merkez.db` | Day-by-day log of one BASELINE vs FULL run for the dashboard |

## Setup

```bash
python -m venv .venv
.venv\Scripts\python -m pip install networkx streamlit plotly pandas
```

Run every command from the project root; the engine reads `data/` with relative paths.

## Model options

`SimConfig` feature flags: `smart_routing`, `risk_learning`, `capacity_growth`, `mobilization`,
plus `mobilization_factor` (default 1.5) and `growth_rate` (default 1.02).

Presets: `BASELINE`, `ROUTING`, `ROUTING_LEARNING`, `CAPACITY_ONLY`, `ROUTING_CAPACITY`, `FULL`.

Environment options (applied to every preset):

- `--allocation sequential|interleaved` — sequential routes each demand in full before the next
  (original behaviour); interleaved lets a day's demands compete in 250 t round-robin chunks.
- `--shock-timing known|in_transit` — known reveals a day's shocks before routing (original);
  in_transit reveals them after routing, so they hit freight already on the road.

Defaults reproduce the original behaviour exactly. The final model uses
`--allocation interleaved --shock-timing in_transit`.

## Reproducing the results

```bash
.venv\Scripts\python experiments.py --seeds 50 --out results
.venv\Scripts\python experiments.py --seeds 50 --allocation interleaved --out results_interleaved
.venv\Scripts\python experiments.py --seeds 50 --allocation interleaved --shock-timing in_transit --out results_in_transit
.venv\Scripts\python sensitivity.py --seeds 20 --out results_sensitivity
.venv\Scripts\python engine.py --allocation interleaved --shock-timing in_transit
.venv\Scripts\streamlit run dashboard.py
```

Seeds start at 1000 by default (`--start-seed`); the same seed always gives the same shocks and
demand, so every run is reproducible. Backlog totals are in ton-days: a ton waiting three days
counts three times.
