"""Structural audit of release inputs. Does not require a model or the worked plans."""
from collections import Counter

from .evidence import requests


def inspect(archive):
    rows = archive.tables
    clients = requests(archive.root)
    samples = requests(archive.root, True)
    cases = {r.case_id: r for r in clients + samples}
    if len(cases) != len(clients) + len(samples):
        raise ValueError("Sample and scored case IDs overlap")
    if set(archive.by_case) - {None} != set(cases):
        raise ValueError("Case/scope ID coverage mismatch")
    if set(archive.briefs) != {r.campaign_id for r in cases.values()}:
        raise ValueError("Brief coverage mismatch")
    delivery_ids = {r["delivery_id"] for r in rows["delivery_report"]}
    pairs = Counter((r["scope_id"], r["ad_id"]) for r in rows["delivery_report"])
    for name, index in archive.by_delivery.items():
        if index.keys() - delivery_ids:
            raise ValueError(f"Orphan {name} records")
    if archive.limits.keys() - pairs.keys():
        raise ValueError("Limit without delivery")
    if archive.by_scope.keys() - archive.scopes.keys():
        raise ValueError("Delivery without scope")
    for d in rows["delivery_report"]:
        peer = archive.ads[d["ad_id"]]["ad_source"] == "peer"
        if peer != (archive.scopes[d["scope_id"]]["case_id"] is None):
            raise ValueError(f"Owner mismatch for {d['delivery_id']}")
    for req in cases.values():
        packet = archive.packet(req)
        if set(packet.references) - packet.source_ids():
            raise ValueError(f"Unresolved named reference in {req.case_id}")
    assets = {p for ad in archive.ads for p in archive.media(ad)}
    return {
        "scored": len(clients), "samples": len(samples), "briefs": len(archive.briefs),
        "objectives": dict(Counter(r.objective for r in clients)),
        "assets": dict(Counter(p.suffix for p in sorted(assets))),
        "galleries": sum(len(archive.media(ad)) > 1 for ad in archive.ads),
        "multi_delivery_placements": sum(n > 1 for n in pairs.values()),
        "comparisons": len({r["comparison_id"] for r in rows["ab_tests"]}),
        "empty_scopes": sorted(archive.scopes.keys() - archive.by_scope.keys()),
        "tables": {t: {"rows": len(records), "columns": [c["name"] for c in archive.schema[t]]}
                   for t, records in rows.items()},
    }
