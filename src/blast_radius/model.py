"""Topology model: nodes and the redundancy-aware dependencies between them.

A node is **up** when, for every one of its requirement groups, at least one
member of that group is up. Groups are ANDed; members of a group are ORed:

    ap-12:
      requires:
        - access-sw-3            # needs its switch...
        - any: [wlc-1, wlc-2]    # ...and either wireless controller

So "down only if all parents are down" holds within each group, and a node
with several independent needs goes down if any one need is lost entirely.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


class TopologyError(ValueError):
    """The topology is malformed: unknown references, empty groups or a dependency cycle."""


@dataclass(frozen=True)
class Group:
    members: tuple[str, ...]

    @property
    def redundant(self) -> bool:
        return len(self.members) > 1


@dataclass(frozen=True)
class Node:
    id: str
    kind: str = "device"
    site: str | None = None
    weight: int = 1  # how much it matters when this node is down (e.g. users or services behind it)
    requires: tuple[Group, ...] = ()
    attrs: dict[str, Any] = field(default_factory=dict, compare=False, hash=False)


@dataclass
class Topology:
    nodes: dict[str, Node]
    children: dict[str, set[str]] = field(init=False, repr=False)
    order: list[str] = field(init=False, repr=False)  # parents always before children

    def __post_init__(self) -> None:
        self.children = {n: set() for n in self.nodes}
        for node in self.nodes.values():
            for group in node.requires:
                if not group.members:
                    raise TopologyError(f"{node.id}: empty requirement group")
                for parent in group.members:
                    if parent not in self.nodes:
                        raise TopologyError(f"{node.id}: requires unknown node {parent!r}")
                    if parent == node.id:
                        raise TopologyError(f"{node.id}: requires itself")
                    self.children[parent].add(node.id)
        self.order = self._topological_order()

    def _topological_order(self) -> list[str]:
        indegree = {n: len({p for g in node.requires for p in g.members}) for n, node in self.nodes.items()}
        queue = deque(sorted(n for n, d in indegree.items() if d == 0))
        order = []
        while queue:
            n = queue.popleft()
            order.append(n)
            for child in sorted(self.children[n]):
                indegree[child] -= 1
                if indegree[child] == 0:
                    queue.append(child)
        if len(order) != len(self.nodes):
            stuck = sorted(n for n, d in indegree.items() if d > 0)
            raise TopologyError(f"dependency cycle among: {', '.join(stuck)}")
        return order

    def parents(self, node_id: str) -> set[str]:
        return {p for g in self.nodes[node_id].requires for p in g.members}

    def descendants(self, node_id: str) -> set[str]:
        seen, stack = set(), [node_id]
        while stack:
            for c in self.children[stack.pop()]:
                if c not in seen:
                    seen.add(c)
                    stack.append(c)
        return seen

    def edges(self) -> set[tuple[str, str]]:
        """(parent, child) pairs."""
        return {(p, c) for c, node in self.nodes.items() for g in node.requires for p in g.members}

    @property
    def total_weight(self) -> int:
        return sum(n.weight for n in self.nodes.values())


def _group(spec: Any, where: str) -> Group:
    if isinstance(spec, str):
        return Group((spec,))
    if isinstance(spec, dict) and set(spec) == {"any"} and isinstance(spec["any"], list):
        return Group(tuple(str(m) for m in spec["any"]))
    raise TopologyError(f"{where}: requirement must be a node id or {{any: [...]}}, got {spec!r}")


def from_dict(data: dict) -> Topology:
    if not isinstance(data, dict) or not isinstance(data.get("nodes"), dict):
        raise TopologyError("topology must be a mapping with a 'nodes' mapping")
    defaults = data.get("defaults", {}) or {}
    nodes = {}
    for node_id, spec in data["nodes"].items():
        spec = {**defaults, **(spec or {})}
        known = {"kind", "site", "weight", "requires"}
        nodes[str(node_id)] = Node(
            id=str(node_id),
            kind=spec.get("kind", "device"),
            site=spec.get("site"),
            weight=int(spec.get("weight", 1)),
            requires=tuple(_group(g, str(node_id)) for g in spec.get("requires", []) or []),
            attrs={k: v for k, v in spec.items() if k not in known},
        )
    return Topology(nodes)


def load(path: str | Path) -> Topology:
    return from_dict(yaml.safe_load(Path(path).read_text(encoding="utf-8")))
