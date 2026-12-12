import csv
from dataclasses import replace
from campaign.metrics import signed_value
from evaluation.economics import check_values, unit_value
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from campaign.evidence import Archive, requests
from campaign.reporting import FIELDS, publish
from evaluation.output import check_row
from evaluation.creative import check_creative
from main import run

ROOT = Path(__file__).resolve().parents[2] / "dataset"


class Reporting(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive = Archive(ROOT)
        cls.cases = {r.case_id: r for r in requests(ROOT, False)}
        cls.temp = TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.folder = Path(cls.temp.name)
        cls.output = cls.folder / "output.csv"
        report = run(ROOT, False, traces=cls.folder, output=cls.output)
        assert not report["check_failures"]

    def trace(self, name):
        with (self.folder / (name + ".jsonl")).open() as stream:
            return {r["stage"]: r["data"] for r in map(json.loads, stream)}

    def test_coverage_and_reports(self):
        with self.output.open(newline="") as stream, (ROOT / "output.csv").open() as template:
            rows = csv.DictReader(stream)
            self.assertEqual(rows.fieldnames, next(csv.reader(template)))
            self.assertEqual([row["case_id"] for row in rows], list(self.cases))
        report = (self.folder / "evaluation/evaluation.md").read_text()
        self.assertEqual(report.count("| PASS |"), len(self.cases))
        self.assertIn("$0.00", (self.folder / "evaluation/usage_report.md").read_text())

    def test_tampering(self):
        trace = self.trace("case_433")
        row = trace["recommendation"]
        row["comparisons_json"][-1]["fits_deadline"] = False
        row["evidence_refs_json"].append(dict(source_id="invented", detail="unsupported"))
        errors = check_row(self.archive.packet(self.cases["case_433"]), trace["proposal"], row)
        self.assertIn("test schedule", errors)
        self.assertIn("evidence coverage", errors)

    def test_pool_and_pending(self):
        self.assertIn("192 qualifying", self.trace("case_412")["recommendation"]["rationale"])
        self.assertIn("worst case", self.trace("case_642")["recommendation"]["rationale"])

    def test_explain_rank_and_caps(self):
        rationale = self.trace("case_332")["recommendation"]["rationale"]
        for term in ("$4.83", "$6.45", "shared $105 cap", "$70 capacity"):
            self.assertIn(term, rationale)
        booking = self.trace("case_197")["recommendation"]["rationale"]
        self.assertIn("20 whole outcomes", booking)
        self.assertIn("32 whole outcomes", booking)
        self.assertIn("Only one complete reservation", booking)

    def test_explain_confounding_and_pending(self):
        for name, phrase in [("case_596", "household overlap"), ("case_561", "to settle"),
                             ("case_612", "Compare whole deliveries only")]:
            record = self.trace(name)["recommendation"]["comparisons_json"][0]
            self.assertIn(phrase, record["finding"])

    def creative_errors(self, name, trace):
        packet = self.archive.packet(self.cases[name])
        return check_creative(packet, trace["proposal"], trace["recommendation"], self.archive)

    def test_caption_only_and_video_are_distinct(self):
        trace = self.trace("case_570")
        test = trace["recommendation"]["comparisons_json"][-1]
        self.assertEqual(test["ad_variant_id"], "ad_12")
        self.assertIn("pickup time", test["treatment_copy"])
        test["ad_variant_id"] = "ad_13"
        self.assertIn("test conflicts with approval", self.creative_errors("case_570", trace))
        video = self.trace("case_236")["recommendation"]
        self.assertIn("244/6772", video["creative_recommendations_json"][-1]["reference"])
        self.assertIn("unchanged caption", video["comparisons_json"][-1]["held_fixed"])

    def test_window_and_gallery_identity(self):
        trace = self.trace("case_71")
        cue = next(iter(trace["proposal"]["clearance"].values()))["observation"]
        cue["detail"] = "00:19.000 Outside the delivered cut."
        self.assertIn("cue outside playback", self.creative_errors("case_71", trace))
        trace = self.trace("case_303")
        for gate in trace["proposal"]["clearance"].values():
            gate["observation"]["assets"].reverse()
        self.assertIn("unverified media or order", self.creative_errors("case_303", trace))

    def test_language_and_confounding(self):
        isolated = self.trace("case_640")["recommendation"]["comparisons_json"][0]["finding"]
        self.assertIn("te-IN", isolated)
        self.assertIn("isolates this translation", isolated)
        bundled = self.trace("case_641")["recommendation"]["comparisons_json"][0]["finding"]
        self.assertIn("translation and CTA effects cannot be separated", bundled)
        trace = self.trace("case_455")
        test = trace["recommendation"]["comparisons_json"][-1]
        self.assertIn("మీ పిన్ కోడ్", test["treatment_copy"])
        test["treatment_copy"] = "Check your PIN code."
        self.assertIn("test removes approved copy", self.creative_errors("case_455", trace))

    def test_locked_crop_and_rerun(self):
        trace = self.trace("case_52")
        test = trace["recommendation"]["comparisons_json"][-1]
        self.assertEqual(test["treatment_ad_variant_id"], "ad_167")
        test["treatment_copy"] = "Unauthorized replacement"
        self.assertIn("modified locked caption", self.creative_errors("case_52", trace))
        self.assertIn("mandatory full image", self.trace("case_639")["recommendation"]["rationale"])
        self.assertIn("2026-09-01", self.trace("case_58")["recommendation"]["comparisons_json"][0]["finding"])

    def test_requested_second_variant(self):
        trace = self.trace("case_264")
        test = trace["recommendation"]["comparisons_json"][-1]
        self.assertEqual(test["ad_variant_id"], "ad_25")
        self.assertIn("banking", test["varied"][0])
        test["ad_variant_id"] = "ad_24"
        test["scope_id"] = trace["proposal"]["allocations"][0]["scope"]["scope_id"]
        self.assertIn("wrong second variant", self.creative_errors("case_264", trace))

    def test_shortened_contribution_terms(self):
        for number, winner in [(36, "ad_09"), (44, "ad_50"), (158, "ad_123"),
                               (296, "ad_124"), (532, "ad_11"), (569, "ad_51")]:
            with self.subTest(case=number):
                row = self.trace(f"case_{number}")["recommendation"]
                self.assertEqual(row["allocations_json"][0]["ad_variant_id"], winner)
                values = sorted(m["unit_contribution_usd"] for m in row["decision_metrics_json"])
                self.assertEqual(values, [22 if number < 200 else 18, 25])

    def test_decimal_and_future_terms(self):
        req = self.cases["case_296"]
        second = next(d for d in self.archive.packet(req).deliveries if d.key[0] == "ad_124")
        updated = replace(req, question=req.question.replace("$25 for", "$25.75 for"))
        for parser in (signed_value, unit_value):
            self.assertEqual(parser(updated, second), 25.75)
            self.assertIsNone(parser(replace(updated, as_of="2026-06-15"), second))

    def test_reservation_only_incentive(self):
        row = self.trace("case_145")["recommendation"]
        packet = self.archive.packet(self.cases["case_145"])
        record = next(m for m in row["decision_metrics_json"] if m["ad_variant_id"] == "ad_92")
        self.assertEqual(record["primary"]["status"], "projected")
        self.assertEqual(record["primary"]["value"], 18 * (28 - 2) - 125)
        record["forecast"]["projected_outcomes"] += 1
        self.assertIn("reservation forecast mismatch", check_values(packet, row))

    def test_detect_missing_second_price(self):
        row = self.trace("case_296")["recommendation"]
        packet = self.archive.packet(self.cases["case_296"])
        record = next(m for m in row["decision_metrics_json"] if m["ad_variant_id"] == "ad_124")
        del record["unit_contribution_usd"]
        record["primary"]["value"] = None
        self.assertIn("wrong unit contribution", check_values(packet, row))
        self.assertIn("net value mismatch", check_values(packet, row))

    def test_failed_publish_preserves_previous_file(self):
        row = self.trace("case_433")["recommendation"]
        target = self.folder / "previous.csv"
        target.write_text("previous")
        for invalid in [None, [1], [{"bad": float("nan")}]]:
            row[FIELDS[1]] = invalid
            with self.assertRaises(ValueError):
                publish(target, [row], ["case_433"])
            self.assertEqual(target.read_text(), "previous")
