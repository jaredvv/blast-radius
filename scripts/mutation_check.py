#!/usr/bin/env python3
"""Small, dependency-free mutation test for the core engine.

Plants one deliberate bug at a time in the source, runs the test suite, and
expects it to fail. A mutant that survives means the tests can't tell the
buggy engine from the real one. Exits non-zero if any mutant survives.

    python scripts/mutation_check.py
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "blast_radius"

# (file, original snippet, mutated snippet, what the bug means)
MUTANTS = [
    ("engine.py", "if alive == 0:", "if alive <= 1:", "a node with one surviving path counted as down"),
    ("engine.py", "if alive == 0:", "if alive < 0:", "nothing ever propagates"),
    ("engine.py", "if alive < len(group.members):", "if alive <= len(group.members):", "every node reported degraded"),
    # Not listed: removing the `break` after a node goes down, and dropping the
    # `g.redundant` check in single_path. Both are equivalent mutants (no input
    # can tell them apart from the real code), so no test could kill them.
    ("engine.py", "degraded.pop(node_id, None)", "pass", "down nodes also listed as degraded"),
    ("engine.py", "node_id not in current.down", "True", "every observed node becomes a root"),
    ("engine.py", "current = impact(topo, roots)", "pass", "roots don't explain later nodes"),
    ("engine.py", "current.down - observed", "set()", "missing alerts never reported"),
    (
        "engine.py",
        "together - alone - set(members)",
        "together - set(members)",
        "shared fate includes single-failure impact",
    ),
    (
        "engine.py",
        "extra = joint - solo[a] - solo[b]",
        "extra = joint - solo[a]",
        "N-2 counts one failure's own impact",
    ),
    ("engine.py", "if hit.collateral:", "if True:", "nodes with no impact reported as SPOFs"),
    ("model.py", "indegree[child] -= 1", "indegree[child] -= 2", "topological order broken"),
    ("model.py", "if parent == node.id:", "if False:", "self-dependency accepted"),
    ("diff.py", "if pct > max_removed_pct:", "if pct > max_removed_pct * 10:", "guard lets mass deletions through"),
    ("diff.py", "old.nodes[n].kind in protected_kinds", "False", "protected kinds not enforced"),
    (
        "diff.py",
        "if pct > max_edges_removed_pct:",
        "if pct > max_edges_removed_pct + 10:",
        "dependency guard too loose",
    ),
    ("diff.py", "if pct > max_removed_pct:", "if pct >= max_removed_pct:", "guard off by one at the threshold"),
]


def run_tests() -> bool:
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider", "--hypothesis-seed=0"],
        cwd=ROOT,
        capture_output=True,
    )
    return proc.returncode == 0


def main() -> int:
    if not run_tests():
        print("test suite fails on unmutated code; fix that first")
        return 2
    survivors = []
    for filename, original, mutated, meaning in MUTANTS:
        path = SRC / filename
        source = path.read_text()
        if source.count(original) != 1:
            print(f"SKIP  {filename}: snippet not found exactly once: {original!r}")
            survivors.append(meaning)
            continue
        path.write_text(source.replace(original, mutated))
        try:
            killed = not run_tests()
        finally:
            path.write_text(source)
        print(f"{'KILLED' if killed else 'SURVIVED':8}  {filename}: {meaning}")
        if not killed:
            survivors.append(meaning)
    print(f"\n{len(MUTANTS) - len(survivors)}/{len(MUTANTS)} mutants killed")
    return 1 if survivors else 0


if __name__ == "__main__":
    sys.exit(main())
