"""Small counterexamples with answers derived independently of release rows."""
from decimal import Decimal
from fractions import Fraction
from itertools import product
from random import Random
from unittest import TestCase

from campaign.evidence import latest
from campaign.metrics import meets, rate_check, worst_case
from campaign.planner import Line, maximize


class Synthetic(TestCase):
    def test_inclusive_operators_and_display_rounding(self):
        self.assertTrue(meets(8, 100, "<=", 8))
        self.assertTrue(meets(94, 100, ">=", 94))
        self.assertIsNone(meets(0, 0, ">=", 0))
        self.assertIsNone(meets(None, 100, "<=", 10))
        row = dict(report_id="R", numerator=8004, denominator=100000)
        check = rate_check(row, "bad", "<=", Decimal("8"))
        self.assertEqual(check["value"], 8)
        self.assertIs(check["meets_limit"], False)

    def test_fixed_cohort(self):
        self.assertTrue(worst_case(0, 2, 100, 2)["meets_limit"])
        self.assertFalse(worst_case(1, 2, 100, 2)["meets_limit"])
        with self.assertRaises(ValueError):
            worst_case(99, 2, 100, 2)

    def test_published_and_effective(self):
        active = dict(reported_on="2026-01-02", effective_on="2026-01-03")
        future = dict(reported_on="2026-01-03", effective_on="2026-01-10")
        late = dict(reported_on="2026-01-09", effective_on="2026-01-04")
        for rows in ([late, active, future], [future, active, late]):
            self.assertEqual(latest(rows, "2026-01-05", effective=True), active)
        with self.assertRaises(ValueError):
            latest([active, active], "2026-01-05", effective=True)

    def test_non_greedy(self):
        lines = [Line(ad, market, 13500, Fraction(1, 1) / cost)
                 for (ad, market), cost in zip(product("AB", "NS"), [2, Fraction(5, 2), 4, 10])]
        actual = maximize(lines, 13500, {"N": 8000, "S": 5500}, [({"A"}, 7000)])
        self.assertEqual(actual, [1500, 5500, 6500, 0])

    def test_seeded_exhaustive_oracle(self):
        rng = Random(1212)
        for _ in range(50):
            budget, north, south, shared = [rng.randrange(10) for _ in range(4)]
            lines = [Line(ad, market, rng.randrange(6), Fraction(rng.randrange(1, 10), rng.randrange(1, 10)))
                     for ad, market in product("AB", "NS")]
            result = maximize(lines, budget, {"N": north, "S": south}, [({"A"}, shared)])
            def score(x):
                return sum(n * line.gain for n, line in zip(x, lines))
            best = max(score(x) for x in product(*(range(line.cap + 1) for line in lines))
                       if sum(x) <= budget and x[0] + x[1] <= shared
                       and x[0] + x[2] <= north and x[1] + x[3] <= south)
            self.assertEqual(score(result), best)
