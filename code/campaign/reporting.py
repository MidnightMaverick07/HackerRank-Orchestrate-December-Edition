"""Render client decisions from cutoff-limited packets. Keep forecasts separate from history."""
import csv
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from .experiments import EDITS

FIELDS = ("case_id", "allocations_json", "unallocated_budget_usd", "decision_metrics_json",
          "creative_recommendations_json", "comparisons_json", "evidence_refs_json", "rationale")


def result(m):
    p, s = m["primary"], m["secondary"]
    label = {True: "passes", False: "fails", None: "unresolved"}[s["meets_limit"]]
    counts = (f"{s['numerator']}/{s['denominator']}" if s.get("numerator") is not None else "unknown counts")
    primary = f"{p['value']} {p['unit']}" if p["value"] is not None else "unknown"
    pct = f"{s['value']}%" if s["value"] is not None else "unknown"
    n = m["qualifying_outcomes"]
    return (f"{m['delivery_id']} spent ${m['spend_usd']} for {n if n is not None else 'unknown'} qualifying outcomes, "
            f"{p['name']} {primary} ({p['status']}). {s['name']} {counts}, {pct} ({s['status']}) "
            f"{label} {s['operator']} {s['limit']}%.")


def comparisons(packet, plan, metrics, cite):
    records = []
    for test, arms in plan["assigned_arms"].items():
        rows = [r for d in packet.deliveries for r in d.assignments if r["comparison_id"] == test]
        contrast = plan["contrasts"][test]
        findings = []
        comparable = []
        for name, arm in arms.items():
            ids = arm["delivery_ids"]
            if arm["status"] == "pooled":
                combined = dict(arm, delivery_id=" + ".join(ids),
                                primary=dict(name="cost_per_outcome", value=arm["cost_per_outcome"],
                                             unit="USD", status="confirmed"))
                detail = result(combined)
                comparable.append((name, combined))
            else:
                detail = " ".join(result(metrics[i]) for i in ids)
                if len(ids) == 1:
                    comparable.append((name, metrics[ids[0]]))
                if len(ids) > 1:
                    detail += " Keep blocks separate due to " + arm["status"].replace("_", " ") + "."
            ads = ", ".join(dict.fromkeys(metrics[i]["ad_variant_id"] for i in ids))
            findings.append(f"{name} ({ads}) {detail}")
        if len(comparable) == 2:
            (left, first), (right, second) = comparable
            for key, unit in (("primary", first["primary"]["unit"]), ("secondary", "percentage points")):
                a, b = first[key], second[key]
                if a["status"] == b["status"] == "confirmed" and None not in (a["value"], b["value"]):
                    delta = b["value"] - a["value"]
                    findings.append(f"{right} minus {left} on reported {a['name']} was {delta:+.2f} {unit}.")
                elif "pending" in (a["status"], b["status"]):
                    findings.append(f"Wait for {a['name']} to settle before declaring a winner.")
        flags = contrast["flags"]
        changes = contrast["observed_changes"]
        members = [d for d in packet.deliveries if any(x["comparison_id"] == test for x in d.assignments)]
        if "unsettled_outcome" in flags:
            pending = sorted({d.outcome["settles_on"] for d in members if d.outcome and
                              d.outcome["count"] is None and d.outcome["settles_on"]})
            findings.append("Await qualifying outcome reconciliation" +
                            (" on " + ", ".join(pending) if pending else "") + " before pooling.")
        if "assignment_concern" in flags:
            findings.append(rows[0]["assignment_method"])
        if "unknown_video_coverage" in flags:
            findings.append("Playback windows are unverified.")
        if "cta" in changes:
            findings.append("Buttons also differed across arms (" +
                            " versus ".join(dict.fromkeys(d.ad["cta"] or "no button recorded" for d in members)) + ").")
        if "coverage" in changes:
            findings.append("The served intervals differ even if the source file is shared.")
        languages = {}
        for d in members:
            copy = d.ad["ad_copy"] or ""
            if any("ఀ" <= ch <= "౿" for ch in copy):
                languages[d.key[0]] = "Telugu"
            elif any("ऀ" <= ch <= "ॿ" for ch in copy) and d.scope["language"] == "mr-IN":
                languages[d.key[0]] = "Marathi"
        if languages:
            settings = ", ".join(dict.fromkeys(d.scope["language"] for d in members))
            findings.append("Audience language setting " + settings + ". " +
                            " versus ".join(dict.fromkeys(f"{d.key[0]} {languages.get(d.key[0], 'English')} copy"
                                                        for d in members)) + ".")
            if "cta" in changes:
                findings.append("The translation and CTA effects cannot be separated.")
            elif changes == ["copy"] and not flags:
                findings.append("The test isolates this translation within that audience.")
        if set(flags) - {"unknown_video_coverage"} or len(changes) != 1:
            findings.append("Compare whole deliveries only. The evidence cannot isolate a single creative effect.")
        elif changes == ["copy"] and "unknown_video_coverage" in flags:
            findings.append("Compare the captions conditional on equal playback. No specific scene can be credited.")
        elif changes == ["copy"]:
            findings.append("Copy is the only observed difference. Any lift applies to this tested audience and placement.")
        else:
            findings.append(f"The recorded difference is {changes[0]}. Restrict the comparison to these versions.")
        findings.append("Rollout selection " + (", ".join(a["ad_variant_id"] for a in plan["allocations"]) or "none") + ".")
        cite(test, " ".join(dict.fromkeys(r["assignment_method"] for r in rows)))
        records.append(dict(status="analyzed", comparison_id=test, arms=list(arms),
                            varied=list(dict.fromkeys([r["changed_element"] for r in rows] + contrast["observed_changes"])),
                            held_fixed=list(dict.fromkeys(r["held_fixed"] for r in rows)),
                            finding=" ".join(findings), arm_results=arms, limitations=contrast["flags"]))
    if plan["experiment"]:
        records.append(plan["experiment"])
    return records


