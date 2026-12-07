"""Edge cases found by mutmut: behaviour the main tests didn't pin down."""

import re

import pytest
import yaml

from blast_radius import explain, impact, shared_fate, single_points_of_failure
from blast_radius.diff import guard
from blast_radius.engine import worst_pairs
from blast_radius.model import TopologyError, from_dict, load


def topo(nodes: dict, **extra):
    return from_dict({"nodes": nodes, **extra})


# ------------------------------------------------------------------ model


@pytest.mark.parametrize("data", [None, [], {"nodes": []}, {"nodes": None}, {}])
def test_topology_must_be_a_mapping_of_nodes(data):
    with pytest.raises(TopologyError, match="^topology must be a mapping with a 'nodes' mapping$"):
        from_dict(data)


def test_defaults_and_missing_fields():
    t = topo({"a": None, "b": {"requires": None}}, defaults=None)
    assert t.nodes["a"].weight == 1
    assert t.nodes["a"].kind == "device"
    assert t.nodes["b"].requires == ()


def test_defaults_apply_to_every_node():
    t = topo({"a": {}, "b": {"weight": 5}}, defaults={"site": "hub", "weight": 3})
    assert (t.nodes["a"].site, t.nodes["a"].weight) == ("hub", 3)
    assert t.nodes["b"].weight == 5


def test_unknown_fields_are_kept_as_attrs_and_known_ones_are_not():
    t = topo({"a": {"kind": "fw", "site": "s", "weight": 2, "owner": "netops"}, "b": {"requires": ["a"], "rack": 4}})
    assert t.nodes["a"].attrs == {"owner": "netops"}
    assert t.nodes["b"].attrs == {"rack": 4}


def test_bad_requirement_names_the_node():
    with pytest.raises(TopologyError, match="^b: requirement must be"):
        topo({"a": {}, "b": {"requires": [{"all": ["a"]}]}})


def test_a_member_repeated_in_one_requirement_is_rejected():
    # counted twice it would look like a second path: c would never be flagged LAST PATH
    with pytest.raises(TopologyError, match="^c: 'a' listed twice in one requirement$"):
        topo({"a": {}, "b": {}, "c": {"requires": [{"any": ["a", "a", "b"]}]}})


def test_the_same_parent_in_two_requirements_is_allowed():
    t = topo({"a": {}, "b": {}, "c": {"requires": ["a", {"any": ["a", "b"]}]}})
    assert [g.members for g in t.nodes["c"].requires] == [("a",), ("a", "b")]


def test_a_node_spec_must_be_a_mapping():
    expected = "a: node must be a mapping (kind, site, weight, requires), got 'hello'"
    with pytest.raises(TopologyError, match=f"^{re.escape(expected)}$"):
        topo({"a": "hello"})


def test_defaults_must_be_a_mapping():
    with pytest.raises(TopologyError, match=r"^defaults must be a mapping, got \['x'\]$"):
        topo({"a": {}}, defaults=["x"])


@pytest.mark.parametrize("weight", ["abc", None, [1]])
def test_weight_must_be_a_whole_number(weight):
    with pytest.raises(TopologyError, match=f"^{re.escape(f'a: weight must be a whole number, got {weight!r}')}$"):
        topo({"a": {"weight": weight}})


def test_weight_given_as_a_numeric_string_is_accepted():
    assert topo({"a": {"weight": "7"}}).nodes["a"].weight == 7


@pytest.mark.parametrize("requires", [{"any": ["a"]}, "a"])
def test_requires_must_be_a_list(requires):
    # a mapping used to be read as its keys: "requires unknown node 'any'"
    expected = f"b: requires must be a list, e.g. [a, {{any: [b, c]}}], got {requires!r}"
    with pytest.raises(TopologyError, match=f"^{re.escape(expected)}$"):
        topo({"a": {}, "b": {"requires": requires}})


def _write(tmp_path, text: str) -> str:
    path = tmp_path / "t.yml"
    path.write_text(text, encoding="utf-8")
    return str(path)


@pytest.mark.parametrize(
    "text,key",
    [
        ("nodes:\n  a: {}\n  b: {}\n  a: {kind: fw}\n", "a"),  # a node defined twice
        ("nodes:\n  a: {kind: fw, kind: router}\n", "kind"),  # a field set twice
    ],
)
def test_load_rejects_duplicate_keys(tmp_path, text, key):
    with pytest.raises(yaml.YAMLError, match=f"duplicate key '{key}'"):
        load(_write(tmp_path, text))


def test_load_allows_merge_keys_to_be_overridden_but_not_repeated_keys_after_them(tmp_path):
    base = "base: &b {kind: switch, site: hub}\nnodes:\n  a: {<<: *b, kind: router"
    t = load(_write(tmp_path, base + "}\n"))
    assert (t.nodes["a"].kind, t.nodes["a"].site) == ("router", "hub")
    with pytest.raises(yaml.YAMLError, match="duplicate key 'kind'"):
        load(_write(tmp_path, base + ", kind: fw}\n"))


def test_load_builds_mappings_lazily_like_safe_load(tmp_path):
    # a self-referencing alias only works if mappings are filled in after creation, as SafeLoader does
    t = load(_write(tmp_path, "nodes:\n  a: &x {kind: fw, peer: *x}\n"))
    assert t.nodes["a"].kind == "fw" and t.nodes["a"].attrs["peer"]["kind"] == "fw"


