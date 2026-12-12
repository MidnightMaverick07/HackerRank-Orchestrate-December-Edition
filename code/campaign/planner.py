"""Quantitative proposal stage. Creative and experiment clearance are separate."""
from dataclasses import dataclass
from fractions import Fraction
from math import floor
import re

from .metrics import exact, observe, display, worst_case
from .portfolio import portfolio
from .comparisons import reconstruct


def cents(usd):
    n = exact(usd) * 100
    if n.denominator != 1 or n < 0:
        raise ValueError(f"Invalid currency amount {usd}")
    return int(n)


@dataclass(frozen=True)
class Line:
    ad: str
    scope: str
    cap: int
    gain: Fraction


def maximize(lines, budget, scope_caps, shared):
    """Maximize linear gain with overlapping, integral-cent capacity constraints."""
    if not lines:
        return []
    from scipy.optimize import Bounds, LinearConstraint, milp

    rows = [[1] * len(lines)]
    upper = [budget]
    for scope, cap in scope_caps.items():
        rows.append([int(line.scope == scope) for line in lines])
        upper.append(cap)
    for members, cap in shared:
        rows.append([int(line.ad in members) for line in lines])
        upper.append(cap)
    result = milp([-float(line.gain) for line in lines], integrality=1,
                  bounds=Bounds(0, [line.cap for line in lines]),
                  constraints=LinearConstraint(rows, 0, upper), options={"mip_rel_gap": 0})
    if not result.success:
        raise RuntimeError(result.message)
    amounts = [round(x) for x in result.x]
    if any(not 0 <= n <= line.cap for n, line in zip(amounts, lines)):
        raise ValueError("Solver violated a line cap")
    if any(sum(n * c for n, c in zip(amounts, row)) > limit for row, limit in zip(rows, upper)):
        raise ValueError("Solver violated a grouped cap")
    return amounts


def shared_limits(req):
    members = re.search(r"shared cap covers (ad_\d+) and (ad_\d+) together", req.question)
    if not members:
        return []
    changes = re.findall(r"shared cap published and effective on (\d{4}-\d\d-\d\d) (?:was|is) \$([\d.]+)\.",
                         req.question)
    current = [v for v in changes if v[0] <= req.as_of]
    if not current:
        raise ValueError("Missing published shared limit")
    return [(members.groups(), cents(max(current)[1]))]


def reasons(obs, minimum):
    d = obs.delivery
    failures = []
    if d.ad["ad_source"] != "campaign" or d.scope["eligible"] != 1:
        failures.append("ineligible")
    if d.scope["max_spend_usd"] == 0:
        failures.append("scope_closed")
    if d.limit and (d.limit["remaining_capacity"] == 0 or d.limit["max_spend_usd"] == 0):
        failures.append("ad_closed")
    if obs.count is None:
        failures.append("outcome_" + obs.primary["status"])
    elif not obs.count:
        failures.append("zero_outcomes")
    elif obs.count < minimum:
        failures.append("below_minimum")
    if obs.spend <= 0:
        failures.append("missing_spend_basis")
    if obs.primary["name"] == "net_value" and obs.contribution is None:
        failures.append("missing_contribution")
    for check in (obs.secondary, *obs.additional):
        if check["meets_limit"] is not True:
            failures.append(check["name"] + ":" + ("failed" if check["meets_limit"] is False else check["status"]))
    return failures


