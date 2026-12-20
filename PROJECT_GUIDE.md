# Engineering walkthrough

## What problem is being solved?

Service telemetry often has duplicates, invalid records and large variation between services. PipelinePulse demonstrates a practical batch architecture where validation and idempotency protect downstream analytics, and anomaly detection surfaces unusual patterns without conflating them with confirmed outages.

## How to explain the architecture

1. **Ingestion:** a CSV reader checks headers. Each row is validated and normalized to UTC. Bad records are aggregated by rejection reason.
2. **Feature engineering:** transform positively skewed latency and payload using log(1+x); map 5xx codes to a binary indicator.
3. **Model:** train independent Isolation Forest models on a clean training period. The decision-function sign determines flags; negate its value so larger scores rank as more anomalous.
4. **Persistence:** SQLite transactions insert unseen event IDs and record ingestion statistics together. Unique constraints enforce first-seen idempotency; indexes support common filters.
5. **Serving:** SQL groups records by service and UTC day, and the read-only FastAPI application returns these summaries.
6. **Presentation:** the dashboard consumes the same JSON shape locally and on GitHub Pages. Static hosting displays a generated snapshot, not a hosted Python process.

## Questions to understand before an interview

**Why Isolation Forest?** It is an unsupervised tree-based model suitable for unusual patterns where incident labels are scarce. It does not guarantee detection of every outlier, and its threshold can produce false positives.

**How is leakage avoided?** Training events have different IDs, different RNG state and an earlier time window. The independent label file is never accessed by the fitting and scoring functions.

**What do the metrics mean?** Precision is the fraction of flagged events that were truly injected anomalies. Recall measures how many injected anomalies were found. F1 balances these. The demonstration has modest precision, so a human investigation process would need to account for false alerts.

**Why process duplicates after validating?** Invalid submissions should still register in data-quality metrics. Valid repeated IDs are ignored by the database, with the first accepted payload preserved.

**Is this truly real-time?** No. It is a batch-processing demonstration. The local dashboard can refresh after another batch commits. A future streaming version would need an event broker, durable offsets, proper backpressure and an always-on service.

**What is the main scaling bottleneck?** The list-based feature matrix, SQLite's single writer, and re-aggregating all events. Introduce bounded chunks, durable model artifacts, stronger database concurrency, and incremental windows only after measuring actual throughput.

## Try these experiments

- Run the default demo on a fresh database and verify the README counts.
- Import the sample CSV twice and inspect why the second import adds zero new records.
- Compare the effects of different contamination thresholds using a separate validation set. Keep the holdout untouched until final evaluation.
- Test an unseen service and a non-finite latency; inspect the rejection reason output.
- Add unit tests for missing IDs and concurrent readers.
- Measure ingestion throughput and memory use on larger fictional datasets; report the measured environment and parameters.

## Suggested next milestones

1. Version model artifacts and introduce time-based train, validation and holdout splits.
2. Move to PostgreSQL and add migrations plus transactional integration tests.
3. Separate ingestion from serving using a queue and retries with explicit idempotency keys.
4. Add distribution-drift monitoring and an alert-review workflow.
5. Secure production deployments with authentication, access controls and monitoring.

Do not present these ideas as already implemented. Run, inspect and extend the working implementation to build your own understanding and document your contributions.
