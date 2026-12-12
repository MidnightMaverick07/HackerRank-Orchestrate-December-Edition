"""Checks on the actual client-facing record, after rendering."""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal


def check_row(packet, plan, row):
    errors = []
    sources = {ref["source_id"] for ref in row["evidence_refs_json"] if ref["detail"]}
    req = packet.request
    if not sources <= packet.source_ids() or not {req.case_id, req.campaign_id, *packet.references} <= sources:
        errors.append("evidence coverage")
    if (row["case_id"] != req.case_id or row["allocations_json"] != plan["allocations"]
            or row["unallocated_budget_usd"] != plan["unallocated_budget_usd"] or not row["rationale"].strip()):
        errors.append("decision changed during rendering")
    membership = defaultdict(set)
    for d in packet.deliveries:
        for a in d.assignments:
            membership[a["comparison_id"]].add(a["arm_id"])
    metrics = {m["delivery_id"]: m for m in row["decision_metrics_json"]}
    if set(metrics) != {d.delivery_id for d in packet.deliveries}:
        errors.append("metric coverage")
    for m in plan["metrics"]:
        rendered = metrics.get(m["delivery_id"], {})
        for field in ("primary", "secondary"):
            if any(rendered.get(field, {}).get(k) != v for k, v in m[field].items()):
                errors.append("changed " + field)
        if any(key and key not in sources for key in
               (m["delivery_id"], m["outcome_report_id"], m["secondary"].get("report_id"))):
            errors.append("missing metric source")
    seen = set()
    for test in row["comparisons_json"]:
        if any(not test[k] or not all(isinstance(v, str) and v.strip() for v in test[k])
               for k in ("arms", "varied", "held_fixed")):
            errors.append("comparison controls")
        key = test["comparison_id"]
        if test["status"] == "analyzed":
            if key in seen or key not in sources or set(test["arms"]) != membership.get(key) or not test["finding"]:
                errors.append("assignment mismatch")
            seen.add(key)
        elif test["status"] == "proposed":
            if key is not None or not test["decision_rule"] or len(test["arms"]) != 2:
                errors.append("test design")
            for slot in [test, *test.get("alternatives", [])]:
                if "estimated_cost_usd" not in slot:
                    continue
                cost = Decimal(str(slot["estimated_cost_usd"]))
                balance = Decimal(str(row["unallocated_budget_usd"]))
                if slot.get("media_per_arm_usd") is not None:
                    if cost != Decimal(str(slot["media_per_arm_usd"])) * 2 + Decimal(str(slot["setup_usd"])):
                        errors.append("test arithmetic")
                if slot["available_for_test_usd"] != balance or slot["fits_budget"] != (cost <= balance):
                    errors.append("test balance")
                if "start_date" in slot:
                    n, daily = slot["minimum_per_arm"], slot["daily_per_arm"]
                    days = (n + daily - 1) // daily
                    ready = date.fromisoformat(slot["start_date"]) + timedelta(days=days+slot["reporting_days"])
                    fits = ready <= date.fromisoformat(slot["result_deadline"])
                    if (slot["fits_deadline"] != fits or slot["earliest_result_if_enrolled"] != ready.isoformat()
                            or slot["feasible"] != (fits and n <= slot["available_per_arm"] and cost <= balance)):
                        errors.append("test schedule")
        else:
            errors.append("comparison status")
    if seen != membership.keys():
        errors.append("missing assigned test")
    for item in row["creative_recommendations_json"]:
        if item["ad_variant_id"] and item["ad_variant_id"] not in sources:
            errors.append("missing creative source")
    return errors


def reports(folder, rows, errors):
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "evaluation.md").open("x", encoding="utf-8") as stream:
        stream.write("# Automated campaign review\n\nChecks cover cutoff-linked citations, reported metrics, "
                     "assignment IDs, media hashes, playback intervals, test arithmetic, funded eligibility, spending constraints and objective value. "
                     "Signed contribution rates are checked separately. The value check shares creative decisions and cohort bounds.\n\n"
                     "| Case | Automated verdict | Sources | Metrics | Comparisons | Unallocated USD |\n"
                     "|---|---|---:|---:|---:|---:|\n")
        for row in rows:
            key = row["case_id"]
            verdict = "FAIL " + ", ".join(errors[key]) if key in errors else "PASS"
            stream.write(f"| {key} | {verdict} | {len(row['evidence_refs_json'])} | "
                         f"{len(row['decision_metrics_json'])} | {len(row['comparisons_json'])} | "
                         f"{row['unallocated_budget_usd']:.2f} |\n")
    with (folder / "usage_report.md").open("x", encoding="utf-8") as stream:
        stream.write(f"# Runtime usage\n\nThis run processed {len(rows)} scored requests using local Python, "
                     "SQLite, a numerical optimizer and precomputed asset annotations. "
                     "Development and annotation work is outside the inference run.\n\n"
                     "No model provider or model was invoked. Model calls, input tokens, output tokens, "
                     "total tokens and average tokens per request were all zero. "
                     "Estimated model cost was $0.00 total and $0.00 per request.\n")
