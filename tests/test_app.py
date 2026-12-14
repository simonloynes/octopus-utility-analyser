"""Tests for Octopus CSV ingestion and FastAPI endpoints."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app import app
from db import init_db
from ingest import detect_meter_type, ingest_csv_text


SAMPLE_ELEC_CSV = """Consumption (kwh), Estimated Cost Inc. Tax (p) if applicable, Standing Charge Inc. Tax (p) if applicable, Start, End
0.500, 10.0, 1.00, 2026-11-01T00:00:00+00:00, 2026-11-01T00:30:00+00:00
0.100, 1.20, 1.00, 2026-11-01T01:00:00+00:00, 2026-11-01T01:30:00+00:00
1.500, 30.0, 1.00, 2026-11-02T00:00:00+00:00, 2026-11-02T00:30:00+00:00
1.200, 14.40, 1.00, 2026-11-02T01:00:00+00:00, 2026-11-02T01:30:00+00:00
"""

SAMPLE_EXPORT_CSV = """Consumption (kwh), Estimated Cost Inc. Tax (p) if applicable, Standing Charge Inc. Tax (p) if applicable, Start, End
0E-18, 0, no data, 2026-11-01T00:00:00+00:00, 2026-11-01T00:30:00+00:00
0.250, 3.75, no data, 2026-11-02T12:00:00+00:00, 2026-11-02T12:30:00+00:00
"""

SAMPLE_GAS_CSV = """Consumption (kwh), Estimated Cost Inc. Tax (p) if applicable, Standing Charge Inc. Tax (p) if applicable, Start, End
2.000, 12.0, 0.59, 2026-11-01T00:00:00+00:00, 2026-11-01T00:30:00+00:00
"""


def test_detect_meter_type():
    assert detect_meter_type("import-electric-november.csv") == "electricity_import"
    assert detect_meter_type("export-electric-november.csv") == "electricity_export"
    assert detect_meter_type("import-gas-november.csv") == "gas_import"


def test_ingest_deduplication_and_api(tmp_path, monkeypatch):
    db_file = tmp_path / "test.db"
    monkeypatch.setenv("OCTOPUS_DB_PATH", str(db_file))
    init_db(db_file)

    res1 = ingest_csv_text(SAMPLE_ELEC_CSV, "import-electric.csv")
    res2 = ingest_csv_text(SAMPLE_ELEC_CSV, "import-electric.csv")
    assert res1.rows_processed == 4
    assert res2.rows_processed == 4

    ingest_csv_text(SAMPLE_EXPORT_CSV, "export-electric.csv")
    ingest_csv_text(SAMPLE_GAS_CSV, "import-gas.csv")

    with TestClient(app) as client:
        meta = client.get("/api/meta").json()
        assert meta["min_date"] == "2026-11-01"
        assert meta["max_date"] == "2026-11-02"
        assert meta["total_readings"] == 7

        settings = client.get("/api/settings").json()
        assert settings["ev_amps"] == 7.0
        assert settings["ev_volts"] == 230.0
        assert settings["ev_window_start"] == "00:30"
        assert settings["ev_window_end"] == "05:30"

        flag_resp = client.post(
            "/api/days/2026-11-02/flag",
            json={"ev_charged": True, "note": "Overnight granny charger"},
        )
        assert flag_resp.status_code == 200
        assert flag_resp.json()["ev_charged"] is True

        summary = client.get("/api/summary?start=2026-11-01&end=2026-11-02").json()
        assert summary["electricity_import"]["kwh"] == 3.3
        assert summary["electricity_export"]["kwh"] == 0.25
        assert summary["gas_import"]["kwh"] == 2.0
        assert summary["ev_stats"]["ev_days"] == 1
        assert summary["ev_stats"]["non_ev_days"] == 1
        # 01:00 slot on 2026-11-02 has 1.200 - 0.100 baseline = 1.100, capped at 0.805 kWh (7A * 230V * 0.5h)
        assert summary["ev_stats"]["ev_kwh"] == 0.81
        assert summary["ev_stats"]["ev_cost_gbp"] == 0.1

        days = client.get("/api/days?start=2026-11-01&end=2026-11-02").json()
        assert len(days) == 2
        assert days[0]["date"] == "2026-11-02"
        assert days[0]["ev_charged"] is True
        assert days[0]["ev_kwh"] == 0.81
        assert days[0]["ev_cost_gbp"] == 0.1
        assert days[0]["note"] == "Overnight granny charger"

        # Pre-flag a future date with no readings yet
        future_flag = client.post("/api/days/2026-12-10/flag", json={"ev_charged": True})
        assert future_flag.status_code == 200
        cal = client.get("/api/calendar?month=2026-12").json()
        assert cal["days"]["2026-12-10"]["ev_charged"] is True
        assert cal["days"]["2026-12-10"]["has_readings"] is False

        # Tariff periods per meter
        t1 = client.post(
            "/api/tariffs",
            json={"meter_type": "electricity_import", "name": "Variable", "start_date": "2026-11-01", "end_date": "2026-11-01"},
        ).json()
        t2 = client.post(
            "/api/tariffs",
            json={"meter_type": "electricity_import", "name": "Fixed Day & Night", "start_date": "2026-11-02"},
        ).json()
        t3 = client.post(
            "/api/tariffs",
            json={"meter_type": "electricity_export", "name": "Outgoing Octopus", "start_date": "2026-11-01"},
        ).json()
        t4 = client.post(
            "/api/tariffs",
            json={"meter_type": "gas_import", "name": "Flexible Gas", "start_date": "2026-11-01"},
        ).json()
        days_with_tariffs = client.get("/api/days?start=2026-11-01&end=2026-11-02").json()
        assert days_with_tariffs[0]["tariffs_applied"]["electricity_import"] == "Fixed Day & Night"
        assert days_with_tariffs[1]["tariffs_applied"]["electricity_import"] == "Variable"
        assert days_with_tariffs[0]["tariffs_applied"]["electricity_export"] == "Outgoing Octopus"
        assert days_with_tariffs[0]["tariffs_applied"]["gas_import"] == "Flexible Gas"

        # Update tariff end_date via PUT
        updated_t2 = client.put(
            f"/api/tariffs/{t2['id']}",
            json={"meter_type": "electricity_import", "name": "Fixed Day & Night", "start_date": "2026-11-02", "end_date": "2026-11-30"},
        )
        assert updated_t2.status_code == 200
        assert updated_t2.json()["end_date"] == "2026-11-30"

        for tid in (t1["id"], t2["id"], t3["id"], t4["id"]):
            assert client.delete(f"/api/tariffs/{tid}").status_code == 200

        # Export & restore database
        exported = client.get("/api/db/export")
        assert exported.status_code == 200
        assert exported.content.startswith(b"SQLite format 3\x00")
        restored = client.post(
            "/api/db/restore",
            files={"file": ("octopus.db", exported.content, "application/octet-stream")},
        )
        assert restored.status_code == 200
        assert restored.json()["restored"] is True
        assert restored.json()["total_readings"] == 7