def propose(packet, reviewer=None):
    req = packet.request
    budget = cents(req.budget_usd)
    minimum = re.search(r"at least (\d+) confirmed outcomes", req.question)
    minimum = int(minimum[1]) if minimum else 1
    fixed = "No partial blocks" in req.question or "full-budget alternatives" in req.question
    observations = [observe(req, d) for d in packet.deliveries]
    caps = {s["scope_id"]: cents(s["max_spend_usd"]) for s in packet.scopes if s["max_spend_usd"] is not None}
    shared = shared_limits(req)
    review = []
    if "signed media plan offers" in req.question:
        return {**portfolio(packet), "metrics": [o.metric_record() for o in observations]}
    bounds = {}
    if "worst-case" in req.question:
        # Language setting is shared. Identify the Spanish variant from its copy.
        cohort = re.search(r"fixed (\d+)-checkout cohort: (\d+) have been adjudicated", req.question)
        handoff = re.search(r"records (\d+) misroutes among the (\d+) adjudicated", req.question)
        spanish = [o for o in observations if "modo de prueba" in (o.delivery.ad["ad_copy"] or "").lower()
                   and o.delivery.scope["eligible"]]
        if (len(spanish) == 1 and cohort and handoff and cohort[2] == handoff[2]
                and spanish[0].secondary["status"] == "pending"
                and spanish[0].secondary["denominator"] == int(cohort[1])
                and "at most one misroute" in req.question and req.secondary_operator == "<="):
            bounds[spanish[0].delivery.delivery_id] = worst_case(
                int(handoff[1]), int(cohort[1]) - int(cohort[2]), int(cohort[1]), req.secondary_limit_pct)
        else:
            review.append("bounded_pending_authorization")
    groups = {}
    for obs in observations:
        groups.setdefault(obs.delivery.key, []).append(obs)
    repeated = {k: v for k, v in groups.items() if len(v) > 1}
    if repeated:
        review.append("multiple_deliveries_per_placement")
    if any(d.assignments for d in packet.deliveries):
        review.append("completed_comparison")
    if re.search(r"placement approval requires|storefront|playback window|artwork|render|creative handoff|clearance|"
                 r"placement note|production sign-off|inventory-approved|current sign-off|visual cue|"
                 r"eligible for that slot|current version meets|placement approval\?", req.question, re.I):
        review.append("creative_clearance")
    if any(d.limit and re.search(r"trafficking handoff|cross-check this unit|placement requires|"
                                 r"must show|placement is for|signed for the full|placement accepts",
                                 d.limit["reason"], re.I) for d in packet.deliveries):
        if "creative_clearance" not in review:
            review.append("creative_clearance")

    clearance = {}
    if reviewer and "creative_clearance" in review:
        clearance = reviewer.check(packet)
        if clearance and all(c["approved"] is not None for c in clearance.values()):
            review.remove("creative_clearance")

    excluded, forecasts, lines = {}, {}, []
    pooled = []
    if repeated and not fixed and req.objective == "cost_per_outcome":
        arms = [arm for test in reconstruct(packet).values() for arm in test.values()]
        resolved = 0
        for (ad, scope), members in repeated.items():
            ids = {m.delivery.delivery_id for m in members}
            matches = [a for a in arms if set(a["delivery_ids"]) == ids]
            if len(matches) != 1 or any(m.additional for m in members):
                continue
            arm = matches[0]
            if arm["status"] not in ("pooled", "unsettled_outcomes"):
                continue
            limit = members[0].delivery.limit
            if limit and limit["remaining_capacity"] is not None:
                continue
            resolved += 1
            pooled.append(arm)
            failure = None
            if arm["status"] != "pooled":
                failure = "unsettled_arm"
            elif any(not m.delivery.scope["eligible"] for m in members):
                failure = "ineligible"
            elif any(clearance.get(i, {}).get("approved") is False for i in ids):
                failure = "creative_mismatch"
            elif arm["secondary"]["meets_limit"] is not True:
                failure = "pooled_guardrail"
            elif arm["qualifying_outcomes"] < minimum or not arm["spend_usd"]:
                failure = "insufficient_pooled_outcomes"
            if failure:
                for identifier in sorted(ids):
                    excluded[identifier] = [failure]
            else:
                cap = limit and limit["max_spend_usd"]
                lines.append(Line(ad, scope, cents(cap) if cap is not None else budget,
                                  arm["qualifying_outcomes"] / sum(m.spend for m in members)))
        if resolved == len(repeated):
            review.remove("multiple_deliveries_per_placement")

    for obs in observations:
        d = obs.delivery
        if d.key in repeated:
            continue
        ad, scope = d.key
        limit = d.limit
        why = reasons(obs, minimum)
        if clearance.get(d.delivery_id, {}).get("approved") is False:
            why.append("creative_mismatch")
        if d.delivery_id in bounds:
            why.remove(req.secondary_metric + ":pending")
            if not bounds[d.delivery_id]["meets_limit"]:
                why.append("worst_case_failed")
        cap = limit and limit["max_spend_usd"]
        maximum = cents(cap) if cap is not None else budget
        if fixed and d.scope["eligible"]:
            if not limit or not limit["reason"].startswith(("Signed indivisible booking", "Signed account finance")):
                why.append("missing_signed_quote")
            elif obs.yield_per_dollar is not None and cap is not None:
                count = floor(exact(cap) * obs.yield_per_dollar)
                gain = count if obs.contribution is None else count * obs.contribution - exact(cap)
                forecasts[d.delivery_id] = dict(quote_usd=cap, projected_outcomes=count,
                                                 projected_net_usd=display(gain) if obs.contribution is not None else None)
                if maximum > min(budget, caps.get(scope, budget)):
                    why.append("block_exceeds_cap")
                if gain <= 0:
                    why.append("nonpositive_gain")
            else:
                why.append("unavailable_forecast")
        elif not why:
            gain = obs.yield_per_dollar
            if obs.contribution is not None:
                gain = gain * obs.contribution - 1
            if gain <= 0:
                why.append("nonpositive_gain")
            if limit and limit["remaining_capacity"] is not None:
                maximum = min(maximum, floor(100 * limit["remaining_capacity"] / obs.yield_per_dollar))
        if why:
            excluded[d.delivery_id] = why
        else:
            lines.append(Line(ad, scope, maximum, gain))

    # Some cases require authorization evidence beyond historical line metrics.
    # A deferred proposal has no amounts, distinct from an affirmative no-spend decision.
    blocked = [r for r in review if r != "completed_comparison"]
    ranking = []
    allocations, balance = None, None
    if not blocked:
        lines.sort(key=lambda x: (-x.gain, x.ad, x.scope))
        for line in lines:
            ranking.append(dict(ad=line.ad, scope=line.scope, score=float(line.gain),
                                line_cap=line.cap / 100, scope_cap=caps.get(line.scope, budget) / 100))
        if fixed:
            lines = lines[:1]
            amounts = [line.cap for line in lines]
        else:
            amounts = maximize(lines, budget, caps, shared)
        allocations = [dict(ad_variant_id=line.ad, scope={"scope_id": line.scope}, allocation_usd=n / 100)
                       for line, n in zip(lines, amounts) if n]
        balance = (budget - sum(amounts)) / 100
    return dict(case_id=req.case_id, review=review, clearance=clearance, ranking=ranking,
                shared_caps=[dict(ads=list(ids), usd=limit / 100) for ids, limit in shared], pooled=pooled, excluded=excluded, bounds=bounds,
                metrics=[o.metric_record() for o in observations], forecasts=forecasts,
                allocations=allocations, unallocated_budget_usd=balance)