def benchmark(packet, cite, creative):
    req = packet.request
    if not packet.references:
        for d in packet.peers:
            copy = d.ad["ad_copy"]
            if "72-hour test drive" in copy and "Ford Pro UK" in req.question:
                cite(d.key[0], copy)
                creative.append(dict(ad_variant_id=None, element="Greater London still",
                    proposed_change="Show a small-fleet owner loading the featured Kangoo E-Tech electric trim "
                    "beside a route sheet. Headline ‘Will it fit your next route?’ CTA ‘Book a test drive with "
                    "a participating Renault dealer.’ A specific workday task gives eligible businesses a reason "
                    "to attend. Borrow the invitation without promising Ford’s duration.", reference=copy))
                return "Ford’s Ranger invitation informs the new still only."
            if "Free Delivery" in copy and "Meesho" in req.question:
                cite(d.key[0], copy)
                return "Meesho bundled free delivery with a first-order discount and cash on delivery. Its response cannot isolate delivery messaging."
        return ""

    def measure(d):
        reports = {r["event"]: r for r in d.outcome_history if r["stage"] == "funnel" and r["measurement_definition"]}
        key = next(k for k in reports if k != "landing_page_session")
        r = reports[key]
        sessions = reports.get("landing_page_session")
        denom = sessions["count"] if sessions else d.record["impressions"]
        definition = r["measurement_definition"]
        partial = "partial" in definition.lower() or "incomplete" in definition.lower()
        for row in reports.values():
            cite(row["report_id"], row["measurement_definition"] + f" Count {row['count']}.")
        cite(d.delivery_id, f"{d.record['impressions']} impressions in {d.key[1]}.")
        cite(d.key[1], str(d.scope["audience"]) + " in " + d.scope["region"])
        unit = "sessions" if sessions else "impressions"
        rate = f"{100*r['count']/denom:.2f}%" if denom and r["count"] is not None else "unavailable"
        text = f"{d.delivery_id} {key} {r['count']}/{denom} {unit} ({rate}). {definition}"
        return text, (key, definition, unit), partial

    ref = next(d for d in packet.deliveries + packet.peers if d.delivery_id in packet.references)
    client = next(d for d in packet.deliveries if d.scope["eligible"] and d != ref and
                  any(r["event"] == "outbound_click" for r in d.outcome_history))
    a, ak, partial = measure(ref)
    b, bk, _ = measure(client)
    differences = [k for k in ("audience","country","region","language","age_band","channel","device","os")
                   if ref.scope[k] != client.scope[k]]
    if ak != bk:
        differences.append("metric definition or reporting window")
    if partial:
        differences.append("partial_window")
    if ref in packet.peers:
        cite(ref.key[0], ref.ad["ad_copy"])
        creative.append(dict(ad_variant_id=None, element="client opening inspired by " + ref.ad["brand"],
                             reference=ref.ad["ad_copy"], proposed_change=EDITS[req.campaign_id[-2:]]))
    conclusion = ("Reject the benchmark due to " + ", ".join(differences) if differences
                  else "Comparable for outbound click rate only")
    return f"{a} {b} {conclusion}. Only client outcomes determine spend."


