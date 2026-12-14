"""FastAPI backend for Octopus Energy utility analysis and EV charging day flagging."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import tempfile
from typing import Literal

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from db import DEFAULT_SETTINGS, METER_TYPES, get_connection, get_db_path, init_db
from ingest import ingest_csv_text

STATIC_DIR = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(title="Octopus Utility Analyser", lifespan=lifespan)
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


class DayFlagPayload(BaseModel):
    ev_charged: bool
    note: str | None = None


class SettingsPayload(BaseModel):
    ev_window_start: str
    ev_window_end: str
    ev_amps: float
    ev_volts: float = 230.0
    ev_method: Literal["baseline_capped", "capped_only"] = "baseline_capped"


class TariffPayload(BaseModel):
    meter_type: Literal["electricity_import", "electricity_export", "gas_import"] = "electricity_import"
    name: str
    start_date: str
    end_date: str | None = None
    note: str = ""


def _get_ev_settings(conn) -> dict[str, str | float]:
    rows = conn.execute("SELECT key, value FROM settings").fetchall()
    merged = {**DEFAULT_SETTINGS, **{r["key"]: r["value"] for r in rows}}
    amps = float(merged["ev_amps"])
    volts = float(merged["ev_volts"])
    return {
        "ev_window_start": merged["ev_window_start"],
        "ev_window_end": merged["ev_window_end"],
        "ev_amps": amps,
        "ev_volts": volts,
        "ev_method": merged["ev_method"],
        "ev_kw": round((amps * volts) / 1000.0, 3),
        "ev_max_slot_kwh": round(((amps * volts) / 1000.0) * 0.5, 4),
    }


def _in_window(local_time: str, start_t: str, end_t: str) -> bool:
    if start_t <= end_t:
        return start_t <= local_time < end_t
    return local_time >= start_t or local_time < end_t


def _compute_ev_by_day(
    conn,
    start: str | None,
    end: str | None,
) -> tuple[dict[str, dict[str, float]], dict[str, str | float]]:
    settings = _get_ev_settings(conn)
    where, params = _date_clause(start, end, col="r.local_date")
    extra = (
        " AND r.meter_type = 'electricity_import'"
        if where
        else "WHERE r.meter_type = 'electricity_import'"
    )
    rows = conn.execute(
        f"""
        SELECT
            r.local_date,
            r.local_time,
            r.consumption_kwh,
            COALESCE(r.estimated_cost_p, 0.0) AS cost_p,
            COALESCE(df.ev_charged, 0) AS ev_charged
        FROM readings r
        LEFT JOIN day_flags df ON df.date = r.local_date
        {where}{extra}
        """,
        params,
    ).fetchall()

    start_t = str(settings["ev_window_start"])
    end_t = str(settings["ev_window_end"])
    max_slot_kwh = float(settings["ev_max_slot_kwh"])
    use_baseline = settings["ev_method"] == "baseline_capped"

    baseline_sums: dict[str, list[float]] = {}
    if use_baseline:
        for row in rows:
            if row["ev_charged"] == 0 and _in_window(row["local_time"], start_t, end_t):
                bucket = baseline_sums.setdefault(row["local_time"], [0.0, 0.0])
                bucket[0] += row["consumption_kwh"]
                bucket[1] += 1.0

    baseline_avg = {
        t: (vals[0] / vals[1]) for t, vals in baseline_sums.items() if vals[1] > 0
    }

    ev_by_day: dict[str, dict[str, float]] = {}
    for row in rows:
        if row["ev_charged"] != 1 or not _in_window(row["local_time"], start_t, end_t):
            continue
        slot_kwh = row["consumption_kwh"]
        if slot_kwh <= 0:
            continue
        base = baseline_avg.get(row["local_time"], 0.0) if use_baseline else 0.0
        excess = max(0.0, slot_kwh - base)
        ev_kwh = min(max_slot_kwh, excess)
        ev_cost_p = ev_kwh * (row["cost_p"] / slot_kwh)
        day_entry = ev_by_day.setdefault(row["local_date"], {"ev_kwh": 0.0, "ev_cost_p": 0.0})
        day_entry["ev_kwh"] += ev_kwh
        day_entry["ev_cost_p"] += ev_cost_p

    formatted = {
        d: {
            "ev_kwh": round(vals["ev_kwh"], 2),
            "ev_cost_gbp": round(vals["ev_cost_p"] / 100.0, 2),
        }
        for d, vals in ev_by_day.items()
    }
    return formatted, settings


def _date_clause(start: str | None, end: str | None, col: str = "local_date") -> tuple[str, list[str]]:
    clauses: list[str] = []
    params: list[str] = []
    if start:
        clauses.append(f"{col} >= ?")
        params.append(start)
    if end:
        clauses.append(f"{col} <= ?")
        params.append(end)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return where, params


@app.get("/")
def serve_index():
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Frontend not built yet.")
    return FileResponse(index_path)


@app.get("/api/settings")
def get_settings():
    conn = get_connection()
    try:
        return _get_ev_settings(conn)
    finally:
        conn.close()


@app.post("/api/settings")
def update_settings(payload: SettingsPayload):
    if payload.ev_amps <= 0 or payload.ev_volts <= 0:
        raise HTTPException(status_code=400, detail="Amps and Volts must be positive")
    conn = get_connection()
    try:
        updates = {
            "ev_window_start": payload.ev_window_start,
            "ev_window_end": payload.ev_window_end,
            "ev_amps": str(payload.ev_amps),
            "ev_volts": str(payload.ev_volts),
            "ev_method": payload.ev_method,
        }
        for k, v in updates.items():
            conn.execute(
                """
                INSERT INTO settings (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (k, v),
            )
        conn.commit()
        return _get_ev_settings(conn)
    finally:
        conn.close()


