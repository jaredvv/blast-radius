"""Property-based tests: invariants that must hold on any valid topology.

Hypothesis generates random DAGs with random redundancy groups and random
failure sets, and shrinks any counterexample to the smallest topology that
breaks the rule.
"""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from blast_radius.diff import diff, guard
from blast_radius.engine import explain, impact
from blast_radius.model import Group, Node, Topology


@st.composite
def topologies(draw, max_nodes: int = 14) -> Topology:
    n = draw(st.integers(min_value=1, max_value=max_nodes))
    ids = [f"n{i}" for i in range(n)]
    nodes = {}
    for i, node_id in enumerate(ids):
        earlier = ids[:i]  # only depend on earlier nodes, so it's always a DAG
        groups = []
        if earlier:
            for _ in range(draw(st.integers(min_value=0, max_value=3))):
                members = draw(st.lists(st.sampled_from(earlier), min_size=1, max_size=3, unique=True))
                groups.append(Group(tuple(members)))
        nodes[node_id] = Node(node_id, weight=draw(st.integers(min_value=0, max_value=5)), requires=tuple(groups))
    return Topology(nodes)


@st.composite
def topology_and_failures(draw):
    topo = draw(topologies())
    failed = draw(st.sets(st.sampled_from(sorted(topo.nodes)), max_size=4))
    return topo, failed


@settings(max_examples=300)
@given(topology_and_failures())
def test_result_is_exactly_the_fixed_point(case):
    """Down nodes lost a whole group; up nodes still have a live member in every group."""
    topo, failed = case
    r = impact(topo, failed)
    assert failed <= r.down
    for node_id, node in topo.nodes.items():
        if node_id in failed:
            continue
        lost_a_group = any(all(m in r.down for m in g.members) for g in node.requires)
        assert (node_id in r.down) == lost_a_group, node_id


@settings(max_examples=300)
@given(topology_and_failures(), st.data())
def test_more_failures_never_bring_anything_back(case, data):
    topo, failed = case
    extra = data.draw(st.sets(st.sampled_from(sorted(topo.nodes)), max_size=3))
    assert impact(topo, failed).down <= impact(topo, failed | extra).down


@settings(max_examples=300)
@given(topology_and_failures())
def test_every_chain_is_a_real_dependency_path(case):
    topo, failed = case
    r = impact(topo, failed)
    for node_id in r.collateral:
        chain = r.chain(node_id)
        assert chain[0] in failed and chain[-1] == node_id
        for parent, child in zip(chain, chain[1:], strict=False):
            assert parent in topo.parents(child)
            assert parent in r.down


@settings(max_examples=300)
@given(topology_and_failures())
def test_explain_recovers_minimal_roots(case):
    """Feed the full outage back in: the roots reproduce it exactly, come from the
    real failures, and none of them is redundant."""
    topo, failed = case
    observed = impact(topo, failed).down
    e = explain(topo, observed)

    assert set(e.roots) <= failed
    assert impact(topo, e.roots).down == observed
    assert e.predicted_not_observed == set()
    assert set(e.explained) == observed - set(e.roots)
    for root in e.roots:
        others = [x for x in e.roots if x != root]
        assert root not in impact(topo, others).down


@settings(max_examples=200)
@given(topology_and_failures())
def test_degraded_nodes_are_up_and_lost_something(case):
    topo, failed = case
    r = impact(topo, failed)
    for node_id, groups in r.degraded.items():
        assert node_id not in r.down
        for group, alive in groups:
            assert 0 < alive < len(group.members)
    assert r.single_path <= set(r.degraded)


@settings(max_examples=200)
@given(topologies())
def test_snapshot_against_itself_is_empty_and_accepted(topo):
    assert diff(topo, topo).empty
    assert guard(topo, topo).ok


@settings(max_examples=200)
@given(topologies())
def test_order_puts_parents_first(topo):
    position = {n: i for i, n in enumerate(topo.order)}
    for parent, child in topo.edges():
        assert position[parent] < position[child]
