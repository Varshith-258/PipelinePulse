"""Validated batch ingestion, per-service anomaly models, SQLite storage and analytics."""
from __future__ import annotations

import argparse
import csv
import json
import math
import sqlite3
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from sklearn.ensemble import IsolationForest
from sklearn.metrics import precision_score, recall_score, f1_score, confusion_matrix

from generate_data import FIELDS, SERVICES, generate

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY,
    timestamp TEXT NOT NULL,
    service TEXT NOT NULL,
    latency_ms REAL NOT NULL CHECK(latency_ms > 0),
    payload_bytes INTEGER NOT NULL CHECK(payload_bytes > 0),
    status_code INTEGER NOT NULL CHECK(status_code BETWEEN 100 AND 599),
    anomaly_score REAL NOT NULL,
    is_anomaly INTEGER NOT NULL CHECK(is_anomaly IN (0,1)),
    signal TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_service_time ON events(service, timestamp);
CREATE INDEX IF NOT EXISTS idx_events_anomalies ON events(is_anomaly, anomaly_score DESC);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    started_at TEXT NOT NULL,
    source TEXT NOT NULL,
    received INTEGER NOT NULL,
    accepted INTEGER NOT NULL,
    rejected INTEGER NOT NULL,
    duplicate INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS rejections (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    row_number INTEGER NOT NULL,
    reason TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


@dataclass(frozen=True)
class Event:
    event_id: str
    timestamp: str
    service: str
    latency_ms: float
    payload_bytes: int
    status_code: int


def validate(row: dict) -> Event:
    """Reject malformed rows before they reach storage or model scoring."""
    event_id = (row.get("event_id") or "").strip()
    if not event_id or len(event_id) > 128:
        raise ValueError("invalid_event_id")
    service = (row.get("service") or "").strip()
    if service not in SERVICES:
        raise ValueError("unknown_service")
    try:
        stamp = datetime.fromisoformat((row.get("timestamp") or "").replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            raise ValueError
        stamp = stamp.astimezone(timezone.utc).isoformat(timespec="seconds")
    except (ValueError, OverflowError):
        raise ValueError("invalid_timestamp") from None
    try:
        latency = float(row.get("latency_ms") or "")
        if not math.isfinite(latency) or not 0 < latency <= 600_000:
            raise ValueError
    except (ValueError, OverflowError):
        raise ValueError("invalid_latency") from None
    try:
        payload = int(row.get("payload_bytes") or "")
        if not 0 < payload <= 100_000_000:
            raise ValueError
    except (ValueError, OverflowError):
        raise ValueError("invalid_payload") from None
    try:
        status = int(row.get("status_code") or "")
        if not 100 <= status <= 599:
            raise ValueError
    except (ValueError, OverflowError):
        raise ValueError("invalid_status") from None
    if None in row:
        raise ValueError("extra_csv_columns")
    return Event(event_id, stamp, service, latency, payload, status)


def read_csv(path: Path):
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if not set(FIELDS).issubset(reader.fieldnames or []):
            raise ValueError("CSV missing required columns: " + ", ".join(
                sorted(set(FIELDS) - set(reader.fieldnames or []))))
        for number, row in enumerate(reader, start=2):
            yield number, row


def features(events: list[Event]) -> np.ndarray:
    return np.array([[math.log1p(e.latency_ms), math.log1p(e.payload_bytes),
                      float(e.status_code >= 500)] for e in events], dtype=float)


class Detector:
    """A service-local Isolation Forest fitted only on a trusted baseline."""
    def __init__(self):
        self.models = {}
        self.limits = {}

    @classmethod
    def fit(cls, baseline: Path) -> "Detector":
        grouped = defaultdict(list)
        seen = set()
        for number, row in read_csv(baseline):
            try:
                event = validate(row)
            except ValueError as exc:
                raise ValueError(f"Baseline row {number}: {exc}") from exc
            if event.event_id in seen:
                raise ValueError(f"Baseline row {number}: duplicate event ID")
            seen.add(event.event_id)
            grouped[event.service].append(event)
        detector = cls()
        for service in SERVICES:
            events = grouped[service]
            if len(events) < 50:
                raise ValueError(f"Need at least 50 baseline events for {service}")
            detector.models[service] = IsolationForest(n_estimators=100, contamination=.04,
                                                      random_state=258, n_jobs=1).fit(features(events))
            detector.limits[service] = (float(np.quantile([e.latency_ms for e in events], .99)),
                                       float(np.quantile([e.payload_bytes for e in events], .99)))
        return detector

    def score(self, events: list[Event]) -> list[tuple[float, int, str]]:
        result = [None] * len(events)
        grouped = defaultdict(list)
        for i, event in enumerate(events):
            grouped[event.service].append((i, event))
        for service, indexed in grouped.items():
            model = self.models[service]
            scores = -model.decision_function(features([e for _, e in indexed]))
            latency_limit, payload_limit = self.limits[service]
            for (i, event), score in zip(indexed, scores):
                signals = []
                if event.latency_ms > latency_limit:
                    signals.append("High latency")
                if event.payload_bytes > payload_limit:
                    signals.append("Large payload")
                if event.status_code >= 500:
                    signals.append("Server error")
                abnormal = int(score > 0)
                result[i] = (float(score), abnormal,
                             " / ".join(signals) if signals else "Unusual combination" if abnormal else "Normal")
        return result


def connect(db: Path) -> sqlite3.Connection:
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA)
    return conn


def ingest(db: Path, source: Path, detector: Detector) -> dict:
    """Insert unseen event IDs atomically; record invalid rows and replay counts."""
    valid, rejects = [], []
    received = 0
    for number, row in read_csv(source):
        received += 1
        try:
            valid.append(validate(row))
        except ValueError as exc:
            rejects.append((number, str(exc)))
    scores = detector.score(valid)
    with closing(connect(db)) as conn, conn:
        run_id = conn.execute("INSERT INTO runs(started_at,source,received,accepted,rejected,duplicate)"
                              " VALUES(?,?,?,?,?,?)",
                              (datetime.now(timezone.utc).isoformat(timespec="seconds"),
                               source.name, received, 0, len(rejects), 0)).lastrowid
        accepted = 0
        for event, (score, anomaly, signal) in zip(valid, scores):
            cursor = conn.execute("INSERT INTO events VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(event_id) DO NOTHING",
                                  (event.event_id, event.timestamp, event.service, event.latency_ms,
                                   event.payload_bytes, event.status_code, score, anomaly, signal))
            accepted += cursor.rowcount
        duplicate = len(valid) - accepted
        conn.execute("UPDATE runs SET accepted=?,duplicate=? WHERE id=?", (accepted, duplicate, run_id))
        conn.executemany("INSERT INTO rejections(run_id,row_number,reason) VALUES(?,?,?)",
                         [(run_id, number, reason) for number, reason in rejects])
    return dict(run_id=run_id, received=received, accepted=accepted,
                rejected=len(rejects), duplicate=duplicate)


def evaluate(db: Path, labels: Path) -> dict:
    """Evaluate on independent labeled demo events; labels are never model features."""
    with labels.open(newline="", encoding="utf-8") as handle:
        truth = {row["event_id"]: int(row["is_anomaly"]) for row in csv.DictReader(handle)}
    with closing(connect(db)) as conn:
        rows = conn.execute("SELECT event_id,is_anomaly FROM events ORDER BY event_id").fetchall()
        matched = [r for r in rows if r["event_id"] in truth]
        if not matched:
            raise ValueError("No predicted events match evaluation labels")
        actual = [truth[r["event_id"]] for r in matched]
        predicted = [r["is_anomaly"] for r in matched]
        tn, fp, fn, tp = map(int, confusion_matrix(actual, predicted, labels=[0, 1]).ravel())
        metrics = dict(scope="Labeled synthetic holdout; not production performance",
                       count=len(matched), precision=round(precision_score(actual, predicted, zero_division=0), 4),
                       recall=round(recall_score(actual, predicted, zero_division=0), 4),
                       f1=round(f1_score(actual, predicted, zero_division=0), 4),
                       true_positive=tp, false_positive=fp, false_negative=fn, true_negative=tn)
        with conn:
            conn.execute("INSERT INTO metadata VALUES('demo_evaluation',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                         (json.dumps(metrics),))
    return metrics


def snapshot(db: Path) -> dict:
    """Aggregate typed data using SQL. All anomalies returned (up to 1000, highest score first)."""
    with closing(connect(db)) as conn:
        conn.execute("BEGIN")  # Consistent read snapshot, even while a batch is committed.
        def rows(sql):
            return [dict(r) for r in conn.execute(sql)]
        services = rows("""
            SELECT service, COUNT(*) AS events, SUM(is_anomaly) AS anomalies,
                   ROUND(AVG(latency_ms),1) AS avg_latency, SUM(status_code>=500) AS errors
            FROM events GROUP BY service ORDER BY service
        """)
        daily = rows("""
            SELECT substr(timestamp,1,10) AS day, service, COUNT(*) AS events,
                   SUM(is_anomaly) AS anomalies, ROUND(AVG(latency_ms),1) AS avg_latency
            FROM events GROUP BY day,service ORDER BY day,service
        """)
        anomalies = rows("""SELECT * FROM events WHERE is_anomaly=1
                              ORDER BY anomaly_score DESC,event_id LIMIT 1000""")
        runs = rows("SELECT * FROM runs ORDER BY id DESC LIMIT 20")
        quality = rows("""SELECT COALESCE(SUM(received),0) AS received,COALESCE(SUM(accepted),0) AS accepted,
                           COALESCE(SUM(rejected),0) AS rejected,COALESCE(SUM(duplicate),0) AS duplicate
                           FROM runs""")[0]
        rejects = rows("SELECT reason,COUNT(*) AS count FROM rejections GROUP BY reason ORDER BY count DESC,reason")
        meta = conn.execute("SELECT value FROM metadata WHERE key='demo_evaluation'").fetchone()
        evaluation = json.loads(meta["value"]) if meta else None
        stamp = conn.execute("SELECT MAX(started_at) FROM runs").fetchone()[0]
    return dict(schema_version=1, generated_at=stamp, services=services, daily=daily,
                anomalies=anomalies, runs=runs, quality=quality, rejection_reasons=rejects,
                evaluation=evaluation, anomaly_limit=1000)


def export(db: Path, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + ".tmp")
    temporary.write_text(json.dumps(snapshot(db), indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("demo", help="Generate an independent synthetic training/test dataset, ingest and export")
    demo.add_argument("--data-dir", type=Path, default=Path("data"))
    demo.add_argument("--db", type=Path, default=Path("data/pipeline.db"))
    demo.add_argument("--snapshot", type=Path, default=Path("snapshot.json"))
    run = commands.add_parser("ingest", help="Ingest a CSV using a trusted baseline")
    run.add_argument("--baseline", type=Path, required=True)
    run.add_argument("--input", type=Path, required=True)
    run.add_argument("--db", type=Path, default=Path("data/pipeline.db"))
    out = commands.add_parser("export", help="Export analytics to a static JSON snapshot")
    out.add_argument("--db", type=Path, default=Path("data/pipeline.db"))
    out.add_argument("--snapshot", type=Path, default=Path("snapshot.json"))
    args = parser.parse_args()
    if args.command == "demo":
        baseline, source, labels = generate(args.data_dir)
        print(json.dumps(ingest(args.db, source, Detector.fit(baseline)), indent=2))
        print(json.dumps(evaluate(args.db, labels), indent=2))
        export(args.db, args.snapshot)
    elif args.command == "ingest":
        print(json.dumps(ingest(args.db, args.input, Detector.fit(args.baseline)), indent=2))
    else:
        export(args.db, args.snapshot)


if __name__ == "__main__":
    main()
