"""Compare two topology snapshots and refuse suspicious ones.

Topology is usually rebuilt from inventory and controllers on a schedule. A bad
pull (an API timeout, a half-synced inventory) can produce a snapshot missing
half the network, and anything that uses it for alert severity or maintenance
previews then gives confidently wrong answers. The guard fails closed: keep the
last good snapshot unless the new one passes.
"""

from __future__ import annotations

from dataclasses import dataclass

from .model import Topology


@dataclass
class TopologyDiff:
    added: set[str]
    removed: set[str]
    changed: set[str]  # kind, site, weight or requirements differ
    edges_added: set[tuple[str, str]]
    edges_removed: set[tuple[str, str]]

    @property
    def empty(self) -> bool:
        return not (self.added or self.removed or self.changed or self.edges_added or self.edges_removed)


def diff(old: Topology, new: Topology) -> TopologyDiff:
    common = old.nodes.keys() & new.nodes.keys()
    return TopologyDiff(
        added=set(new.nodes) - set(old.nodes),
        removed=set(old.nodes) - set(new.nodes),
        changed={n for n in common if old.nodes[n] != new.nodes[n]},
        edges_added=new.edges() - old.edges(),
        edges_removed=old.edges() - new.edges(),
    )


@dataclass
class GuardResult:
    ok: bool
    problems: list[str]


def guard(old: Topology, new: Topology, max_removed_pct: float = 10.0, max_edges_removed_pct: float = 15.0,
          protected_kinds: frozenset[str] = frozenset()) -> GuardResult:  # fmt: skip
    """Fail closed if the new snapshot drops too much, or drops anything of a protected kind."""
    d = diff(old, new)
    problems = []
    if old.nodes:
        pct = 100 * len(d.removed) / len(old.nodes)
        if pct > max_removed_pct:
            problems.append(f"{len(d.removed)} of {len(old.nodes)} nodes removed ({pct:.0f}% > {max_removed_pct:g}%)")
    old_edges = old.edges()
    if old_edges:
        pct = 100 * len(d.edges_removed) / len(old_edges)
        if pct > max_edges_removed_pct:
            problems.append(
                f"{len(d.edges_removed)} of {len(old_edges)} dependencies removed "
                f"({pct:.0f}% > {max_edges_removed_pct:g}%)"
            )
    gone = sorted(n for n in d.removed if old.nodes[n].kind in protected_kinds)
    if gone:
        problems.append(f"protected node(s) removed: {', '.join(gone)}")
    return GuardResult(ok=not problems, problems=problems)
