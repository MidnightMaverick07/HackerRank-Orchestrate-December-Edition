from datetime import date
from pathlib import Path
from unittest import TestCase

from campaign.evidence import Archive, requests
from campaign.experiments import price, proposal, schedule
from campaign.planner import propose

ROOT = Path(__file__).resolve().parents[2] / "dataset"


class Experiments(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive = Archive(ROOT)
        cls.cases = {r.case_id: r for split in [True, False] for r in requests(ROOT, split)}

    def experiment(self, n):
        packet = self.archive.packet(self.cases[f"case_{n}"])
        plan = propose(packet)
        balance = plan["unallocated_budget_usd"]
        result = proposal(packet, plan)
        self.assertEqual(plan["unallocated_budget_usd"], balance)
        return result

    def test_two_arms_and_one_setup(self):
        terms = price(55.99, per_arm=24, setup=8)
        self.assertEqual(terms["shortfall_usd"], .01)
        self.assertEqual(terms["affordable_per_arm_usd"], 23.99)
        self.assertFalse(terms["fits_budget"])
        with self.assertRaises(ValueError):
            price(50, per_arm=25, total=50)

    def test_balance_after_rollout(self):
        self.assertEqual(self.experiment(636)["headroom_usd"], 10)
        short = self.experiment(637)
        self.assertEqual(short["shortfall_usd"], 20)
        self.assertNotIn("fits_deadline", short)

    def test_distinct_constraints(self):
        self.assertTrue(self.experiment(50)["feasible"])
        self.assertFalse(self.experiment(88)["fits_budget"])
        self.assertTrue(self.experiment(138)["fits_deadline"])
        self.assertFalse(self.experiment(426)["fits_deadline"])
        self.assertEqual(self.experiment(433)["selected_slot"], "Accelerated")
        blocked = self.experiment(459)
        self.assertIsNone(blocked["selected_slot"])
        self.assertEqual(blocked["missing_per_arm"], 3)
        self.assertFalse(blocked["alternatives"][0]["fits_deadline"])

    def test_round_up_delivery_then_add_reporting(self):
        terms = schedule(date(2026, 12, 30), date(2027, 1, 3), 13, 13, 12, 2)
        self.assertEqual(terms["earliest_result_if_enrolled"], "2027-01-03")
        self.assertTrue(terms["fits_deadline"])

    def test_contaminated_assignment(self):
        self.assertEqual(self.experiment(219)["ad_variant_id"], "ad_13")
        self.assertIsNone(self.experiment(412))
