import json
from pathlib import Path
from shutil import which
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless

from campaign.creative import contrasts, describe, export_review, sample_frames, windows
from campaign.evidence import Archive, requests

ROOT = Path(__file__).resolve().parents[2] / "dataset"


class CreativeEvidence(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive = Archive(ROOT)
        cls.packets = {r.case_id: cls.archive.packet(r) for split in (True, False)
                       for r in requests(ROOT, split) if r.case_id in
                       {"case_640", "case_641", "case_71", "case_34", "case_52"}}

    def test_language_and_cta(self):
        isolated = contrasts(self.packets["case_640"])["ab-test_640"]
        bundled = contrasts(self.packets["case_641"])["ab-test_641"]
        self.assertTrue(isolated["copy_only_candidate"])
        self.assertFalse(bundled["copy_only_candidate"])
        self.assertEqual(bundled["observed_changes"], ["copy", "cta"])

    def test_contamination(self):
        findings = contrasts(self.packets["case_52"])["ab-test_52"]
        self.assertIn("assignment_concern", findings["flags"])
        self.assertFalse(findings["copy_only_candidate"])

    def test_coverage(self):
        p = self.packets["case_71"]
        a, b = [d for d in p.deliveries if d.assignments]
        self.assertEqual(a.ad["media_path"], b.ad["media_path"])
        self.assertEqual(windows(a), [[400, 4400]])
        self.assertEqual(windows(b), [[31700, 35800]])
        self.assertEqual(contrasts(p)["ab-test_71"]["observed_changes"], ["coverage"])

    def test_exclusive_end_and_gap(self):
        self.assertEqual(sample_frames(list(range(10)), [(1, 3), (6, 9)]), [1, 2, 6, 7, 8])
        with self.assertRaises(ValueError):
            sample_frames([1, 20], [(3, 20)])

    def test_segment_denominator(self):
        d = next(d for d in self.packets["case_34"].deliveries if d.segments)
        for r in describe(d)["segment_engagement"]:
            self.assertAlmostEqual(r["clicks_per_100"], r["cta_clicks"] * 100 / r["playbacks_at_start"], places=4)

    @skipUnless(which("ffmpeg") and which("ffprobe"), "FFmpeg unavailable")
    def test_extract_actual_frames(self):
        with TemporaryDirectory() as tmp:
            target = Path(tmp) / "review"
            export_review(self.archive, self.packets["case_71"], target)
            items = json.loads((target / "manifest.json").read_text())
            self.assertEqual(len(list(target.glob("*.png"))), 18)
            for item in items.values():
                for asset in item["inspection"]:
                    for frame in asset.get("frames", []):
                        self.assertTrue(any(a <= float(frame["original_ms"]) < b
                                            for a, b in item["recorded_windows_ms"]))
