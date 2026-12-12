from fractions import Fraction
from pathlib import Path
from unittest import TestCase

from campaign.evidence import Archive, requests
from campaign.planner import propose
from evaluation.main import Checker
from evaluation.optimality import linear, verify

ROOT = Path(__file__).resolve().parents[2] / "dataset"


class Optimality(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive = Archive(ROOT)
        cls.cases = {r.case_id: r for r in requests(ROOT, False)}

    def test_feasible_but_inferior_placement(self):
        req = self.cases["case_359"]
        packet = self.archive.packet(req)
        plan = propose(packet)
        self.assertTrue(verify(packet, plan)["verified"])
        plan["allocations"][0]["ad_variant_id"] = "ad_118"
        checker = Checker(ROOT, False)
        self.addCleanup(checker.close)
        self.assertEqual(checker.check(req, plan), [])
        self.assertFalse(verify(packet, plan)["verified"])

    def test_no_spend_is_not_a_shortcut(self):
        for name in ("case_442", "case_197", "case_412"):
            packet = self.archive.packet(self.cases[name])
            plan = propose(packet)
            self.assertTrue(verify(packet, plan)["verified"])
            plan["allocations"] = []
            self.assertFalse(verify(packet, plan)["verified"])

    def test_ties_and_subcent_amounts(self):
        gains = dict(a=1, b=1)
        limits = {frozenset(gains): 1}
        self.assertTrue(linear(gains, limits, dict(b=1))["verified"])
        self.assertFalse(linear(gains, limits, dict(a=Fraction(1, 200), b=Fraction(199, 200)))["verified"])

    def test_crossing_groups_require_a_different_proof(self):
        limits = {frozenset("ab"): 10, frozenset("bc"): 10, frozenset("abc"): 20}
        self.assertFalse(linear(dict(a=2, b=3, c=2), limits, dict(b=10))["verified"])
