#!/usr/bin/env python3
"""
Plot protocol power metrics across multiple sampling intervals.

Inputs:
  - Three CSVs (e.g., 1_second.csv, 30_second.csv, 60_second.csv)
Each CSV must contain at least:
  trace_file, energy_mwh, drain_mah

The script generates THREE sets of plots (each for Energy and Drain):
  A) Per-protocol across intervals:
       one plot per protocol (TCP/UDP/QUIC), showing BASE (single collapsed bar)
       vs that protocol across the 1s/30s/60s intervals (mean ± error).

       IMPORTANT: BASE only exists at the "BASE" category. It does NOT occupy
       (even invisibly) the interval categories. The plotting code is "sparse-aware"
       so missing values do not offset other bars/points.

  B) Per-interval across protocols:
       one plot per interval, showing BASE/TCP/UDP/QUIC for that interval
       (mean ± error).

  C) One "all data" plot:
       grouped bars by protocol with a bar per interval (mean ± error),
       with BASE included only once.

Scatter plots:
  - Points are offset only among visible series at each x-category (no invisible pushing).

Output:
  Writes PNG/PDF files into --out_dir, organized into subfolders:
    per_protocol/, per_interval/, all_data/
"""

from __future__ import annotations

import argparse
import math
import os
import re
from pathlib import Path
from typing import List, Tuple, Dict, Optional

import pandas as pd
import matplotlib.pyplot as plt

PROTOCOL_ORDER: List[str] = ["BASE", "TCP", "UDP", "QUIC"]
INTERVAL_ORDER: List[str] = ["1s", "30s", "60s"]


def infer_protocol(trace_file: str) -> str:
    base = os.path.basename(str(trace_file)).upper()
    for p in PROTOCOL_ORDER:
        if p in base:
            return p
    return "UNKNOWN"


def error_bar(series: pd.Series, mode: str) -> float:
    sd = float(series.std(ddof=1))
    if not math.isfinite(sd):
        sd = 0.0
    if mode == "sem":
        n = max(1, int(series.shape[0]))
        return sd / math.sqrt(n)
    return sd


def slugify(s: str) -> str:
    s = s.strip().lower()
    s = re.sub(r"[^a-z0-9]+", "_", s)
    s = re.sub(r"_+", "_", s).strip("_")
    return s


def _ensure_numeric(df: pd.DataFrame, col: str) -> None:
    df[col] = pd.to_numeric(df[col], errors="coerce")


def load_with_interval(path: Path, interval_label: str) -> pd.DataFrame:
    df = pd.read_csv(path)
    required = {"trace_file", "energy_mwh", "drain_mah"}
    if not required.issubset(df.columns):
        missing = sorted(required - set(df.columns))
        raise SystemExit(f"{path} missing required columns: {missing}")

    df = df.copy()
    df["protocol"] = df["trace_file"].apply(infer_protocol)
    df = df[df["protocol"].isin(PROTOCOL_ORDER)]
    df["interval"] = interval_label

    _ensure_numeric(df, "energy_mwh")
    _ensure_numeric(df, "drain_mah")
    return df


def summarize(df: pd.DataFrame, value_col: str, err_mode: str) -> pd.DataFrame:
    """
    Return a tidy summary with mean and error per (interval, protocol).
    Columns: interval, protocol, mean, err, n
    """
    rows = []
    for (interval, protocol), g in df.groupby(["interval", "protocol"], sort=False):
        s = g[value_col].dropna()
        rows.append(
            {
                "interval": interval,
                "protocol": protocol,
                "mean": float(s.mean()) if len(s) else float("nan"),
                "err": error_bar(s, err_mode) if len(s) else 0.0,
                "n": int(len(s)),
            }
        )
    out = pd.DataFrame(rows)
    out["interval"] = pd.Categorical(out["interval"], categories=INTERVAL_ORDER, ordered=True)
    out["protocol"] = pd.Categorical(out["protocol"], categories=PROTOCOL_ORDER, ordered=True)
    return out.sort_values(["interval", "protocol"]).reset_index(drop=True)


def _is_finite(x: object) -> bool:
    try:
        v = float(x)
    except Exception:
        return False
    return math.isfinite(v) and (not math.isnan(v))


