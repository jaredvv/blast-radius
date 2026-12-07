import json
from pathlib import Path

import pytest
import yaml

from blast_radius.cli import main
from blast_radius.diff import diff, guard
from blast_radius.engine import impact
from blast_radius.model import from_dict, load
from blast_radius.render import mermaid

EXAMPLES = Path(__file__).parent.parent / "examples"
HYBRID = str(EXAMPLES / "hybrid.yml")


def run(capsys, *args):
    code = main(list(args))
    return code, capsys.readouterr().out


def test_impact_json(capsys):
    code, out = run(capsys, "impact", HYBRID, "br1-fw", "--format", "json")
    data = json.loads(out)
    assert code == 0
    assert data["down"] == ["br1-aps", "br1-users", "br1-vpn"]
    assert data["chains"]["br1-users"] == ["br1-fw", "br1-vpn", "br1-aps", "br1-users"]


def test_explain_accepts_comma_and_space_lists(capsys):
    _, a = run(capsys, "explain", HYBRID, "--down", "br1-fw,br1-vpn", "br1-aps", "--format", "json")
    assert json.loads(a)["roots"] == ["br1-fw"]


def test_spof_and_shared_and_pairs_run(capsys):
    assert run(capsys, "spof", HYBRID, "--kind", "firewall")[1].splitlines()[1].startswith("br1-fw")
    assert "[hub-wlc-1, hub-wlc-2]" in run(capsys, "shared", HYBRID)[1]
    assert "hub-power-a + hub-power-b" in run(capsys, "pairs", HYBRID, "--kind", "power")[1]


def test_render_mermaid_marks_states(capsys):
    _, out = run(capsys, "render", HYBRID, "--fail", "br1-fw")
    assert out.startswith("flowchart TD")
    assert "class br1_fw failed" in out
    assert "class br1_aps,br1_users,br1_vpn down" in out


def test_render_ids_are_unique_when_names_clean_up_the_same():
    t = from_dict({"nodes": {"a-b": {}, "a.b": {}, "a_b": {}, "a_b_2": {}, "c": {"requires": ["a-b", "a.b", "a_b"]}}})
    out = mermaid(t, only_affected=False)
    # names that are already valid ids keep them; the rest get a suffix in name order, skipping taken ids
    assert '  a_b["a_b<br/><small>device</small>"]' in out
    assert '  a_b_3["a-b<br/><small>device</small>"]' in out
    assert '  a_b_4["a.b<br/><small>device</small>"]' in out
    assert {"  a_b_3 --> c", "  a_b_4 --> c", "  a_b --> c"} <= set(out.splitlines())


def test_render_escapes_quotes_in_labels():
    t = from_dict({"nodes": {'rack "A"': {"kind": 'say "hi"'}}})
    assert 'rack__A_["rack #quot;A#quot;<br/><small>say #quot;hi#quot;</small>"]' in mermaid(t, only_affected=False)


def test_render_ids_do_not_depend_on_what_is_drawn():
    t = from_dict({"nodes": {"a-b": {}, "a_b": {"requires": ["a-b"]}, "x": {}}})
    out = mermaid(t, impact(t, ["a-b"]))
    assert "class a_b_2 failed" in out and "class a_b down" in out


def test_errors_exit_2(capsys, tmp_path):
    bad = tmp_path / "bad.yml"
    bad.write_text("nodes: {a: {requires: [b]}}")
    assert main(["spof", str(bad)]) == 2
    assert main(["impact", HYBRID, "nope"]) == 2


@pytest.mark.parametrize(
    "text,message",
    [
        ("nodes:\n  a: hello\n", "a: node must be a mapping"),
        ("nodes:\n  a: {weight: abc}\n", "a: weight must be a whole number, got 'abc'"),
        ("nodes:\n  a: {}\n  b: {requires: {any: [a]}}\n", "b: requires must be a list"),
        ("nodes:\n  a: {}\n  b: {requires: [{any: [a, a]}]}\n", "b: 'a' listed twice in one requirement"),
        ("nodes:\n  a: {}\n  a: {kind: fw}\n", "invalid YAML: duplicate key 'a' in "),
        ("nodes: {a: [}\n", "invalid YAML: "),
    ],
)
def test_malformed_input_is_a_one_line_error_not_a_traceback(capsys, tmp_path, text, message):
    bad = tmp_path / "bad.yml"
    bad.write_text(text)
    assert main(["spof", str(bad)]) == 2
    err = capsys.readouterr().err
    assert err.startswith(f"blast: {message}") and err.count("\n") == 1