def test_cycle_error_lists_only_the_nodes_in_the_cycle():
    with pytest.raises(TopologyError, match="^dependency cycle among: x, y$"):
        topo({"root": {}, "leaf": {"requires": ["root"]}, "x": {"requires": ["y"]}, "y": {"requires": ["x"]}})


# ----------------------------------------------------------------- engine


def test_unknown_nodes_are_named_in_both_impact_and_explain():
    t = topo({"a": {}})
    for call in (lambda: impact(t, ["zz", "yy"]), lambda: explain(t, ["a", "zz", "yy"])):
        with pytest.raises(KeyError) as err:
            call()
        assert err.value.args[0] == "unknown node(s): yy, zz"


def test_chain_follows_the_alphabetically_first_member_of_a_lost_group():
    t = topo({"p2": {}, "p1": {}, "c": {"requires": [{"any": ["p2", "p1"]}]}})
    assert impact(t, ["p1", "p2"]).chain("c") == ["p1", "c"]


def test_spof_weight_excludes_the_node_itself_and_ties_break_on_count_then_name():
    t = topo(
        {
            "big": {"weight": 100},
            "x": {"weight": 10, "requires": ["big"]},
            "s1": {},
            "s2": {},
            "y1": {"weight": 5, "requires": ["s1"]},
            "y2": {"weight": 5, "requires": ["s1"]},
            "z": {"weight": 10, "requires": ["s2"]},
        }
    )
    ranked = [(r.node, r.weight, r.down) for r in single_points_of_failure(t)]
    # big: 110 down minus its own 100; s1 ties big on weight but takes down more nodes
    assert ranked == [("s1", 10, 2), ("big", 10, 1), ("s2", 10, 1)]


def test_shared_fate_puts_the_heaviest_protected_set_first():
    t = topo(
        {
            "a1": {},
            "a2": {},
            "b1": {},
            "b2": {},
            "light": {"weight": 1, "requires": [{"any": ["a1", "a2"]}]},
            "heavy": {"weight": 50, "requires": [{"any": ["b1", "b2"]}]},
        }
    )
    assert [s.members for s in shared_fate(t)] == [("b1", "b2"), ("a1", "a2")]


def _pairs_topology(n: int) -> dict:
    # n redundant pairs; pair i protects a node of weight i+1
    nodes = {}
    for i in range(n):
        nodes[f"p{i:02d}a"] = {}
        nodes[f"p{i:02d}b"] = {}
        nodes[f"s{i:02d}"] = {"weight": i + 1, "requires": [{"any": [f"p{i:02d}a", f"p{i:02d}b"]}]}
    return nodes


def test_worst_pairs_sorted_by_weight_then_name_and_capped_at_ten():
    t = topo(_pairs_topology(12))
    pairs = worst_pairs(t, [n for n in t.nodes if n.startswith("p")])
    assert len(pairs) == 10
    assert pairs[0] == (("p11a", "p11b"), 12)
    assert [w for _, w in pairs] == list(range(12, 2, -1))


def test_worst_pairs_ties_break_on_the_pair_name():
    t = topo({"b1": {}, "b2": {}, "a1": {}, "a2": {},
              "x": {"requires": [{"any": ["b1", "b2"]}]}, "y": {"requires": [{"any": ["a1", "a2"]}]}})  # fmt: skip
    assert [p for p, _ in worst_pairs(t, ["b1", "b2", "a1", "a2"])] == [("a1", "a2"), ("b1", "b2")]


# ------------------------------------------------------------------ guard


def _chain(n: int) -> dict:
    return {f"n{i:02d}": {"requires": [f"n{i - 1:02d}"]} if i else {} for i in range(n)}


def test_guard_defaults_are_ten_percent_of_nodes_and_fifteen_percent_of_edges():
    old = topo({**{f"solo{i:02d}": {} for i in range(80)}, **_chain(20)})  # 100 nodes, 19 edges
    ten = topo(old_spec_without(old, solo=10))
    eleven = topo(old_spec_without(old, solo=11))
    assert guard(old, ten).ok
    assert not guard(old, eleven).ok

    edges_old = topo(_chain(21))  # 20 edges; dropping the last k nodes removes k edges
    assert guard(edges_old, topo(_chain(18)), max_removed_pct=100).ok  # 3 of 20 = 15%
    edges_old = topo(_chain(26))  # 25 edges
    assert not guard(edges_old, topo(_chain(22)), max_removed_pct=100).ok  # 4 of 25 = 16%


def old_spec_without(t, solo: int) -> dict:
    spec = {}
    for nid, node in t.nodes.items():
        if nid.startswith("solo") and int(nid[4:]) < solo:
            continue
        spec[nid] = {"requires": [list(g.members)[0] for g in node.requires]}
    return spec


def test_guard_names_every_protected_node_removed():
    old = topo({"fw1": {"kind": "firewall"}, "fw2": {"kind": "firewall"}, **{f"x{i}": {} for i in range(30)}})
    new = topo({f"x{i}": {} for i in range(30)})
    assert "protected node(s) removed: fw1, fw2" in guard(old, new, protected_kinds=frozenset({"firewall"})).problems