def plot_grouped_bars_sparse(
    categories: List[str],
    series: List[Tuple[str, List[float], List[float]]],
    title: str,
    ylabel: str,
    out_path: Path,
    capsize: float = 6.0,
) -> None:
    """
    Grouped bars, but "sparse-aware":
      - For each x-category, only series with finite y values are plotted.
      - Offsets/widths are computed per-category using ONLY visible series,
        so missing/NaN values do not shift other bars.
    """
    plt.figure()
    base_x = list(range(len(categories)))

    # Precompute visible series indices per category
    visible_by_cat: List[List[int]] = []
    for j in range(len(categories)):
        vis = []
        for i, (_name, means, _errs) in enumerate(series):
            if j < len(means) and _is_finite(means[j]):
                vis.append(i)
        visible_by_cat.append(vis)

    # Plot per category with its own offsets/width
    for j, x0 in enumerate(base_x):
        vis = visible_by_cat[j]
        if not vis:
            continue
        k = len(vis)
        width = 0.8 / k
        offsets = [(-0.4 + width / 2.0) + t * width for t in range(k)]
        for t, i in enumerate(vis):
            name, means, errs = series[i]
            y = float(means[j])
            e = float(errs[j]) if (j < len(errs) and _is_finite(errs[j])) else 0.0
            plt.bar(
                x0 + offsets[t],
                y,
                yerr=e,
                capsize=capsize,
                width=width,
                label=name if j == 0 else "_nolegend_",
            )

    # One legend entry per series (even if first visible point isn't at cat 0)
    handles, labels = plt.gca().get_legend_handles_labels()
    # Matplotlib trick above labels only those visible at first category;
    # So we rebuild legend using plotted artists grouped by label.
    label_to_handle: Dict[str, object] = {}
    for h, lab in zip(handles, labels):
        if lab != "_nolegend_" and lab not in label_to_handle:
            label_to_handle[lab] = h
    if label_to_handle:
        plt.legend(label_to_handle.values(), label_to_handle.keys())

    plt.xticks(base_x, categories)
    plt.ylabel(ylabel)
    plt.title(title)
    plt.tight_layout()
    plt.savefig(out_path)
    plt.close()


def plot_scatter_series_sparse(
    categories: List[str],
    series: List[Tuple[str, List[float], List[float]]],
    title: str,
    ylabel: str,
    out_path: Path,
    capsize: float = 6.0,
    step: float = 0.18,
) -> None:
    """
    Scatter+errorbars, "sparse-aware":
      - For each x-category, only series with finite y are considered visible.
      - Offsets are computed per-category among only visible series,
        so missing/NaN values do not shift other points.
    """
    plt.figure()
    base_x = list(range(len(categories)))

    # visible indices per category
    visible_by_cat: List[List[int]] = []
    for j in range(len(categories)):
        vis = []
        for i, (_name, means, _errs) in enumerate(series):
            if j < len(means) and _is_finite(means[j]):
                vis.append(i)
        visible_by_cat.append(vis)

    # Build x positions per (series i, category j) where visible
    x_pos: Dict[Tuple[int, int], float] = {}
    for j, x0 in enumerate(base_x):
        vis = visible_by_cat[j]
        if not vis:
            continue
        k = len(vis)
        if k == 1:
            x_pos[(vis[0], j)] = x0
            continue
        mid = (k - 1) / 2.0
        for t, i in enumerate(vis):
            x_pos[(i, j)] = x0 + (t - mid) * step

    # Plot each series using only its visible points
    for i, (name, means, errs) in enumerate(series):
        xs: List[float] = []
        ys: List[float] = []
        es: List[float] = []
        for j in range(len(categories)):
            key = (i, j)
            if key not in x_pos:
                continue
            y = float(means[j])
            e = float(errs[j]) if (j < len(errs) and _is_finite(errs[j])) else 0.0
            xs.append(x_pos[key])
            ys.append(y)
            es.append(e)
        if not xs:
            continue
        plt.errorbar(xs, ys, yerr=es, fmt="o", capsize=capsize, label=name)

    plt.xticks(base_x, categories)
    plt.ylabel(ylabel)
    plt.title(title)
    plt.legend()
    plt.tight_layout()
    plt.savefig(out_path)
    plt.close()