@app.get("/api/tariffs")
def list_tariffs():
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT id, meter_type, name, start_date, end_date, note FROM tariffs ORDER BY start_date ASC, id ASC"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


@app.post("/api/tariffs")
def create_tariff(payload: TariffPayload):
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Tariff name is required")
    try:
        datetime.strptime(payload.start_date, "%Y-%m-%d")
        if payload.end_date:
            datetime.strptime(payload.end_date, "%Y-%m-%d")
            if payload.end_date < payload.start_date:
                raise HTTPException(status_code=400, detail="End date cannot be before start date")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD") from exc

    conn = get_connection()
    try:
        cur = conn.execute(
            "INSERT INTO tariffs (meter_type, name, start_date, end_date, note) VALUES (?, ?, ?, ?, ?)",
            (payload.meter_type, name, payload.start_date, payload.end_date or None, payload.note.strip()),
        )
        conn.commit()
        row = conn.execute(
            "SELECT id, meter_type, name, start_date, end_date, note FROM tariffs WHERE id = ?",
            (cur.lastrowid,),
        ).fetchone()
        return dict(row)
    finally:
        conn.close()


@app.put("/api/tariffs/{tariff_id}")
def update_tariff(tariff_id: int, payload: TariffPayload):
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Tariff name is required")
    try:
        datetime.strptime(payload.start_date, "%Y-%m-%d")
        if payload.end_date:
            datetime.strptime(payload.end_date, "%Y-%m-%d")
            if payload.end_date < payload.start_date:
                raise HTTPException(status_code=400, detail="End date cannot be before start date")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD") from exc

    conn = get_connection()
    try:
        conn.execute(
            """
            UPDATE tariffs
            SET meter_type = ?, name = ?, start_date = ?, end_date = ?, note = ?
            WHERE id = ?
            """,
            (payload.meter_type, name, payload.start_date, payload.end_date or None, payload.note.strip(), tariff_id),
        )
        conn.commit()
        row = conn.execute(
            "SELECT id, meter_type, name, start_date, end_date, note FROM tariffs WHERE id = ?",
            (tariff_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Tariff not found")
        return dict(row)
    finally:
        conn.close()


@app.delete("/api/tariffs/{tariff_id}")
def delete_tariff(tariff_id: int):
    conn = get_connection()
    try:
        conn.execute("DELETE FROM tariffs WHERE id = ?", (tariff_id,))
        conn.commit()
        return {"deleted": tariff_id}
    finally:
        conn.close()


@app.get("/api/meta")
def get_meta():
    conn = get_connection()
    try:
        bounds = conn.execute(
            "SELECT MIN(local_date) AS min_date, MAX(local_date) AS max_date, COUNT(*) AS total_readings FROM readings"
        ).fetchone()
        imports = conn.execute(
            "SELECT id, filename, meter_type, rows_processed, min_start, max_end, imported_at "
            "FROM imports ORDER BY id DESC LIMIT 20"
        ).fetchall()
        return {
            "min_date": bounds["min_date"],
            "max_date": bounds["max_date"],
            "total_readings": bounds["total_readings"],
            "imports": [dict(row) for row in imports],
        }
    finally:
        conn.close()


@app.get("/api/summary")
def get_summary(
    start: str | None = Query(default=None),
    end: str | None = Query(default=None),
):
    where, params = _date_clause(start, end)
    conn = get_connection()
    try:
        rows = conn.execute(
            f"""
            SELECT
                meter_type,
                COALESCE(SUM(consumption_kwh), 0.0) AS kwh,
                COALESCE(SUM(estimated_cost_p), 0.0) AS cost_p,
                COALESCE(SUM(standing_charge_p), 0.0) AS standing_p
            FROM readings
            {where}
            GROUP BY meter_type
            """,
            params,
        ).fetchall()

        by_meter = {
            m: {"kwh": 0.0, "cost_gbp": 0.0, "standing_charge_gbp": 0.0, "total_cost_gbp": 0.0}
            for m in METER_TYPES
        }
        for row in rows:
            m = row["meter_type"]
            cost_gbp = round(row["cost_p"] / 100.0, 2)
            standing_gbp = round(row["standing_p"] / 100.0, 2)
            by_meter[m] = {
                "kwh": round(row["kwh"], 2),
                "cost_gbp": cost_gbp,
                "standing_charge_gbp": standing_gbp,
                "total_cost_gbp": round(cost_gbp + standing_gbp, 2),
            }

        ev_rows = conn.execute(
            f"""
            WITH daily_elec AS (
                SELECT local_date, SUM(consumption_kwh) AS kwh
                FROM readings
                {where + (" AND " if where else "WHERE ") + "meter_type = 'electricity_import'"}
                GROUP BY local_date
            )
            SELECT
                COALESCE(df.ev_charged, 0) AS ev_charged,
                COUNT(*) AS day_count,
                AVG(de.kwh) AS avg_kwh
            FROM daily_elec de
            LEFT JOIN day_flags df ON df.date = de.local_date
            GROUP BY COALESCE(df.ev_charged, 0)
            """,
            params,
        ).fetchall()

        ev_days = 0
        non_ev_days = 0
        ev_avg = 0.0
        non_ev_avg = 0.0
        for row in ev_rows:
            if row["ev_charged"] == 1:
                ev_days = row["day_count"]
                ev_avg = row["avg_kwh"] or 0.0
            else:
                non_ev_days = row["day_count"]
                non_ev_avg = row["avg_kwh"] or 0.0

        ev_by_day, ev_settings = _compute_ev_by_day(conn, start, end)
        ev_total_kwh = round(sum(v["ev_kwh"] for v in ev_by_day.values()), 2)
        ev_total_cost_gbp = round(sum(v["ev_cost_gbp"] for v in ev_by_day.values()), 2)

        delta_per_day = max(0.0, ev_avg - non_ev_avg) if ev_days > 0 and non_ev_days > 0 else 0.0
        est_total_ev_kwh = delta_per_day * ev_days

        elec_imp = by_meter["electricity_import"]
        house_elec_kwh = round(max(0.0, elec_imp["kwh"] - ev_total_kwh), 2)
        house_elec_cost_gbp = round(max(0.0, elec_imp["cost_gbp"] - ev_total_cost_gbp), 2)
        house_elec_total_cost_gbp = round(house_elec_cost_gbp + elec_imp["standing_charge_gbp"], 2)

        return {
            "electricity_import": elec_imp,
            "house_electricity": {
                "kwh": house_elec_kwh,
                "cost_gbp": house_elec_cost_gbp,
                "standing_charge_gbp": elec_imp["standing_charge_gbp"],
                "total_cost_gbp": house_elec_total_cost_gbp,
            },
            "electricity_export": {
                "kwh": by_meter["electricity_export"]["kwh"],
                "credit_gbp": by_meter["electricity_export"]["cost_gbp"],
            },
            "net_electricity_kwh": round(
                elec_imp["kwh"] - by_meter["electricity_export"]["kwh"], 2
            ),
            "gas_import": by_meter["gas_import"],
            "ev_stats": {
                "ev_days": ev_days,
                "non_ev_days": non_ev_days,
                "ev_kwh": ev_total_kwh,
                "ev_cost_gbp": ev_total_cost_gbp,
                "ev_avg_elec_kwh": round(ev_avg, 2),
                "non_ev_avg_elec_kwh": round(non_ev_avg, 2),
                "estimated_ev_delta_per_day_kwh": round(delta_per_day, 2),
                "estimated_total_ev_kwh": round(est_total_ev_kwh, 2),
            },
            "ev_settings": ev_settings,
        }
    finally:
        conn.close()


@app.get("/api/timeseries")
def get_timeseries(
    start: str | None = Query(default=None),
    end: str | None = Query(default=None),
    granularity: Literal["daily", "weekly", "monthly", "half_hourly"] = Query(default="daily"),
):
    where, params = _date_clause(start, end, col="r.local_date")
    conn = get_connection()
    try:
        if granularity == "half_hourly":
            rows = conn.execute(
                f"""
                SELECT
                    r.start_ts AS period,
                    r.local_date,
                    r.local_time,
                    SUM(CASE WHEN r.meter_type = 'electricity_import' THEN r.consumption_kwh ELSE 0 END) AS electricity_import_kwh,
                    SUM(CASE WHEN r.meter_type = 'electricity_export' THEN r.consumption_kwh ELSE 0 END) AS electricity_export_kwh,
                    SUM(CASE WHEN r.meter_type = 'gas_import' THEN r.consumption_kwh ELSE 0 END) AS gas_import_kwh,
                    SUM(CASE WHEN r.meter_type = 'electricity_import' THEN COALESCE(r.estimated_cost_p, 0) ELSE 0 END) / 100.0 AS elec_energy_cost_gbp,
                    SUM(CASE WHEN r.meter_type = 'electricity_import' THEN COALESCE(r.estimated_cost_p, 0) + COALESCE(r.standing_charge_p, 0) ELSE 0 END) / 100.0 AS elec_cost_gbp,
                    SUM(CASE WHEN r.meter_type = 'electricity_export' THEN COALESCE(r.estimated_cost_p, 0) ELSE 0 END) / 100.0 AS export_credit_gbp,
                    SUM(CASE WHEN r.meter_type = 'gas_import' THEN COALESCE(r.estimated_cost_p, 0) ELSE 0 END) / 100.0 AS gas_energy_cost_gbp,
                    SUM(CASE WHEN r.meter_type = 'gas_import' THEN COALESCE(r.estimated_cost_p, 0) + COALESCE(r.standing_charge_p, 0) ELSE 0 END) / 100.0 AS gas_cost_gbp,
                    MAX(COALESCE(df.ev_charged, 0)) AS ev_charged
                FROM readings r
                LEFT JOIN day_flags df ON df.date = r.local_date
                {where}
                GROUP BY r.start_ts, r.local_date, r.local_time
                ORDER BY r.start_ts ASC
                """,
                params,
            ).fetchall()
            return [
                {
                    "period": row["period"],
                    "local_date": row["local_date"],
                    "local_time": row["local_time"],
                    "electricity_import_kwh": round(row["electricity_import_kwh"], 3),
                    "electricity_export_kwh": round(row["electricity_export_kwh"], 3),
                    "net_electricity_kwh": round(
                        row["electricity_import_kwh"] - row["electricity_export_kwh"], 3
                    ),
                    "gas_import_kwh": round(row["gas_import_kwh"], 3),
                    "elec_energy_cost_gbp": round(row["elec_energy_cost_gbp"], 4),
                    "elec_cost_gbp": round(row["elec_cost_gbp"], 4),
                    "export_credit_gbp": round(row["export_credit_gbp"], 4),
                    "gas_energy_cost_gbp": round(row["gas_energy_cost_gbp"], 4),
                    "gas_cost_gbp": round(row["gas_cost_gbp"], 4),
                    "ev_charged": bool(row["ev_charged"]),
                }
                for row in rows
            ]

        if granularity == "daily":
            period_expr = "r.local_date"
        elif granularity == "weekly":
            # ISO-like week starting Monday: date of the Monday of that week
            period_expr = "date(r.local_date, 'weekday 0', '-6 days')"
        else:  # monthly
            period_expr = "substr(r.local_date, 1, 7)"

        ev_by_day, _ = _compute_ev_by_day(conn, start, end)

        rows = conn.execute(
            f"""
            WITH per_day AS (
                SELECT
                    r.local_date,
                    {period_expr} AS period,
                    SUM(CASE WHEN r.meter_type = 'electricity_import' THEN r.consumption_kwh ELSE 0 END) AS elec_in,
                    SUM(CASE WHEN r.meter_type = 'electricity_export' THEN r.consumption_kwh ELSE 0 END) AS elec_out,
                    SUM(CASE WHEN r.meter_type = 'gas_import' THEN r.consumption_kwh ELSE 0 END) AS gas_in,
                    SUM(CASE WHEN r.meter_type = 'electricity_import' THEN COALESCE(r.estimated_cost_p, 0) ELSE 0 END) AS elec_energy_cost_p,
                    SUM(CASE WHEN r.meter_type = 'electricity_import' THEN COALESCE(r.estimated_cost_p, 0) + COALESCE(r.standing_charge_p, 0) ELSE 0 END) AS elec_cost_p,
                    SUM(CASE WHEN r.meter_type = 'electricity_export' THEN COALESCE(r.estimated_cost_p, 0) ELSE 0 END) AS export_credit_p,
                    SUM(CASE WHEN r.meter_type = 'gas_import' THEN COALESCE(r.estimated_cost_p, 0) ELSE 0 END) AS gas_energy_cost_p,
                    SUM(CASE WHEN r.meter_type = 'gas_import' THEN COALESCE(r.estimated_cost_p, 0) + COALESCE(r.standing_charge_p, 0) ELSE 0 END) AS gas_cost_p,
                    MAX(COALESCE(df.ev_charged, 0)) AS ev_charged
                FROM readings r
                LEFT JOIN day_flags df ON df.date = r.local_date
                {where}
                GROUP BY r.local_date
            )
            SELECT
                local_date,
                period,
                elec_in,
                elec_out,
                gas_in,
                elec_energy_cost_p / 100.0 AS elec_energy_cost_gbp,
                elec_cost_p / 100.0 AS elec_cost_gbp,
                export_credit_p / 100.0 AS export_credit_gbp,
                gas_energy_cost_p / 100.0 AS gas_energy_cost_gbp,
                gas_cost_p / 100.0 AS gas_cost_gbp,
                ev_charged
            FROM per_day
            ORDER BY local_date ASC
            """,
            params,
        ).fetchall()

        buckets: dict[str, dict] = {}
        for row in rows:
            p = row["period"]
            ev_day = ev_by_day.get(row["local_date"], {"ev_kwh": 0.0, "ev_cost_gbp": 0.0})
            b = buckets.setdefault(
                p,
                {
                    "period": p,
                    "electricity_import_kwh": 0.0,
                    "electricity_export_kwh": 0.0,
                    "gas_import_kwh": 0.0,
                    "elec_energy_cost_gbp": 0.0,
                    "elec_cost_gbp": 0.0,
                    "export_credit_gbp": 0.0,
                    "gas_energy_cost_gbp": 0.0,
                    "gas_cost_gbp": 0.0,
                    "ev_kwh": 0.0,
                    "ev_cost_gbp": 0.0,
                    "ev_days": 0,
                },
            )
            b["electricity_import_kwh"] += row["elec_in"]
            b["electricity_export_kwh"] += row["elec_out"]
            b["gas_import_kwh"] += row["gas_in"]
            b["elec_energy_cost_gbp"] += row["elec_energy_cost_gbp"]
            b["elec_cost_gbp"] += row["elec_cost_gbp"]
            b["export_credit_gbp"] += row["export_credit_gbp"]
            b["gas_energy_cost_gbp"] += row["gas_energy_cost_gbp"]
            b["gas_cost_gbp"] += row["gas_cost_gbp"]
            b["ev_kwh"] += ev_day["ev_kwh"]
            b["ev_cost_gbp"] += ev_day["ev_cost_gbp"]
            b["ev_days"] += row["ev_charged"]

        result = []
        for b in buckets.values():
            house_kwh = max(0.0, b["electricity_import_kwh"] - b["ev_kwh"])
            house_energy_cost = max(0.0, b["elec_energy_cost_gbp"] - b["ev_cost_gbp"])
            house_cost = max(0.0, b["elec_cost_gbp"] - b["ev_cost_gbp"])
            result.append(
                {
                    "period": b["period"],
                    "electricity_import_kwh": round(b["electricity_import_kwh"], 2),
                    "house_elec_kwh": round(house_kwh, 2),
                    "ev_kwh": round(b["ev_kwh"], 2),
                    "ev_cost_gbp": round(b["ev_cost_gbp"], 2),
                    "electricity_export_kwh": round(b["electricity_export_kwh"], 2),
                    "net_electricity_kwh": round(
                        b["electricity_import_kwh"] - b["electricity_export_kwh"], 2
                    ),
                    "gas_import_kwh": round(b["gas_import_kwh"], 2),
                    "elec_energy_cost_gbp": round(b["elec_energy_cost_gbp"], 2),
                    "elec_cost_gbp": round(b["elec_cost_gbp"], 2),
                    "house_elec_energy_cost_gbp": round(house_energy_cost, 2),
                    "house_elec_cost_gbp": round(house_cost, 2),
                    "export_credit_gbp": round(b["export_credit_gbp"], 2),
                    "gas_energy_cost_gbp": round(b["gas_energy_cost_gbp"], 2),
                    "gas_cost_gbp": round(b["gas_cost_gbp"], 2),
                    "ev_charged": bool(b["ev_days"]) if granularity == "daily" else b["ev_days"],
                }
            )
        return result
    finally:
        conn.close()


@app.get("/api/ev-profile")
def get_ev_profile(
    start: str | None = Query(default=None),
    end: str | None = Query(default=None),
):
    """Return average half-hourly electricity import kWh split by EV vs non-EV days."""
    where, params = _date_clause(start, end, col="r.local_date")
    extra = " AND r.meter_type = 'electricity_import'" if where else "WHERE r.meter_type = 'electricity_import'"
    conn = get_connection()
    try:
        rows = conn.execute(
            f"""
            SELECT
                r.local_time,
                AVG(CASE WHEN COALESCE(df.ev_charged, 0) = 1 THEN r.consumption_kwh END) AS ev_avg_kwh,
                AVG(CASE WHEN COALESCE(df.ev_charged, 0) = 0 THEN r.consumption_kwh END) AS non_ev_avg_kwh
            FROM readings r
            LEFT JOIN day_flags df ON df.date = r.local_date
            {where}{extra}
            GROUP BY r.local_time
            ORDER BY r.local_time ASC
            """,
            params,
        ).fetchall()
        return [
            {
                "time": row["local_time"],
                "ev_avg_kwh": round(row["ev_avg_kwh"], 3) if row["ev_avg_kwh"] is not None else None,
                "non_ev_avg_kwh": round(row["non_ev_avg_kwh"], 3) if row["non_ev_avg_kwh"] is not None else None,
            }
            for row in rows
        ]
    finally:
        conn.close()


@app.get("/api/days")
def get_days(
    start: str | None = Query(default=None),
    end: str | None = Query(default=None),
):
    where, params = _date_clause(start, end, col="r.local_date")
    conn = get_connection()
    try:
        rows = conn.execute(
            f"""
            SELECT
                r.local_date AS date,
                SUM(CASE WHEN r.meter_type = 'electricity_import' THEN r.consumption_kwh ELSE 0 END) AS electricity_import_kwh,
                SUM(CASE WHEN r.meter_type = 'electricity_import' THEN COALESCE(r.estimated_cost_p, 0) ELSE 0 END) AS elec_in_cost_p,
                SUM(CASE WHEN r.meter_type = 'electricity_import' THEN COALESCE(r.standing_charge_p, 0) ELSE 0 END) AS elec_in_sc_p,
                MIN(CASE WHEN r.meter_type = 'electricity_import' AND r.consumption_kwh > 0 THEN r.estimated_cost_p / r.consumption_kwh END) AS elec_in_min_rate_p,
                MAX(CASE WHEN r.meter_type = 'electricity_import' AND r.consumption_kwh > 0 THEN r.estimated_cost_p / r.consumption_kwh END) AS elec_in_max_rate_p,
                SUM(CASE WHEN r.meter_type = 'electricity_export' THEN r.consumption_kwh ELSE 0 END) AS electricity_export_kwh,
                SUM(CASE WHEN r.meter_type = 'electricity_export' THEN COALESCE(r.estimated_cost_p, 0) ELSE 0 END) AS elec_out_cost_p,
                SUM(CASE WHEN r.meter_type = 'gas_import' THEN r.consumption_kwh ELSE 0 END) AS gas_import_kwh,
                SUM(CASE WHEN r.meter_type = 'gas_import' THEN COALESCE(r.estimated_cost_p, 0) ELSE 0 END) AS gas_cost_p,
                SUM(CASE WHEN r.meter_type = 'gas_import' THEN COALESCE(r.standing_charge_p, 0) ELSE 0 END) AS gas_sc_p,
                SUM(
                    CASE
                        WHEN r.meter_type IN ('electricity_import', 'gas_import')
                        THEN COALESCE(r.estimated_cost_p, 0) + COALESCE(r.standing_charge_p, 0)
                        WHEN r.meter_type = 'electricity_export'
                        THEN -COALESCE(r.estimated_cost_p, 0)
                        ELSE 0
                    END
                ) / 100.0 AS net_cost_gbp,
                SUM(
                    CASE
                        WHEN r.meter_type IN ('electricity_import', 'gas_import')
                        THEN COALESCE(r.estimated_cost_p, 0)
                        WHEN r.meter_type = 'electricity_export'
                        THEN -COALESCE(r.estimated_cost_p, 0)
                        ELSE 0
                    END
                ) / 100.0 AS energy_net_cost_gbp,
                MAX(COALESCE(df.ev_charged, 0)) AS ev_charged,
                MAX(COALESCE(df.note, '')) AS note
            FROM readings r
            LEFT JOIN day_flags df ON df.date = r.local_date
            {where}
            GROUP BY r.local_date
            ORDER BY r.local_date DESC
            """,
            params,
        ).fetchall()
        ev_by_day, _ = _compute_ev_by_day(conn, start, end)
        tariffs = conn.execute(
            "SELECT id, meter_type, name, start_date, end_date, note FROM tariffs ORDER BY start_date DESC, id DESC"
        ).fetchall()

        def _tariffs_for_date(d: str) -> dict[str, str | None]:
            matched: dict[str, str | None] = {m: None for m in METER_TYPES}
            for tf in tariffs:
                m = tf["meter_type"]
                if matched.get(m) is None and tf["start_date"] <= d and (not tf["end_date"] or d <= tf["end_date"]):
                    matched[m] = tf["name"]
            return matched

        result = []
        for row in rows:
            ev = ev_by_day.get(row["date"], {"ev_kwh": 0.0, "ev_cost_gbp": 0.0})
            elec_kwh = row["electricity_import_kwh"]
            export_kwh = row["electricity_export_kwh"]
            gas_kwh = row["gas_import_kwh"]
            result.append(
                {
                    "date": row["date"],
                    "tariffs_applied": _tariffs_for_date(row["date"]),
                    "electricity_import_kwh": round(elec_kwh, 2),
                    "house_elec_kwh": round(max(0.0, elec_kwh - ev["ev_kwh"]), 2),
                    "ev_kwh": ev["ev_kwh"],
                    "ev_cost_gbp": ev["ev_cost_gbp"],
                    "electricity_export_kwh": round(export_kwh, 2),
                    "net_electricity_kwh": round(elec_kwh - export_kwh, 2),
                    "gas_import_kwh": round(gas_kwh, 2),
                    "net_cost_gbp": round(row["net_cost_gbp"], 2),
                    "energy_net_cost_gbp": round(row["energy_net_cost_gbp"], 2),
                    "house_net_cost_gbp": round(row["net_cost_gbp"] - ev["ev_cost_gbp"], 2),
                    "house_energy_net_cost_gbp": round(row["energy_net_cost_gbp"] - ev["ev_cost_gbp"], 2),
                    "ev_charged": bool(row["ev_charged"]),
                    "note": row["note"],
                    "tariffs": {
                        "elec_in_avg_p": round(row["elec_in_cost_p"] / elec_kwh, 2) if elec_kwh > 0 else None,
                        "elec_in_min_p": round(row["elec_in_min_rate_p"], 2) if row["elec_in_min_rate_p"] is not None else None,
                        "elec_in_max_p": round(row["elec_in_max_rate_p"], 2) if row["elec_in_max_rate_p"] is not None else None,
                        "elec_in_sc_p": round(row["elec_in_sc_p"], 2),
                        "elec_in_cost_gbp": round(row["elec_in_cost_p"] / 100.0, 2),
                        "elec_out_avg_p": round(row["elec_out_cost_p"] / export_kwh, 2) if export_kwh > 0 else None,
                        "elec_out_credit_gbp": round(row["elec_out_cost_p"] / 100.0, 2),
                        "gas_avg_p": round(row["gas_cost_p"] / gas_kwh, 2) if gas_kwh > 0 else None,
                        "gas_sc_p": round(row["gas_sc_p"], 2),
                        "gas_cost_gbp": round(row["gas_cost_p"] / 100.0, 2),
                        "ev_avg_p": round((ev["ev_cost_gbp"] * 100.0) / ev["ev_kwh"], 2) if ev["ev_kwh"] > 0 else None,
                    },
                }
            )
        return result
    finally:
        conn.close()


@app.get("/api/calendar")
def get_calendar(month: str = Query(..., pattern=r"^\d{4}-\d{2}$")):
    """Return EV flags and optional usage summary for every flagged or recorded day in YYYY-MM."""
    prefix = f"{month}-%"
    conn = get_connection()
    try:
        flags = conn.execute(
            "SELECT date, ev_charged, note FROM day_flags WHERE date LIKE ?",
            (prefix,),
        ).fetchall()
        readings = conn.execute(
            """
            SELECT
                local_date AS date,
                SUM(CASE WHEN meter_type = 'electricity_import' THEN consumption_kwh ELSE 0 END) AS electricity_import_kwh
            FROM readings
            WHERE local_date LIKE ?
            GROUP BY local_date
            """,
            (prefix,),
        ).fetchall()

        days: dict[str, dict] = {}
        for r in readings:
            days[r["date"]] = {
                "ev_charged": False,
                "note": "",
                "has_readings": True,
                "electricity_import_kwh": round(r["electricity_import_kwh"], 1),
            }
        for f in flags:
            entry = days.setdefault(
                f["date"],
                {
                    "ev_charged": False,
                    "note": "",
                    "has_readings": False,
                    "electricity_import_kwh": 0.0,
                },
            )
            entry["ev_charged"] = bool(f["ev_charged"])
            entry["note"] = f["note"]

        return {"month": month, "days": days}
    finally:
        conn.close()


@app.post("/api/days/{date}/flag")
def set_day_flag(date: str, payload: DayFlagPayload):
    try:
        datetime.strptime(date, "%Y-%m-%d")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Date must be YYYY-MM-DD") from exc

    conn = get_connection()
    try:
        existing = conn.execute("SELECT note FROM day_flags WHERE date = ?", (date,)).fetchone()
        note = payload.note if payload.note is not None else (existing["note"] if existing else "")
        now_ts = datetime.now(timezone.utc).isoformat()
        conn.execute(
            """
            INSERT INTO day_flags (date, ev_charged, note, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(date) DO UPDATE SET
                ev_charged = excluded.ev_charged,
                note = excluded.note,
                updated_at = excluded.updated_at
            """,
            (date, 1 if payload.ev_charged else 0, note, now_ts),
        )
        conn.commit()
        return {"date": date, "ev_charged": payload.ev_charged, "note": note}
    finally:
        conn.close()


@app.post("/api/upload")
async def upload_csvs(
    files: list[UploadFile] = File(...),
    meter_type: str = Form(default="auto"),
):
    results = []
    conn = get_connection()
    try:
        for f in files:
            raw_bytes = await f.read()
            try:
                text = raw_bytes.decode("utf-8")
            except UnicodeDecodeError:
                text = raw_bytes.decode("latin-1")
            try:
                res = ingest_csv_text(text, f.filename or "upload.csv", meter_type=meter_type, conn=conn)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            results.append(
                {
                    "filename": res.filename,
                    "meter_type": res.meter_type,
                    "rows_processed": res.rows_processed,
                    "min_start": res.min_start,
                    "max_end": res.max_end,
                }
            )
    finally:
        conn.close()
    return {"ingested": results}


@app.get("/api/db/export")
def export_database():
    """Create a consistent SQLite snapshot and return it as a downloadable octopus.db file."""
    init_db()
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
        tmp_path = Path(tmp.name)
    src = get_connection()
    dst = sqlite3.connect(tmp_path)
    try:
        src.backup(dst)
        dst.close()
        data = tmp_path.read_bytes()
    finally:
        src.close()
        tmp_path.unlink(missing_ok=True)
    return Response(
        content=data,
        media_type="application/octet-stream",
        headers={"Content-Disposition": 'attachment; filename="octopus.db"'},
    )


@app.post("/api/db/restore")
async def restore_database(file: UploadFile = File(...)):
    """Validate an uploaded SQLite database and restore it into the active DB."""
    raw_bytes = await file.read()
    if not raw_bytes.startswith(b"SQLite format 3\x00"):
        raise HTTPException(status_code=400, detail="Uploaded file is not a valid SQLite database.")

    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
        tmp.write(raw_bytes)
        tmp_path = Path(tmp.name)

    try:
        src = sqlite3.connect(tmp_path)
        try:
            tables = {
                r[0]
                for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            if "readings" not in tables:
                raise HTTPException(
                    status_code=400,
                    detail="SQLite file is missing the 'readings' table.",
                )
            init_db()
            dst = sqlite3.connect(get_db_path())
            try:
                src.backup(dst)
                dst.commit()
            finally:
                dst.close()
        finally:
            src.close()

        init_db()
        check = get_connection()
        try:
            count = check.execute("SELECT COUNT(*) FROM readings").fetchone()[0]
        finally:
            check.close()
        return {"restored": True, "total_readings": count}
    finally:
        tmp_path.unlink(missing_ok=True)
