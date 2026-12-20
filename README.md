# PipelinePulse

**End-to-end data quality and anomaly monitoring for service telemetry.**

PipelinePulse is an AI-assisted portfolio project for exploring practical data engineering, backend development, SQL analytics and applied machine learning. It ingests fictional telemetry, validates each record, detects unusual events using service-specific Isolation Forest models, stores results transactionally in SQLite, and exposes an interactive dashboard and read-only REST API.

**[Open interactive demo](https://varshith-258.github.io/PipelinePulse/)** · **[Source repository](https://github.com/Varshith-258/PipelinePulse)**

The GitHub Pages demo uses a precomputed JSON snapshot; the Python API runs locally or in Docker. Everything uses synthetic data and requires no API keys or paid services.

## Architecture

```text
Trusted baseline CSV ───────► Per-service Isolation Forest
                                   │
Incoming telemetry CSV ─► Validation ─► Feature extraction + scoring
                              │                     │
                              ▼                     ▼
                       Reject reasons       SQLite transaction
                                             ├─ unique events
                                             ├─ ingestion runs
                                             └─ rejection audit
                                                    │
                                                    ▼
                                  SQL aggregations / FastAPI / JSON export
                                                    │
                                                    ▼
                                      Interactive monitoring dashboard
```

### Key capabilities

- **Data quality:** required-field checks, timezone-aware timestamp normalization, numeric bounds and known service validation; invalid rows counted by reason.
- **Idempotent ingestion:** unique event IDs prevent replay duplicates; first valid event wins if an ID is repeated with a different value.
- **ML detection:** a reproducibly seeded Isolation Forest per service trained on a separate baseline; log-transformed latency and payload plus a server-error indicator.
- **SQL analytics:** indexed event storage, atomic ingestion batches, daily rollups, service metrics and anomaly ranking.
- **API:** FastAPI endpoints with OpenAPI documentation, validated query parameters and predictable error responses.
- **Interactive dashboard:** service filter, daily chart, ranked anomalies, search, signal and sort controls, pagination, CSV export, quality breakdown and honest model evaluation.
- **Reproducible:** synthetic data generator, automated tests, pinned Python dependencies and a Dockerfile.

## Measured demo results

Reproduce these numbers by running the default demo on a **fresh database**. The seeded baseline comprises 1,400 independent normal events. The labeled holdout comprises 1,440 normal events and 64 deliberately injected anomalies.

| Ingestion outcome | Count |
| --- | ---: |
| Received | 1,524 |
| Valid unique events stored | 1,504 |
| Duplicate replays | 12 |
| Invalid rows rejected | 8 |

| Holdout metric | Result |
| --- | ---: |
| Precision | 41.35% |
| Recall | 67.19% |
| F1 | 51.19% |
| True positives / false positives | 43 / 61 |
| False negatives / true negatives | 21 / 1,379 |

The event labels are used **only** after scoring to evaluate the classifier. The low precision illustrates the operational challenge of alert fatigue; this prototype is not a production monitoring or incident-classification system. These results are from fictional data, not a real deployment or benchmark.

## Get started

Python 3.12 is the tested version.

```bash
git clone https://github.com/Varshith-258/PipelinePulse.git
cd PipelinePulse
python -m venv .venv
# macOS/Linux:
source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python pipeline.py demo
python -m unittest -v
python -m uvicorn api:app --host 127.0.0.1 --port 8000
```

- Dashboard: http://127.0.0.1:8000/
- Interactive API documentation: http://127.0.0.1:8000/docs
- The default demo creates CSV files and a database under `data/`, which is ignored by Git. The committed `snapshot.json` is generated from the demo, not manually fabricated.
- Rerunning `demo` on the same database logs another batch and recognizes replay duplicates. For a clean repeat use a new path, e.g. `python pipeline.py demo --db data/repeat.db --snapshot data/repeat.json`.

### Static-only demo

No Python dependencies are required to view the included snapshot:

```bash
python -m http.server 8080
```

Visit http://127.0.0.1:8080/. A GitHub Pages deployment hosts the same frontend plus JSON; it does not execute Python.

### Ingest a new batch

After the demo initializes a trusted baseline:

```bash
python pipeline.py ingest --baseline data/baseline.csv --input sample_events.csv
python pipeline.py export --snapshot snapshot.json
```

The included small example contains fictional rows with new IDs, a duplicate, and an invalid record. Refresh the local API dashboard to see the updated database. The evaluation card remains explicitly scoped to the original labeled synthetic holdout.

CSV schema:

| Column | Validation |
| --- | --- |
| event_id | Nonempty, at most 128 characters; unique in store |
| timestamp | ISO 8601 with timezone; normalized to UTC |
| service | checkout, catalog, search, identity |
| latency_ms | Finite, strictly positive, at most 600,000 |
| payload_bytes | Positive integer, at most 100,000,000 |
| status_code | Integer 100–599 |

Do not put confidential telemetry in a public GitHub repository. The sample dataset contains no personal information.

### Docker (optional)

```bash
docker build -t pipelinepulse .
docker run --rm -p 127.0.0.1:8000:8000 pipelinepulse
```

The Dockerfile builds a demonstration database and runs the API as a non-root user. The container is disposable; for durable data use a writable volume and the `PIPELINE_DB` environment variable. Docker was provided as a deployment option; the local Python test suite is the verified execution environment.

## API reference

| Method | Endpoint | Result |
| --- | --- | --- |
| GET | /api/health | Ready status and stored-event count |
| GET | /api/snapshot | Complete dashboard analytics |
| GET | /api/services | Per-service event, anomaly, latency and error metrics |
| GET | /api/anomalies?service=checkout&limit=20 | Ranked anomaly results, optionally filtered |
| GET | /docs | Swagger UI |

The API returns HTTP 503 when the database has not been initialized. Invalid query limits return 422; an unknown service returns 400.

For lightweight snapshots, the top 1,000 scored anomalous records are returned; the optional service filter operates on those records. Overall SQL counts are not truncated.

## Repository structure

```text
PipelinePulse/
├── api.py                # Layer exposing read-only JSON and dashboard assets
├── pipeline.py           # Validation, feature extraction, scoring, persistence, CLI
├── generate_data.py      # Deterministic synthetic telemetry and ground truth
├── test_pipeline.py      # Nine automated test cases
├── sample_events.csv     # Small illustrative input batch
├── index.html            # Dashboard structure
├── dashboard.css         # Responsive dashboard styling
├── dashboard.js          # Data loading, filtering, rendering and CSV export
├── snapshot.json         # Reproducible demo output
├── requirements.txt      # Tested Python dependency versions
├── Dockerfile            # Non-root container configuration
└── PROJECT_GUIDE.md      # Engineering decisions and suggested extensions
```

## Trade-offs and next steps

- Processing is **batch-based**, not an actual Kafka/Spark streaming service. Incoming batches are read into memory, appropriate for this small demo.
- SQLite keeps setup simple; concurrent writers and high ingestion volume would benefit from PostgreSQL, staging tables and incremental aggregates.
- The heuristic signal strings describe baseline-relative latency/payload or status, not explanations of the tree-based model.
- Models are recreated from the trusted baseline for each ingestion. A production system would version training data, thresholds and model artifacts, calibrate alerts with domain-specific costs, and monitor distribution drift.
- The local API has no authentication or rate limiting. Keep it bound to localhost unless adding production security controls.

See [PROJECT_GUIDE.md](PROJECT_GUIDE.md) for design questions, experiments and an extension roadmap.

Built as an AI-assisted learning and portfolio project. Review and run the code yourself before presenting it as your own engineering experience.