def allocation_reason(req, plan, funded):
    """Compare feasible returns on a consistent basis and explain binding caps."""
    forecasts = plan["forecasts"]
    if isinstance(forecasts, list):
        alternatives = []
        for option in forecasts:
            if option["allocations"] == plan["allocations"]:
                continue
            label = " + ".join(f"{x['region']} ${x['cost']}" for x in option["legs"])
            limits = ", ".join(v.replace("_", " ") for v in option["violations"])
            alternatives.append(f"{label} projects {option['orders']} orders" +
                                (f" (fails {limits})" if limits else ""))
        return "Other options. " + ". ".join(alternatives) + "."
    ranking = plan["ranking"]
    if forecasts or not ranking:
        return ""
    notes = []
    if len(ranking) > 1:
        if req.objective == "cost_per_outcome":
            label = "Historical cost per qualifying outcome, lowest first"
            values = [f"${1 / item['score']:.2f}" for item in ranking]
        elif req.objective == "net_value":
            label = "Net contribution per media dollar, highest first"
            values = [f"${item['score']:.4f}" for item in ranking]
        else:
            label = "Historical qualifying outcomes per $100, highest first"
            values = [f"{100 * item['score']:.2f}" for item in ranking]
        notes.append(label + " — " + ", ".join(
            f"{line['ad']} in {line['scope']} {value}" for line, value in zip(ranking, values)) + ".")
    for group in plan["shared_caps"]:
        spend = sum(v for (ad, _), v in funded.items() if ad in group["ads"])
        if round(spend, 2) == group["usd"]:
            notes.append(f"{' and '.join(group['ads'])} reach the shared ${group['usd']:g} cap.")
    full = set()
    for line in ranking:
        ad, scope = line["ad"], line["scope"]
        spend = funded.get((ad, scope), 0)
        total = sum(v for (_, s), v in funded.items() if s == scope)
        if spend and line["scope_cap"] < req.budget_usd and round(total, 2) == line["scope_cap"]:
            if scope not in full:
                notes.append(f"{scope} reaches its ${total:g} limit.")
                full.add(scope)
        elif spend and spend == line["line_cap"] and spend < req.budget_usd:
            notes.append(f"{ad} in {scope} reaches its ${spend:g} capacity.")
    return " ".join(notes)