def per_protocol_plots(summary: pd.DataFrame, value_name: str, ylabel: str, out_dir: Path, fmt: str) -> None:
    """
    For each protocol in {TCP, UDP, QUIC} generate plots across intervals:
      - grouped bar: BASE (single collapsed) vs PROTOCOL across intervals
      - scatter:      BASE (single collapsed) vs PROTOCOL across intervals

    X-axis categories: ["BASE", "1s", "30s", "60s"]
      - BASE series has a real value only at "BASE"
      - PROTOCOL series has values only at intervals
    The sparse-aware plotting ensures interval bars/points are NOT offset by BASE.
    """
    out_dir.mkdir(parents=True, exist_ok=True)

    # Collapse BASE across intervals -> one bar/point
    base_rows = summary[summary["protocol"] == "BASE"]
    if len(base_rows) > 0:
        base_mean = float(base_rows["mean"].mean())
        base_err = float(base_rows["err"].mean())
    else:
        base_mean, base_err = float("nan"), 0.0

    cats = ["BASE"] + INTERVAL_ORDER

    for protocol in [p for p in PROTOCOL_ORDER if p != "BASE"]:
        subp = summary[summary["protocol"] == protocol].set_index("interval")

        prot_means = [float(subp.loc[i, "mean"]) if i in subp.index else float("nan") for i in INTERVAL_ORDER]
        prot_errs = [float(subp.loc[i, "err"]) if i in subp.index else 0.0 for i in INTERVAL_ORDER]

        # BASE only at BASE category
        base_series_means = [base_mean] + [float("nan")] * len(INTERVAL_ORDER)
        base_series_errs = [base_err] + [float("nan")] * len(INTERVAL_ORDER)

        # PROTOCOL only at interval categories
        prot_series_means = [float("nan")] + prot_means
        prot_series_errs = [float("nan")] + prot_errs

        series = [
            ("BASE", base_series_means, base_series_errs),
            (protocol, prot_series_means, prot_series_errs),
        ]

        plot_grouped_bars_sparse(
            categories=cats,
            series=series,
            title=f"{value_name}: {protocol} vs BASE across intervals (mean ± error)",
            ylabel=ylabel,
            out_path=out_dir / f"{slugify(value_name)}_{protocol.lower()}_bar.{fmt}",
        )
        plot_scatter_series_sparse(
            categories=cats,
            series=series,
            title=f"{value_name}: {protocol} vs BASE across intervals (mean ± error)",
            ylabel=ylabel,
            out_path=out_dir / f"{slugify(value_name)}_{protocol.lower()}_scatter.{fmt}",
        )


def per_interval_plots(summary: pd.DataFrame, value_name: str, ylabel: str, out_dir: Path, fmt: str) -> None:
    """
    For each interval generate plots across protocols (includes BASE).
    Here BASE is a real bar/point (not collapsed) for that interval.
    """
    out_dir.mkdir(parents=True, exist_ok=True)

    for interval in INTERVAL_ORDER:
        sub = summary[summary["interval"] == interval].set_index("protocol")
        cats = [p for p in PROTOCOL_ORDER if p in set(sub.index)]
        means = [float(sub.loc[p, "mean"]) for p in cats]
        errs = [float(sub.loc[p, "err"]) for p in cats]
        series = [(interval, means, errs)]

        # Only one series, but use sparse-aware versions for consistency.
        plot_grouped_bars_sparse(
            categories=cats,
            series=series,
            title=f"{value_name}: protocols at {interval} (mean ± error)",
            ylabel=ylabel,
            out_path=out_dir / f"{slugify(value_name)}_{interval}_bar.{fmt}",
        )
        plot_scatter_series_sparse(
            categories=cats,
            series=series,
            title=f"{value_name}: protocols at {interval} (mean ± error)",
            ylabel=ylabel,
            out_path=out_dir / f"{slugify(value_name)}_{interval}_scatter.{fmt}",
        )


