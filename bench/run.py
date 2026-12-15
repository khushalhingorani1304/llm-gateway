"""Measures the latency the gateway adds on top of the provider.

Starts a mock provider (fixed 50 ms response) and the gateway, then sends
the same load directly to the provider and through the gateway, and
compares latency percentiles. Requests use unique prompts and default
temperature, so nothing is served from cache.

    python bench/run.py --requests 2000 --concurrency 50
"""
import argparse
import asyncio
import os
import platform
import statistics
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
UPSTREAM = "http://127.0.0.1:9001/v1/chat/completions"
GATEWAY = "http://127.0.0.1:9000/v1/chat/completions"


def start(args, env=None):
    return subprocess.Popen([sys.executable, "-m", "uvicorn", *args, "--log-level", "warning"], cwd=ROOT,
                            env={**os.environ, **(env or {})})


async def wait_ready(url):
    async with httpx.AsyncClient() as c:
        for _ in range(100):
            try:
                await c.get(url)
                return
            except httpx.HTTPError:
                await asyncio.sleep(0.1)
    raise RuntimeError(f"{url} did not start")


async def load(url, model, headers, n, concurrency):
    latencies, errors = [], 0
    sem = asyncio.Semaphore(concurrency)
    async with httpx.AsyncClient(limits=httpx.Limits(max_connections=concurrency), timeout=30) as c:
        async def one(i):
            nonlocal errors
            async with sem:
                t = time.perf_counter()
                r = await c.post(url, headers=headers, json={"model": model, "messages": [{"role": "user", "content": f"req {i}"}]})
                latencies.append((time.perf_counter() - t) * 1000)
                errors += r.status_code != 200

        await asyncio.gather(*(one(i) for i in range(min(200, n))))  # warm-up
        latencies.clear()
        started = time.perf_counter()
        await asyncio.gather(*(one(i) for i in range(n)))
        elapsed = time.perf_counter() - started
    q = statistics.quantiles(latencies, n=100)
    return {"p50": q[49], "p95": q[94], "p99": q[98], "rps": n / elapsed, "errors": errors}


async def main(n, concurrency):
    procs = [
        start(["bench.mock_upstream:app", "--port", "9001"]),
        start(["gateway.app:app_from_env", "--factory", "--port", "9000"], {"GATEWAY_CONFIG": "bench/bench.yaml"}),
    ]
    try:
        await wait_ready("http://127.0.0.1:9001/docs")
        await wait_ready("http://127.0.0.1:9000/health")
        direct = await load(UPSTREAM, "mock-model", {}, n, concurrency)
        via = await load(GATEWAY, "bench", {"Authorization": "Bearer sk-bench"}, n, concurrency)
    finally:
        for p in procs:
            p.terminate()

    rows = [("Direct to provider", direct), ("Through gateway", via)]
    lines = [
        f"{n} requests, concurrency {concurrency}, mock provider with 50 ms fixed latency, single uvicorn worker",
        f"Machine: {platform.system()} {platform.machine()}, Python {platform.python_version()}",
        "",
        "| | p50 (ms) | p95 (ms) | p99 (ms) | req/s | errors |",
        "| --- | --- | --- | --- | --- | --- |",
        *[f"| {name} | {r['p50']:.1f} | {r['p95']:.1f} | {r['p99']:.1f} | {r['rps']:.0f} | {r['errors']} |" for name, r in rows],
        "",
        f"Added latency: **{via['p50'] - direct['p50']:+.1f} ms at p50**, {via['p99'] - direct['p99']:+.1f} ms at p99.",
    ]
    print("\n".join(lines))
    out = ROOT / "bench" / "results"
    out.mkdir(exist_ok=True)
    (out / "latest.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--requests", type=int, default=2000)
    ap.add_argument("--concurrency", type=int, default=50)
    a = ap.parse_args()
    asyncio.run(main(a.requests, a.concurrency))
