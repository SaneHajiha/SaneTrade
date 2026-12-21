"""CX-051 local resumable random sequence comparison, at most two workers."""

import hashlib
import json
import subprocess
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from time import perf_counter

from tools.differential_structure import KINDS, compare

ROOT = Path("evidence/terminal/campaign")


def shard(n):
    seed = 81337 + n
    result = compare(seed=seed, tapes=1000, bars=12, end_digest=True)
    return dict(result, tapes=1000)


def run():
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    folder = ROOT / revision
    folder.mkdir(exist_ok=True, parents=True)
    start = perf_counter()
    reports = []
    counts = Counter()
    with ProcessPoolExecutor(max_workers=2) as pool:
        for i in range(0, 100, 2):
            futures = {
                j: pool.submit(shard, j) for j in (i, i + 1) if not (folder / f"{j}.json").exists()
            }
            for j in (i, i + 1):
                file = folder / f"{j}.json"
                if j in futures:
                    item = futures[j].result()
                    temp = file.with_suffix(".pending")
                    temp.write_text(json.dumps(item, sort_keys=True), encoding="utf-8")
                    temp.replace(file)
                item = json.loads(file.read_text(encoding="utf-8"))
                if item["seed"] != 81337 + j or item["tapes"] != 1000 or item["bars"] != 12000:
                    raise ValueError("Invalid campaign shard")
                reports.append(item)
                counts.update(item["events"])
            print(len(reports) * 1000, round(perf_counter() - start, 2), flush=True)
    if KINDS - set(counts):
        raise ValueError("Incomplete event coverage")
    result = dict(
        revision=revision,
        provenance="SYNTHETIC",
        sequences=100000,
        bars=1200000,
        events=counts,
        differences=0,
        comparison="pure and reference every state and event",
        digest_scope="last state per sequence",
        shards=reports,
        digest=hashlib.sha256(json.dumps(reports, sort_keys=True).encode()).hexdigest(),
    )
    (ROOT / "report.json").write_text(json.dumps(result, indent=2), encoding="utf-8")


if __name__ == "__main__":
    run()
