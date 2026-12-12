import csv
from dataclasses import replace
import json
from pathlib import Path
from unittest import TestCase

from campaign.audit import inspect
from campaign.comparisons import reconstruct
from campaign.evidence import Archive, requests
from campaign.planner import propose
from evaluation.main import Checker, compare_sample, check_cross_line_rules
from main import run

ROOT = Path(__file__).resolve().parents[2] / "dataset"


class Release(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive = Archive(ROOT)
        cls.cases = {r.case_id: r for split in [True, False] for r in requests(ROOT, split)}

    def packet(self, name, **overrides):
        return self.archive.packet(replace(self.cases[name], **overrides))

    def delivery(self, name, identifier, cutoff):
        return next(d for d in self.packet(name, as_of=cutoff).deliveries if d.delivery_id == identifier)

    def test_inventory(self):
        report = inspect(self.archive)
        self.assertEqual((report["briefs"], report["scored"], report["samples"]), (30, 500, 37))
        self.assertEqual(report["assets"], {".jpg": 60, ".mp4": 28})
        self.assertEqual(report["comparisons"], 98)

    def test_every_source_within_cutoff(self):
        for name in self.cases:
            p = self.packet(name)
            for d in p.deliveries + p.peers:
                self.assertIn(d.scope["case_id"], (name, None))
                self.assertEqual(d.ad["campaign_id"], p.request.campaign_id)
                self.assertLessEqual(d.record["delivery_date"], p.request.as_of)
                for row in (d.outcome_history + d.secondary_history + d.limit_history +
                            d.segments + d.assignments):
                    self.assertLessEqual(row["reported_on"], p.request.as_of)
                    self.assertLessEqual(row.get("effective_on", ""), p.request.as_of)
                    self.assertEqual(row.get("delivery_id", d.delivery_id), d.delivery_id)

    def test_all_worked_allocations_and_metric_rows(self):
        with (ROOT / "sample_output.csv").open() as f:
            examples = list(csv.DictReader(f))
        self.assertEqual(len(examples), 37)
        self.assertEqual(sum(len(json.loads(x["decision_metrics_json"])) for x in examples), 270)
        for row in examples:
            with self.subTest(case=row["case_id"]):
                packet = self.packet(row["case_id"])
                self.assertFalse(compare_sample(propose(packet), row))
                for ref in json.loads(row["evidence_refs_json"]):
                    self.assertIn(ref["source_id"], packet.source_ids())

    def test_scored_smoke(self):
        report = run(ROOT, False)
        self.assertEqual(report["requests"], 500)
        self.assertFalse(report["check_failures"])

    def test_pending_to_zero(self):
        for day, n in [(5, None), (7, None), (8, 0)]:
            d = self.delivery("case_01", "delivery_04", f"2026-06-{day:02d}")
            self.assertEqual(d.audits["seven_day_uninstall_rate"]["numerator"], n)

    def test_reconciliation_suspends_approval(self):
        metric = "correct_practice_org_share_of_workflow_starts"
        for day, expected in [(8, None), (9, 85), (12, None), (17, None), (18, 85)]:
            d = self.delivery("case_189", "delivery_947", f"2026-11-{day:02d}")
            self.assertEqual(metric in d.audits, day >= 9)
            self.assertEqual(d.audits.get(metric, {}).get("numerator"), expected)

    def test_identical_text_different_signed_records(self):
        a, b = self.packet("case_164"), self.packet("case_323")
        self.assertEqual(a.request.question, b.request.question)
        self.assertTrue({d.delivery_id for d in a.deliveries}.isdisjoint(d.delivery_id for d in b.deliveries))
        self.assertEqual([propose(p)["allocations"][0]["ad_variant_id"] for p in (a, b)],
                         ["ad_01", "ad_05"])
        d = self.delivery("case_164", "delivery_923", "2026-01-29")
        self.assertEqual(d.outcome["count"], 23)
        self.assertTrue(any(r["count"] == 27 for r in d.outcome_history))

    def test_peer_and_archive_reference(self):
        p = self.packet("case_68")
        self.assertEqual([d.delivery_id for d in p.peers], ["delivery_1977"])
        self.assertTrue(all(d.ad["ad_source"] == "campaign" for d in p.deliveries))
        p = self.packet("case_46")
        self.assertFalse(p.peers)
        self.assertIn("delivery_1963", p.source_ids())

    def test_blocks_and_incentives(self):
        fixed = propose(self.packet("case_54"))
        self.assertEqual(fixed["unallocated_budget_usd"], 10)
        self.assertEqual(sorted(v["projected_outcomes"] for v in fixed["forecasts"].values()), [7, 11])
        net = propose(self.packet("case_59"))
        self.assertEqual(net["forecasts"]["delivery_832"]["projected_net_usd"], 46.65)
        self.assertEqual(propose(self.packet("case_470"))["allocations"], [])

    def test_portfolio(self):
        for name, amounts in [("case_293", [60, 60]), ("case_442", [42, 58])]:
            plan = propose(self.packet(name))
            self.assertEqual([a["allocation_usd"] for a in plan["allocations"]], amounts)
            self.assertEqual(len(plan["forecasts"]), 4)

    def test_two_guards_and_bounded_audit(self):
        self.assertEqual(propose(self.packet("case_429"))["allocations"], [])
        for case, winner, high in [("case_642", "ad_191", 2), ("case_643", "ad_107", 3)]:
            plan = propose(self.packet(case))
            self.assertEqual(plan["allocations"][0]["ad_variant_id"], winner)
            self.assertEqual(next(iter(plan["bounds"].values()))["worst_pct"], high)
            pending = next(m for m in plan["metrics"] if m["ad_variant_id"] == "ad_191")
            self.assertIsNone(pending["secondary"]["meets_limit"])

    def test_creative_clearance_deferred(self):
        for case in ["case_71", "case_638", "case_639"]:
            self.assertIsNone(propose(self.packet(case))["allocations"])

    def test_assignment_blocks(self):
        for case, status in [("case_107", "pooled"), ("case_58", "unsettled_outcomes"),
                             ("case_52", "separate_placements"), ("case_457", "pooled")]:
            p = self.packet(case)
            arm = next(iter(reconstruct(p).values()))["arm_02"]
            self.assertEqual(arm["status"], status)
            self.assertEqual(len(arm["delivery_ids"]), 2)
            if status == "pooled":
                rows = [d for d in p.deliveries if d.delivery_id in arm["delivery_ids"]]
                self.assertEqual(arm["qualifying_outcomes"], sum(d.outcome["count"] for d in rows))

    def test_independent_checker_rejects_tampering(self):
        checker = Checker(ROOT, False)
        self.addCleanup(checker.close)
        p = self.packet("case_01")
        plan = propose(p)
        self.assertEqual(checker.check(p.request, plan), [])
        plan["allocations"][0]["allocation_usd"] = 1000
        errors = checker.check(p.request, plan)
        self.assertIn("budget reconciliation", errors)
        self.assertIn("scope cap", errors)

    def test_infeasible_portfolios_and_shared_limit(self):
        both = {("ad_13", "Seattle"): 60, ("ad_12", "Boston"): 60}
        self.assertEqual(check_cross_line_rules(self.cases["case_293"], both), [])
        self.assertIn("local ceiling", check_cross_line_rules(self.cases["case_442"], both))
        self.assertIn("invalid portfolio prices", check_cross_line_rules(
            self.cases["case_293"], {("ad_13", "Seattle"): 42}))
        self.assertIn("shared cap", check_cross_line_rules(
            self.cases["case_82"], {("ad_135", "N"): 72, ("ad_136", "W"): 39}))

    def test_reviewed_creatives_and_guardrails(self):
        from campaign.clearance import Reviewer
        reviewer = Reviewer(self.archive)
        for name, winner in [("case_71", "ad_200"), ("case_192", "ad_201"),
                             ("case_638", "ad_188"), ("case_639", None),
                             ("case_513", None), ("case_58", "ad_131"),
                             ("case_161", "ad_92"), ("case_449", "ad_173")]:
            with self.subTest(case=name):
                plan = propose(self.packet(name), reviewer)
                self.assertEqual([x["ad_variant_id"] for x in plan["allocations"]],
                                 [winner] if winner else [])

    def test_stale_window_defers(self):
        from campaign.clearance import Reviewer
        packet = self.packet("case_71")
        first, *others = packet.deliveries
        changed = replace(first, segments=first.segments[1:])
        plan = propose(replace(packet, deliveries=(changed, *others)), Reviewer(self.archive))
        self.assertIsNone(plan["allocations"])

    def test_independent_pooled_check(self):
        checker = Checker(ROOT, False)
        self.addCleanup(checker.close)
        packet = self.packet("case_107")
        plan = propose(packet)
        self.assertFalse(checker.check(packet.request, plan))
        plan["pooled"][0]["qualifying_outcomes"] += 1
        self.assertIn("incorrect pooled results", checker.check(packet.request, plan))
