#!/usr/bin/env python3
"""
Generate BOTH bar charts and scatter-with-error-bar charts for:
  - Energy (mWh)
  - Drain (mAh)

Each protocol (BASE/TCP/UDP/QUIC) is aggregated from its 5 runs into:
  mean ± error (std or sem)

Input CSV must include:
  trace_file, energy_mwh, drain_mah
"""

from __future__ import annotations

import argparse
import math
import os
from pathlib import Path
from typing import List

import pandas as pd
import matplotlib.pyplot as plt


PROTOCOL_ORDER: List[str] = ["BASE", "TCP", "UDP", "QUIC"]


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
        return sd / math.sqrt(len(series))
    return sd


def plot_bar(labels, means, errs, title, ylabel, out_path: Path):
    plt.figure()
    x = range(len(labels))
    plt.bar(x, means, yerr=errs, capsize=6)
    plt.xticks(x, labels)
    plt.ylabel(ylabel)
    plt.title(title)
    plt.tight_layout()
    plt.savefig(out_path)
    plt.close()


def plot_scatter(labels, means, errs, title, ylabel, out_path: Path):
    plt.figure()
    x = range(len(labels))
    plt.errorbar(x, means, yerr=errs, fmt='o', capsize=6)
    plt.xticks(x, labels)
    plt.ylabel(ylabel)
    plt.title(title)
    plt.tight_layout()
    plt.savefig(out_path)
    plt.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--in_csv", required=True, type=Path)
    ap.add_argument("--out_dir", default=Path("plots"), type=Path)
    ap.add_argument("--fmt", choices=["png", "pdf"], default="png")
    ap.add_argument("--err", choices=["std", "sem"], default="std")
    args = ap.parse_args()

    df = pd.read_csv(args.in_csv)

    required = {"trace_file", "energy_mwh", "drain_mah"}
    if not required.issubset(df.columns):
        raise SystemExit(f"CSV missing required columns: {sorted(required)}")

    df["protocol"] = df["trace_file"].apply(infer_protocol)
    df = df[df["protocol"].isin(PROTOCOL_ORDER)]

    df["energy_mwh"] = pd.to_numeric(df["energy_mwh"], errors="coerce")
    df["drain_mah"] = pd.to_numeric(df["drain_mah"], errors="coerce")

    args.out_dir.mkdir(parents=True, exist_ok=True)

    # ---------- ENERGY ----------
    gE = df.groupby("protocol")["energy_mwh"]

    labels_E = [p for p in PROTOCOL_ORDER if p in gE.groups]
    means_E = [gE.get_group(p).mean() for p in labels_E]
    errs_E = [error_bar(gE.get_group(p), args.err) for p in labels_E]

    plot_bar(
        labels_E, means_E, errs_E,
        title=f"Energy over 1 hour (mean ± {args.err.upper()})",
        ylabel="Energy (mWh)",
        out_path=args.out_dir / f"energy_bar.{args.fmt}",
    )

    plot_scatter(
        labels_E, means_E, errs_E,
        title=f"Energy over 1 hour (mean ± {args.err.upper()})",
        ylabel="Energy (mWh)",
        out_path=args.out_dir / f"energy_scatter.{args.fmt}",
    )

    # ---------- DRAIN ----------
    gD = df.groupby("protocol")["drain_mah"]

    labels_D = [p for p in PROTOCOL_ORDER if p in gD.groups]
    means_D = [gD.get_group(p).mean() for p in labels_D]
    errs_D = [error_bar(gD.get_group(p), args.err) for p in labels_D]

    plot_bar(
        labels_D, means_D, errs_D,
        title=f"Battery drain over 1 hour (mean ± {args.err.upper()})",
        ylabel="Drain (mAh)",
        out_path=args.out_dir / f"drain_bar.{args.fmt}",
    )

    plot_scatter(
        labels_D, means_D, errs_D,
        title=f"Battery drain over 1 hour (mean ± {args.err.upper()})",
        ylabel="Drain (mAh)",
        out_path=args.out_dir / f"drain_scatter.{args.fmt}",
    )

    # Sanity print
    counts = df.groupby("protocol").size().reindex(PROTOCOL_ORDER).to_dict()
    print("Runs per protocol:", counts)
    print(f"Plots written to: {args.out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

