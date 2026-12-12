"""Evaluate the fixed two-market quote format, with a separate pooled guardrail."""
from dataclasses import asdict, dataclass
from itertools import combinations
import re

from .metrics import meets


@dataclass(frozen=True)
class Leg:
    ad: str
    region: str
    cost: int
    orders: int
    adverse: int
    cohort: int


def parse_quote(question):
    singles = re.findall(
        r"spend \$(\d+) on (ad_\d+) in (\w+) for (\d+) qualifying orders from (\d+) installs with (\d+) expected uninstall",
        question)
    bundle = re.search(
        r"bundle: spend \$(\d+) on (\w+) (ad_\d+) for (\d+) qualifying orders and "
        r"\$(\d+) on (\w+) (ad_\d+) for (\d+)\.", question)
    cohorts = re.findall(r"(\d+)(?: uninstalls?)? from (\d+) (\w+) installs", question)
    if len(singles) != 2 or not bundle or len(cohorts) != 2 or "overlaps both" not in question:
        raise ValueError("Unrecognized signed bundle")
    options = [(Leg(ad, region, int(cost), int(q), int(n), int(d)),)
               for cost, ad, region, q, d, n in singles]
    rates = {region: (int(n), int(d)) for n, d, region in cohorts}
    values = bundle.groups()
    options.append(tuple(Leg(ad, region, int(cost), int(q), *rates[region])
                         for cost, region, ad, q in (values[:4], values[4:])))
    return options


def portfolio(packet):
    req = packet.request
    options = parse_quote(req.question)
    local = re.search(r"(\d+)% uninstall cap in every funded market", req.question)
    placements = {}
    for d in packet.deliveries:
        if d.scope["eligible"]:
            key = (d.key[0], d.scope["region"])
            if key in placements:
                raise ValueError("Ambiguous market booking")
            placements[key] = d
    alternatives = []
    # Each option can be booked once. Overlap prohibits reusing a market.
    for size in range(1, len(options) + 1):
        for selection in combinations(options, size):
            legs = [leg for option in selection for leg in option]
            if len({leg.region for leg in legs}) != len(legs):
                continue
            cost = sum(leg.cost for leg in legs)
            n = sum(leg.adverse for leg in legs)
            denom = sum(leg.cohort for leg in legs)
            reasons = []
            if cost > req.budget_usd:
                reasons.append("budget")
            if not meets(n, denom, req.secondary_operator, req.secondary_limit_pct):
                reasons.append("portfolio_rate")
            allocations = []
            for leg in legs:
                d = placements.get((leg.ad, leg.region))
                if not d:
                    reasons.append("missing_eligible_placement")
                    continue
                if local and not meets(leg.adverse, leg.cohort, "<=", local[1]):
                    reasons.append(f"market_rate:{leg.region}")
                if any(cap is not None and leg.cost > cap for cap in
                       (d.scope["max_spend_usd"], d.limit and d.limit["max_spend_usd"])):
                    reasons.append(f"spend_cap:{leg.region}")
                allocations.append(dict(ad_variant_id=leg.ad, scope={"scope_id": d.key[1]},
                                        allocation_usd=leg.cost))
            alternatives.append(dict(legs=[asdict(leg) for leg in legs], cost=cost,
                                     orders=sum(leg.orders for leg in legs), numerator=n,
                                     denominator=denom, violations=reasons, allocations=allocations))
    winner = max((a for a in alternatives if not a["violations"]),
                 key=lambda a: (a["orders"], -a["cost"]), default=None)
    return dict(case_id=req.case_id, review=[], forecasts=alternatives, excluded={},
                allocations=winner["allocations"] if winner else [],
                unallocated_budget_usd=float(req.budget_usd) - (winner["cost"] if winner else 0))
