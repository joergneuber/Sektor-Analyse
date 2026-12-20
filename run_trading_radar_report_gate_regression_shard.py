"""Run one fail-closed shard of the Trading-Radar report-gate regression suite."""
from __future__ import annotations

import math
import subprocess
import sys
from pathlib import Path

TARGET = "tests/test_trading_radar_report_gate.py"
SHARD_COUNT = 8


def partition_nodeids(nodeids: list[str], shard_index: int, shard_count: int = SHARD_COUNT) -> list[str]:
    """Partition collected pytest node IDs into deterministic, exhaustive shards."""
    if shard_count < 1:
        raise ValueError("shard_count muss mindestens 1 sein")
    if not 0 <= shard_index < shard_count:
        raise ValueError(f"shard_index muss zwischen 0 und {shard_count - 1} liegen")
    if not nodeids:
        return []
    shard_size = math.ceil(len(nodeids) / shard_count)
    start = shard_index * shard_size
    return nodeids[start:start + shard_size]


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print(f"Aufruf: {Path(sys.argv[0]).name} <shard 0-{SHARD_COUNT - 1}>", file=sys.stderr)
        return 2
    try:
        shard_index = int(args[0])
    except ValueError:
        print("Shard-Index muss eine Ganzzahl sein.", file=sys.stderr)
        return 2
    if not 0 <= shard_index < SHARD_COUNT:
        print(f"Shard-Index muss zwischen 0 und {SHARD_COUNT - 1} liegen.", file=sys.stderr)
        return 2

    collected = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-W", "error", TARGET],
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    )
    nodeids = [
        line.strip()
        for line in collected.stdout.splitlines()
        if line.strip().startswith(TARGET + "::")
    ]
    if not nodeids:
        print("Report-Gate-Regression: keine Tests gesammelt; Freigabe gesperrt.", file=sys.stderr)
        return 1

    shard = partition_nodeids(nodeids, shard_index)
    if not shard:
        print(
            f"Report-Gate-Regression: Shard {shard_index + 1}/{SHARD_COUNT} ist leer; "
            "Freigabe gesperrt.",
            file=sys.stderr,
        )
        return 1

    print(
        f"Report-Gate-Regression: Shard {shard_index + 1}/{SHARD_COUNT}; "
        f"{len(shard)}/{len(nodeids)} Tests.",
        flush=True,
    )
    subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-W", "error", *shard],
        check=True,
        timeout=180,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
