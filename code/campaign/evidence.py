"""Read-only release adapters. A case packet is the boundary for downstream tools."""
import csv
import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

TABLES = {
    "case_scopes": "scope_id",
    "ads": "ad_id",
    "delivery_report": "delivery_id",
    "ad_limits": "limit_id",
    "outcome_reports": "report_id",
    "secondary_reports": "report_id",
    "video_segment_metrics": "segment_report_id",
    "ab_tests": "comparison_id,arm_id,delivery_id",
}
Row = dict[str, str | int | float | None]


@dataclass(frozen=True)
class Request:
    case_id: str
    campaign_id: str
    question: str
    as_of: str
    decision_deadline: str
    budget_usd: Decimal
    objective: str
    success_event: str
    outcome_value_usd: Decimal | None
    incentive_cost_usd: Decimal | None
    secondary_metric: str
    secondary_operator: str
    secondary_limit_pct: Decimal

    @classmethod
    def parse(cls, row):
        fields = dict(row)
        for name in ("as_of", "decision_deadline"):
            fields[name] = date.fromisoformat(row[name]).isoformat()
        for name in ("budget_usd", "secondary_limit_pct", "outcome_value_usd", "incentive_cost_usd"):
            fields[name] = Decimal(row[name]) if row[name] else None
        req = cls(**fields)
        if req.secondary_operator not in ("<=", ">=") or req.objective not in (
            "cost_per_outcome", "max_confirmed_outcomes", "net_value"
        ):
            raise ValueError(f"Unsupported request rules in {req.case_id}")
        if req.budget_usd < 0 or not 0 <= req.secondary_limit_pct <= 100:
            raise ValueError(f"Invalid amount or threshold in {req.case_id}")
        return req


def requests(root: Path, sample=False):
    name = "sample_marketing_requests.csv" if sample else "marketing_requests.csv"
    with (root / name).open(encoding="utf-8-sig", newline="") as stream:
        items = [Request.parse(row) for row in csv.DictReader(stream)]
    if len({r.case_id for r in items}) != len(items):
        raise ValueError(f"Duplicate request in {name}")
    return items


def group(rows, key):
    index = defaultdict(list)
    for row in rows:
        index[row[key]].append(row)
    return dict(index)


def latest(rows, cutoff, *, effective=False):
    """Select by publication, never by report ID or presence of a measured value."""
    visible = [row for row in rows if row["reported_on"] <= cutoff]
    if effective:
        visible = [row for row in visible if row["effective_on"] <= cutoff]
    def key(row):
        return (row.get("effective_on", ""), row["reported_on"])
    if not visible:
        return None
    winner = max(visible, key=key)
    if sum(key(row) == key(winner) for row in visible) > 1:
        raise ValueError(f"Ambiguous snapshot for {winner}")
    return winner


@dataclass(frozen=True)
class Delivery:
    record: Row
    scope: Row
    ad: Row
    outcome_history: tuple[Row, ...]
    outcome: Row | None
    secondary_history: tuple[Row, ...]
    audits: dict[str, Row]
    limit_history: tuple[Row, ...]
    limit: Row | None
    segments: tuple[Row, ...]
    assignments: tuple[Row, ...]

    @property
    def key(self):
        return self.ad["ad_id"], self.scope["scope_id"]

    @property
    def delivery_id(self):
        return self.record["delivery_id"]


@dataclass(frozen=True)
class Packet:
    request: Request
    brief: dict[str, str]
    scopes: tuple[Row, ...]
    deliveries: tuple[Delivery, ...]
    peers: tuple[Delivery, ...]
    references: tuple[str, ...]

    def source_ids(self):
        ids = {self.request.case_id, self.request.campaign_id}
        ids.update(s["scope_id"] for s in self.scopes)
        for d in self.deliveries + self.peers:
            ids.update((*d.key, d.delivery_id))
            ids.update(r["report_id"] for r in d.outcome_history + d.secondary_history)
            ids.update(r["limit_id"] for r in d.limit_history)
            ids.update(r["segment_report_id"] for r in d.segments)
            ids.update(r["comparison_id"] for r in d.assignments)
        return ids


