"""Redundancy-aware failure impact analysis for networks."""

from .engine import Impact, explain, impact, shared_fate, single_points_of_failure
from .model import Group, Node, Topology, TopologyError, load

__all__ = [
    "Group",
    "Impact",
    "Node",
    "Topology",
    "TopologyError",
    "explain",
    "impact",
    "load",
    "shared_fate",
    "single_points_of_failure",
]
__version__ = "0.1.0"
