#!/usr/bin/env python3
"""Summarize a finished `mutmut run` and fail if any mutant was not caught.

A timeout counts as caught: the tests noticed the change (usually a property
test that stopped terminating) even though they didn't fail fast.

    mutmut run && python scripts/mutmut_gate.py
"""

from __future__ import annotations

import subprocess
import sys
from collections import Counter

CAUGHT = {"killed", "timeout"}


def main() -> int:
    out = subprocess.run(["mutmut", "results", "--all", "true"], capture_output=True, check=True).stdout.decode("utf-8")
    statuses = {}
    for line in out.splitlines():
        name, sep, status = line.strip().rpartition(": ")
        if sep:
            statuses[name] = status.strip()
    if not statuses:
        print("no mutmut results found; did `mutmut run` complete?")
        return 2
    counts = Counter(statuses.values())
    caught = sum(counts[s] for s in CAUGHT)
    print(f"mutmut: {caught}/{len(statuses)} mutants caught ({dict(counts)})")
    missed = sorted(n for n, s in statuses.items() if s not in CAUGHT)
    for name in missed:
        print(f"  {statuses[name]:10} {name}   (see: mutmut show {name})")
    return 1 if missed else 0


if __name__ == "__main__":
    sys.exit(main())
