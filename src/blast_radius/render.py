"""Text, JSON and Mermaid output."""

from __future__ import annotations

import json
import re

from .engine import Explanation, Impact, Ranked, SharedFate
from .model import Topology


def _mermaid_ids(node_ids: list[str]) -> dict[str, str]:
    """A unique Mermaid id per node: the node id with unsafe characters made `_`.

    Ids that are already safe keep themselves. If two others clean up to the same
    id (`a-b` and `a.b`, or `a-b` next to a real `a_b`), they get `_2`, `_3`, ...
    in name order, so the output is the same on every run.
    """
    ids = {n: n for n in node_ids if re.fullmatch(r"[A-Za-z0-9_]+", n)}
    used = set(ids.values())
    for n in sorted(set(node_ids) - ids.keys()):
        base = re.sub(r"[^A-Za-z0-9_]", "_", n)
        mid, i = base, 2
        while mid in used:
            mid, i = f"{base}_{i}", i + 1
        ids[n] = mid
        used.add(mid)
    return ids


def _label(text: str) -> str:
    return text.replace('"', "#quot;")


def mermaid(topo: Topology, result: Impact | None = None, only_affected: bool = True) -> str:
    """Dependency graph (parent --> child). Dashed edges are redundant paths."""
    if result and only_affected:
        keep = set(result.down) | set(result.degraded)
        keep |= {p for n in keep for p in topo.parents(n)}
    else:
        keep = set(topo.nodes)

    mid = _mermaid_ids(list(topo.nodes))  # from every node, so ids don't depend on what is drawn
    lines = ["flowchart TD"]
    for n in topo.order:
        if n in keep:
            node = topo.nodes[n]
            lines.append(f'  {mid[n]}["{_label(n)}<br/><small>{_label(str(node.kind))}</small>"]')
    for n in topo.order:
        if n not in keep:
            continue
        for group in topo.nodes[n].requires:
            arrow = "-.->" if group.redundant else "-->"
            for p in group.members:
                if p in keep:
                    lines.append(f"  {mid[p]} {arrow} {mid[n]}")
    if result:
        lines += [
            "  classDef failed fill:#7f1d1d,color:#fff,stroke:#450a0a",
            "  classDef down fill:#fecaca,stroke:#b91c1c,color:#450a0a",
            "  classDef degraded fill:#fef3c7,stroke:#b45309,color:#451a03",
        ]
        for cls, members in (("failed", result.failed), ("down", result.collateral), ("degraded", result.degraded)):
            ids = [mid[n] for n in sorted(members) if n in keep]
            if ids:
                lines.append(f"  class {','.join(ids)} {cls}")
    return "\n".join(lines)


def impact_text(topo: Topology, r: Impact) -> str:
    out = [
        f"Failing {', '.join(sorted(r.failed))} takes down {len(r.collateral)} other node(s) "
        f"(weight {r.weight(topo)} of {topo.total_weight})."
    ]
    if r.collateral:
        out.append("\nDown:")
        for n in sorted(r.collateral, key=lambda n: (topo.nodes[n].site or "", n)):
            node = topo.nodes[n]
            site = f" [{node.site}]" if node.site else ""
            out.append(f"  {n}{site}  ({node.kind})  via {' -> '.join(r.chain(n))}")
    if r.degraded:
        out.append("\nStill up, redundancy reduced:")
        for n in sorted(r.degraded):
            parts = [f"{alive}/{len(g.members)} of [{', '.join(g.members)}]" for g, alive in r.degraded[n]]
            flag = "  <- LAST PATH" if n in r.single_path else ""
            out.append(f"  {n}: {'; '.join(parts)}{flag}")
    return "\n".join(out)


def impact_json(topo: Topology, r: Impact) -> str:
    return json.dumps(
        {
            "failed": sorted(r.failed),
            "down": sorted(r.collateral),
            "weight": r.weight(topo),
            "total_weight": topo.total_weight,
            "chains": {n: r.chain(n) for n in sorted(r.collateral)},
            "degraded": {
                n: [{"group": list(g.members), "alive": alive} for g, alive in groups]
                for n, groups in sorted(r.degraded.items())
            },
            "single_path": sorted(r.single_path),
        },
        indent=2,
    )


def explain_text(e: Explanation, observed: int) -> str:
    out = [f"{observed} node(s) reported down -> {len(e.roots)} root cause(s): {', '.join(e.roots) or 'none'}"]
    by_root: dict[str, list[str]] = {}
    for n, root in e.explained.items():
        by_root.setdefault(root, []).append(n)
    for root in e.roots:
        children = sorted(by_root.get(root, []))
        out.append(f"  {root}: explains {len(children)}" + (f" ({', '.join(children)})" if children else ""))
    if e.predicted_not_observed:
        out.append(
            f"\nPredicted down but not reported ({len(e.predicted_not_observed)}): "
            f"{', '.join(sorted(e.predicted_not_observed))}\n"
            "  -> missing alerts, a monitoring gap, or a stale dependency in the topology"
        )
    return "\n".join(out)


def explain_json(e: Explanation) -> str:
    return json.dumps(
        {
            "roots": e.roots,
            "explained": dict(sorted(e.explained.items())),
            "predicted_not_observed": sorted(e.predicted_not_observed),
        },  # fmt: skip
        indent=2,
    )


def spof_text(topo: Topology, ranked: list[Ranked]) -> str:
    if not ranked:
        return "No single points of failure: every single failure is absorbed by redundancy."
    width = max(len(r.node) for r in ranked)
    out = [f"{'node':<{width}}  {'kind':<10}  weight  nodes down"]
    for r in ranked:
        out.append(f"{r.node:<{width}}  {topo.nodes[r.node].kind:<10}  {r.weight:>6}  {r.down:>10}")
    return "\n".join(out)


def shared_fate_text(topo: Topology, fates: list[SharedFate]) -> str:
    if not fates:
        return "No redundant groups protect anything."
    out = []
    for f in fates:
        w = sum(topo.nodes[n].weight for n in f.protects)
        out.append(f"[{', '.join(f.members)}] protects {len(f.protects)} node(s), weight {w}")
        out.append(f"  if they share a fate (conduit, power, upstream): {', '.join(sorted(f.protects))}")
    return "\n".join(out)
