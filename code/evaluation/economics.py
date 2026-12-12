"""Reconcile historical values and reservation forecasts independently of the agent."""
from decimal import Decimal
from fractions import Fraction
import re


def unit_value(req, delivery):
    if req.objective != "net_value":
        return None
    if "terms published and effective on " in req.question:
        tail = req.question.split("terms published and effective on ", 1)[1]
        day, _, statement = tail.partition(" are ")
        if day > req.as_of:
            return None
        # Extract the two lists independently, preserving sign-off order.
        sentence = statement.split(". ", 1)[0]
        ads = re.findall(r"\bad_\d+\b", sentence)
        prices = re.findall(r"\$(\d+(?:\.\d+)?)", sentence)
        if not ads or len(ads) != len(set(ads)) or len(ads) != len(prices):
            raise ValueError("Ambiguous contribution table")
        table = dict(zip(ads, map(Fraction, prices)))
        return table.get(delivery.key[0])
    if req.incentive_cost_usd is not None:
        if not delivery.limit:
            return None
        reason = delivery.limit["reason"]
        prefix = reason.partition(" per qualifying order")[0]
        if "Contribution is $" not in prefix:
            return None
        return Fraction(prefix.rsplit("$", 1)[1]) - Fraction(req.incentive_cost_usd)
    return None if req.outcome_value_usd is None else Fraction(req.outcome_value_usd)


def check_values(packet, row):
    req = packet.request
    if req.objective != "net_value":
        return []
    records = {m["delivery_id"]: m for m in row["decision_metrics_json"]}
    errors = []
    for d in packet.deliveries:
        m = records.get(d.delivery_id, {})
        rate = unit_value(req, d)
        primary = m.get("primary", {})
        if rate is None:
            if primary.get("value") is not None:
                errors.append("unsupported contribution")
            continue
        if Decimal(str(m.get("unit_contribution_usd", 0))) != rate:
            errors.append("wrong unit contribution")
        if not d.outcome or d.outcome["count"] is None:
            continue
        n = d.outcome["count"]
        paid = Fraction(str(d.record["spend_usd"]))
        expected_status = "confirmed"
        if req.incentive_cost_usd is not None:
            price = Fraction(str(d.limit["max_spend_usd"]))
            n = (price * n) // paid
            paid = price
            expected_status = "projected"
            forecast = m.get("forecast", {})
            if forecast.get("projected_outcomes") != n or forecast.get("projected_net_usd") != primary.get("value"):
                errors.append("reservation forecast mismatch")
        expected = float(round(n * rate - paid, 2))
        if primary.get("status") != expected_status or primary.get("value") != expected:
            errors.append("net value mismatch")
    return errors
