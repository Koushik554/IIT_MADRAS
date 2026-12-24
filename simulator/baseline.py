"""The healthy platform: code, configuration, documents and history."""

REPO = {
    "README.md": "# parcel-data\n\nHourly scan ingestion, daily shipment load, delivery mart and billing export.\n",
    "requirements.txt": "requests==2.32.3\npython-dateutil==2.9.0\npyarrow==17.0.0\nnumpy==1.26.4\n",
    "pipelines/ingest_scans.py": '''"""Pull scan events from the carrier API and the scan-events subscription every hour."""
from datetime import datetime, timezone

from common.config import load
from common.http import get_json
from common.warehouse import append_rows


def parse_time(value: str) -> datetime:
    """Carriers send ISO 8601 with an offset, for example 2026-12-01T08:30:00+05:30."""
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def fetch(window_start: str) -> list[dict]:
    cfg = load("config/ingest.yaml")["carrier_api"]
    rows, page = [], 1
    while True:
        body = get_json(cfg["base_url"] + "/v2/scans", params={"since": window_start, "page": page, "page_size": cfg["page_size"]},
                        max_retries=cfg["max_retries"], backoff_seconds=cfg["backoff_seconds"])
        rows += body["items"]
        if not body["has_more"]:
            return rows
        page += 1


def run(window_start: str) -> None:
    out = []
    for row in fetch(window_start):
        row["scanned_at"] = parse_time(row["scanned_at"])
        out.append(row)
    append_rows("raw_scan_events", out)
''',
    "pipelines/load_shipments.py": '''"""Load the daily shipments file that the order system drops in the landing bucket."""
import logging

from common.storage import read_parquet
from common.warehouse import table_columns, write_partition

log = logging.getLogger("load_shipments")


def run(load_date: str) -> None:
    rows = read_parquet(f"gs://parcel-landing/shipments/{load_date}/shipments.parquet")
    columns = table_columns("raw_shipments")
    unknown = sorted(set(rows[0]) - set(columns))
    if unknown:
        log.warning("ignoring fields not in raw_shipments: %s", ", ".join(unknown))
    write_partition("raw_shipments", load_date, [{c: r.get(c) for c in columns} for r in rows])
''',
    "sql/delivery_performance.sql": """-- One row per carrier and load date.
INSERT INTO mart_delivery_performance
WITH scans AS (
  SELECT shipment_id, COUNT(*) AS scan_count FROM raw_scan_events GROUP BY shipment_id
)
SELECT s.load_date,
       s.carrier,
       COUNT(*) AS shipment_count,
       SUM(CASE WHEN s.status = 'DELIVERED' THEN 1 ELSE 0 END) AS delivered_count,
       ROUND(AVG(CASE WHEN s.status = 'DELIVERED' THEN CASE WHEN s.delivered_at <= s.promised_at THEN 1.0 ELSE 0.0 END END), 3) AS on_time_rate,
       ROUND(AVG(s.weight_kg), 3) AS avg_weight_kg,
       SUM(COALESCE(sc.scan_count, 0)) AS scan_count
FROM raw_shipments s
JOIN dim_carrier c ON c.carrier = s.carrier AND c.is_current = 1
LEFT JOIN scans sc ON sc.shipment_id = s.shipment_id
WHERE s.load_date = :load_date
GROUP BY s.load_date, s.carrier
""",
    "sql/billing_export.sql": """-- Carrier billing: 42 per billable kilogram.
INSERT INTO billing_export
SELECT load_date, carrier, ROUND(avg_weight_kg * shipment_count, 2), ROUND(avg_weight_kg * shipment_count * 42, 2)
FROM mart_delivery_performance
WHERE load_date = :load_date
""",
    "config/ingest.yaml": """carrier_api:
  base_url: https://api.carrier-gateway.example
  credentials: projects/parcel-prod/secrets/carrier-api/versions/latest
  page_size: 500
  max_retries: 5
  backoff_seconds: 30
scan_events_subscription:
  name: scan-events-sub
  ack_deadline_seconds: 120
""",
    "config/schedules.yaml": """# UTC
ingest_scans: "5 * * * *"
load_shipments:
  cron: "0 2 * * *"
  wait_for: gs://parcel-landing/shipments/{date}/_SUCCESS
transform_delivery:
  cron: "0 3 * * *"
  wait_for: load_shipments
export_billing:
  cron: "0 4 * * *"
  wait_for: transform_delivery
""",
    "config/workers.yaml": """worker_pool:
  machine: n2-standard-2
  memory_limit_mb: 2048
  disk_gb: 50
  log_retention_days: 3
""",
    "config/monitors.yaml": """monitors:
  - name: on_time_rate_low
    query: SELECT SUM(on_time_rate * delivered_count) / SUM(delivered_count) FROM mart_delivery_performance WHERE load_date = :today
    alert_below: 0.80
    notify: data-team
  - name: scan_volume_low
    query: SELECT COUNT(*) FROM raw_scan_events WHERE ingested_at >= :hour_start AND ingested_at < :hour_end
    alert_below: 65
    days: mon-sat
    notify: data-team
  - name: shipment_count_change
    query: SELECT SUM(shipment_count) FROM mart_delivery_performance WHERE load_date = :today
    alert_change_pct: 40
    compare_with: same_weekday_last_week
    notify: data-team
  - name: billing_amount_change
    query: SELECT SUM(amount) FROM billing_export WHERE load_date = :today
    alert_change_pct: 60
    compare_with: same_weekday_last_week
    notify: data-team
""",
    "terraform/iam.tf": """resource "google_storage_bucket_iam_member" "loader_landing" {
  bucket = "parcel-landing"
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:shipment-loader@parcel-prod.iam.gserviceaccount.com"
}

resource "google_bigquery_dataset_iam_member" "transform_mart" {
  dataset_id = "mart"
  role       = "roles/bigquery.dataEditor"
  member     = "serviceAccount:transform@parcel-prod.iam.gserviceaccount.com"
}
""",
    "terraform/bigquery.tf": """resource "google_bigquery_reservation" "pipelines" {
  name          = "pipelines"
  location      = "asia-south1"
  slot_capacity = 400
}
""",
}

