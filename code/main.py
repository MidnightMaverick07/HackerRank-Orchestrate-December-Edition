"""Generate and check campaign recommendations."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path

from campaign.audit import inspect
from campaign.clearance import Reviewer
from campaign.creative import contrasts, describe, export_review
from campaign.comparisons import reconstruct
from campaign.evidence import Archive, requests
from campaign.planner import propose
from campaign.experiments import proposal
from campaign.reporting import render, publish
from evaluation.main import Checker
from evaluation.output import check_row, reports
from evaluation.creative import check_creative
from evaluation.economics import check_values
from evaluation.optimality import verify


def run(root, sample, case_id=None, traces=None, review_dir=None, output=None):
    if output and (sample or case_id or output.resolve().is_relative_to(root.resolve())):
        raise ValueError("Output requires a complete scored run outside the dataset")
    rows = []
    archive = Archive(root)
    selected = requests(root, sample)
    if case_id:
        selected = [r for r in selected if r.case_id == case_id]
        if not selected:
            raise ValueError(f"Case {case_id} absent from selected split")
    if traces:
        if traces.resolve().is_relative_to(root.resolve()):
            raise ValueError("Trace directory cannot be inside dataset")
        traces.mkdir(parents=True, exist_ok=True)
    reviewer = Reviewer(archive)
    checker = Checker(root, sample)
    errors, held = {}, []
    try:
        if sample and not case_id and {r.case_id for r in selected} != set(checker.samples):
            raise ValueError("Worked plan ID mismatch")
        for req in selected:
            packet = archive.packet(req)
            plan = propose(packet, reviewer)
            plan["experiment"] = proposal(packet, plan) if plan["allocations"] is not None else None
            plan["assigned_arms"] = reconstruct(packet)
            plan["contrasts"] = contrasts(packet)
            plan["creatives"] = {d.delivery_id: describe(d) for d in packet.deliveries + packet.peers}
            if review_dir:
                export_review(archive, packet, review_dir)
            issues = checker.check(req, plan)
            row = None
            quality = None
            if plan["allocations"] is not None:
                quality = verify(packet, plan)
                if not quality["verified"]:
                    issues.append("objective mismatch")
                row = render(packet, plan)
                issues.extend(check_row(packet, plan, row))
                issues.extend(check_creative(packet, plan, row, archive))
                issues.extend(check_values(packet, row))
                rows.append(row)
            if issues:
                errors[req.case_id] = issues
            if plan["allocations"] is None:
                held.append(req.case_id)
            if traces:
                # Exclusive creation prevents different runs overwriting evidence.
                with (traces / f"{req.case_id}.jsonl").open("x", encoding="utf-8") as f:
                    for stage, data in [("evidence", asdict(packet)), ("proposal", plan), ("recommendation", row), ("optimality", quality), ("checks", issues)]:
                        f.write(json.dumps(dict(stage=stage, data=data), default=str,
                                           ensure_ascii=False, allow_nan=False) + "\n")
            if case_id:
                print(json.dumps(plan, indent=2, ensure_ascii=False))
    finally:
        checker.close()
    if output and traces and not held:
        reports(traces / "evaluation", rows, errors)
    if output and not errors and not held:
        publish(output, rows, [r.case_id for r in selected])
    return dict(requests=len(selected), numeric_proposals=len(selected) - len(held),
                deferred=len(held), check_failures=errors)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=Path(__file__).resolve().parents[1] / "dataset")
    parser.add_argument("--mode", choices=["inspect", "sample", "diagnose", "generate"], default="inspect")
    parser.add_argument("--case")
    parser.add_argument("--traces", type=Path)
    parser.add_argument("--review-dir", type=Path, help="Export one case's playback evidence to a new folder")
    args = parser.parse_args()
    if args.review_dir and (not args.case or args.mode == "inspect"):
        parser.error("--review-dir requires a case in sample or diagnose mode")
    if args.mode == "inspect":
        if args.case or args.traces:
            parser.error("--case and --traces require sample or diagnose")
        result = inspect(Archive(args.dataset))
    else:
        result = run(args.dataset, args.mode == "sample", args.case, args.traces, args.review_dir,
                     Path(__file__).resolve().parents[1] / "output.csv" if args.mode == "generate" else None)
    print(json.dumps(result, indent=2, sort_keys=True))
    if result.get("check_failures") or result.get("deferred"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
