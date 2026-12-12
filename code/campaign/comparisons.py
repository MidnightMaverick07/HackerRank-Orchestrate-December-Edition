"""Reconstruct assigned arms before any causal or rollout interpretation."""
from collections import defaultdict
from .metrics import display, observe, rate_check


def _arm(req, members):
    deliveries = [d for d, _ in members]
    result = {"delivery_ids": [d.delivery_id for d in deliveries]}
    if len(members) == 1:
        obs = observe(req, deliveries[0])
        result.update(status="single", metrics=obs.metric_record())
        return result

    # Positive evidence is required to combine distinct batches of people.
    if len({d.key for d in deliveries}) != 1:
        return dict(result, status="separate_placements")
    if not all(d.outcome and d.outcome["count"] is not None for d in deliveries):
        return dict(result, status="unsettled_outcomes")
    if not all(any(phrase in row["assignment_method"].lower() for phrase in (
        "with disjoint subjects", "roster passed deduplication and no replacements",
        "assigned treatment has multiple deliveries"
    )) for _, row in members):
        return dict(result, status="unverified_assignment")
    audits = [d.audits.get(req.secondary_metric) for d in deliveries]
    if not all(a and a["numerator"] is not None and a["denominator"] for a in audits):
        return dict(result, status="unsettled_secondary")
    if len({a["window_days"] for a in audits}) > 1:
        return dict(result, status="different_windows")
    if req.objective != "cost_per_outcome":
        return dict(result, status="review_objective")
    spend = sum(observe(req, d).spend for d in deliveries)
    count = sum(d.outcome["count"] for d in deliveries)
    combined = dict(numerator=sum(a["numerator"] for a in audits),
                    denominator=sum(a["denominator"] for a in audits), report_id=None)
    rate = rate_check(combined, req.secondary_metric, req.secondary_operator, req.secondary_limit_pct)
    rate.pop("report_id")
    rate["report_ids"] = [a["report_id"] for a in audits]
    return dict(result, status="pooled", spend_usd=float(spend), qualifying_outcomes=count,
                outcome_report_ids=[d.outcome["report_id"] for d in deliveries],
                cost_per_outcome=display(spend / count) if count else None, secondary=rate)


def reconstruct(packet):
    tests = defaultdict(lambda: defaultdict(list))
    for d in packet.deliveries:
        for row in d.assignments:
            tests[row["comparison_id"]][row["arm_id"]].append((d, row))
    return {test: {arm: _arm(packet.request, members) for arm, members in arms.items()}
            for test, arms in tests.items()}