class Archive:
    """Index once per run. Only packet() exports case data to the decision engine."""

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.schema = {}
        self.tables = {}
        for name, pk in TABLES.items():
            path = self.root / f"{name}.sqlite"
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                db.row_factory = sqlite3.Row
                # Identifiers are constants controlled by TABLES.
                self.schema[name] = [dict(r) for r in db.execute(f"PRAGMA table_info({name})")]
                self.tables[name] = [dict(r) for r in db.execute(f"SELECT * FROM {name} ORDER BY {pk}")]
        self.briefs = {}
        for f in sorted((self.root / "campaign_briefs").glob("*.md")):
            body = f.read_text(encoding="utf-8")
            campaign, = re.findall(r"\*\*Campaign ID\*\*\s+`(campaign_\d+)`", body)
            if campaign in self.briefs:
                raise ValueError(f"Duplicate brief for {campaign}")
            self.briefs[campaign] = {"file": str(f.relative_to(self.root)), "body": body}

        self.ads = {r["ad_id"]: r for r in self.tables["ads"]}
        self.scopes = {r["scope_id"]: r for r in self.tables["case_scopes"]}
        self.by_case = group(self.scopes.values(), "case_id")
        self.by_scope = group(self.tables["delivery_report"], "scope_id")
        self.by_delivery = {
            name: group(self.tables[name], "delivery_id")
            for name in ("outcome_reports", "secondary_reports", "video_segment_metrics", "ab_tests")
        }
        self.limits = defaultdict(list)
        for row in self.tables["ad_limits"]:
            self.limits[row["scope_id"], row["ad_id"]].append(row)

    def media(self, ad_id):
        paths = []
        for relative in self.ads[ad_id]["media_path"].splitlines():
            path = (self.root / relative).resolve()
            if not path.is_relative_to(self.root / "media") or not path.is_file():
                raise ValueError(f"Invalid asset for {ad_id}: {relative}")
            paths.append(path)
        return tuple(paths)

    def _delivery(self, req, record, scope, ad):
        cutoff = req.as_of
        def visible(name):
            rows = self.by_delivery[name].get(record["delivery_id"], ())
            return tuple(sorted((r for r in rows if r["reported_on"] <= cutoff),
                                key=lambda r: r["reported_on"]))

        history = visible("outcome_reports")
        qualifying = [r for r in history if r["stage"] == "outcome" and r["event"] == req.success_event]
        if "signed seven-day reconciliation" in req.question.lower():
            qualifying = [r for r in qualifying if "signed seven-day reconciliation"
                          in (r["measurement_definition"] or "").lower()]
        audits = visible("secondary_reports")
        limits = tuple(r for r in self.limits.get((scope["scope_id"], ad["ad_id"]), ())
                       if r["reported_on"] <= cutoff and r["effective_on"] <= cutoff)
        return Delivery(
            record, scope, ad, history, latest(qualifying, cutoff), audits,
            {metric: latest(rows, cutoff) for metric, rows in group(audits, "metric").items()},
            limits, latest(limits, cutoff, effective=True),
            visible("video_segment_metrics"), visible("ab_tests")
        )

    def packet(self, req: Request) -> Packet:
        scopes = tuple(self.by_case.get(req.case_id, ()))
        if not scopes:
            raise ValueError(f"Missing scopes for {req.case_id}")
        refs = tuple(re.findall(r"\bdelivery_\d+\b", req.question))
        include_peers = bool(refs or re.search(r"\bpeer\b|Ford Pro UK", req.question, re.I))
        deliveries, peers = [], []
        for s in scopes + (tuple(self.by_case.get(None, ())) if include_peers else ()):
            for record in self.by_scope.get(s["scope_id"], ()):
                if record["delivery_date"] > req.as_of:
                    continue
                ad = self.ads[record["ad_id"]]
                if s["case_id"] is None:
                    if ad["ad_source"] != "peer" or ad["campaign_id"] != req.campaign_id:
                        continue
                    if refs and record["delivery_id"] not in refs:
                        continue
                    target = peers
                else:
                    if ad["campaign_id"] != req.campaign_id or ad["ad_source"] != "campaign":
                        raise ValueError(f"Inconsistent owner of {record['delivery_id']}")
                    target = deliveries
                target.append(self._delivery(req, record, s, ad))
        return Packet(req, self.briefs[req.campaign_id], scopes, tuple(deliveries), tuple(peers), refs)
