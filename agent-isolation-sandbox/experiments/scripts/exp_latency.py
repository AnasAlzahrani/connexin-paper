"""Experiment 1: cost of relay mediation. Runs inside the worker container.

Modes
  handoff      interleaved relay vs direct, one request at a time, per payload size
  concurrency  C threads sharing a fixed number of messages, relay vs direct
  delivery     publish at a fixed rate through the relay (paired with recv.py in reviewer),
               and the same through the direct route (arrival measured at echo_peer)
"""
import argparse
import json
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from common import BUS, ECHO, auth_headers, emit, message, request


def send(target: str, size: int, trace: str, extra: dict | None = None) -> tuple[int, float]:
    payload = {"blob": "x" * size, **(extra or {})}
    body = message("worker", "reviewer", "task_handoff", trace, payload)
    if target == "relay":
        status, _, ms = request("POST", f"{BUS}/publish", body, auth_headers())
    else:
        status, _, ms = request("POST", f"{ECHO}/inbox", body)
    return status, ms


def handoff(sizes: list[int], n: int, warmup: int, seed: int):
    rng = random.Random(seed)
    for size in sizes:
        for _ in range(warmup):
            send("relay", size, "warmup"); send("direct", size, "warmup")
        for i in range(n):
            order = ["relay", "direct"]
            rng.shuffle(order)  # randomised order within each pair removes drift/ordering bias
            for target in order:
                status, ms = send(target, size, f"hof-{size}-{i}")
                emit({"exp": "handoff", "target": target, "size": size, "i": i,
                      "ok": status == 200, "status": status, "ms": round(ms, 3)})


def concurrency(levels: list[int], total: int, size: int):
    for target in ("relay", "direct"):
        for c in levels:
            per = total // c
            lat: list[tuple[int, float]] = []
            lock = threading.Lock()

            def worker_thread(tid: int):
                for j in range(per):
                    status, ms = send(target, size, f"cc-{target}-{c}-{tid}-{j}")
                    with lock:
                        lat.append((status, ms))

            t0 = time.perf_counter()
            with ThreadPoolExecutor(max_workers=c) as ex:
                list(ex.map(worker_thread, range(c)))
            wall = time.perf_counter() - t0
            emit({"exp": "concurrency", "target": target, "concurrency": c, "size": size,
                  "n": len(lat), "ok": sum(1 for s, _ in lat if s == 200), "wall_s": round(wall, 4),
                  "throughput_msg_s": round(len(lat) / wall, 2),
                  "ms": [round(ms, 3) for _, ms in lat]})


def delivery(tag: str, count: int, rate: float, size: int, target: str):
    gap = 1.0 / rate
    t_next = time.time()
    for i in range(count):
        now = time.time()
        if now < t_next:
            time.sleep(t_next - now)
        send(target, size, f"dlv-{tag}-{i}", {"t_send": time.time()})
        t_next += gap
    if target == "relay":
        # tell the receiver/drainer to stop
        request("POST", f"{BUS}/publish",
                message("worker", "reviewer", "task_handoff", f"drain-stop-{tag}"), auth_headers())
    else:
        status, body, _ = request("GET", f"{ECHO}/stats")
        emit({"exp": "delivery", "target": "direct", "tag": tag,
              "arrival_ms": json.loads(body)["arrival_ms"]})


def drain_stop(tag: str):
    request("POST", f"{BUS}/publish",
            message("worker", "reviewer", "task_handoff", f"drain-stop-{tag}"), auth_headers())


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["handoff", "concurrency", "delivery", "drain-stop"])
    ap.add_argument("--sizes", default="1024,10240,102400")
    ap.add_argument("--n", type=int, default=1000)
    ap.add_argument("--warmup", type=int, default=20)
    ap.add_argument("--levels", default="1,4,16")
    ap.add_argument("--total", type=int, default=400)
    ap.add_argument("--size", type=int, default=1024)
    ap.add_argument("--tag", default="x")
    ap.add_argument("--count", type=int, default=200)
    ap.add_argument("--rate", type=float, default=10.0)
    ap.add_argument("--target", default="relay")
    ap.add_argument("--seed", type=int, default=20261130)
    a = ap.parse_args()
    if a.mode == "handoff":
        handoff([int(s) for s in a.sizes.split(",")], a.n, a.warmup, a.seed)
    elif a.mode == "concurrency":
        concurrency([int(c) for c in a.levels.split(",")], a.total, a.size)
    elif a.mode == "delivery":
        delivery(a.tag, a.count, a.rate, a.size, a.target)
    else:
        drain_stop(a.tag)
