"""blast: what breaks if this fails?

blast impact  topology.yml hub-dx-1 hub-vpn       # what goes down, what loses redundancy
blast explain topology.yml --down a,b,c,d          # collapse many down nodes into root causes
blast spof    topology.yml                         # single points of failure, worst first
blast shared  topology.yml                         # what each redundant group protects
blast pairs   topology.yml --kind circuit          # N-2: pairs worse together than apart
blast diff    old.yml new.yml --max-removed 10     # snapshot delta guard (exit 1 = reject)
blast render  topology.yml --fail X > graph.mmd    # Mermaid diagram of the impact

Exit codes: 0 ok, 1 `diff` rejected the new snapshot, 2 bad input (unreadable or
malformed topology, unknown node, bad arguments).
"""

from __future__ import annotations

import argparse
import sys

import yaml

from . import __version__, render
from .diff import diff, guard
from .engine import explain, impact, shared_fate, single_points_of_failure, worst_pairs
from .model import TopologyError, load


def _split(values: list[str]) -> list[str]:
    return [v for item in values for v in item.split(",") if v]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="blast", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--version", action="version", version=f"blast-radius {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    fmt = argparse.ArgumentParser(add_help=False)
    fmt.add_argument("--format", choices=["text", "json"], default="text")

    p = sub.add_parser("impact", parents=[fmt], help="impact of failing one or more nodes")
    p.add_argument("topology")
    p.add_argument("failed", nargs="+")

    p = sub.add_parser("explain", parents=[fmt], help="root causes for a set of down nodes")
    p.add_argument("topology")
    p.add_argument("--down", nargs="+", required=True, help="node ids, space or comma separated")

    p = sub.add_parser("spof", help="single points of failure")
    p.add_argument("topology")
    p.add_argument("--kind", action="append", help="only consider these node kinds")
    p.add_argument("--top", type=int, default=20)

    p = sub.add_parser("shared", help="what each redundant group protects")
    p.add_argument("topology")

    p = sub.add_parser("pairs", help="N-2: failure pairs worse together than apart")
    p.add_argument("topology")
    p.add_argument("--kind", action="append", help="candidate node kinds (default: all nodes with dependents)")
    p.add_argument("--top", type=int, default=10)

    p = sub.add_parser("diff", help="compare snapshots; exit 1 if the guard rejects the new one")
    p.add_argument("old")
    p.add_argument("new")
    p.add_argument("--max-removed", type=float, default=10.0, help="max %% of nodes removed (default 10)")
    p.add_argument("--max-edges-removed", type=float, default=15.0, help="max %% of dependencies removed")
    p.add_argument("--protect", action="append", default=[], help="node kind that must never disappear")

    p = sub.add_parser("render", help="Mermaid diagram")
    p.add_argument("topology")
    p.add_argument("--fail", nargs="*", default=[])
    p.add_argument("--all", action="store_true", help="draw the whole topology, not just the affected part")

    args = ap.parse_args(argv)
    try:
        return _run(args)
    except KeyError as err:  # str() of a KeyError would quote the message
        print(f"blast: {err.args[0]}", file=sys.stderr)
    except yaml.YAMLError as err:  # multi-line, with the file, line and column; keep it on one line
        print(f"blast: invalid YAML: {' '.join(line.strip() for line in str(err).splitlines())}", file=sys.stderr)
    except (TopologyError, OSError) as err:
        print(f"blast: {err}", file=sys.stderr)
    return 2


def _run(args: argparse.Namespace) -> int:
    if args.cmd == "diff":
        old, new = load(args.old), load(args.new)
        d = diff(old, new)
        g = guard(old, new, args.max_removed, args.max_edges_removed, frozenset(args.protect))
        print(f"+{len(d.added)} -{len(d.removed)} ~{len(d.changed)} nodes, "
              f"+{len(d.edges_added)} -{len(d.edges_removed)} dependencies")  # fmt: skip
        for label, items in (("added", d.added), ("removed", d.removed), ("changed", d.changed)):
            if items:
                print(f"  {label}: {', '.join(sorted(items))}")
        print("ACCEPT" if g.ok else "REJECT: " + "; ".join(g.problems))
        return 0 if g.ok else 1

    topo = load(args.topology)

    if args.cmd == "impact":
        r = impact(topo, _split(args.failed))
        print(render.impact_json(topo, r) if args.format == "json" else render.impact_text(topo, r))
    elif args.cmd == "explain":
        down = _split(args.down)
        e = explain(topo, down)
        print(render.explain_json(e) if args.format == "json" else render.explain_text(e, len(set(down))))
    elif args.cmd == "spof":
        ranked = single_points_of_failure(topo, set(args.kind) if args.kind else None)
        print(render.spof_text(topo, ranked[: args.top]))
    elif args.cmd == "shared":
        print(render.shared_fate_text(topo, shared_fate(topo)))
    elif args.cmd == "pairs":
        candidates = [n for n, node in topo.nodes.items()
                      if topo.children[n] and (not args.kind or node.kind in args.kind)]  # fmt: skip
        pairs = worst_pairs(topo, candidates, args.top)
        if not pairs:
            print("No failure pair is worse together than apart.")
        for (a, b), w in pairs:
            print(f"{a} + {b}: extra weight {w} lost beyond either failing alone")
    elif args.cmd == "render":
        r = impact(topo, _split(args.fail)) if args.fail else None
        print(render.mermaid(topo, r, only_affected=not args.all))
    return 0


if __name__ == "__main__":
    sys.exit(main())
