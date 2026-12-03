# /// script
# requires-python = ">=3.10"
# dependencies = ["simpy"]
# ///
"""
Local web page for the VPC rail-drop simulation.

Start:  uv run server.py            then open http://localhost:8000
        (or: pip install simpy && python server.py --port 8000)

The numbers come straight from vpc_simpy_model.py; this file only serves them.
It listens on this computer only (127.0.0.1).
"""
import argparse
import json
import statistics as st
import threading
import types
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import simpy
import vpc_simpy_model as vpc

HERE = Path(__file__).resolve().parent
NAMES = [n for n, _ in vpc.STATIONS]
REPS_ALLOWED = (10, 20, 30, 50, 100)
IMAGES = ("chart_queues_baseline.png", "chart_ready_curve.png", "chart_scenarios.png")


# ---------------------------------------------------------------- car-by-car log
# The model only reports totals, so these two thin wrappers note when each car
# enters a bay, starts and finishes. They do not change the model's behavior.
_last = threading.local()


class LogEnv(simpy.Environment):
    def __init__(self):
        super().__init__()
        self.stations, self.cars, self.began = [], {}, {}
        _last.env = self

    def timeout(self, delay=0, value=None):
        self.began[self.active_process] = self.now   # the last wait before release is the work
        return simpy.Timeout(self, delay, value)


class LogResource(simpy.Resource):
    def __init__(self, env, capacity=1):
        super().__init__(env, capacity)
        self.idx = len(env.stations)
        self.free = list(range(capacity))
        env.stations.append(self)

    def _do_put(self, event):
        before = len(self.users)
        more = super()._do_put(event)
        if len(self.users) > before:
            event.bay = min(self.free)
            self.free.remove(event.bay)
        return more

    def _do_get(self, event):
        req, env = event.request, self._env
        self.free.append(req.bay)
        env.cars.setdefault(req.proc, []).append(
            [self.idx, req.bay, req.usage_since, env.began[req.proc], env.now])
        return super()._do_get(event)


vpc.simpy = types.SimpleNamespace(Environment=LogEnv, Resource=LogResource)


def car_log():
    """Cars from the latest run: steps of [station, bay, enter bay, start, end], minutes since the drop."""
    cars = sorted(_last.env.cars.values(), key=lambda v: (v[0][3], v[0][1]))
    return [[[s, b] + [round(t - vpc.DROP_TIME, 2) for t in ts] for s, b, *ts in v] for v in cars]


def make_cfg(capacity, night_install, vehicles, share):
    cfg = vpc.build({"capacity": dict(zip(NAMES, capacity)),
                     "runs_24h": {"Install"} if night_install else set()})
    cfg["vehicles"], cfg["share_accessories"] = vehicles, share
    return cfg


@lru_cache(maxsize=128)
def simulate(capacity, night_install, vehicles, share, reps):
    cfg = make_cfg(capacity, night_install, vehicles, share)
    cars = []
    outs, dwells, trace = [], [], []
    for r in range(reps):
        # same seeds as vpc_simpy_model.main(), so results match its CSVs
        out, dwell, tr = vpc.run_once(cfg, seed=1000 + r, trace=(r == 0))
        outs.append(out)
        dwells.append(dwell)
        if r == 0:
            trace, cars = tr, car_log()
    mk, mk_ci = vpc.ci95([o["makespan_h"] for o in outs])
    dw, dw_ci = vpc.ci95([o["avg_dwell_h"] for o in outs])
    # jobs that run past 22:00 count as busy time but not open time, so cap at 100%
    util = {n: min(1.0, st.mean(o[f"util_{n}"] for o in outs)) for n in NAMES}
    last = max(d[-1] for d in dwells)
    grid = [h / 2 for h in range(int(last * 2) + 2)]
    return {
        "all_ready_h": mk, "all_ready_ci95": mk_ci,
        "avg_dwell_h": dw, "avg_dwell_ci95": dw_ci,
        "ready_24h": st.mean(o["ready_24h"] for o in outs),
        "util": util, "constraint": max(util, key=util.get),
        "wait_h": {n: st.mean(o[f"avg_wait_{n}_h"] for o in outs) for n in NAMES},
        "curve": [[h, st.mean(sum(x <= h for x in d) / len(d) for d in dwells)] for h in grid],
        "trace": trace, "cars": cars, "capacity": dict(zip(NAMES, capacity)), "share": share, "vehicles": vehicles, "reps": reps, "night": night_install,
    }


def slim(result):
    return {k: v for k, v in result.items() if k not in ("trace", "cars")}


def preset_args(overrides):
    cfg = vpc.build(overrides)
    return (tuple(cfg["capacity"][n] for n in NAMES), "Install" in cfg["runs_24h"],
            cfg["vehicles"], cfg["share_accessories"])


def number(q, key, default, lo, hi):
    try:
        v = int(q.get(key, [default])[0])
    except ValueError:
        v = lo - 1
    if not lo <= v <= hi:
        raise ValueError(f"{key} must be a whole number from {lo} to {hi}")
    return v


def api_presets():
    out = []
    for name, ov in vpc.SCENARIOS.items():
        cap, night, veh, share = preset_args(ov)
        out.append({"name": name, "capacity": dict(zip(NAMES, cap)), "night": night,
                    "vehicles": veh, "share": round(share * 100),
                    "result": slim(simulate(cap, night, veh, share, 30))})
    return {"stations": [{"name": n, "time": t} for n, t in vpc.STATIONS], "presets": out}


def api_run(q):
    cap = tuple(number(q, n, vpc.BASE["capacity"][n], 1, 20) for n in NAMES)
    reps = number(q, "reps", 30, 1, 100)
    if reps not in REPS_ALLOWED:
        raise ValueError(f"reps must be one of {REPS_ALLOWED}")
    vehicles = number(q, "vehicles", 300, 1, 600)
    share = number(q, "share", 60, 0, 100) / 100
    night = number(q, "night", 0, 0, 1) == 1
    return {"run": simulate(cap, night, vehicles, share, reps),
            # base case uses the same train and runs, so the comparison is fair
            "baseline": slim(simulate(preset_args({})[0], False, vehicles, share, reps))}


class Handler(BaseHTTPRequestHandler):
    def reply(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def json(self, code, obj):
        self.reply(code, json.dumps(obj).encode(), "application/json")

    def do_GET(self):
        url = urlparse(self.path)
        try:
            if url.path == "/":
                self.reply(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
            elif url.path[1:] in IMAGES:
                self.reply(200, (HERE / url.path[1:]).read_bytes(), "image/png")
            elif url.path == "/api/presets":
                self.json(200, api_presets())
            elif url.path == "/api/run":
                self.json(200, api_run(parse_qs(url.query)))
            else:
                self.json(404, {"error": "not found"})
        except ValueError as e:
            self.json(400, {"error": str(e)})

    def log_message(self, fmt, *args):
        print(self.address_string(), fmt % args, flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8000)
    port = ap.parse_args().port
    print(f"Simulation page: http://localhost:{port}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
