"""Extract reviewable creative evidence without inferring visual facts from filenames."""
from bisect import bisect_left
from decimal import Decimal
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import subprocess


def segments(delivery):
    # Publication revisions replace earlier measurements of the same interval.
    latest = {}
    for row in delivery.segments:
        key = row["segment_start_ms"], row["segment_end_ms"]
        if key not in latest or latest[key]["reported_on"] < row["reported_on"]:
            latest[key] = row
    return [latest[key] for key in sorted(latest)]


def windows(delivery):
    """Merge contiguous segments only. Preserve holes in recorded coverage."""
    ranges = []
    for row in segments(delivery):
        start, end = row["segment_start_ms"], row["segment_end_ms"]
        if ranges and start <= ranges[-1][1]:
            ranges[-1][1] = max(end, ranges[-1][1])
        else:
            ranges.append([start, end])
    return ranges


def describe(delivery):
    engagement = []
    for row in segments(delivery):
        n, d = row["cta_clicks"], row["playbacks_at_start"]
        engagement.append(dict(source_id=row["segment_report_id"],
                               interval_ms=[row["segment_start_ms"], row["segment_end_ms"]],
                               cta_clicks=n, playbacks_at_start=d,
                               clicks_per_100=round(n * 100 / d, 4) if d and n is not None else None))
    return dict(ad_id=delivery.ad["ad_id"], copy=delivery.ad["ad_copy"], cta=delivery.ad["cta"],
                audience_language=delivery.scope["language"], recorded_windows_ms=windows(delivery),
                segment_engagement=engagement, assets=delivery.ad["media_path"].splitlines())


def contrasts(packet):
    """Surface observable differences and separate unresolved assignment issues."""
    tests = {}
    for delivery in packet.deliveries:
        for row in delivery.assignments:
            tests.setdefault(row["comparison_id"], []).append((row, delivery))
    results = {}
    for test, pairs in tests.items():
        fields = {}
        for row, d in pairs:
            features = {key: d.scope[key] for key in (
                "region", "country", "audience", "platform", "channel", "os", "device", "age_band", "language")}
            features.update(copy=d.ad["ad_copy"], cta=d.ad["cta"], assets=d.ad["media_path"],
                            delivery_date=d.record["delivery_date"],
                            coverage=tuple(map(tuple, windows(d))))
            for name, value in features.items():
                fields.setdefault(name, {}).setdefault(row["arm_id"], set()).add(value)
        varied = [name for name, arms in fields.items() if len(set.union(*arms.values())) > 1]
        flags = []
        if len(fields["copy"]) != 2:
            flags.append("incomplete_arms")
        if any(len(items) > 1 for arms in fields.values() for items in arms.values()):
            flags.append("within_arm_variation")
        if any(word in row["assignment_method"].lower() for row, _ in pairs for word in
               ("unlinked roster", "repeat shoppers", "audience expansion", "cannot clear household overlap")):
            flags.append("assignment_concern")
        if any(d.outcome is None or d.outcome["count"] is None for _, d in pairs):
            flags.append("unsettled_outcome")
        if any(d.ad["media_path"].endswith(".mp4") and not windows(d) for _, d in pairs):
            flags.append("unknown_video_coverage")
        # A necessary screen for isolation, never sufficient proof of causality.
        controls = all(all(k in row["held_fixed"].lower() for k in ("offer", "audience", "placement"))
                       for row, _ in pairs)
        results[test] = dict(observed_changes=varied, flags=flags,
                             copy_only_candidate=varied == ["copy"] and controls and not flags)
    return results


@lru_cache(maxsize=64)
def frame_times(path):
    raw = subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_frames",
        "-show_entries", "frame=best_effort_timestamp_time", "-of", "json", str(path)
    ], timeout=60)
    pts = [Decimal(f["best_effort_timestamp_time"]) for f in json.loads(raw)["frames"]]
    if not pts or pts != sorted(pts):
        raise ValueError(f"Unusable frame timestamps: {path}")
    return [(t - pts[0]) * 1000 for t in pts]


def sample_frames(times, intervals):
    """Use actual presentation timestamps. The end of each interval is exclusive."""
    indices = set()
    for start, end in intervals:
        first, stop = bisect_left(times, start), bisect_left(times, end)
        if first >= stop:
            raise ValueError(f"No frames inside {start}–{end} ms")
        indices.update([first, (first + stop) // 2, stop - 1])
    return sorted(indices)


def export_review(archive, packet, target: Path):
    if target.resolve().is_relative_to(archive.root):
        raise ValueError("Review files must be outside the dataset")
    target.mkdir(parents=True, exist_ok=False)
    manifest = {}
    for d in packet.deliveries + packet.peers:
        item = manifest[d.delivery_id] = describe(d)
        item["inspection"] = []
        for card, path in enumerate(archive.media(d.ad["ad_id"]), 1):
            digest = sha256(path.read_bytes()).hexdigest()
            entry = dict(card=card, sha256=digest, path=str(path.relative_to(archive.root)))
            item["inspection"].append(entry)
            if path.suffix.lower() != ".mp4":
                continue
            intervals = [s["interval_ms"] for s in item["segment_engagement"]]
            if not intervals:
                entry["status"] = "unknown_playback"
                continue
            times = frame_times(path)
            indices = sample_frames(times, intervals)
            pattern = f"{digest[:12]}-{len(manifest)}-{card}-%03d.png"
            selection = "+".join(f"eq(n\\,{i})" for i in indices)
            subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", str(path),
                            "-vf", f"select={selection}", "-vsync", "0", str(target / pattern)],
                           check=True, timeout=90)
            entry["frames"] = []
            for serial, index in enumerate(indices, 1):
                filename = pattern % serial
                if not (target / filename).is_file():
                    raise RuntimeError(f"Frame missing: {filename}")
                entry["frames"].append(dict(file=filename, original_ms=str(times[index])))
    (target / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
