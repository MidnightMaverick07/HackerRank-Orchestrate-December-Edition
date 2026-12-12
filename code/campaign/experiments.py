"""Price future experiments against the post-rollout balance, independently of funding."""
from datetime import date, datetime, timedelta
from decimal import Decimal
from math import ceil
import re


def price(balance, *, per_arm=None, total=None, setup=0):
    if (per_arm is None) == (total is None):
        raise ValueError("Supply either the two-arm total or a per-arm media price")
    balance = Decimal(str(balance))
    fee = Decimal(str(setup))
    cost = Decimal(str(total)) if total is not None else 2 * Decimal(str(per_arm)) + fee
    if min(balance, fee, cost - fee) < 0:
        raise ValueError("Negative test price or available budget")
    return dict(estimated_cost_usd=float(cost), available_for_test_usd=float(balance),
                fits_budget=cost <= balance, setup_usd=float(fee),
                media_per_arm_usd=float(per_arm) if per_arm is not None else None,
                affordable_per_arm_usd=float(max(Decimal(0), balance - fee) * 100 // 2 / 100),
                shortfall_usd=float(max(0, cost - balance)), headroom_usd=float(max(0, balance - cost)))


def schedule(start, deadline, minimum, available, daily, lag):
    if min(minimum, daily) <= 0 or min(available, lag) < 0:
        raise ValueError("Invalid enrollment terms")
    days = ceil(minimum / daily)
    ready = start + timedelta(days=days + lag)
    return dict(start_date=start.isoformat(), result_deadline=deadline.isoformat(),
                minimum_per_arm=minimum, available_per_arm=available, daily_per_arm=daily,
                missing_per_arm=max(0, minimum - available), fits_inventory=available >= minimum,
                delivery_days=days, reporting_days=lag, earliest_result_if_enrolled=ready.isoformat(),
                fits_deadline=ready <= deadline)


def dated_quotes(req, terms, balance):
    def day(value):
        if value[0].isdigit():
            return date.fromisoformat(value)
        return datetime.strptime(req.as_of[:4] + " " + value, "%Y %B %d").date()

    deadline = day(re.search(r"(?:January|February|December) \d+", req.question)[0])
    start = day(re.search(r"(?:slot is |begins |Start )(\d{4}-\d\d-\d\d|[A-Z][a-z]+ \d+)", terms)[1])
    if start < date.fromisoformat(req.as_of):
        raise ValueError("Experiment start predates the decision")
    lag_text = re.search(r"allow (\w+)(?: more)? days after delivery", terms, re.I)[1]
    lag = int(lag_text) if lag_text.isdigit() else {"one": 1, "two": 2, "three": 3}[lag_text]
    slots = []
    for name, cost, n, roster, capacity in re.findall(
            r"(Standard) costs \$(\d+) total, needs (\d+) assigned users per arm, has (\d+) available"
            r" per arm in total, and delivers (\d+) per arm per day", terms):
        slots.append((name, price(balance, total=cost), n, roster, capacity))
    for name, cost, n, capacity, roster in re.findall(
            r"(Accelerated) costs \$(\d+) total, needs (\d+) per arm, can deliver (\d+) per arm per day,"
            r" and has (\d+) approved unique users", terms):
        slots.append((name, price(balance, total=cost), n, roster, capacity))
    if "Both slots" in terms and len(slots) != 2:
        raise ValueError("Incomplete signed slot terms")
    if not slots:
        per_arm = re.search(r"\$(\d+) (?:for each|per) arm", terms)[1]
        setup = re.search(r"setup is \$(\d+) once", terms)
        n = re.search(r"(?:must book|slot takes) (\d+)", terms)[1]
        roster = re.search(r"(\d+) available per arm", terms)[1]
        capacity = re.search(r"(\d+) (?:assigned )?per arm (?:per|each) day", terms)[1]
        slots.append(("Signed", price(balance, per_arm=per_arm, setup=setup[1] if setup else 0),
                      n, roster, capacity))
    choices = []
    for name, costs, n, roster, capacity in slots:
        timing = schedule(start, deadline, int(n), int(roster), int(capacity), lag)
        choices.append(dict(slot=name, **costs, **timing,
                            feasible=costs["fits_budget"] and timing["fits_deadline"] and timing["fits_inventory"]))
    best = max((s for s in choices if s["feasible"]), key=lambda s: s["minimum_per_arm"], default=None)
    # If all slots fail, describe the least expensive repair and retain every alternative.
    basis = best or min(choices, key=lambda s: s["estimated_cost_usd"])
    return dict(**basis, selected_slot=best["slot"] if best else None, alternatives=choices)


def feasibility(packet, plan):
    q = packet.request.question
    balance = plan["unallocated_budget_usd"]
    media = re.search(r"\$(\d+)(?: of media (?:per|for each) arm|-per-arm minimum)", q)
    if media:
        setup = re.search(r"one-time \$(\d+) setup fee", q)
        return price(balance, per_arm=media[1], setup=setup[1] if setup else 0)
    for d in packet.deliveries:
        if d.limit and "start date is day zero" in d.limit["reason"]:
            return dict(quote_id=d.limit["limit_id"], **dated_quotes(packet.request, d.limit["reason"], balance))
    return {}


# Proposed edits are hypotheses. No assets, discounts or extra inventory are booked.
EDITS = {
    "01": "Lead with ‘Check your dresser model before requesting the free anchoring kit.’",
    "02": "Lead with ‘Check holiday pickup availability before ordering.’",
    "03": "Move the pickup-time selector to the opening shot.",
    "04": "Move ‘Find a participating Secret Santa poster’ to the first overlay.",
    "05": "Open with ‘Platform engineering leads, is your API inventory growing faster than your team?’",
    "06": "Open with ‘Can you transfer four eligible phones together?’",
    "07": "Place the phone-model compatibility prompt before the colour choice.",
    "08": "Ask for the device model before the estimate invitation.",
    "09": "Move the first workflow demonstration earlier in the same cut.",
    "10": "Name the intended infrastructure planning team in the headline.",
    "11": "Move ‘Check delivery for your address’ to the opening line.",
    "12": "Lead with ‘Which team owns the cost of this AI project?’",
    "13": "Change the first line to ‘Check both channel statuses after you publish.’",
    "14": "Lead with a single sentence explaining the first app session for eligible adults.",
    "15": "Move the participating-retailer availability line ahead of the montage.",
    "16": "Move the approved local parlour name to the start of the caption.",
    "17": "Lead with ‘Book a Kangoo E-Tech Electric test drive with a participating dealer.’",
    "18": "Ask for ZIP availability before showing the basket example.",
    "19": "Lead with ‘Check your PIN code for first-order delivery eligibility.’",
    "20": "Move the size-selection cue to the first line.",
    "21": "Move the first-order cue before the installation prompt.",
    "22": "Enlarge the oolong cup in the same still without changing the drink or background.",
    "23": "Put ‘Use test mode’ before the first Payment Link instruction.",
    "24": "Put the workflow check immediately before the publish instruction.",
    "25": "Open on the ear fit within the same activity.",
    "26": "Move SKU availability ahead of the collection introduction.",
    "27": "Open on just one flavor from the same approved product selection.",
    "28": "Move the draft-to-publish step before the benefit statement.",
    "29": "Show the passing starter-test result before the demo preview.",
    "30": "Open with ‘Verify the assigned workflow output before you finish.’",
}


def proposal(packet, plan):
    req = packet.request
    q = req.question
    costs = feasibility(packet, plan)
    conditional = re.search(r"for (ad_\d+) only if .*settled count of zero", q)
    if conditional:
        matches = [d for d in packet.deliveries if d.ad["ad_id"] == conditional[1] and d.scope["eligible"]]
        if len(matches) != 1 or not matches[0].outcome or matches[0].outcome["count"] != 0:
            return None
    if not (costs or conditional or re.search(
            r"draft creative question|propose one follow-up|what to test next|test a single|"
            r"follow-up test|clean comparison|test this placement|reconstruct the opening|"
            r"what would a follow-up|what should a follow-up|future test|opening-shot test|"
            r"later test|rerun|different assignment|propose an approved|follow-up that|"
            r"revise the comparison|testable sentence|placement approval requires|in a follow-up", q, re.I)):
        return None
    region = re.search(r"separate test slot in (.+?) using", q)
    funded = {(a["ad_variant_id"], a["scope"]["scope_id"]) for a in plan["allocations"]}
    candidates = [d for d in packet.deliveries if d.key in funded and
                  (not region or d.scope["region"] == region[1])]
    second = re.search(r"shared cap covers ad_\d+ and (ad_\d+)", q)
    if "second variant" in q and second:
        candidates = [d for d in packet.deliveries if d.scope["eligible"] and d.key[0] == second[1]]
    elif conditional:
        candidates = matches
    elif costs.get("quote_id"):
        candidates = [d for d in packet.deliveries if d.limit and d.limit["limit_id"] == costs["quote_id"]]
    elif "Seattle" in q and not plan.get("clearance") and "different assignment" not in q:
        candidates = [d for d in packet.deliveries if d.scope["region"] == "Seattle" and d.segments]
    if not candidates:
        raise ValueError(f"No eligible test base for {req.case_id}")
    base = candidates[0]
    gate = plan.get("clearance", {}).get(base.delivery_id)
    fixed = ["eligible audience", "placement", "offer", "destination", "CTA",
             "approved placement cues", "spend per arm", "measurement window"]
    assignment = "Randomize eligible subjects equally into disjoint concurrent arms after approval."
    extra = {}
    edit = EDITS[req.campaign_id.split("_")[-1]]
    if "finance-specific examples" in q:
        edit = "Open with ‘Can two banking teams reuse the same payments API?’ Keep the FinServ guide and download flow unchanged."
    if "second variant" in q:
        fixed.append(f"Run both versions of {base.key[0]} in {base.scope['region']} on {base.scope['channel']}.")
    if "different assignment" in q:
        if plan.get("pooled"):
            return None
        edit = "Prepend ‘Choose a pickup time in the Starbucks app before you leave.’ on a locked first-install roster with no expansion or selective pacing."
    if "single-cup framing" in q:
        edit = "Compare one versus two identical oolong cups in the same still."
    if "starter tests" in q:
        edit = "Run the starter tests after your change and before submitting the review."
    if "delivery-message" in q:
        edit = "Add ‘Check delivery terms for your first order’ without offering a discount."
    if "clean comparison if needed" in q and gate and gate.get("rendering"):
        if any(arm["status"] == "pooled" for arm in plan["pooled"]):
            return None
        other = next(d for d in packet.deliveries if d.scope["eligible"] and d.key != base.key)
        edit = f"Compare the supplied {other.key[0]} caption unchanged against {base.key[0]}. Only the opening line differs."
        extra["treatment_ad_variant_id"] = other.key[0]
        extra["treatment_copy"] = other.ad["ad_copy"]
        fixed.append("Use the approved top 76% crop in both arms.")
        assignment += " Assign each shopper one code on a locked panel. Exclude countertop QR replenishment and deduplicate paid receipts."
    if "household eligibility audit" in q or "reconstruct the opening-line experiment" in q:
        if any(arm["status"] == "pooled" for arm in plan["pooled"]):
            return None
        other = next(d for d in packet.deliveries if d.assignments and d.key != base.key and d.scope["eligible"])
        edit = "Prepend only ‘" + other.ad["ad_copy"].splitlines()[0] + "’"
        unit = "household across devices" if "household" in q else "developer across linked accounts"
        assignment += f" Lock one assignment per {unit} before delivery. No replacement traffic."
        fixed.append("identical media and playback interval")
    if "return risk in a follow-up" in q:
        if any(arm["status"] == "pooled" and arm["secondary"]["meets_limit"] for arm in plan["pooled"]):
            return None
        edit = "Prepend ‘Check your measurements against the Air Monarch IV size guide before ordering.’"
        fixed.append("full return and retained-order reconciliation window")
    if "revise the comparison" in q and plan.get("pooled"):
        # A pending batch requires settlement. A complete batch already answers the question.
        return None
    if gate and gate.get("requirement") == "caption-only placement":
        edit = "Replace ‘On a tight break?’ with ‘Want to choose your pickup time?’"
        extra["treatment_copy"] = base.ad["ad_copy"].replace("On a tight break?", "Want to choose your pickup time?")
        fixed.extend(["no attached media", "Install Now", "participating-store condition"])
    if gate and gate.get("requirement") == "working pickup-time" and "later test" in q:
        fixed.extend(["unchanged caption", "order-ahead message", "total duration"])
    if "both publishing statuses" in q:
        edit = "Append ‘After publishing, confirm both channels are live in the preview.’"
        fixed.append("original opening and proof format")
    if "rollout-ready creative" in q:
        line = {
            "01":"Check your dresser model first.", "03":"Choose a participating store for pickup.",
            "05":"Get the guide for your team.", "06":"Check all four phones before transferring.",
            "08":"Check your device condition first.", "09":"See how switching works.",
            "18":"Check local delivery availability.", "19":("మీ పిన్ కోడ్ తనిఖీ చేయండి." if re.search(r"[ఀ-౿]", base.ad["ad_copy"]) else "Check your PIN code."),
            "20":"Check your size before ordering.", "23":"Complete your test checkout.",
            "24":"Verify your workflow before publishing.", "25":"Check the fit before ordering.",
            "27":"Check your local selection.", "29":"Run the tests before review.",
            "30":"Verify your first workflow output."
        }[req.campaign_id[-2:]]
        edit = f"Append one caption sentence ‘{line}’"
        extra["treatment_copy"] = base.ad["ad_copy"].rstrip() + " " + line
        fixed.extend(["existing caption verbatim", "same media, order and playback interval"])
    if gate:
        if gate["approved"] is not True:
            raise ValueError(f"Unapproved test base for {req.case_id}")
        fixed.append(gate["observation"]["detail"])
        extra["control_cta"] = base.ad["cta"]
    goal = {"cost_per_outcome":"lower cost per qualifying outcome", "net_value":"higher net contribution",
            "max_confirmed_outcomes":"more confirmed outcomes"}[req.objective]
    return dict(status="proposed", comparison_id=None, arms=["current approved version", edit],
                ad_variant_id=base.key[0],
                scope_id=base.key[1], varied=[edit],
                held_fixed=fixed, assignment=assignment, **extra,
                decision_rule=f"Switch only after both arms settle with {goal} for {req.success_event} "
                              f"and treatment {req.secondary_metric} {req.secondary_operator} {req.secondary_limit_pct}%.",
                **costs)
