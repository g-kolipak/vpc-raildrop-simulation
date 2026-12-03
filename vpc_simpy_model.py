"""
Vehicle Processing Center (VPC) rail-drop simulation in SimPy.

A train drops 300 new vehicles at 06:00. Each vehicle flows through:
  Unload railcars -> Arrival inspection -> [Accessory install, 60% of vehicles]
  -> Wash & detail -> Stage & load trucks -> Ready for trucks

Each station has a number of bays/crews (capacity), a triangular cycle-time
distribution and a shift calendar (06:00-22:00). A job started before the
shift ends is finished; no new job starts while the station is closed.

The script runs four scenarios x 30 replications, then writes:
  results_summary.csv, results_by_replication.csv,
  chart_ready_curve.png, chart_queues_baseline.png, chart_scenarios.png

All numbers are illustrative assumptions, not company data.

Usage:  pip install simpy pandas matplotlib
        python vpc_simpy_model.py            (all scenarios)
        python vpc_simpy_model.py --reps 50  (more replications)
"""
import argparse
import math
import random
import statistics as st

import simpy

# ---------------------------------------------------------------- inputs
STATIONS = [  # name, (min, mode, max) minutes
    ("Unload", (3, 4, 6)),
    ("Inspect", (8, 10, 14)),
    ("Install", (30, 40, 60)),
    ("Wash", (4, 5, 7)),
    ("Load", (6, 8, 12)),
]
BASE = dict(
    vehicles=300,
    share_accessories=0.60,
    shift_start=6,   # hour
    shift_end=22,    # hour
    capacity={"Unload": 4, "Inspect": 3, "Install": 4, "Wash": 2, "Load": 3},
    runs_24h=set(),  # stations that work around the clock
)
SCENARIOS = {
    "Baseline": {},
    "+2 install bays": {"capacity": {"Install": 6}},
    "Cross-train 1 loader": {"capacity": {"Install": 5, "Load": 2}},
    "Night shift on install": {"runs_24h": {"Install"}},
}
DROP_TIME = 6 * 60  # minutes after midnight, day 1


def build(overrides):
    cfg = {**BASE, "capacity": dict(BASE["capacity"]), "runs_24h": set(BASE["runs_24h"])}
    cfg["capacity"].update(overrides.get("capacity", {}))
    cfg["runs_24h"] |= overrides.get("runs_24h", set())
    return cfg


# ---------------------------------------------------------------- shift calendar
def is_open(cfg, station, t):
    if station in cfg["runs_24h"]:
        return True
    m = t % 1440
    return cfg["shift_start"] * 60 <= m < cfg["shift_end"] * 60


def minutes_until_open(cfg, t):
    m = t % 1440
    start = cfg["shift_start"] * 60
    return start - m if m < start else 1440 - m + start


def open_minutes(cfg, station, a, b):
    """Minutes a station is open between times a and b."""
    if station in cfg["runs_24h"]:
        return b - a
    total, day = 0.0, math.floor(a / 1440) * 1440
    while day < b:
        lo = max(a, day + cfg["shift_start"] * 60)
        hi = min(b, day + cfg["shift_end"] * 60)
        total += max(0.0, hi - lo)
        day += 1440
    return total