DOCS = {
    "contracts/shipments.md": """# Shipments file contract (owner: order-platform)

Delivered daily before 01:45 UTC to gs://parcel-landing/shipments/{date}/, followed by a _SUCCESS marker.

| field | type | notes |
|---|---|---|
| shipment_id | string | unique |
| carrier | string | matches dim_carrier.carrier |
| customer_name, customer_email | string | personal data |
| weight_kg | decimal | kilograms, 0.1 to 40 |
| promised_at, delivered_at | timestamp UTC | delivered_at is null until delivered |
| status | string | DELIVERED or IN_TRANSIT |

Breaking changes need ten working days' notice to data-oncall.
""",
    "contracts/carrier_scans.md": """# Carrier scan API contract (owner: carrier-gateway)

GET /v2/scans, page_size up to 500, 6 requests per hour for each client. One full page normally covers an hour. Each shipment has a PICKUP, HUB_ARRIVAL and OUT_FOR_DELIVERY scan.
Times are ISO 8601 with the carrier's local offset. BlueLine and RapidGo send +05:30; NorthStar and SwiftShip send Z.
""",
    "runbooks/operations.md": """# Operations notes

- Hubs run a reduced service on Sundays, so Sunday volumes are well below weekdays.
- load_date holds the shipments moved on the previous day.
- A pipeline retry is safe: partitions are overwritten.
- transform_delivery needs about 1.5 GB of worker memory at weekday volume.
- The delivery dashboard refreshes at 03:15 UTC. Billing goes to finance at 06:00 UTC.
""",
}

EVENTS = [
    ("2026-12-07T10:00:00Z", "ci-deployer@parcel-prod.iam.gserviceaccount.com", "deploy", "pipelines", "deployed main"),
    ("2026-12-09T14:20:00Z", "ci-deployer@parcel-prod.iam.gserviceaccount.com", "deploy", "monitoring", "deployed main"),
    ("2026-12-11T06:30:00Z", "platform", "maintenance", "worker-pool", "routine node image upgrade completed, no disruption"),
    ("2026-12-13T22:00:00Z", "gcp-status", "service_health", "cloud-storage/europe-west1", "elevated latency, resolved after 14 minutes; other regions unaffected"),
]

LINEAGE = [
    ("carrier-api", "raw_scan_events", "ingest_scans"),
    ("scan-events-sub", "raw_scan_events", "ingest_scans"),
    ("order-platform", "gs://parcel-landing/shipments", "daily export"),
    ("gs://parcel-landing/shipments", "raw_shipments", "load_shipments"),
    ("raw_shipments", "mart_delivery_performance", "transform_delivery"),
    ("raw_scan_events", "mart_delivery_performance", "transform_delivery"),
    ("dim_carrier", "mart_delivery_performance", "transform_delivery"),
    ("mart_delivery_performance", "billing_export", "export_billing"),
    ("mart_delivery_performance", "delivery-dashboard", "dashboard refresh"),
    ("billing_export", "finance-ledger", "daily pickup at 06:00"),
]

SCHEMA_HISTORY = [
    ("2026-06-01T08:00:00Z", "dim_carrier", "added is_current; carriers can now have several history rows"),
    ("2026-09-14T08:00:00Z", "raw_shipments", "added origin_hub TEXT"),
]

PAST_INCIDENTS = [
    ("INC-101", "2026-08-03", "Scan ingestion stopped", "ingest_scans failed for two hours with connection timeouts", "Carrier gateway outage on the provider's side", "Waited for recovery, then backfilled"),
    ("INC-114", "2026-09-21", "Shipment load failed", "load_shipments could not read the landing bucket", "Landing bucket had been moved to another project", "Updated the bucket path"),
    ("INC-127", "2026-10-30", "Dashboard on-time rate fell to 60%", "Real delays after a storm closed two hubs", "Genuine operational delay, data was correct", "No data change"),
]
