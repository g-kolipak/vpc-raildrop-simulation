# VPC Rail-Drop Simulation

A discrete-event simulation of a vehicle processing center (VPC). A train drops **300 new vehicles at 06:00**. Each vehicle goes through five stations:

**Unload railcars → Arrival inspection → Accessory install (60% of vehicles) → Wash & detail → Stage & load trucks**

The question: *where does dwell time come from, and which change gets vehicles to dealers fastest?*

> All cycle times, staffing levels and shift hours are **made-up examples**, not data from any company. The point is the method.

## What's in this folder

| File | What it is |
| --- | --- |
| `vpc_simpy_model.py` | The model, in **SimPy** (open-source Python). Runs 4 scenarios × 30 replications and writes the CSVs and charts below. |
| `server.py` | Small web server for the live page. It only listens on your own computer. |
| `index.html` | The live page: change the bays, run it, and watch the cars move |
| `VPC_RailDrop_Model.cfg` | A **JaamSim** version of the same model (free drag-and-drop simulator). **Not run yet.** |
| `results_summary.csv` | Mean results per scenario with 95% confidence intervals and station utilization |
| `results_by_replication.csv` | Every replication, for anyone who wants to check the stats |
| `chart_queues_baseline.png` | Baseline queue lengths over time: shows the constraint |
| `chart_ready_curve.png` | Share of vehicles ready vs. hours since the drop, by scenario |
| `chart_scenarios.png` | Time until all 300 are ready, with confidence intervals |
| `console_output.txt` | The results table printed by the Python run |

## Model assumptions

| Station | Bays / crews | Cycle time, min (min / most likely / max) |
| --- | ---: | ---: |
| Unload railcars | 4 | 3 / 4 / 6 |
| Arrival inspection | 3 | 8 / 10 / 14 |
| Accessory install (60% of vehicles) | 4 | 30 / 40 / 60 |
| Wash & detail | 2 | 4 / 5 / 7 |
| Stage & load trucks | 3 | 6 / 8 / 12 |

- Shifts run 06:00 to 22:00 (two shifts). A job started before 22:00 is finished; no new job starts until 06:00.
- Triangular distributions, because without time studies you usually only have min, typical and max from the floor.
- Not modeled yet: breakdowns, yard space limits, truck departure windows, steady daily arrivals from rail and port.

## Results (SimPy, 30 replications each)

| Scenario | All 300 ready (h) | Avg dwell (h) | Ready within 24 h | Constraint |
| --- | ---: | ---: | ---: | --- |
| Baseline | 47.4 ± 1.6 | 17.3 ± 0.4 | 63% | Install, 99% busy |
| +2 install bays | 30.6 ± 0.4 (−35%) | 12.9 ± 0.2 | 76% | Install, 97% |
| Cross-train 1 loader → install | 34.9 ± 0.4 (−26%) | 15.0 ± 0.2 | 68% | Install, 98% (Load rises to 81%) |
| Night shift on install only | 33.7 ± 0.6 (−29%) | 15.5 ± 0.2 | 63% | Install, 97% |

**Three findings:**

1. **Install is the constraint.** It's busy about 97% of its open hours (99% if you also count jobs that run past 22:00). Its queue builds all day, sits overnight, then drains on day 2. Inspection also peaks at about 200 waiting in the first hours, but it catches up.
2. **Cross-training gets most of the gain for free.** Moving one loader to install cuts total time by about 26% with no new headcount. But load utilization jumps from 44% to 81%, so **the bottleneck starts shifting**. Watch loading next.
3. **A night shift on install alone doesn't help next-day readiness** (still 63% within 24 h). Install finishes vehicles overnight, but wash and loading are closed, so those vehicles wait until 06:00. Improving one station in isolation doesn't fix the system. That's the case for simulating the whole flow instead of one step.

**Recommendation:** cross-train first (no capital), measure the result, and use the model to decide whether more bays are worth the cost.

## How to run it

### Live page
```
uv run server.py
```
Then open http://localhost:8000. No `uv`? Use `pip install simpy`, then `python server.py`.

### SimPy (the analysis)
```
pip install simpy pandas matplotlib
python vpc_simpy_model.py
```
It takes about 3 seconds. To change staffing or add a scenario, edit `BASE` and `SCENARIOS` at the top of the file.

### JaamSim (not run yet)
1. Download JaamSim from **jaamsim.com** (free).
2. File → Open → `VPC_RailDrop_Model.cfg`, then press **Play**.
3. To change scenario: select **Simulation**, open the *Multiple Runs* tab and set `StartingScenarioNumber` (1 = Baseline, 2 = +2 bays, 3 = cross-train, 4 = night install).

This file has not been opened in JaamSim yet, so it may need small fixes. All results above come from SimPy.

## How it maps to SIMIO

| This model | SIMIO equivalent |
| --- | --- |
| Rail drop of 300 at 06:00 (EntityGenerator) | Source with an arrival table |
| Stations with N bays (EntityProcessor, Capacity) | Server, Initial Capacity = N |
| Triangular cycle times | `Random.Triangular(min, mode, max)` |
| Shift threshold 06:00–22:00 | Work schedule on each Server |
| 60/40 accessory split (Branch) | Path selection weights / entity property |
| TimeInSystem statistics → sink | Sink with tally statistic |
| 4 scenarios × 30 replications | Experiment with responses and a SMORE plot |