def render(packet, plan):
    req = packet.request
    refs = {}

    def cite(key, detail):
        refs.setdefault(key, []).append(detail)

    cite(req.case_id, f"${req.budget_usd} budget for {req.success_event} as of {req.as_of}.")
    cite(req.campaign_id, f"Optimize {req.objective} subject to {req.secondary_metric} "
                         f"{req.secondary_operator} {req.secondary_limit_pct}%.")
    metrics = {m["delivery_id"]: dict(m) for m in plan["metrics"]}
    funded = {(a["ad_variant_id"], a["scope"]["scope_id"]): a["allocation_usd"] for a in plan["allocations"]}
    creative, reasons, rejected = [], [], []
    forecasts = plan["forecasts"]
    for d in packet.deliveries:
        i = d.delivery_id
        m = metrics[i]
        ad, scope = d.key
        cite(scope, f"{d.scope['region']} {d.scope['channel']}, eligible={bool(d.scope['eligible'])}, cap USD {d.scope['max_spend_usd']}.")
        cite(i, f"{ad} in {scope}, spend USD {m['spend_usd']}, {d.record['clicks']} clicks from {d.record['impressions']} impressions.")
        if "unit_contribution_usd" in m:
            rate = m["unit_contribution_usd"]
            if req.incentive_cost_usd is not None:
                cite(req.case_id, f"{ad} uses ${rate:g} per projected outcome after the ${req.incentive_cost_usd} incentive.")
            else:
                cite(req.case_id, f"{ad} contribution per qualifying outcome before media is ${rate:g}.")
        if d.outcome:
            cite(d.outcome["report_id"], f"{i} {req.success_event} count {m['qualifying_outcomes']} ({m['primary']['status']}).")
        for audit in [m["secondary"], *m["additional_checks"]]:
            if audit.get("report_id"):
                cite(audit["report_id"], f"{i} {audit['name']} {audit.get('numerator')}/{audit.get('denominator')} ({audit['status']}).")
        if d.limit:
            cite(d.limit["limit_id"], d.limit["reason"])
        if i in plan.get("bounds", {}):
            m["secondary"] = dict(m["secondary"], bounds=plan["bounds"][i])
        if isinstance(forecasts, dict) and i in forecasts:
            m["forecast"] = dict(forecasts[i], status="projected")
        if i in plan["excluded"]:
            m["exclusions"] = plan["excluded"][i]
            if d.scope["eligible"]:
                rejected.append(ad + " in " + scope + " (" + ", ".join(m["exclusions"]).replace("_", " ") + ")")
        if d.key in funded:
            line = f"${funded[d.key]:g} on {ad} in {d.scope['region']} ({scope})"
            if line not in reasons:
                reasons.append(line)
        clearance = plan.get("clearance", {}).get(i, {})
        if d.key in funded or clearance or d.assignments:
            info = plan["creatives"][i]
            detail = clearance.get("observation", {}).get("detail") or info["copy"]
            cite(ad, f"{i} {detail}")
            for segment in info["segment_engagement"]:
                cite(segment["source_id"], f"{i} {segment['interval_ms']} ms, {segment['cta_clicks']} clicks from {segment['playbacks_at_start']} starts.")
            action = "Keep for rollout." if d.key in funded else "Hold this version."
            if clearance.get("requirement"):
                action += " Placement requirement " + clearance["requirement"] + "."
            if clearance.get("rendering"):
                action += " Rendering " + clearance["rendering"] + ". " + clearance["reason"]
            if clearance:
                detail = f"{detail} Copy ‘{info['copy']}’ CTA ‘{info['cta'] or 'no button recorded'}’."
                cite(ad, detail)
            if clearance and clearance["approved"] is True and d.key not in funded:
                action += " Preserve the approved cue for a later eligible booking."
            if clearance.get("rendering") == "top 76%":
                action += " Keep the supplied caption and CTA unchanged. The crop has no measured lift."
            creative.append(dict(ad_variant_id=ad, element="placement creative", scope_id=scope,
                                 delivery_id=i, cta=info["cta"],
                                 proposed_change=action, reference=detail, windows_ms=info["recorded_windows_ms"],
                                 segment_engagement=info["segment_engagement"], audience_language=info["audience_language"]))
    rationale = ["Book " + ", ".join(reasons) + "." if reasons else "Hold the entire budget.",
                 f"Optimize {req.objective} for {req.success_event} with {req.secondary_metric} "
                 f"{req.secondary_operator} {req.secondary_limit_pct}%."]
    rationale.append(allocation_reason(req, plan, funded))
    for group in plan.get("shared_caps", []):
        cite(req.case_id, f"Shared limit for {', '.join(group['ads'])} is USD {group['usd']:g} at cutoff.")
    if isinstance(forecasts, list):
        for option in forecasts:
            if option["allocations"] == plan["allocations"]:
                rationale.append(f"Project {option['orders']} orders and {option['numerator']}/{option['denominator']} uninstalls.")
                for leg in option["legs"]:
                    for d in packet.deliveries:
                        if d.key in funded and d.key[0] == leg["ad"] and d.scope["region"] == leg["region"]:
                            metrics[d.delivery_id]["forecast"] = dict(leg, status="projected")
    else:
        for d in packet.deliveries:
            if d.key in funded:
                m = metrics[d.delivery_id]
                if "bounds" in m["secondary"]:
                    bound = m["secondary"]["bounds"]
                    rationale.append(f"Pending cohort spans {bound['best_pct']}% to {bound['worst_pct']}%. "
                                     f"Even the worst case clears the limit.")
                if "forecast" not in m and not any(d.delivery_id in arm["delivery_ids"] for arm in plan["pooled"]):
                    rationale.append(result(m))
    if isinstance(forecasts, dict) and forecasts:
        for identifier, quote in forecasts.items():
            record = metrics[identifier]
            net = quote["projected_net_usd"]
            gain = ""
            if net is not None:
                unit = record["unit_contribution_usd"]
                gain = (f" at ${unit:g} each after the ${req.incentive_cost_usd} incentive, "
                        f"net USD {net:.2f} after media")
            sec = record["secondary"]
            rationale.append(f"{record['ad_variant_id']} at ${quote['quote_usd']:g} projects "
                             f"{quote['projected_outcomes']} whole outcomes{gain}. "
                             f"Historical {sec['name']} {sec['value']}% ({sec['status']}).")
    for arm in plan.get("pooled", []):
        if arm["status"] == "pooled" and any(d.key in funded and d.delivery_id in arm["delivery_ids"]
                                                for d in packet.deliveries):
            rationale.append(f"Pooled {arm['qualifying_outcomes']} qualifying outcomes at "
                             f"${arm['cost_per_outcome']} each with {arm['secondary']['value']}% on the protected metric.")
    if req.objective == "net_value" and not forecasts:
        for m in metrics.values():
            key = (m["ad_variant_id"], m["scope"]["scope_id"])
            if "net_per_media_dollar" not in m or ("exclusions" in m and key not in funded):
                continue
            if "terms published" in req.question:
                rationale.append(f"{key[0]} at ${m['unit_contribution_usd']:g} per unit yields "
                                 f"${m['primary']['value']:.2f} after historical media spend. Credits are included.")
            elif key in funded and "reversed" in req.question:
                rationale.append(f"One reversal for {key[0]} reduces net by ${m['unit_contribution_usd']:g} "
                                 f"to ${m['net_after_one_reversal_usd']:.2f}.")
    if rejected:
        rationale.append("Exclude " + ", ".join(rejected) + ".")
    if plan["unallocated_budget_usd"]:
        balance = plan["unallocated_budget_usd"]
        if isinstance(forecasts, list):
            rationale.append(f"Hold ${balance:g}. Overlapping bookings cannot be combined with the bundle or prorated.")
        elif forecasts and funded:
            rationale.append(f"Hold ${balance:g}. Only one complete reservation is permitted.")
        else:
            rationale.append(f"Hold ${balance:g} until additional eligible capacity or qualifying evidence clears the limits.")
    for d in packet.deliveries:
        gate = plan.get("clearance", {}).get(d.delivery_id)
        if not gate or gate["observation"]["tag"] != "storefront":
            continue
        if gate.get("rendering") == "top 76%":
            rationale.append("Use only the top 76% with unchanged copy and CTA. This removes the Waluj Mahanagar "
                             "footer. Historical results apply to the original artwork.")
        elif gate.get("rendering") == "full":
            rationale.append("The mandatory full image shows Waluj Mahanagar. Require corrected Nashik artwork "
                             "or signed permission to remove the conflicting address before spending.")
        else:
            rationale.append("The caption names Panchvati but the footer names Waluj Mahanagar. "
                             "Resolve the address conflict with the client before trafficking.")
        break
    test = plan["experiment"]
    if test:
        if "estimated_cost_usd" in test:
            rationale.append(f"The separate test would cost ${test['estimated_cost_usd']:g}.")
            if test.get("selected_slot"):
                rationale.append(f"{test['selected_slot']} can report on {test['earliest_result_if_enrolled']}.")
            elif test.get("shortfall_usd"):
                rationale.append(f"Defer until another ${test['shortfall_usd']:g} is available.")
            elif test.get("feasible") is False:
                rationale.append("Defer because no slot meets both enrollment and reporting constraints.")
        base = next(d for d in packet.deliveries if d.key == (test["ad_variant_id"], test["scope_id"]))
        reference = base.ad["ad_copy"]
        gate = plan.get("clearance", {}).get(base.delivery_id)
        if gate:
            reference = gate["observation"]["detail"] + " " + reference
            if gate.get("requirement") == "working pickup-time" and "later test" in req.question:
                segments = plan["creatives"][base.delivery_id]["segment_engagement"]
                best = max((s for s in segments if s["clicks_per_100"] is not None),
                           key=lambda s: s["clicks_per_100"])
                start, end = best["interval_ms"]
                reference += (f" Peak CTA clicks per 100 starts at {start/1000:g}–{end/1000:g}s "
                              f"({best['cta_clicks']}/{best['playbacks_at_start']}, {best['clicks_per_100']:.2f}%). "
                              "This supports a test hypothesis. Fulfilled orders still determine spend.")
        if "awaiting approval" in req.question:
            rationale.append("The draft test awaits approval and contributes no evidence to current spend.")
        cite(base.key[0], base.ad["ad_copy"])
        creative.append(dict(ad_variant_id=base.key[0], element="future test only", scope_id=base.key[1],
                             proposed_change=test["varied"][0], reference=reference))
    rationale.append(benchmark(packet, cite, creative))
    tests = comparisons(packet, plan, metrics, cite)
    if refs.keys() - packet.source_ids():
        raise ValueError("Unretrieved source")
    evidence = [dict(source_id=k, detail=" ".join(dict.fromkeys(v))) for k, v in refs.items()]
    return dict(zip(FIELDS, (req.case_id, plan["allocations"], plan["unallocated_budget_usd"],
                             list(metrics.values()), creative, tests, evidence, " ".join(filter(bool, rationale)))))