def test_unknown_node_message_is_not_quoted(capsys):
    assert main(["impact", HYBRID, "zz"]) == 2
    assert capsys.readouterr().err == "blast: unknown node(s): zz\n"


def test_missing_file_exits_2(capsys, tmp_path):
    assert main(["spof", str(tmp_path / "nope.yml")]) == 2
    assert capsys.readouterr().err.startswith("blast: [Errno 2]")


# ------------------------------------------------------------- diff guard


def shrink(tmp_path: Path, drop: list[str]) -> str:
    data = yaml.safe_load(Path(HYBRID).read_text())
    for n in drop:
        del data["nodes"][n]
    for spec in data["nodes"].values():  # drop dangling references too
        reqs = []
        for g in spec.get("requires", []):
            if isinstance(g, str):
                if g not in drop:
                    reqs.append(g)
            else:
                members = [m for m in g["any"] if m not in drop]
                if members:
                    reqs.append({"any": members})
        spec["requires"] = reqs
    path = tmp_path / "new.yml"
    path.write_text(yaml.safe_dump(data))
    return str(path)


def test_small_change_is_accepted(capsys, tmp_path):
    code, out = run(capsys, "diff", HYBRID, shrink(tmp_path, ["hub-console"]))
    assert code == 0 and "ACCEPT" in out and "removed: hub-console" in out


def test_half_the_network_vanishing_is_rejected(capsys, tmp_path):
    hub = [n for n in yaml.safe_load(Path(HYBRID).read_text())["nodes"] if n.startswith("hub-a")]
    code, out = run(capsys, "diff", HYBRID, shrink(tmp_path, [*hub, "br1-access-1", "br1-access-2"]),
                    "--max-removed", "5")  # fmt: skip
    assert code == 1 and "REJECT" in out


@pytest.mark.parametrize("removed,ok", [(5, True), (6, False)])
def test_node_removal_threshold_is_exact(removed, ok):
    old = from_dict({"nodes": {f"h{i}": {} for i in range(50)}})
    new = from_dict({"nodes": {f"h{i}": {} for i in range(removed, 50)}})
    result = guard(old, new, max_removed_pct=10)  # 5/50 = 10% passes, 6/50 = 12% fails
    assert result.ok is ok


@pytest.mark.parametrize("removed,ok", [(3, True), (4, False)])
def test_dependency_removal_threshold_is_exact(removed, ok):
    deps = {f"c{i}": {"requires": ["root"]} for i in range(20)}
    old = from_dict({"nodes": {"root": {}, **deps}})
    new = from_dict({"nodes": {"root": {}, **{k: ({} if int(k[1:]) < removed else v) for k, v in deps.items()}}})
    result = guard(old, new, max_edges_removed_pct=15)  # 3/20 = 15% passes, 4/20 = 20% fails
    assert result.ok is ok


def test_protected_kind_can_never_disappear(tmp_path):
    old = from_dict({"nodes": {"fw": {"kind": "firewall"}, **{f"h{i}": {} for i in range(50)}}})
    new = from_dict({"nodes": {f"h{i}": {} for i in range(50)}})
    assert guard(old, new).ok
    result = guard(old, new, protected_kinds=frozenset({"firewall"}))
    assert not result.ok and "protected node(s) removed: fw" in result.problems[0]


def test_changed_requirements_are_detected():
    old = from_dict({"nodes": {"a": {}, "b": {}, "c": {"requires": ["a"]}}})
    new = from_dict({"nodes": {"a": {}, "b": {}, "c": {"requires": [{"any": ["a", "b"]}]}}})
    d = diff(old, new)
    assert d.changed == {"c"} and d.edges_added == {("b", "c")}


@pytest.mark.parametrize("path", sorted(EXAMPLES.glob("*.yml")))
def test_examples_load(path, capsys):
    assert main(["spof", str(path)]) == 0


def test_telemetry_lab_example_matches_the_lab_fabric():
    """Two spines, each linked to both leaves (gnmi-telemetry-lab's topology.clab.yml)."""
    t = load(EXAMPLES / "telemetry-lab.yml")
    for spine in ("spine1", "spine2"):
        one = impact(t, [spine])
        assert one.collateral == set()  # no single spine is a SPOF...
        assert one.single_path == {"leaf1", "leaf2"}  # ...but each leaf is down to its last spine
    both = impact(t, ["spine1", "spine2"]).collateral
    assert {"leaf1", "leaf2", "host1", "host2", "client1", "client2", "host1-to-host2"} <= both
    assert impact(t, ["leaf1"]).collateral == {"client1", "host1", "client1-to-client2", "host1-to-host2"}
