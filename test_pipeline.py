"""Run with python -m unittest -v. Each test uses isolated temporary data."""
import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import api
from generate_data import FIELDS, generate, write_csv
from pipeline import Detector, connect, evaluate, export, ingest, read_csv, snapshot, validate


class PipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.baseline, cls.source, cls.labels = generate(cls.root / "data", normal_count=240, anomaly_count=24)
        cls.detector = Detector.fit(cls.baseline)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def new_db(self):
        return self.root / f"{self._testMethodName}.db"

    def test_validation_normalizes_timezone_and_rejects_bad_values(self):
        base = {"event_id":"test", "timestamp":"2026-12-01T01:00:00+01:00", "service":"checkout",
                "latency_ms":"25.5", "payload_bytes":"100", "status_code":"200"}
        self.assertEqual(validate(base).timestamp,"2026-12-01T00:00:00+00:00")
        for key, value, reason in [
            ("event_id", "", "invalid_event_id"), ("latency_ms", "nan", "invalid_latency"),
            ("latency_ms", "-2", "invalid_latency"), ("payload_bytes", "1.1", "invalid_payload"),
            ("timestamp", "2026-12-01T00:00:00", "invalid_timestamp"),
            ("status_code", "600", "invalid_status"), ("service", "other", "unknown_service")
        ]:
            with self.subTest(key=key,value=value):
                with self.assertRaisesRegex(ValueError,reason):
                    validate({**base,key:value})

    def test_ingest_counts_and_sql_aggregations(self):
        db = self.new_db()
        result = ingest(db,self.source,self.detector)
        self.assertEqual(result,dict(run_id=1,received=284,accepted=264,rejected=8,duplicate=12))
        data=snapshot(db)
        self.assertEqual(sum(x["events"] for x in data["services"]),264)
        self.assertEqual(sum(x["events"] for x in data["daily"]),264)
        self.assertEqual(sum(x["count"] for x in data["rejection_reasons"]),8)
        self.assertEqual(sum(x["anomalies"] for x in data["services"]),len(data["anomalies"]))

    def test_duplicate_replay_is_idempotent(self):
        db=self.new_db()
        ingest(db,self.source,self.detector)
        second=ingest(db,self.source,self.detector)
        self.assertEqual(second["accepted"],0)
        self.assertEqual(second["duplicate"],276)
        data=snapshot(db)
        self.assertEqual(data["quality"]["accepted"],264)
        self.assertEqual(len(data["runs"]),2)
        self.assertEqual(sum(data["quality"][x] for x in ("accepted","duplicate","rejected")),data["quality"]["received"])

    def test_model_uses_separate_baseline_and_scores(self):
        baseline_ids={row["event_id"] for _,row in read_csv(self.baseline)}
        with self.labels.open(newline="") as f:
            test_ids={r["event_id"] for r in csv.DictReader(f)}
        self.assertFalse(baseline_ids & test_ids)
        self.assertEqual(set(self.detector.models),{"checkout","catalog","search","identity"})
        records=[validate(row) for _,row in read_csv(self.baseline)][:15]
        scores=self.detector.score(records)
        self.assertEqual(len(scores),len(records))
        self.assertTrue(all(flag in (0,1) and isinstance(signal,str) for _,flag,signal in scores))

    def test_missing_columns_fail_before_db_write(self):
        broken=self.root/"broken.csv"
        broken.write_text("event_id,service\na,checkout\n")
        db=self.new_db()
        with self.assertRaisesRegex(ValueError,"CSV missing required columns"):
            ingest(db,broken,self.detector)
        self.assertFalse(db.exists())

    def test_invalid_baseline_rejected(self):
        broken=self.root/"bad_baseline.csv"
        write_csv(broken,FIELDS,[{k:"" for k in FIELDS}])
        with self.assertRaisesRegex(ValueError,"Baseline row 2"):
            Detector.fit(broken)

    def test_evaluation_and_snapshot_export(self):
        db=self.new_db()
        ingest(db,self.source,self.detector)
        result=evaluate(db,self.labels)
        self.assertEqual(result["count"],264)
        self.assertEqual(result["true_positive"]+result["false_negative"],24)
        self.assertEqual(sum(result[k] for k in ("true_positive","false_positive","true_negative","false_negative")),264)
        self.assertTrue(0<=result["f1"]<=1)
        dest=self.root/"test-snapshot.json"
        export(db,dest)
        loaded=json.loads(dest.read_text())
        self.assertEqual(loaded["evaluation"],result)
        self.assertEqual(loaded["schema_version"],1)

    def test_api_endpoints_and_validation(self):
        db=self.new_db()
        ingest(db,self.source,self.detector)
        with patch.object(api,"DB",db), TestClient(api.app) as client:
            self.assertEqual(client.get("/api/health").json(),{"status":"ok","stored_events":264})
            self.assertEqual(len(client.get("/api/services").json()),4)
            self.assertEqual(client.get("/api/snapshot").status_code,200)
            response=client.get("/api/anomalies?service=checkout&limit=2")
            self.assertEqual(response.status_code,200)
            self.assertLessEqual(len(response.json()["items"]),2)
            self.assertTrue(all(x["service"]=="checkout" for x in response.json()["items"]))
            self.assertEqual(client.get("/api/anomalies?service=unknown").status_code,400)
            self.assertEqual(client.get("/api/anomalies?limit=0").status_code,422)
            self.assertEqual(client.get("/").status_code,200)
            self.assertIn("PipelinePulse",client.get("/").text)
            self.assertEqual(client.get("/dashboard.js").status_code,200)
            self.assertEqual(client.get("/snapshot.json").status_code,200)
            self.assertEqual(client.get("/docs").status_code,200)

    def test_api_uninitialized_database(self):
        with patch.object(api,"DB",self.new_db()), TestClient(api.app) as client:
            self.assertEqual(client.get("/api/health").status_code,503)


if __name__=="__main__":
    unittest.main()