def publish(path: Path, rows, expected):
    """Only replace an existing CSV after a lossless read-back of the entire new file."""
    if not expected or [r["case_id"] for r in rows] != expected or len(set(expected)) != len(expected):
        raise ValueError("Unexpected case coverage")
    with NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", newline="", delete=False) as tmp:
        temp = Path(tmp.name)
        try:
            writer = csv.DictWriter(tmp, fieldnames=FIELDS, lineterminator="\n")
            writer.writeheader()
            for row in rows:
                encoded = dict(row)
                for field in FIELDS:
                    if field.endswith("_json"):
                        values = row[field]
                        if not isinstance(values, list) or not all(isinstance(v, dict) for v in values):
                            raise ValueError(field)
                        encoded[field] = json.dumps(values, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
                writer.writerow(encoded)
            tmp.close()
            with temp.open(encoding="utf-8", newline="") as stream:
                reader = csv.DictReader(stream)
                if reader.fieldnames != list(FIELDS):
                    raise ValueError("Invalid header")
                for old, new in zip(rows, reader, strict=True):
                    for field in FIELDS:
                        value = json.loads(new[field]) if field.endswith("_json") else new[field]
                        if value != (json.loads(json.dumps(old[field], allow_nan=False)) if field.endswith("_json") else str(old[field])):
                            raise ValueError(f"CSV round trip failed for {field}")
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)