# ---------------------------------------------------------------- model
def run_once(cfg, seed, trace=False):
    rng = random.Random(seed)
    env = simpy.Environment()
    res = {n: simpy.Resource(env, capacity=cfg["capacity"][n]) for n, _ in STATIONS}
    busy = {n: 0.0 for n, _ in STATIONS}
    wait = {n: [] for n, _ in STATIONS}
    done_times = []
    trace_rows = []

    def vehicle(needs_acc):
        for name, (a, c, b) in STATIONS:
            if name == "Install" and not needs_acc:
                continue
            arrive = env.now
            with res[name].request() as req:
                yield req
                while not is_open(cfg, name, env.now):          # wait for the shift
                    yield env.timeout(minutes_until_open(cfg, env.now))
                wait[name].append(env.now - arrive)
                d = rng.triangular(a, b, c)                      # (low, high, mode)
                busy[name] += d
                yield env.timeout(d)
        done_times.append(env.now)

    def rail_drop():
        yield env.timeout(DROP_TIME)
        for _ in range(cfg["vehicles"]):
            env.process(vehicle(rng.random() < cfg["share_accessories"]))

    def monitor():  # queue lengths every 10 minutes, for charts
        while True:
            trace_rows.append({"hours": (env.now - DROP_TIME) / 60,
                               **{n: len(res[n].queue) for n, _ in STATIONS},
                               "Ready": len(done_times)})
            if len(done_times) == cfg["vehicles"]:
                return
            yield env.timeout(10)

    env.process(rail_drop())
    if trace:
        env.process(_delayed(env, DROP_TIME, monitor))
    env.run()

    end = max(done_times)
    dwell = sorted((t - DROP_TIME) / 60 for t in done_times)
    util = {}
    for n, _ in STATIONS:
        om = open_minutes(cfg, n, DROP_TIME, end)
        util[n] = busy[n] / (cfg["capacity"][n] * om) if om else 0.0
    out = {
        "makespan_h": (end - DROP_TIME) / 60,
        "avg_dwell_h": st.mean(dwell),
        "p90_dwell_h": dwell[int(0.9 * (len(dwell) - 1))],
        "ready_24h": sum(d <= 24 for d in dwell) / len(dwell),
        **{f"util_{n}": u for n, u in util.items()},
        **{f"avg_wait_{n}_h": (st.mean(w) / 60 if w else 0.0) for n, w in wait.items()},
    }
    return out, dwell, trace_rows


def _delayed(env, delay, proc):
    yield env.timeout(delay)
    yield env.process(proc())


def ci95(xs):
    n = len(xs)
    m = st.mean(xs)
    if n < 2:
        return m, 0.0
    t = {5: 2.78, 10: 2.26, 20: 2.09, 30: 2.05, 50: 2.01}.get(n, 1.96 if n > 50 else 2.05)
    return m, t * st.stdev(xs) / math.sqrt(n)


