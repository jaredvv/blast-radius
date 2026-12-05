"""Failure propagation and the questions built on it.

* impact(): what goes down, and what loses redundancy, if these nodes fail?
* explain(): given everything observed down (e.g. from alerts), which failures explain it?
* single_points_of_failure(): which single failures cost the most?
* shared_fate(): which redundant groups protect what, and what breaks if the whole group fails?
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from itertools import combinations

from .model import Group, Topology


@dataclass(frozen=True)
class LostGroup:
    node: str
    group: Group


@dataclass
class Impact:
    failed: frozenset[str]
    down: set[str]  # failed nodes plus everything that lost a whole requirement group
    reasons: dict[str, Group] = field(default_factory=dict)  # node -> the group it lost entirely
    degraded: dict[str, list[tuple[Group, int]]] = field(default_factory=dict)  # node -> (group, survivors)

    @property
    def collateral(self) -> set[str]:
        """Down because of something else, not failed itself."""
        return self.down - self.failed

    @property
    def single_path(self) -> set[str]:
        """Still up, but now on their last path for at least one redundant group."""
        return {n for n, groups in self.degraded.items() if any(g.redundant and alive == 1 for g, alive in groups)}

    def weight(self, topo: Topology) -> int:
        return sum(topo.nodes[n].weight for n in self.down)

    def chain(self, node: str) -> list[str]:
        """Why is `node` down? Walks back to a failed node: [failed, ..., node]."""
        path = [node]
        while path[-1] not in self.failed:
            # every member of the lost group is down; follow the first one
            path.append(sorted(self.reasons[path[-1]].members)[0])
        return list(reversed(path))


def impact(topo: Topology, failed: Iterable[str]) -> Impact:
    failed = frozenset(failed)
    unknown = failed - topo.nodes.keys()
    if unknown:
        raise KeyError(f"unknown node(s): {', '.join(sorted(unknown))}")

    down = set(failed)
    reasons: dict[str, Group] = {}
    degraded: dict[str, list[tuple[Group, int]]] = {}

    for node_id in topo.order:  # parents are decided before children
        if node_id in failed:
            continue
        for group in topo.nodes[node_id].requires:
            alive = sum(1 for m in group.members if m not in down)
            if alive == 0:
                down.add(node_id)
                reasons[node_id] = group
                break
            if alive < len(group.members):
                degraded.setdefault(node_id, []).append((group, alive))
        if node_id in down:
            degraded.pop(node_id, None)

    return Impact(failed=failed, down=down, reasons=reasons, degraded=degraded)


@dataclass
class Explanation:
    roots: list[str]  # minimal failures that account for the observations
    explained: dict[str, str]  # observed-down node -> the root that explains it
    predicted_not_observed: set[str]  # should be down given the roots, but nobody reported it


def explain(topo: Topology, observed_down: Iterable[str]) -> Explanation:
    """Collapse a set of down nodes into the root failures that explain them.

    Walks nodes parents-first: an observed node is a root only if the roots
    found so far don't already take it down. 27 alerts from one site behind a
    failed WAN become one root (the WAN), with 26 explained.
    """
    observed = set(observed_down)
    unknown = observed - topo.nodes.keys()
    if unknown:
        raise KeyError(f"unknown node(s): {', '.join(sorted(unknown))}")

    roots: list[str] = []
    current = impact(topo, [])
    for node_id in topo.order:
        if node_id in observed and node_id not in current.down:
            roots.append(node_id)
            current = impact(topo, roots)

    explained = {}
    for node_id in observed - set(roots):
        explained[node_id] = current.chain(node_id)[0]
    return Explanation(roots=roots, explained=explained, predicted_not_observed=current.down - observed)


@dataclass(frozen=True)
class Ranked:
    node: str
    weight: int
    down: int


def single_points_of_failure(topo: Topology, kinds: set[str] | None = None) -> list[Ranked]:
    """Every node whose failure takes down something besides itself, worst first."""
    out = []
    for node_id, node in topo.nodes.items():
        if kinds and node.kind not in kinds:
            continue
        if not topo.children[node_id]:
            continue
        hit = impact(topo, [node_id])
        if hit.collateral:
            out.append(Ranked(node_id, hit.weight(topo) - node.weight, len(hit.collateral)))
    return sorted(out, key=lambda r: (-r.weight, -r.down, r.node))


@dataclass(frozen=True)
class SharedFate:
    members: tuple[str, ...]
    protects: frozenset[str]  # nodes that survive any single member failing but not all of them


def shared_fate(topo: Topology) -> list[SharedFate]:
    """For each redundant group, what depends on the group as a whole.

    These are the things to check for hidden shared risk: two "redundant" WAN
    circuits in the same conduit, two controllers on one power feed.
    """
    groups = {tuple(sorted(g.members)) for n in topo.nodes.values() for g in n.requires if g.redundant}
    results = []
    for members in sorted(groups):
        together = impact(topo, members).collateral
        alone: set[str] = set()
        for m in members:
            alone |= impact(topo, [m]).collateral
        protects = together - alone - set(members)
        if protects:
            results.append(SharedFate(members, frozenset(protects)))
    return sorted(results, key=lambda s: (-sum(topo.nodes[n].weight for n in s.protects), s.members))


def worst_pairs(topo: Topology, candidates: list[str], top: int = 10) -> list[tuple[tuple[str, str], int]]:
    """Pairs of failures whose joint impact exceeds the sum of their separate impacts (N-2 analysis)."""
    solo = {c: impact(topo, [c]).down for c in candidates}
    scored = []
    for a, b in combinations(sorted(candidates), 2):
        joint = impact(topo, [a, b]).down
        extra = joint - solo[a] - solo[b]
        if extra:
            scored.append(((a, b), sum(topo.nodes[n].weight for n in extra)))
    # scored is already in name order and sorted() is stable, so ties stay alphabetical
    return sorted(scored, key=lambda x: -x[1])[:top]
