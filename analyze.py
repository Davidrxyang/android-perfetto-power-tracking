#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import fnmatch
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import List, Dict, Any, Optional


DEFAULT_GLOBS = ["*.pftrace", "*.perfetto-trace", "*.trace", "*.ctrace", "*.pb"]


def find_trace_files(traces_dir: Path, globs: List[str]) -> List[Path]:
    files: List[Path] = []
    for root, _, filenames in os.walk(traces_dir):
        for fn in filenames:
            if any(fnmatch.fnmatch(fn, g) for g in globs):
                files.append(Path(root) / fn)
    return sorted(files)


def _flatten_sql(sql: str) -> str:
    # Your trace_processor executes one query per newline, so force single-line SQL.
    one_line = " ".join(sql.strip().split())
    if not one_line.endswith(";"):
        one_line += ";"
    return one_line


def run_trace_processor(trace_path: Path, sql: str, tp_bin: str) -> str:
    cmd = [tp_bin, str(trace_path)]
    one_line = _flatten_sql(sql) + "\n"
    proc = subprocess.run(
        cmd,
        input=one_line.encode("utf-8"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"trace_processor failed for {trace_path}\n"
            f"STDERR:\n{proc.stderr.decode('utf-8', errors='replace')}"
        )
    return proc.stdout.decode("utf-8", errors="replace")


def parse_single_row_table(output: str) -> Dict[str, str]:
    lines = []
    for line in output.splitlines():
        line = line.rstrip()
        if not line:
            continue
        if "Trace loaded:" in line or "Query executed" in line:
            continue
        if re.fullmatch(r"[-\s]+", line.strip()):
            continue
        lines.append(line)

    if len(lines) < 2:
        raise ValueError(f"Unexpected output (need header + row). Output:\n{output}")

    header = lines[0].split()
    row = lines[1].split()
    if len(row) < len(header):
        row = row + [""] * (len(header) - len(row))

    return {header[i]: row[i] for i in range(len(header))}


def _to_int(x: str) -> int:
    return int(float(x))


def _to_float_or_none(x: Optional[str]) -> Optional[float]:
    if x is None:
        return None
    x = str(x).strip()
    if x in ("", "null", "NULL"):
        return None
    return float(x)


def summarize_trace(trace_path: Path, tp_bin: str) -> Dict[str, Any]:
    """
    Full-trace (~1 hour) metrics, robust (no cross-track timestamp joins):
      - energy/power from batt.power_mw
      - charge delta from batt.charge_uah
      - capacity delta from batt.capacity_pct
      - avg/max current from batt.current_ua (time-weighted)
      - avg/min/max voltage from batt.voltage_uv (time-weighted avg)
    """
    sql = """
WITH
power AS (
  SELECT c.ts AS ts_ns, c.value AS p_mw
  FROM counter c
  JOIN counter_track t ON c.track_id = t.id
  WHERE t.name = 'batt.power_mw'
),
power_d AS (
  SELECT
    ts_ns,
    p_mw,
    LEAD(ts_ns) OVER (ORDER BY ts_ns) AS ts2_ns,
    LEAD(p_mw) OVER (ORDER BY ts_ns) AS p2_mw
  FROM power
),
power_acc AS (
  SELECT
    COUNT(*) AS samples,
    MIN(ts_ns) AS min_ts_ns,
    MAX(ts_ns) AS max_ts_ns,
    MAX(p_mw) AS max_power_mw,
    SUM(
      CASE
        WHEN ts2_ns IS NULL THEN 0
        WHEN ts2_ns <= ts_ns THEN 0
        ELSE 0.5 * (p_mw + p2_mw) * ((ts2_ns - ts_ns) / 1e9)
      END
    ) AS energy_mws
  FROM power_d
),

charge AS (
  SELECT c.ts AS ts_ns, c.value AS q_uah
  FROM counter c
  JOIN counter_track t ON c.track_id = t.id
  WHERE t.name = 'batt.charge_uah'
),
charge_bounds AS (
  SELECT
    COUNT(*) AS charge_samples,
    (SELECT q_uah FROM charge ORDER BY ts_ns ASC LIMIT 1) AS charge_start_uah,
    (SELECT q_uah FROM charge ORDER BY ts_ns DESC LIMIT 1) AS charge_end_uah
  FROM charge
),

cap AS (
  SELECT c.ts AS ts_ns, c.value AS cap_pct
  FROM counter c
  JOIN counter_track t ON c.track_id = t.id
  WHERE t.name = 'batt.capacity_pct'
),
cap_bounds AS (
  SELECT
    COUNT(*) AS cap_samples,
    (SELECT cap_pct FROM cap ORDER BY ts_ns ASC LIMIT 1) AS cap_start_pct,
    (SELECT cap_pct FROM cap ORDER BY ts_ns DESC LIMIT 1) AS cap_end_pct
  FROM cap
),

cur AS (
  SELECT c.ts AS ts_ns, c.value AS i_ua
  FROM counter c
  JOIN counter_track t ON c.track_id = t.id
  WHERE t.name = 'batt.current_ua'
),
cur_d AS (
  SELECT
    ts_ns,
    i_ua,
    LEAD(ts_ns) OVER (ORDER BY ts_ns) AS ts2_ns,
    LEAD(i_ua) OVER (ORDER BY ts_ns) AS i2_ua
  FROM cur
),
cur_acc AS (
  SELECT
    COUNT(*) AS current_samples,
    MAX(i_ua) AS max_current_ua,
    SUM(
      CASE
        WHEN ts2_ns IS NULL THEN 0
        WHEN ts2_ns <= ts_ns THEN 0
        ELSE 0.5 * (i_ua + i2_ua) * ((ts2_ns - ts_ns) / 1e9)
      END
    ) AS current_uas,
    SUM(
      CASE
        WHEN ts2_ns IS NULL THEN 0
        WHEN ts2_ns <= ts_ns THEN 0
        ELSE ((ts2_ns - ts_ns) / 1e9)
      END
    ) AS current_duration_s
  FROM cur_d
),

vol AS (
  SELECT c.ts AS ts_ns, c.value AS v_uv
  FROM counter c
  JOIN counter_track t ON c.track_id = t.id
  WHERE t.name = 'batt.voltage_uv'
),
vol_d AS (
  SELECT
    ts_ns,
    v_uv,
    LEAD(ts_ns) OVER (ORDER BY ts_ns) AS ts2_ns,
    LEAD(v_uv) OVER (ORDER BY ts_ns) AS v2_uv
  FROM vol
),
vol_acc AS (
  SELECT
    COUNT(*) AS voltage_samples,
    MIN(v_uv) AS min_voltage_uv,
    MAX(v_uv) AS max_voltage_uv,
    SUM(
      CASE
        WHEN ts2_ns IS NULL THEN 0
        WHEN ts2_ns <= ts_ns THEN 0
        ELSE 0.5 * (v_uv + v2_uv) * ((ts2_ns - ts_ns) / 1e9)
      END
    ) AS voltage_uvs,
    SUM(
      CASE
        WHEN ts2_ns IS NULL THEN 0
        WHEN ts2_ns <= ts_ns THEN 0
        ELSE ((ts2_ns - ts_ns) / 1e9)
      END
    ) AS voltage_duration_s
  FROM vol_d
)

SELECT
  power_acc.samples,
  (power_acc.max_ts_ns - power_acc.min_ts_ns) / 1e9 AS duration_s,
  power_acc.energy_mws / 3600.0 AS energy_mwh,
  CASE
    WHEN (power_acc.max_ts_ns - power_acc.min_ts_ns) <= 0 THEN NULL
    ELSE power_acc.energy_mws / ((power_acc.max_ts_ns - power_acc.min_ts_ns) / 1e9)
  END AS avg_power_mw,
  power_acc.max_power_mw,

  charge_bounds.charge_samples,
  charge_bounds.charge_start_uah,
  charge_bounds.charge_end_uah,
  (charge_bounds.charge_end_uah - charge_bounds.charge_start_uah) AS delta_charge_uah,

  cap_bounds.cap_samples,
  cap_bounds.cap_start_pct,
  cap_bounds.cap_end_pct,
  (cap_bounds.cap_end_pct - cap_bounds.cap_start_pct) AS delta_cap_pct,

  cur_acc.current_samples,
  (cur_acc.current_uas / NULLIF(cur_acc.current_duration_s,0)) / 1000.0 AS avg_current_ma,
  (cur_acc.max_current_ua / 1000.0) AS max_current_ma,

  vol_acc.voltage_samples,
  (vol_acc.voltage_uvs / NULLIF(vol_acc.voltage_duration_s,0)) / 1e6 AS avg_voltage_v,
  (vol_acc.min_voltage_uv / 1e6) AS min_voltage_v,
  (vol_acc.max_voltage_uv / 1e6) AS max_voltage_v

FROM power_acc
CROSS JOIN charge_bounds
CROSS JOIN cap_bounds
CROSS JOIN cur_acc
CROSS JOIN vol_acc;
"""
    out = run_trace_processor(trace_path, sql, tp_bin)
    row = parse_single_row_table(out)

    samples = _to_int(row["samples"])
    duration_s = float(row["duration_s"])
    energy_mwh = float(row["energy_mwh"])
    avg_power_mw = _to_float_or_none(row.get("avg_power_mw"))
    max_power_mw = float(row["max_power_mw"])

    charge_samples = _to_int(row["charge_samples"]) if row.get("charge_samples") not in ("", "null", "NULL") else 0
    charge_start_uah = _to_float_or_none(row.get("charge_start_uah"))
    charge_end_uah = _to_float_or_none(row.get("charge_end_uah"))
    delta_charge_uah = _to_float_or_none(row.get("delta_charge_uah"))
    drain_mah = None
    if delta_charge_uah is not None:
        drain_mah = (-delta_charge_uah) / 1000.0

    cap_samples = _to_int(row["cap_samples"]) if row.get("cap_samples") not in ("", "null", "NULL") else 0
    cap_start_pct = _to_float_or_none(row.get("cap_start_pct"))
    cap_end_pct = _to_float_or_none(row.get("cap_end_pct"))
    delta_cap_pct = _to_float_or_none(row.get("delta_cap_pct"))

    current_samples = _to_int(row["current_samples"]) if row.get("current_samples") not in ("", "null", "NULL") else 0
    avg_current_ma = _to_float_or_none(row.get("avg_current_ma"))
    max_current_ma = _to_float_or_none(row.get("max_current_ma"))

    voltage_samples = _to_int(row["voltage_samples"]) if row.get("voltage_samples") not in ("", "null", "NULL") else 0
    avg_voltage_v = _to_float_or_none(row.get("avg_voltage_v"))
    min_voltage_v = _to_float_or_none(row.get("min_voltage_v"))
    max_voltage_v = _to_float_or_none(row.get("max_voltage_v"))

    return {
        "samples": samples,
        "duration_s": duration_s,
        "energy_mwh": energy_mwh,
        "avg_power_mw": avg_power_mw,
        "max_power_mw": max_power_mw,

        "charge_samples": charge_samples,
        "charge_start_uah": charge_start_uah,
        "charge_end_uah": charge_end_uah,
        "delta_charge_uah": delta_charge_uah,
        "drain_mah": drain_mah,

        "cap_samples": cap_samples,
        "cap_start_pct": cap_start_pct,
        "cap_end_pct": cap_end_pct,
        "delta_cap_pct": delta_cap_pct,

        "current_samples": current_samples,
        "avg_current_ma": avg_current_ma,
        "max_current_ma": max_current_ma,

        "voltage_samples": voltage_samples,
        "avg_voltage_v": avg_voltage_v,
        "min_voltage_v": min_voltage_v,
        "max_voltage_v": max_voltage_v,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--traces_dir", required=True, type=Path)
    ap.add_argument("--out_csv", required=True, type=Path)
    ap.add_argument("--tp_bin", default="trace_processor")
    ap.add_argument("--glob", action="append", default=[])
    args = ap.parse_args()

    globs = args.glob if args.glob else DEFAULT_GLOBS
    traces = find_trace_files(args.traces_dir, globs)
    if not traces:
        print(f"No traces found in {args.traces_dir} for globs {globs}", file=sys.stderr)
        return 2

    args.out_csv.parent.mkdir(parents=True, exist_ok=True)

    fields = [
        "trace_file",
        "samples", "duration_s", "energy_mwh", "avg_power_mw", "max_power_mw",
        "charge_samples", "charge_start_uah", "charge_end_uah", "delta_charge_uah", "drain_mah",
        "cap_samples", "cap_start_pct", "cap_end_pct", "delta_cap_pct",
        "current_samples", "avg_current_ma", "max_current_ma",
        "voltage_samples", "avg_voltage_v", "min_voltage_v", "max_voltage_v",
    ]

    with args.out_csv.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()

        for i, trace_path in enumerate(traces, 1):
            rel = os.path.relpath(trace_path, args.traces_dir)
            print(f"[{i}/{len(traces)}] {rel}", flush=True)
            try:
                s = summarize_trace(trace_path, args.tp_bin)
                w.writerow({"trace_file": rel, **s})
            except Exception as e:
                print(f"  !! failed: {e}", file=sys.stderr)

    print(f"Done → {args.out_csv}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