# ---------------------------------------------------------------- experiment
def main():
    import pandas as pd
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=30)
    args = ap.parse_args()

    rows, summary, curves, base_trace = [], [], {}, None
    for sname, ov in SCENARIOS.items():
        cfg = build(ov)
        reps, dwells = [], []
        for r in range(args.reps):
            out, dwell, tr = run_once(cfg, seed=1000 + r, trace=(r == 0))
            reps.append(out)
            dwells.append(dwell)
            rows.append({"scenario": sname, "replication": r + 1, **out})
            if r == 0 and sname == "Baseline":
                base_trace = pd.DataFrame(tr)
        df = pd.DataFrame(reps)
        utils = {n: df[f"util_{n}"].mean() for n, _ in STATIONS}
        constraint = max(utils, key=utils.get)
        mk, mk_h = ci95(df.makespan_h.tolist())
        dw, dw_h = ci95(df.avg_dwell_h.tolist())
        summary.append({
            "scenario": sname,
            "all_ready_h": round(mk, 1), "all_ready_ci95": round(mk_h, 1),
            "avg_dwell_h": round(dw, 1), "avg_dwell_ci95": round(dw_h, 1),
            "p90_dwell_h": round(df.p90_dwell_h.mean(), 1),
            "ready_within_24h": round(df.ready_24h.mean(), 3),
            "constraint": constraint, "constraint_util": round(utils[constraint], 3),
            **{f"util_{n}": round(u, 3) for n, u in utils.items()},
        })
        grid = [h / 2 for h in range(0, 2 * 80 + 1)]
        curves[sname] = (grid, [st.mean(sum(d <= h for d in ds) / len(ds) for ds in dwells) for h in grid])

    pd.DataFrame(rows).to_csv("results_by_replication.csv", index=False)
    sm = pd.DataFrame(summary)
    sm.to_csv("results_summary.csv", index=False)

    base = sm.iloc[0]
    print(f"\n{args.reps} replications per scenario (illustrative data)\n")
    print(f"{'Scenario':26}{'All ready (h)':>16}{'Avg dwell (h)':>16}{'Ready <=24h':>13}  Constraint")
    for _, s in sm.iterrows():
        chg = "" if s.scenario == "Baseline" else f" ({(s.all_ready_h / base.all_ready_h - 1) * 100:+.0f}%)"
        print(f"{s.scenario:26}{s.all_ready_h:>8.1f} ± {s.all_ready_ci95:<4.1f}{s.avg_dwell_h:>9.1f} ± {s.avg_dwell_ci95:<4.1f}"
              f"{s.ready_within_24h * 100:>9.0f}%    {s.constraint} {s.constraint_util * 100:.0f}%{chg}")

    colors = {"Baseline": "#8a8f98", "+2 install bays": "#3b7dd8",
              "Cross-train 1 loader": "#e08a2c", "Night shift on install": "#3fa36b"}

    # Chart 1: cumulative share ready
    fig, ax = plt.subplots(figsize=(9, 5))
    for s, (g, v) in curves.items():
        ax.plot(g, [x * 100 for x in v], label=s, color=colors[s], lw=3 if s == "Baseline" else 2)
    ax.axvline(24, color="#e3192b", ls="--", lw=1)
    ax.text(24.5, 4, "24 h", color="#e3192b")
    ax.set(xlabel="Hours since rail drop", ylabel="% of vehicles ready for trucks",
           title="Share of the 300-vehicle drop ready over time", xlim=(0, math.ceil(sm.all_ready_h.max() / 6) * 6 + 6), ylim=(0, 101))
    ax.grid(alpha=.25); ax.legend(frameon=False)
    fig.tight_layout(); fig.savefig("chart_ready_curve.png", dpi=160)

    # Chart 2: baseline queues over time
    fig, ax = plt.subplots(figsize=(9, 5))
    qcol = {"Unload": "#8a8f98", "Inspect": "#3b7dd8", "Install": "#e3192b", "Wash": "#e08a2c", "Load": "#3fa36b"}
    for n, _ in STATIONS:
        ax.plot(base_trace.hours, base_trace[n], label=n, color=qcol[n], lw=2.5 if n == "Install" else 1.6)
    xmax = base_trace.hours.max() + 2
    for d in range(0, int(xmax) + 24, 24):   # shade 22:00-06:00 (16 h to 24 h after a 06:00 drop)
        ax.axvspan(d + 16, d + 24, color="black", alpha=.06, lw=0)
    ax.set(xlabel="Hours since rail drop (shaded = night, stations closed)", ylabel="Vehicles waiting",
           title="Baseline: where vehicles wait (replication 1)", xlim=(0, xmax))
    ax.grid(alpha=.25); ax.legend(frameon=False)
    fig.tight_layout(); fig.savefig("chart_queues_baseline.png", dpi=160)

    # Chart 3: makespan with CI
    fig, ax = plt.subplots(figsize=(9, 4.2))
    y = range(len(sm))[::-1]
    ax.barh(list(y), sm.all_ready_h, xerr=sm.all_ready_ci95, color=[colors[s] for s in sm.scenario], capsize=4)
    ax.set_yticks(list(y)); ax.set_yticklabels(sm.scenario)
    for yi, v, e in zip(y, sm.all_ready_h, sm.all_ready_ci95):
        ax.text(v + e + 1.0, yi, f"{v:.1f} h", va="center")
    ax.set(xlabel="Hours until all 300 vehicles are ready (mean, 95% CI)", title="Scenario comparison")
    ax.set_xlim(0, sm.all_ready_h.max() * 1.22); ax.grid(axis="x", alpha=.25)
    fig.tight_layout(); fig.savefig("chart_scenarios.png", dpi=160)
    print("\nWrote results_summary.csv, results_by_replication.csv and 3 charts.")


if __name__ == "__main__":
    main()
