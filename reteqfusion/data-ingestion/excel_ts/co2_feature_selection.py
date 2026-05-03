"""Select raw plant features that correlate well with gas flow and CO2.

This script loads all rows for one machine from ``cogen_readings``, builds
approximate CO2 targets from the gas meters, removes useless columns, and keeps
only the raw plant features that correlate strongly with ``gaz_debit_nm3h``.

Because ``co2_rate_kgph = gaz_debit_nm3h * 1.96``, selecting features against
``gaz_debit_nm3h`` is equivalent to selecting them against approximate CO2 rate.

Usage
-----
python co2_feature_selection.py --machine-id kilani-cogen
python co2_feature_selection.py --machine-id kilani-cogen --min-abs-corr 0.4
"""

import argparse
import logging
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import psycopg2

from config import DSN

log = logging.getLogger(__name__)

EMISSION_FACTOR_KG_PER_NM3 = 1.96
TARGET_COL = "gaz_debit_nm3h"
CO2_TARGET_COL = "co2_rate_kgph"


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Select the best raw features for Nm3/h gas flow and CO2 approximation."
    )
    parser.add_argument(
        "--machine-id",
        required=True,
        help="Logical machine identifier stored in DB (e.g. kilani-cogen)",
    )
    parser.add_argument(
        "--min-pair-rows",
        type=int,
        default=1000,
        help="Minimum non-null paired rows required for a feature to be evaluated.",
    )
    parser.add_argument(
        "--availability-pct",
        type=float,
        default=95.0,
        help="Minimum availability percentage required relative to the full dataset.",
    )
    parser.add_argument(
        "--min-abs-corr",
        type=float,
        default=0.30,
        help="Minimum absolute Pearson or Spearman correlation required to keep a feature.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path(__file__).parent / "audit" / "co2_feature_selection",
        help="Directory where audit tables and the cleaned dataset will be written.",
    )
    return parser.parse_args()


def load_data(machine_id: str) -> pd.DataFrame:
    sql = """
        SELECT *
        FROM cogen_readings
        WHERE machine_id = %(machine_id)s
        ORDER BY ts
    """
    with psycopg2.connect(DSN) as conn:
        df = pd.read_sql(sql, conn, params={"machine_id": machine_id}, parse_dates=["ts"])

    if df.empty:
        raise ValueError(f"No data found for machine_id={machine_id!r}")

    df = df.sort_values("ts").reset_index(drop=True)
    df[CO2_TARGET_COL] = df[TARGET_COL] * EMISSION_FACTOR_KG_PER_NM3
    df["co2_cumulative_kg"] = df["gaz_consommation_nm3"] * EMISSION_FACTOR_KG_PER_NM3

    time_delta_hours = df["ts"].diff().dt.total_seconds().div(3600)
    gas_counter_delta_nm3 = df["gaz_consommation_nm3"].diff()
    df["co2_rate_from_counter_kgph"] = (
        gas_counter_delta_nm3 * EMISSION_FACTOR_KG_PER_NM3
    ) / time_delta_hours

    log.info(
        "[LOAD] %d rows, range %s -> %s",
        len(df),
        df["ts"].min(),
        df["ts"].max(),
    )
    return df


def _is_cumulative_feature(name: str) -> bool:
    if name in {"gaz_consommation_nm3", "heure_fonctionnement"}:
        return True
    return name.endswith("_kwh") or name.endswith("_kvarh")


