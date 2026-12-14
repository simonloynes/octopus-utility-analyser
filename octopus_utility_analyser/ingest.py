"""CSV ingestion for Octopus Energy export/import CSV files."""

from __future__ import annotations

import argparse
import csv
import io
import sqlite3
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from db import METER_TYPES, get_connection, init_db

UK_TZ = ZoneInfo("Europe/London")
NULL_MARKERS = {"", "no data", "na", "n/a", "null", "none", "-"}


@dataclass
class IngestResult:
    filename: str
    meter_type: str
    rows_processed: int
    min_start: str | None
    max_end: str | None


def detect_meter_type(filename: str) -> str:
    """Infer meter_type from an Octopus Energy CSV filename."""
    lower = Path(filename).name.lower()
    if "gas" in lower:
        return "gas_import"
    if "export" in lower:
        return "electricity_export"
    if "electric" in lower or "import" in lower:
        return "electricity_import"
    raise ValueError(
        f"Could not infer meter type from filename '{filename}'. "
        f"Expected 'gas', 'export', or 'electric'/'import' in the name."
    )


def _parse_float(raw: str | None, *, default: float | None = None) -> float | None:
    if raw is None:
        return default
    cleaned = raw.strip()
    if cleaned.lower() in NULL_MARKERS:
        return default
    return float(cleaned)


def _find_column(headers: list[str], *prefixes: str) -> str | None:
    lowered = {h.lower().strip(): h for h in headers}
    for prefix in prefixes:
        for low, orig in lowered.items():
            if low.startswith(prefix):
                return orig
    for prefix in prefixes:
        for low, orig in lowered.items():
            if prefix in low:
                return orig
    return None


def ingest_csv_text(
    text: str,
    filename: str,
    meter_type: str | None = None,
    conn: sqlite3.Connection | None = None,
) -> IngestResult:
    """Parse an Octopus Energy CSV string and upsert readings into SQLite."""
    resolved_type = (
        detect_meter_type(filename)
        if not meter_type or meter_type == "auto"
        else meter_type
    )
    if resolved_type not in METER_TYPES:
        raise ValueError(f"Invalid meter_type '{resolved_type}'. Must be one of {METER_TYPES}.")

    # Strip UTF-8 BOM if present
    cleaned_text = text.lstrip("\ufeff")
    reader = csv.DictReader(io.StringIO(cleaned_text))
    if not reader.fieldnames:
        raise ValueError(f"CSV '{filename}' has no header row.")

    headers = [h.strip() for h in reader.fieldnames if h is not None]
    col_consumption = _find_column(headers, "consumption")
    col_cost = _find_column(headers, "estimated cost", "cost")
    col_standing = _find_column(headers, "standing charge")
    col_start = _find_column(headers, "start")
    col_end = _find_column(headers, "end")

    if not col_consumption or not col_start or not col_end:
        raise ValueError(
            f"CSV '{filename}' is missing required columns (Consumption, Start, End). "
            f"Found: {headers}"
        )

    rows_to_upsert: list[tuple[str, str, str, str, str, float, float | None, float | None]] = []
    min_start: str | None = None
    max_end: str | None = None

    for raw_row in reader:
        row = {
            (k.strip() if k is not None else ""): (v.strip() if v is not None else "")
            for k, v in raw_row.items()
        }
        start_ts = row.get(col_start, "")
        end_ts = row.get(col_end, "")
        if not start_ts or not end_ts:
            continue

        consumption = _parse_float(row.get(col_consumption), default=None)
        if consumption is None:
            continue

        cost_p = _parse_float(row.get(col_cost), default=None) if col_cost else None
        standing_p = _parse_float(row.get(col_standing), default=None) if col_standing else None

        dt_start = datetime.fromisoformat(start_ts)
        if dt_start.tzinfo is None:
            dt_start = dt_start.replace(tzinfo=UK_TZ)
        local_dt = dt_start.astimezone(UK_TZ)
        local_date = local_dt.date().isoformat()
        local_time = local_dt.strftime("%H:%M")

        rows_to_upsert.append(
            (
                resolved_type,
                start_ts,
                end_ts,
                local_date,
                local_time,
                consumption,
                cost_p,
                standing_p,
            )
        )
        if min_start is None or start_ts < min_start:
            min_start = start_ts
        if max_end is None or end_ts > max_end:
            max_end = end_ts

    own_conn = conn is None
    active_conn = conn or get_connection()
    try:
        active_conn.executemany(
            """
            INSERT INTO readings (
                meter_type, start_ts, end_ts, local_date, local_time,
                consumption_kwh, estimated_cost_p, standing_charge_p
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(meter_type, start_ts) DO UPDATE SET
                end_ts = excluded.end_ts,
                local_date = excluded.local_date,
                local_time = excluded.local_time,
                consumption_kwh = excluded.consumption_kwh,
                estimated_cost_p = excluded.estimated_cost_p,
                standing_charge_p = excluded.standing_charge_p
            """,
            rows_to_upsert,
        )
        active_conn.execute(
            """
            INSERT INTO imports (filename, meter_type, rows_processed, min_start, max_end, imported_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                Path(filename).name,
                resolved_type,
                len(rows_to_upsert),
                min_start,
                max_end,
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        active_conn.commit()
    finally:
        if own_conn:
            active_conn.close()

    return IngestResult(
        filename=Path(filename).name,
        meter_type=resolved_type,
        rows_processed=len(rows_to_upsert),
        min_start=min_start,
        max_end=max_end,
    )


def ingest_path(path: Path, meter_type: str | None = None) -> list[IngestResult]:
    """Ingest a single CSV file or all CSV files inside a directory."""
    init_db()
    files = sorted(path.glob("*.csv")) if path.is_dir() else [path]
    if not files:
        raise FileNotFoundError(f"No CSV files found at {path}")

    conn = get_connection()
    results: list[IngestResult] = []
    try:
        for file_path in files:
            text = file_path.read_text(encoding="utf-8")
            results.append(ingest_csv_text(text, str(file_path), meter_type=meter_type, conn=conn))
    finally:
        conn.close()
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ingest Octopus Energy CSV files into SQLite.")
    parser.add_argument("paths", nargs="+", type=Path, help="CSV files or directories to ingest")
    parser.add_argument(
        "--meter-type",
        default="auto",
        choices=["auto", *METER_TYPES],
        help="Override meter type (default: auto-detect from filename)",
    )
    args = parser.parse_args(argv)

    for target in args.paths:
        results = ingest_path(target, meter_type=args.meter_type)
        for res in results:
            print(
                f"Ingested {res.filename} [{res.meter_type}]: "
                f"{res.rows_processed} rows ({res.min_start} -> {res.max_end})"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
