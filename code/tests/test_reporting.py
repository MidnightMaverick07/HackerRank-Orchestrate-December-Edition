import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from campaign.evidence import Archive, requests
from campaign.reporting import FIELDS, publish
from evaluation.output import check_row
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

    def test_failed_publish_preserves_previous_file(self):
        row = self.trace("case_433")["recommendation"]
        target = self.folder / "previous.csv"
        target.write_text("previous")
        for invalid in [None, [1], [{"bad": float("nan")}]]:
            row[FIELDS[1]] = invalid
            with self.assertRaises(ValueError):
                publish(target, [row], ["case_433"])
            self.assertEqual(target.read_text(), "previous")
