"""Exact second calculation for the release's three allocation models.

Uses the cutoff packet, creative verdicts and signed-input parsers. Never reads
planner rankings, exclusions, forecast values or solver variables.
"""
from collections import defaultdict
from fractions import Fraction
from math import floor
import re

from campaign.metrics import signed_value
from campaign.portfolio import parse_quote


def amount(value):
    return Fraction(str(value))


def cap(d, budget):
    return min([budget] + [amount(v) for v in (d.scope["max_spend_usd"],
               d.limit and d.limit["max_spend_usd"]) if v is not None])


def discrete(options, chosen, model):
    # Empty rollout always has value zero. Equal objectives permit equal-cost ties.
    options.append(({}, 0))
    best = max((score, -sum(book.values())) for book, score in options)
    actual = [(score, -sum(book.values())) for book, score in options if book == chosen]
    return dict(model=model, optimum=str(best[0]), achieved=str(max(actual)[0]) if actual else None,
                verified=best in actual, feasible_options=len(options))


def portfolio_check(packet, chosen):
    req = packet.request
    one, two, bundle = parse_quote(req.question)
    markets = {(d.key[0], d.scope["region"]): d for d in packet.deliveries if d.scope["eligible"]}
    local = re.search(r"(\d+)% uninstall cap", req.question)
    options = []
    for legs in (one, two, one + two, bundle):
        if sum(x.cost for x in legs) > req.budget_usd:
            continue
        if 100 * sum(x.adverse for x in legs) > req.secondary_limit_pct * sum(x.cohort for x in legs):
            continue
        book = {}
        for x in legs:
            d = markets.get((x.ad, x.region))
            if not d or x.cost > cap(d, req.budget_usd) or (local and 100*x.adverse > int(local[1])*x.cohort):
                break
            book[d.key] = x.cost
        else:
            options.append((book, sum(x.orders for x in legs)))
    return discrete(options, chosen, "portfolio")


def protected(req, members, bounds):
    reports = [d.audits.get(req.secondary_metric) for d in members]
    if any(not r or not r["denominator"] or r["numerator"] is None for r in reports):
        return len(members) == 1 and bounds.get(members[0].delivery_id, {}).get("meets_limit", False)
    diff = 100 * sum(r["numerator"] for r in reports) - req.secondary_limit_pct * sum(r["denominator"] for r in reports)
    if "zero live-mode misroutes" in req.question.lower():
        for d in members:
            extra = d.audits.get("live_mode_misrouting_rate")
            if not extra or extra["numerator"] != 0 or not extra["denominator"]:
                return False
    return diff <= 0 if req.secondary_operator == "<=" else diff >= 0


def linear(gains, limits, chosen):
    """Greedy is exact only for nested or disjoint groups with integral cents."""
    groups = list(limits)
    if any(a & b and not (a <= b or b <= a) for a in groups for b in groups):
        return dict(model="crossing groups", verified=False)
    remaining = limits.copy()
    optimum = Fraction(0)
    for key in sorted(gains, key=gains.get, reverse=True):
        relevant = [g for g in groups if key in g]
        available = min(remaining[g] for g in relevant)
        optimum += gains[key] * available
        for g in relevant:
            remaining[g] -= available
    achieved = sum(gains.get(k, 0) * v for k, v in chosen.items())
    valid = (chosen.keys() <= gains.keys() and all(v > 0 and (v*100) % 1 == 0 for v in chosen.values())
             and all(sum(chosen.get(k, 0) for k in group) <= bound for group, bound in limits.items()))
    return dict(model="divisible", optimum=str(optimum), achieved=str(achieved),
                verified=valid and optimum == achieved, eligible_lines=len(gains))


def verify(packet, plan):
    req = packet.request
    chosen = {(a["ad_variant_id"], a["scope"]["scope_id"]): amount(a["allocation_usd"])
              for a in plan["allocations"]}
    if len(chosen) != len(plan["allocations"]):
        return dict(model="duplicate booking", verified=False)
    if "combined projected" in req.question:
        return portfolio_check(packet, chosen)
    fixed = "No partial blocks" in req.question or "full-budget alternatives" in req.question
    threshold = re.search(r"at least (\d+) confirmed outcomes", req.question)
    budget = amount(req.budget_usd)
    grouped = defaultdict(list)
    for d in packet.deliveries:
        if d.scope["eligible"] and d.ad["ad_source"] == "campaign":
            grouped[d.key].append(d)
    gains, options, limits = {}, [], {}

    def constrain(keys, bound):
        group = frozenset(keys)
        limits[group] = min(limits.get(group, budget), amount(bound))

    for key, members in grouped.items():
        d = members[0]
        if any(plan.get("clearance", {}).get(m.delivery_id, {}).get("approved") is False for m in members):
            continue
        if not protected(req, members, plan.get("bounds", {})):
            continue
        if any(not m.outcome or m.outcome["count"] is None for m in members):
            continue
        n = sum(m.outcome["count"] for m in members)
        spend = sum(amount(m.record["spend_usd"]) for m in members)
        if n < (int(threshold[1]) if threshold else 1) or spend <= 0:
            continue
        ceiling = cap(d, budget)
        value = signed_value(req, d)
        if req.objective == "net_value" and value is None:
            continue
        if fixed:
            if not d.limit or not d.limit["max_spend_usd"]:
                continue
            price = amount(d.limit["max_spend_usd"])
            count = floor(price * n / spend)
            score = count if value is None else count * value - price
            if price <= ceiling and score > 0:
                options.append(({key: price}, score))
            continue
        if d.limit and d.limit["remaining_capacity"] is not None:
            ceiling = min(ceiling, Fraction(floor(100 * amount(d.limit["remaining_capacity"]) * spend / n), 100))
        gain = n / spend if value is None else value * n / spend - 1
        if gain > 0 and ceiling > 0:
            gains[key] = gain
            constrain([key], ceiling)
    if fixed:
        return discrete(options, chosen, "block")
    constrain(gains, budget)
    for scope in packet.scopes:
        if scope["max_spend_usd"] is not None:
            constrain((k for k in gains if k[1] == scope["scope_id"]), scope["max_spend_usd"])
    shared = re.search(r"shared cap covers (ad_\d+) and (ad_\d+)", req.question)
    if shared:
        history = re.findall(r"shared cap published and effective on (\S+) \w+ \$(\d+(?:\.\d+)?)", req.question)
        _, bound = max((day, amount(v)) for day, v in history if day <= req.as_of)
        constrain((k for k in gains if k[0] in shared.groups()), bound)
    return linear(gains, limits, chosen)
