"""Generate deterministic, entirely fictional service telemetry for the demo."""
from __future__ import annotations

import csv
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

FIELDS = ["event_id", "timestamp", "service", "latency_ms", "payload_bytes", "status_code"]
SERVICES = {"checkout": (190, 3200), "catalog": (85, 18000), "search": (125, 10000), "identity": (65, 1600)}
START = datetime(2026, 12, 1, tzinfo=timezone.utc)


def write_csv(path: Path, fields: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def make_normal(rng: random.Random, service: str, event_id: str, timestamp: datetime) -> dict:
    latency, payload = SERVICES[service]
    return dict(event_id=event_id, timestamp=timestamp.isoformat(), service=service,
                latency_ms=round(max(5, rng.gauss(latency, latency * .18)), 2),
                payload_bytes=max(50, round(rng.gauss(payload, payload * .21))),
                status_code=rng.choices([200, 201, 404, 503], [90, 7, 2, 1])[0])


def generate(directory: Path, seed: int = 258, normal_count: int = 1440,
             anomaly_count: int = 64) -> tuple[Path, Path, Path]:
    """Training and labeled test events have separate IDs, time windows and RNGs."""
    training_rng, test_rng = random.Random(seed), random.Random(seed + 1)
    training = []
    for service in SERVICES:
        for i in range(350):
            stamp = START - timedelta(days=7) + timedelta(minutes=i * 12)
            training.append(make_normal(training_rng, service, f"train-{service}-{i:04}", stamp))
    services = list(SERVICES)
    events, labels = [], []
    for i in range(normal_count + anomaly_count):
        service = services[i % len(services)]
        stamp = START + timedelta(minutes=test_rng.randrange(14 * 24 * 60))
        event = make_normal(test_rng, service, f"evt-{i:05}", stamp)
        abnormal = i >= normal_count
        if abnormal:
            kind = (i - normal_count) % 3
            if kind == 0:
                event["latency_ms"] *= 12
            elif kind == 1:
                event["payload_bytes"] *= 9
            else:
                event["latency_ms"] *= 7
                event["status_code"] = 503
            event["latency_ms"] = round(event["latency_ms"], 2)
        events.append(event)
        labels.append({"event_id": event["event_id"], "is_anomaly": int(abnormal)})
    # Replay duplicates and deliberately malformed records exercise quality gates.
    events.extend(dict(row) for row in events[:12])
    for i, (field, value) in enumerate([
        ("latency_ms", "-12"), ("payload_bytes", "bad"), ("timestamp", "not-a-date"),
        ("status_code", "999"), ("service", "unknown"), ("event_id", ""),
        ("latency_ms", "NaN"), ("timestamp", "2026-12-03T12:00:00")
    ]):
        event = make_normal(test_rng, "checkout", f"bad-{i}", START)
        event[field] = value
        events.append(event)
    test_rng.shuffle(events)
    training_path, input_path, labels_path = (directory / name for name in
                                              ("baseline.csv", "incoming.csv", "labels.csv"))
    write_csv(training_path, FIELDS, training)
    write_csv(input_path, FIELDS, events)
    write_csv(labels_path, ["event_id", "is_anomaly"], labels)
    return training_path, input_path, labels_path


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("data"))
    parser.add_argument("--seed", type=int, default=258)
    args = parser.parse_args()
    print("\n".join(map(str, generate(args.output, args.seed))))
