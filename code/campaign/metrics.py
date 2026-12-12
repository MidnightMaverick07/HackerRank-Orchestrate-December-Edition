"""Exact arithmetic on observed cohorts. Rounding is confined to display fields."""
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from math import ceil, floor
import re

from .evidence import Delivery, Request


def exact(number):
    return Fraction(str(number))


def display(value):
    return None if value is None else float(round(value, 2))


def meets(n, d, operator, limit):
    if n is None or not d:
        return None
    if operator == "<=":
        return 100 * n <= exact(limit) * d
    if operator == ">=":
        return 100 * n >= exact(limit) * d
    raise ValueError(operator)


def rate_check(row, metric, operator, limit):
    n = row and row["numerator"]
    d = row and row["denominator"]
    rate = Fraction(100 * n, d) if n is not None and d else None
    status = "confirmed" if rate is not None else "unavailable"
    if row and n is None and row["settles_on"]:
        status = "pending"
    result = dict(name=metric, unit="percent", value=display(rate), status=status,
                  numerator=n, denominator=d, operator=operator, limit=float(limit),
                  meets_limit=meets(n, d, operator, limit), report_id=row and row["report_id"])
    if rate is not None:
        ceiling = operator == "<="
        threshold = exact(limit) * d / 100
        result.update(
            cushion_pp=display(exact(limit) - rate if ceiling else rate - exact(limit)),
            event_boundary=floor(threshold) if ceiling else ceil(threshold),
        )
        adverse = n + 1 if ceiling else n - 1
        if 0 <= adverse <= d:
            result["one_adverse_event"] = dict(value=display(Fraction(100 * adverse, d)),
                                               meets_limit=meets(adverse, d, operator, limit))
    return result


def worst_case(observed, unresolved, denominator, limit):
    if denominator <= 0 or min(observed, unresolved) < 0 or observed + unresolved > denominator:
        raise ValueError("Invalid fixed cohort")
    return dict(
        best_pct=display(Fraction(100 * observed, denominator)),
        worst_pct=display(Fraction(100 * (observed + unresolved), denominator)),
        additional_tolerable=max(0, floor(exact(limit) * denominator / 100) - observed),
        meets_limit=meets(observed + unresolved, denominator, "<=", limit),
    )


def signed_value(req: Request, d: Delivery):
    """Resolve only recognized, published terms. Missing economics stay unknown."""
    if req.objective != "net_value":
        return None
    terms = re.search(r"terms published and effective on (\d{4}-\d\d-\d\d) are ([^.]+(?:\.\d+[^.]*)*)",
                      req.question)
    if terms:
        if terms[1] > req.as_of:
            return None
        prices = {ad: exact(v) for v, ad in re.findall(r"\$(\d+(?:\.\d+)?) (?:per qualifying unit )?for (ad_\d+)", terms[2])}
        return prices.get(d.ad["ad_id"])  # offer credits already included
    if req.incentive_cost_usd is not None:
        match = d.limit and re.search(r"Contribution is \$([\d.]+) per qualifying order", d.limit["reason"])
        return exact(match[1]) - exact(req.incentive_cost_usd) if match else None
    return exact(req.outcome_value_usd) if req.outcome_value_usd is not None else None


@dataclass(frozen=True)
class Observation:
    delivery: Delivery
    spend: Fraction
    count: int | None
    contribution: Fraction | None
    primary: dict
    secondary: dict
    additional: tuple[dict, ...]

    @property
    def yield_per_dollar(self):
        if self.count is not None and self.spend:
            return self.count / self.spend
        return None

    def metric_record(self):
        d = self.delivery
        economics = {}
        if self.contribution is not None:
            economics["unit_contribution_usd"] = display(self.contribution)
            if self.count is not None and self.spend and self.primary["status"] == "confirmed":
                net = self.count * self.contribution - self.spend
                economics["net_per_media_dollar"] = float(round(net / self.spend, 6))
                if self.count > 0:
                    economics["net_after_one_reversal_usd"] = display(net - self.contribution)
        return dict(ad_variant_id=d.ad["ad_id"], scope={"scope_id": d.scope["scope_id"]},
                    delivery_id=d.delivery_id, spend_usd=float(self.spend),
                    qualifying_outcomes=self.count, outcome_report_id=d.outcome and d.outcome["report_id"],
                    primary=self.primary, secondary=self.secondary, additional_checks=self.additional, **economics)


def observe(req, d):
    spend = exact(d.record["spend_usd"])
    count = d.outcome and d.outcome["count"]
    contribution = signed_value(req, d)
    value = None
    status = "unavailable"
    if count is not None:
        if req.objective == "cost_per_outcome" and count:
            value = spend / count
        elif req.objective == "max_confirmed_outcomes":
            value = count
        elif req.objective == "net_value" and contribution is not None:
            if req.incentive_cost_usd is not None and d.limit and spend > 0 and d.limit["max_spend_usd"]:
                # These terms are explicitly restricted to the new reservation.
                quote = exact(d.limit["max_spend_usd"])
                value = floor(quote * count / spend) * contribution - quote
                status = "projected"
            else:
                value = count * contribution - spend
        if value is not None and status != "projected":
            status = "confirmed"
    elif d.outcome and d.outcome["settles_on"]:
        status = "pending"
    unit = "count" if req.objective == "max_confirmed_outcomes" else "USD"
    primary = dict(name=req.objective, value=display(value), unit=unit, status=status)
    metric = req.secondary_metric
    secondary = rate_check(d.audits.get(metric), metric, req.secondary_operator, req.secondary_limit_pct)
    additional = []
    if "zero live-mode misroutes" in req.question.lower():
        name = "live_mode_misrouting_rate"
        additional.append(rate_check(d.audits.get(name), name, "<=", Decimal(0)))
    return Observation(d, spend, count, contribution, primary, secondary, tuple(additional))
