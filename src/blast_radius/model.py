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
    """The topology is malformed: bad node specs, unknown or repeated references, empty groups or a cycle."""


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
                seen = set()
                for parent in group.members:
                    # a repeated member would count as an extra path and overstate the redundancy
                    if parent in seen:
                        raise TopologyError(f"{node.id}: {parent!r} listed twice in one requirement")
                    seen.add(parent)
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


def _weight(value: Any, where: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        raise TopologyError(f"{where}: weight must be a whole number, got {value!r}") from None


def from_dict(data: dict) -> Topology:
    if not isinstance(data, dict) or not isinstance(data.get("nodes"), dict):
        raise TopologyError("topology must be a mapping with a 'nodes' mapping")
    defaults = data.get("defaults") or {}
    if not isinstance(defaults, dict):
        raise TopologyError(f"defaults must be a mapping, got {defaults!r}")
    nodes = {}
    for node_id, spec in data["nodes"].items():
        node_id = str(node_id)
        if not isinstance(spec, (dict, type(None))):
            raise TopologyError(f"{node_id}: node must be a mapping (kind, site, weight, requires), got {spec!r}")
        spec = {**defaults, **(spec or {})}
        requires = spec.get("requires") or []
        if not isinstance(requires, list):
            raise TopologyError(f"{node_id}: requires must be a list, e.g. [a, {{any: [b, c]}}], got {requires!r}")
        known = {"kind", "site", "weight", "requires"}
        nodes[node_id] = Node(
            id=node_id,
            kind=spec.get("kind", "device"),
            site=spec.get("site"),
            weight=_weight(spec.get("weight", 1), node_id),
            requires=tuple(_group(g, node_id) for g in requires),
            attrs={k: v for k, v in spec.items() if k not in known},
        )
    return Topology(nodes)


class _StrictLoader(yaml.SafeLoader):
    """SafeLoader that rejects a repeated mapping key instead of silently keeping the last one."""

    def construct_mapping(self, node, deep=False):
        seen = []
        for key_node, _ in node.value:
            if key_node.tag == "tag:yaml.org,2002:merge":
                continue  # `<<: *anchor` merge keys may be overridden; that is the point of them
            key = self.construct_object(key_node)
            if key in seen:
                raise yaml.constructor.ConstructorError(None, None, f"duplicate key {key!r}", key_node.start_mark)
            seen.append(key)
        # PyYAML only ever calls this with deep=False, so passing None or nothing is the same
        return super().construct_mapping(node, deep)  # pragma: no mutate


def load(path: str | Path) -> Topology:
    """Read a topology file: yaml.YAMLError for bad YAML or a duplicate key, TopologyError for a bad model."""
    with open(path, encoding="utf-8") as f:  # pragma: no mutate (utf-8 is also the default where CI runs)
        return from_dict(yaml.load(f, Loader=_StrictLoader))
