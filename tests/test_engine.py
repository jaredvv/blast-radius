from pathlib import Path

import pytest

from blast_radius import explain, impact, load, shared_fate, single_points_of_failure
from blast_radius.engine import worst_pairs
from blast_radius.model import TopologyError, from_dict

EXAMPLES = Path(__file__).parent.parent / "examples"


@pytest.fixture(scope="module")
def hybrid():
    return load(EXAMPLES / "hybrid.yml")


def topo(nodes: dict):
    return from_dict({"nodes": nodes})


# ------------------------------------------------------------- semantics


def test_down_only_when_every_member_of_a_group_is_down():
    t = topo({"a": {}, "b": {}, "c": {"requires": [{"any": ["a", "b"]}]}})
    assert "c" not in impact(t, ["a"]).down
    assert "c" in impact(t, ["a", "b"]).down


def test_groups_are_anded():
    t = topo({"sw": {}, "wlc1": {}, "wlc2": {}, "ap": {"requires": ["sw", {"any": ["wlc1", "wlc2"]}]}})
    assert "ap" in impact(t, ["sw"]).down
    assert "ap" not in impact(t, ["wlc1"]).down


def test_failure_propagates_through_layers():
    t = topo({"a": {}, "b": {"requires": ["a"]}, "c": {"requires": ["b"]}, "d": {"requires": ["c"]}})
    r = impact(t, ["a"])
    assert r.collateral == {"b", "c", "d"}
    assert r.chain("d") == ["a", "b", "c", "d"]


def test_last_path_is_flagged():
    t = topo(
        {
            "a": {},
            "b": {},
            "c": {},
            "x": {"requires": [{"any": ["a", "b"]}]},
            "y": {"requires": [{"any": ["a", "b", "c"]}]},
        }
    )
    r = impact(t, ["a"])
    assert r.single_path == {"x"}
    assert set(r.degraded) == {"x", "y"}


def test_reason_is_the_first_group_lost():
    # z loses both of its groups; the explanation names the first, in declared order
    t = topo({"a": {}, "b": {}, "z": {"requires": ["a", "b"]}})
    r = impact(t, ["a", "b"])
    assert r.reasons["z"].members == ("a",)
    assert r.chain("z") == ["a", "z"]


def test_unknown_failed_node_is_an_error(hybrid):
    with pytest.raises(KeyError, match="nope"):
        impact(hybrid, ["nope"])


# ----------------------------------------------------- the example network


def test_branch_firewall_takes_out_the_branch_but_not_its_lan(hybrid):
    r = impact(hybrid, ["br1-fw"])
    assert r.collateral == {"br1-vpn", "br1-aps", "br1-users"}
    assert "br1-core" not in r.down


def test_one_hub_power_feed_is_survivable(hybrid):
    r = impact(hybrid, ["hub-power-a"])
    assert "hub-pos-terminals" not in r.down
    assert {"hub-fw", "hub-spine-2", "hub-wlc-1"} <= r.single_path


def test_both_power_feeds_is_the_worst_power_or_circuit_pair(hybrid):
    candidates = [n for n, node in hybrid.nodes.items() if node.kind in {"power", "circuit"}]
    (pair, weight), *_ = worst_pairs(hybrid, candidates)
    assert pair == ("hub-power-a", "hub-power-b")
    assert weight > 100


def test_cloud_hub_is_the_biggest_single_point_of_failure(hybrid):
    ranked = single_points_of_failure(hybrid)
    assert ranked[0].node == "cloud-tgw"
    names = {r.node for r in ranked}
    assert "hub-power-a" in names  # takes down devices, though nothing users feel
    # Has dependents, but redundancy absorbs its failure: not a SPOF.
    assert "hub-spine-1" not in names and "hub-wlc-1" not in names


def test_shared_fate_excludes_what_one_member_already_takes_down():
    t = topo({"a": {}, "b": {}, "x": {"requires": [{"any": ["a", "b"]}]}, "y": {"requires": ["a"]}})
    (fate,) = shared_fate(t)
    assert fate.members == ("a", "b") and fate.protects == {"x"}


def test_pairs_score_only_the_extra_damage():
    t = topo({
        "a": {}, "b": {},
        "x": {"weight": 5, "requires": [{"any": ["a", "b"]}]},
        "y": {"weight": 3, "requires": ["a"]},
    })  # fmt: skip
    assert worst_pairs(t, ["a", "b"]) == [(("a", "b"), 5)]


def test_hidden_dependency_branch_wifi_needs_the_hub(hybrid):
    """Branch APs join the hub controllers: losing both hub WLCs kills branch Wi-Fi."""
    fates = {f.members: f.protects for f in shared_fate(hybrid)}
    assert "br1-users" in fates[("hub-wlc-1", "hub-wlc-2")]


def test_alert_storm_collapses_to_root_causes(hybrid):
    outage = impact(hybrid, ["br1-fw", "hub-access-3"]).down
    e = explain(hybrid, outage)
    assert set(e.roots) == {"br1-fw", "hub-access-3"}
    assert len(e.explained) == len(outage) - 2
    assert e.explained["br1-users"] == "br1-fw"


def test_missing_alerts_are_reported(hybrid):
    e = explain(hybrid, ["br1-fw", "br1-vpn"])  # br1-aps and br1-users never alerted
    assert e.predicted_not_observed == {"br1-aps", "br1-users"}


# ------------------------------------------------------------- validation


@pytest.mark.parametrize(
    "nodes,error",
    [
        ({"a": {"requires": ["b"]}}, "unknown node 'b'"),
        ({"a": {"requires": ["a"]}}, "requires itself"),
        ({"a": {"requires": ["b"]}, "b": {"requires": ["a"]}}, "dependency cycle among: a, b"),
        ({"a": {"requires": [{"any": []}]}}, "empty requirement group"),
        ({"a": {"requires": [{"all": ["b"]}]}, "b": {}}, "must be a node id"),
    ],
)
def test_bad_topologies_are_rejected(nodes, error):
    with pytest.raises(TopologyError, match=error):
        topo(nodes)


def test_defaults_and_extra_attributes():
    t = from_dict({"defaults": {"site": "lab"}, "nodes": {"a": {"kind": "router", "vendor": "x"}, "b": None}})
    assert t.nodes["a"].site == "lab" and t.nodes["a"].attrs == {"vendor": "x"}
    assert t.nodes["b"].kind == "device"