def all_data_plots(summary: pd.DataFrame, value_name: str, ylabel: str, out_dir: Path, fmt: str) -> None:
    """
    One plot containing all protocols and all intervals.
    X-axis: ["BASE", "TCP", "UDP", "QUIC"]

    - BASE appears exactly once at "BASE"
    - Interval series appear only at TCP/UDP/QUIC (not at BASE)
    Sparse-aware plotting ensures TCP/UDP/QUIC bars/points are not offset by BASE.
    """
    out_dir.mkdir(parents=True, exist_ok=True)

    cats = PROTOCOL_ORDER  # ["BASE","TCP","UDP","QUIC"]

    base_rows = summary[summary["protocol"] == "BASE"]
    if len(base_rows) > 0:
        base_mean = float(base_rows["mean"].mean())
        base_err = float(base_rows["err"].mean())
    else:
        base_mean, base_err = float("nan"), 0.0

    series: List[Tuple[str, List[float], List[float]]] = []

    # BASE series: only at BASE category
    series.append((
        "BASE",
        [base_mean] + [float("nan")] * (len(cats) - 1),
        [base_err] + [float("nan")] * (len(cats) - 1),
    ))

    # Interval series: only at TCP/UDP/QUIC categories
    for interval in INTERVAL_ORDER:
        sub = summary[summary["interval"] == interval].set_index("protocol")
        means = [float("nan")]  # BASE slot
        errs = [float("nan")]
        for p in cats[1:]:
            if p in sub.index:
                means.append(float(sub.loc[p, "mean"]))
                errs.append(float(sub.loc[p, "err"]))
            else:
                means.append(float("nan"))
                errs.append(float("nan"))
        series.append((interval, means, errs))

    plot_grouped_bars_sparse(
        categories=cats,
        series=series,
        title=f"{value_name}: all protocols × all intervals (mean ± error)",
        ylabel=ylabel,
        out_path=out_dir / f"{slugify(value_name)}_all_bar.{fmt}",
    )
    plot_scatter_series_sparse(
        categories=cats,
        series=series,
        title=f"{value_name}: all protocols × all intervals (mean ± error)",
        ylabel=ylabel,
        out_path=out_dir / f"{slugify(value_name)}_all_scatter.{fmt}",
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv_1s", required=True, type=Path, help="CSV for 1-second sampling interval")
    ap.add_argument("--csv_30s", required=True, type=Path, help="CSV for 30-second sampling interval")
    ap.add_argument("--csv_60s", required=True, type=Path, help="CSV for 60-second sampling interval")
    ap.add_argument("--out_dir", default=Path("plots_intervals"), type=Path)
    ap.add_argument("--fmt", choices=["png", "pdf"], default="png")
    ap.add_argument("--err", choices=["std", "sem"], default="std")
    args = ap.parse_args()

    df = pd.concat(
        [
            load_with_interval(args.csv_1s, "1s"),
            load_with_interval(args.csv_30s, "30s"),
            load_with_interval(args.csv_60s, "60s"),
        ],
        ignore_index=True,
    )

    args.out_dir.mkdir(parents=True, exist_ok=True)

    s_energy = summarize(df, "energy_mwh", args.err)
    s_drain = summarize(df, "drain_mah", args.err)

    per_protocol_dir = args.out_dir / "per_protocol"
    per_interval_dir = args.out_dir / "per_interval"
    all_data_dir = args.out_dir / "all_data"

    # ENERGY
    per_protocol_plots(s_energy, "Energy (mWh)", "Energy (mWh)", per_protocol_dir / "energy", args.fmt)
    per_interval_plots(s_energy, "Energy (mWh)", "Energy (mWh)", per_interval_dir / "energy", args.fmt)
    all_data_plots(s_energy, "Energy (mWh)", "Energy (mWh)", all_data_dir / "energy", args.fmt)

    # DRAIN
    per_protocol_plots(s_drain, "Drain (mAh)", "Drain (mAh)", per_protocol_dir / "drain", args.fmt)
    per_interval_plots(s_drain, "Drain (mAh)", "Drain (mAh)", per_interval_dir / "drain", args.fmt)
    all_data_plots(s_drain, "Drain (mAh)", "Drain (mAh)", all_data_dir / "drain", args.fmt)

    counts = (
        df.groupby(["interval", "protocol"])
        .size()
        .unstack(fill_value=0)
        .reindex(index=INTERVAL_ORDER, columns=PROTOCOL_ORDER)
    )
    print("Runs per (interval, protocol):")
    print(counts.to_string())
    print(f"Plots written to: {args.out_dir.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
