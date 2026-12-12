"""Independent numeric checks. The planner never imports this module."""
import csv
from decimal import Decimal
import json
import sqlite3
import re


def money(value):
    return Decimal(str(value))


def placement(row):
    return row["ad_variant_id"], row["scope"]["scope_id"]


def compare_sample(plan, reference):
    """Compare the worked subset. Diagnostic records beyond the examples are allowed."""
    problems = []
    def amounts(rows):
        return sorted((placement(r), money(r["allocation_usd"])) for r in rows)
    if plan["allocations"] is None or amounts(plan["allocations"]) != amounts(json.loads(reference["allocations_json"])):
        problems.append("placement or amount")
    if plan["unallocated_budget_usd"] is None or money(plan["unallocated_budget_usd"]) != money(reference["unallocated_budget_usd"]):
        problems.append("unallocated budget")
    metrics = {placement(m): m for m in plan["metrics"]}
    for expected in json.loads(reference["decision_metrics_json"]):
        key = placement(expected)
        found = metrics.get(key)
        if not found:
            problems.append(f"missing metric for {key}")
            continue
        for part in ("primary", "secondary"):
            for field, value in expected[part].items():
                if field not in found[part] or value != found[part][field]:
                    problems.append(f"{key} {part}.{field}")
        for field in ("spend_usd", "qualifying_outcomes"):
            if field in expected and found[field] != expected[field]:
                problems.append(f"{key} {field}")
    return problems


def check_cross_line_rules(req, funded):
    """Re-read signed terms instead of accepting the solver's bounds or forecasts."""
    errors = []
    shared = re.search(r"shared cap covers (ad_\d+) and (ad_\d+)", req.question)
    if shared:
        entries = re.findall(r"shared cap published and effective on (\S+) \w+ \$(\d+(?:\.\d+)?)", req.question)
        active = [(day, money(amount)) for day, amount in entries if day <= req.as_of]
        total = sum(v for (ad, _), v in funded.items() if ad in shared.groups())
        if not active or total > max(active)[1]:
            errors.append("shared cap")
    if "combined projected" in req.question and funded:
        # This release has two standalone alternatives and one overlapping bundle.
        text, bundle = req.question.split("Two-market bundle:")
        singles = {}
        for sentence in text.split(". "):
            if " spend $" in sentence:
                amount, ad, orders, installs, adverse = map(int, re.findall(r"\d+", sentence))
                singles[f"ad_{ad}"] = (amount, adverse, installs)
        data = list(map(int, re.findall(r"\d+", bundle.split("Buy each")[0])))
        price1, id1, _, price2, id2, _, n1, d1, n2, d2 = data
        together = {f"ad_{id1}": (price1, n1, d1), f"ad_{id2}": (price2, n2, d2)}
        spend = {ad: v for (ad, _), v in funded.items()}
        if len(spend) != len(funded):
            return errors + ["reused portfolio ad"]
        if spend == {ad: t[0] for ad, t in together.items()}:
            chosen = together.values()
        elif all(ad in singles and singles[ad][0] == value for ad, value in spend.items()):
            chosen = [singles[ad] for ad in spend]
        else:
            return errors + ["invalid portfolio prices"]
        if sum(n for _, n, _ in chosen) * 100 > req.secondary_limit_pct * sum(d for _, _, d in chosen):
            errors.append("pooled ceiling")
        local = re.search(r"(\d+)% uninstall cap", req.question)
        if local and any(n * 100 > int(local[1]) * d for _, n, d in chosen):
            errors.append("local ceiling")
    return errors


