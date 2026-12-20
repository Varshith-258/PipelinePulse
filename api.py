"""Read-only FastAPI service for the local PipelinePulse dashboard."""
from pathlib import Path
import os

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse

from pipeline import snapshot
from generate_data import SERVICES

ROOT = Path(__file__).resolve().parent
DB = Path(os.environ.get("PIPELINE_DB", ROOT / "data" / "pipeline.db"))
app = FastAPI(title="PipelinePulse API", version="1.0.0",
              description="Read-only analytics over validated telemetry in SQLite.")


def current():
    if not DB.is_file():
        raise HTTPException(status_code=503, detail="Run python pipeline.py demo first.")
    return snapshot(DB)


@app.get("/api/health")
def health():
    data = current()
    return {"status": "ok", "stored_events": sum(r["events"] for r in data["services"])}


@app.get("/api/snapshot")
def dashboard_snapshot():
    return current()


@app.get("/api/services")
def services():
    return current()["services"]


@app.get("/api/anomalies")
def anomalies(service: str | None = None, limit: int = Query(50, ge=1, le=1000)):
    if service is not None and service not in SERVICES:
        raise HTTPException(status_code=400, detail="Unknown service")
    data = current()
    result = [row for row in data["anomalies"] if service is None or row["service"] == service]
    return {"items": result[:limit], "returned": min(limit, len(result)), "snapshot_limit": data["anomaly_limit"]}


@app.get("/", include_in_schema=False)
def dashboard():
    return FileResponse(ROOT / "index.html")


@app.get("/dashboard.css", include_in_schema=False)
def css():
    return FileResponse(ROOT / "dashboard.css", media_type="text/css")


@app.get("/dashboard.js", include_in_schema=False)
def javascript():
    return FileResponse(ROOT / "dashboard.js", media_type="text/javascript")


@app.get("/snapshot.json", include_in_schema=False)
def offline_snapshot():
    return FileResponse(ROOT / "snapshot.json", media_type="application/json")