def analyze_features(
    df: pd.DataFrame,
    min_pair_rows: int,
    availability_threshold_pct: float,
    correlation_threshold: float,
) -> tuple[pd.DataFrame, list[str], pd.DataFrame]:
    derived_or_leakage_cols = {
        "ts",
        "machine_id",
        "source_file",
        TARGET_COL,
        CO2_TARGET_COL,
        "co2_cumulative_kg",
        "co2_rate_from_counter_kgph",
    }

    candidate_features = [
        column
        for column in df.columns
        if column not in derived_or_leakage_cols and pd.api.types.is_numeric_dtype(df[column])
    ]

    feature_rows: list[dict] = []

    for column in candidate_features:
        pair = df[[TARGET_COL, column]].dropna()
        pair_rows = len(pair)
        availability_pct = 100.0 * pair_rows / len(df)
        nunique = pair[column].nunique()
        std_value = pair[column].std()

        decision_reasons: list[str] = []
        pearson_corr = np.nan
        spearman_corr = np.nan
        max_abs_corr = np.nan

        if _is_cumulative_feature(column):
            decision_reasons.append("cumulative_or_counter")
        if pair_rows < min_pair_rows:
            decision_reasons.append("too_sparse")
        if nunique <= 1 or (pd.notna(std_value) and abs(std_value) < 1e-9):
            decision_reasons.append("quasi_constant")

        if not decision_reasons:
            pearson_corr = pair[column].corr(pair[TARGET_COL], method="pearson")
            spearman_corr = pair[column].corr(pair[TARGET_COL], method="spearman")
            max_abs_corr = float(np.nanmax(np.abs([pearson_corr, spearman_corr])))

            if availability_pct < availability_threshold_pct:
                decision_reasons.append("low_availability")
            if max_abs_corr < correlation_threshold:
                decision_reasons.append("weak_correlation")

        feature_rows.append(
            {
                "feature": column,
                "pair_rows": pair_rows,
                "availability_pct": round(availability_pct, 1),
                "nunique": int(nunique),
                "std": std_value,
                "pearson_corr": pearson_corr,
                "spearman_corr": spearman_corr,
                "max_abs_corr": max_abs_corr,
                "status": "keep" if not decision_reasons else "drop",
                "decision_reason": ", ".join(decision_reasons) if decision_reasons else "strong_correlation",
            }
        )

    feature_audit = pd.DataFrame(feature_rows)
    for col in ["std", "pearson_corr", "spearman_corr", "max_abs_corr"]:
        feature_audit[col] = feature_audit[col].round(4)

    kept_features = (
        feature_audit[feature_audit["status"] == "keep"]
        .sort_values(
            ["max_abs_corr", "availability_pct", "feature"],
            ascending=[False, False, True],
        )["feature"]
        .tolist()
    )
    clean_df = df[["ts", TARGET_COL, CO2_TARGET_COL] + kept_features].copy()

    return feature_audit, kept_features, clean_df


def save_outputs(
    output_dir: Path,
    machine_id: str,
    feature_audit: pd.DataFrame,
    kept_features: list[str],
    clean_df: pd.DataFrame,
) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    prefix = f"{machine_id}_{stamp}"

    audit_path = output_dir / f"{prefix}_feature_audit.csv"
    kept_path = output_dir / f"{prefix}_kept_features.csv"
    clean_path = output_dir / f"{prefix}_clean_dataset.csv"

    feature_audit.to_csv(audit_path, index=False)
    pd.DataFrame({"feature": kept_features}).to_csv(kept_path, index=False)
    clean_df.to_csv(clean_path, index=False)

    return {
        "audit": audit_path,
        "kept": kept_path,
        "clean": clean_path,
    }


def print_summary(
    df: pd.DataFrame,
    feature_audit: pd.DataFrame,
    kept_features: list[str],
    paths: dict[str, Path],
) -> None:
    removed_count = int((feature_audit["status"] == "drop").sum())

    print()
    print("=" * 72)
    print("CO2 / Nm3 Feature Selection Summary")
    print("=" * 72)
    print(f"Rows loaded               : {len(df):,}")
    print(f"Target                    : {TARGET_COL}")
    print(f"Approx. CO2 target        : {CO2_TARGET_COL} = {TARGET_COL} * {EMISSION_FACTOR_KG_PER_NM3}")
    print(f"Kept features             : {len(kept_features)}")
    print(f"Dropped features          : {removed_count}")
    print()

    print("Top kept features:")
    top_kept = feature_audit[feature_audit["status"] == "keep"].sort_values(
        ["max_abs_corr", "availability_pct", "feature"],
        ascending=[False, False, True],
    )
    for _, row in top_kept.head(15).iterrows():
        print(
            f"  {row['feature']:<32} corr={row['max_abs_corr']:.4f} "
            f"pearson={row['pearson_corr']:.4f} spearman={row['spearman_corr']:.4f} "
            f"avail={row['availability_pct']:.1f}%"
        )

    print()
    print("Dropped feature reasons:")
    drop_reasons = feature_audit[feature_audit["status"] == "drop"]["decision_reason"].value_counts()
    for reason, count in drop_reasons.items():
        print(f"  {reason:<32} {count}")

    print()
    print(f"Audit table               : {paths['audit']}")
    print(f"Kept feature list         : {paths['kept']}")
    print(f"Clean dataset             : {paths['clean']}")
    print("=" * 72)
    print()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-8s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        stream=sys.stdout,
    )
    args = _parse_args()

    df = load_data(args.machine_id)
    feature_audit, kept_features, clean_df = analyze_features(
        df,
        min_pair_rows=args.min_pair_rows,
        availability_threshold_pct=args.availability_pct,
        correlation_threshold=args.min_abs_corr,
    )
    paths = save_outputs(
        args.output_dir,
        args.machine_id,
        feature_audit,
        kept_features,
        clean_df,
    )
    print_summary(df, feature_audit, kept_features, paths)


if __name__ == "__main__":
    main()