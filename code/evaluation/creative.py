"""Check that cited cues belong to the booked creative and the reported playback."""
from hashlib import sha256
import re


def intervals(d):
    # Verify the union independently of the production segment extractor.
    pieces = sorted((s["segment_start_ms"], s["segment_end_ms"]) for s in d.segments)
    spans = []
    for lo, hi in pieces:
        if spans and lo <= spans[-1][1]:
            spans[-1][1] = max(hi, spans[-1][1])
        else:
            spans.append([lo, hi])
    return spans


def check_creative(packet, plan, row, archive):
    issues = []
    q = packet.request.question
    by_id = {d.delivery_id: d for d in packet.deliveries}
    records = {x["delivery_id"]: x for x in row["creative_recommendations_json"] if "delivery_id" in x}
    booked = {(x["ad_variant_id"], x["scope"]["scope_id"]) for x in row["allocations_json"]}
    cited = {x["source_id"] for x in row["evidence_refs_json"]}
    for d in packet.deliveries:
        if (d.assignments or d.key in booked) and d.delivery_id not in records:
            issues.append("missing delivery creative")
    for identifier, item in records.items():
        d = by_id.get(identifier)
        if not d or d.key != (item["ad_variant_id"], item["scope_id"]):
            issues.append("creative placement mismatch")
            continue
        if d.ad["cta"] != item["cta"] or d.scope["language"] != item["audience_language"]:
            issues.append("wrong CTA or audience language")
        spans = intervals(d)
        if item["windows_ms"] != spans:
            issues.append("wrong playback coverage")
        segments = {s["segment_report_id"]: s for s in d.segments}
        for entry in item["segment_engagement"]:
            source = segments.get(entry["source_id"])
            if not source or entry["source_id"] not in cited:
                issues.append("unlinked video segment")
                continue
            n, count = source["cta_clicks"], source["playbacks_at_start"]
            expected = round(n * 100 / count, 4) if n is not None and count else None
            if (entry["interval_ms"] != [source["segment_start_ms"], source["segment_end_ms"]] or
                    entry["clicks_per_100"] != expected or entry["cta_clicks"] != n or
                    entry["playbacks_at_start"] != count):
                issues.append("wrong video segment")
        gate = plan.get("clearance", {}).get(identifier)
        if not gate:
            continue
        cue = gate["observation"]
        hashes = [sha256(p.read_bytes()).hexdigest() for p in archive.media(d.key[0])]
        if hashes != cue.get("assets", []) or spans != cue.get("windows", []):
            issues.append("unverified media or order")
        if (cue["detail"] not in item["reference"] or (d.ad["ad_copy"] or "") not in item["reference"]
                or gate["source"] not in cited):
            issues.append("missing creative evidence")
        if spans:
            times = re.findall(r"(\d+):(\d+)\.(\d{3})", cue["detail"])
            if not times or any(not any(a <= int(m)*60000 + int(s)*1000 + int(ms) < b
                                        for a, b in spans) for m, s, ms in times):
                issues.append("cue outside playback")
        if d.key not in booked:
            continue
        terms = q + " " + (d.limit["reason"] if d.limit else "")
        if "caption-only placement" in terms and (hashes or d.ad["cta"] != "Install Now"
                                                 or "pickup time" not in d.ad["ad_copy"]):
            issues.append("caption-only violation")
        if "maximum 4-second" in terms and (not spans or sum(b-a for a, b in spans) > 4000):
            issues.append("duration violation")
        if "top 76%" in terms and "top 76%" not in item["proposed_change"]:
            issues.append("missing signed crop")
        if "storefront image must run in full" in terms and cue["tag"] == "storefront":
            issues.append("address conflict")
    tests = [t for t in row["comparisons_json"] if t["status"] == "proposed"]
    if len(tests) != int(plan.get("experiment") is not None):
        issues.append("proposed test coverage")
    for test in tests:
        key = test["ad_variant_id"], test["scope_id"]
        base = next((d for d in packet.deliveries if d.key == key and d.scope["eligible"]), None)
        if not base:
            issues.append("invalid test placement")
            continue
        second = re.search(r"second variant.*shared cap covers ad_\d+ and (ad_\d+)", q)
        if second and second[1] != key[0]:
            issues.append("wrong second variant")
        if not plan.get("clearance"):
            continue
        if key not in booked or test.get("control_cta") != base.ad["cta"]:
            issues.append("test conflicts with approval")
        treatment = test.get("treatment_copy", "")
        if "rollout-ready creative" in q:
            if not treatment.startswith(base.ad["ad_copy"].rstrip() + " ") or treatment.strip() == base.ad["ad_copy"].strip():
                issues.append("test removes approved copy")
        if base.limit and "caption-only placement" in base.limit["reason"]:
            if ("pickup time" not in treatment or "no attached media" not in test["held_fixed"]
                    or treatment == base.ad["ad_copy"]):
                issues.append("caption-only test mismatch")
        if base.limit and "top 76%" in base.limit["reason"]:
            if not any(d.scope["eligible"] and d.ad["ad_id"] == test.get("treatment_ad_variant_id")
                       and d.ad["ad_copy"] == treatment and d.ad["cta"] == base.ad["cta"]
                       for d in packet.deliveries):
                issues.append("modified locked caption")
    return issues