class Checker:
    """Read original inputs independently. Do not rely on the planner's exclusion flags."""

    def __init__(self, root, sample):
        self.db = sqlite3.connect(":memory:", uri=True)
        self.db.row_factory = sqlite3.Row
        for name in ("case_scopes", "delivery_report", "ads", "ad_limits", "ab_tests", "outcome_reports", "secondary_reports"):
            uri = (root / f"{name}.sqlite").resolve().as_uri() + "?mode=ro"
            self.db.execute(f"ATTACH ? AS {name}", (uri,))
        self.db.execute("PRAGMA query_only=ON")
        self.samples = {}
        if sample:
            with (root / "sample_output.csv").open(encoding="utf-8", newline="") as f:
                for row in csv.DictReader(f):
                    if row["case_id"] in self.samples:
                        raise ValueError("Duplicate worked case")
                    self.samples[row["case_id"]] = row

    def close(self):
        self.db.close()

    def check_pooled(self, req, plan, ids):
        pools = [p for p in plan.get("pooled", []) if set(p["delivery_ids"]) == ids]
        if len(pools) != 1 or pools[0]["status"] != "pooled":
            return ["missing pooled evidence"]
        pool = pools[0]
        total = n = d = 0
        spend = Decimal(0)
        assignment = None
        for key in ids:
            membership = self.db.execute("""
                SELECT comparison_id,arm_id FROM ab_tests WHERE delivery_id=? AND reported_on<=?
            """, (key, req.as_of)).fetchall()
            if len(membership) != 1 or (assignment and assignment != tuple(membership[0])):
                return ["arm mismatch"]
            assignment = tuple(membership[0])
            outcome = self.db.execute("""
                SELECT count,report_id,spend_usd FROM outcome_reports JOIN delivery_report USING(delivery_id)
                WHERE delivery_id=? AND event=? AND stage='outcome' AND reported_on<=?
                ORDER BY reported_on DESC LIMIT 1
            """, (key, req.success_event, req.as_of)).fetchone()
            audit = self.db.execute("""
                SELECT numerator,denominator,report_id FROM secondary_reports
                WHERE delivery_id=? AND metric=? AND reported_on<=? ORDER BY reported_on DESC LIMIT 1
            """, (key, req.secondary_metric, req.as_of)).fetchone()
            if not outcome or outcome[0] is None or not audit or audit[0] is None or not audit[1]:
                return ["incomplete pooled records"]
            if outcome[1] not in pool["outcome_report_ids"] or audit[2] not in pool["secondary"]["report_ids"]:
                return ["wrong pooled sources"]
            total += outcome[0]
            spend += money(outcome[2])
            n += audit[0]
            d += audit[1]
        all_ids = self.db.execute("""
            SELECT delivery_id FROM ab_tests WHERE comparison_id=? AND arm_id=? AND reported_on<=?
        """, (*assignment, req.as_of))
        if {r[0] for r in all_ids} != ids:
            return ["partial arm"]
        if not total or total != pool["qualifying_outcomes"] or spend != money(pool["spend_usd"]):
            return ["incorrect pooled results"]
        if (n, d) != (pool["secondary"]["numerator"], pool["secondary"]["denominator"]):
            return ["incorrect pooled audit"]
        margin = 100*n - req.secondary_limit_pct*d
        if (margin > 0 if req.secondary_operator == "<=" else margin < 0):
            return ["pooled audit failed"]
        return []

    def check(self, req, plan):
        errors = []
        if self.samples:
            errors += compare_sample(plan, self.samples[req.case_id])
        if plan["case_id"] != req.case_id:
            errors.append("wrong case")
        if plan["allocations"] is None:
            return errors
        funded = {}
        by_scope = {}
        for item in plan["allocations"]:
            ad, scope = placement(item)
            amount = money(item["allocation_usd"])
            if (ad, scope) in funded or amount <= 0 or amount != amount.quantize(Decimal(".01")):
                errors.append(f"invalid allocation {ad} {scope}")
            funded[ad, scope] = amount
            by_scope[scope] = by_scope.get(scope, Decimal(0)) + amount
            rows = self.db.execute("""
                SELECT d.delivery_id, s.max_spend_usd FROM case_scopes s
                JOIN delivery_report d USING(scope_id) JOIN ads a USING(ad_id)
                WHERE s.case_id=? AND s.scope_id=? AND s.eligible=1 AND a.ad_id=?
                AND a.campaign_id=? AND a.ad_source='campaign' AND d.delivery_date<=?
            """, (req.case_id, scope, ad, req.campaign_id, req.as_of)).fetchall()
            if not rows:
                errors.append(f"invalid or ambiguous placement {ad} {scope}")
                continue
            if plan.get("clearance") and any(
                plan["clearance"].get(row[0], {}).get("approved") is not True for row in rows
            ):
                errors.append("creative clearance absent")
            delivery, cap = rows[0]
            if cap is not None and by_scope[scope] > money(cap):
                errors.append("scope cap")
            limit = self.db.execute("""
                SELECT max_spend_usd,remaining_capacity FROM ad_limits
                WHERE scope_id=? AND ad_id=? AND effective_on<=? AND reported_on<=?
                ORDER BY effective_on DESC,reported_on DESC LIMIT 1
            """, (scope, ad, req.as_of, req.as_of)).fetchone()
            if limit and (limit[1] == 0 or (limit[0] is not None and amount > money(limit[0]))):
                errors.append("ad cap")
            if ("No partial blocks" in req.question or "full-budget alternatives" in req.question):
                if not limit or amount != money(limit[0]) or len(funded) > 1:
                    errors.append("invalid block")
            if len(rows) > 1:
                errors.extend(self.check_pooled(req, plan, {row[0] for row in rows}))
                continue
            if "combined projected" in req.question:
                # Projected rates are checked across selected lines below.
                continue
            signed = "signed seven-day reconciliation" in req.question.lower()
            result = self.db.execute("""
                SELECT count,report_id FROM outcome_reports WHERE delivery_id=? AND event=?
                AND stage='outcome' AND reported_on<=?
                AND (?=0 OR measurement_definition LIKE '%signed seven-day reconciliation%')
                ORDER BY reported_on DESC LIMIT 1
            """, (delivery, req.success_event, req.as_of, signed)).fetchone()
            metric = next((m for m in plan["metrics"] if m["delivery_id"] == delivery), None)
            if not result or not result[0] or not metric or (metric["qualifying_outcomes"], metric["outcome_report_id"]) != tuple(result):
                errors.append("invalid qualifying evidence")
            minimum = re.search(r"at least (\d+) confirmed outcomes", req.question)
            if minimum and result and (result[0] or 0) < int(minimum[1]):
                errors.append("minimum qualifying count")
            conditions = [(req.secondary_metric, req.secondary_operator, req.secondary_limit_pct)]
            if "zero live-mode misroutes" in req.question:
                conditions.append(("live_mode_misrouting_rate", "<=", Decimal(0)))
            for name, operator, threshold in conditions:
                audit = self.db.execute("""
                    SELECT numerator,denominator,report_id FROM secondary_reports
                    WHERE delivery_id=? AND metric=? AND reported_on<=?
                    ORDER BY reported_on DESC LIMIT 1
                """, (delivery, name, req.as_of)).fetchone()
                if not audit or not audit[1]:
                    errors.append(f"missing audit {name}")
                    continue
                n, d, source = audit
                if metric and name == req.secondary_metric and metric["secondary"]["report_id"] != source:
                    errors.append("wrong secondary snapshot")
                if n is None:
                    if "worst-case" in req.question and delivery in plan.get("bounds", {}):
                        count = re.search(r"records (\d+) misroutes among the (\d+)", req.question)
                        n = int(count[1]) + d - int(count[2]) if count else None
                    if n is None:
                        errors.append(f"pending audit {name}")
                        continue
                rate = Decimal(n * 100) / d
                if (rate > threshold if operator == "<=" else rate < threshold):
                    errors.append(f"failed audit {name}")
        errors.extend(check_cross_line_rules(req, funded))
        balance = money(plan["unallocated_budget_usd"])
        if balance < 0 or sum(funded.values()) + balance != req.budget_usd:
            errors.append("budget reconciliation")
        return errors
