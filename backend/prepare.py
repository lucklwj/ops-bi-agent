"""Offline dataset preparation: raw files -> parquet + DuckDB template + manifest.

Two built-in datasets:

* ``customer_personality`` -- Kaggle Customer Personality Analysis, one row per
  customer, ~2.2k rows. CSV is semicolon-delimited and ``Income`` has gaps.
* ``online_retail_ii`` -- UCI #502, invoice line items, ~1.07M rows across two
  annual sheets, CC BY 4.0.

The prepared ``.duckdb`` file is opened read-only per session with external file
access disabled, so it is the sandbox boundary. Derived columns live in the
table (documented in ``knowledge/datasets/<id>/schema.yaml``) so generated SQL
stays short and auditable.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import duckdb
import polars as pl

from .config import SETTINGS

MANIFEST = SETTINGS.prepared_dir / "manifest.json"

# Non-product stock codes in Online Retail II: postage, adjustments, fees,
# gift vouchers, samples. Excluding them keeps GMV/product metrics honest.
NON_PRODUCT_CODES = {
    "POST",
    "D",
    "M",
    "DOT",
    "PADS",
    "CRUK",
    "S",
    "AMAZONFEE",
    "BANK CHARGES",
    "DCGS0003",
    "DCGS0004",
    "DCGS0005",
    "DCGS0006",
    "DCGS0007",
    "DCGS0057",
    "DCGS0067",
    "DCGS0076",
    "DCGSSBOY",
    "DCGSSGIRL",
    "TEST001",
    "TEST002",
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sql_list(codes: set[str]) -> str:
    return ", ".join("'" + code.replace("'", "''") + "'" for code in sorted(codes))


# ---------------------------------------------------------------------------
# Customer Personality Analysis
# ---------------------------------------------------------------------------


def load_customer_personality(raw: Path) -> tuple[pl.DataFrame, dict[str, Any]]:
    frame = pl.read_csv(raw, separator=";", infer_schema_length=5000, null_values=["", "NA", "null"])
    raw_rows = frame.height

    date_iso = pl.col("Dt_Customer").str.strptime(pl.Date, "%Y-%m-%d", strict=False)
    date_dmy = pl.col("Dt_Customer").str.strptime(pl.Date, "%d-%m-%Y", strict=False)

    frame = frame.select(
        pl.col("ID").cast(pl.Int64).alias("customer_id"),
        pl.col("Year_Birth").cast(pl.Int64).alias("birth_year"),
        pl.col("Education").cast(pl.Utf8).alias("education"),
        pl.col("Marital_Status").cast(pl.Utf8).alias("marital_status"),
        pl.col("Income").cast(pl.Float64).alias("income"),
        pl.col("Kidhome").cast(pl.Int64).alias("kid_home"),
        pl.col("Teenhome").cast(pl.Int64).alias("teen_home"),
        pl.coalesce([date_iso, date_dmy]).alias("signup_date"),
        pl.col("Recency").cast(pl.Int64).alias("recency_days"),
        pl.col("MntWines").cast(pl.Float64).alias("mnt_wines"),
        pl.col("MntFruits").cast(pl.Float64).alias("mnt_fruits"),
        pl.col("MntMeatProducts").cast(pl.Float64).alias("mnt_meat"),
        pl.col("MntFishProducts").cast(pl.Float64).alias("mnt_fish"),
        pl.col("MntSweetProducts").cast(pl.Float64).alias("mnt_sweet"),
        pl.col("MntGoldProds").cast(pl.Float64).alias("mnt_gold"),
        pl.col("NumDealsPurchases").cast(pl.Int64).alias("num_deals_purchases"),
        pl.col("NumWebPurchases").cast(pl.Int64).alias("num_web_purchases"),
        pl.col("NumCatalogPurchases").cast(pl.Int64).alias("num_catalog_purchases"),
        pl.col("NumStorePurchases").cast(pl.Int64).alias("num_store_purchases"),
        pl.col("NumWebVisitsMonth").cast(pl.Int64).alias("num_web_visits_month"),
        pl.col("AcceptedCmp1").cast(pl.Int64).alias("accepted_cmp1"),
        pl.col("AcceptedCmp2").cast(pl.Int64).alias("accepted_cmp2"),
        pl.col("AcceptedCmp3").cast(pl.Int64).alias("accepted_cmp3"),
        pl.col("AcceptedCmp4").cast(pl.Int64).alias("accepted_cmp4"),
        pl.col("AcceptedCmp5").cast(pl.Int64).alias("accepted_cmp5"),
        pl.col("Complain").cast(pl.Int64).alias("complain"),
        pl.col("Z_CostContact").cast(pl.Int64).alias("z_cost_contact"),
        pl.col("Z_Revenue").cast(pl.Int64).alias("z_revenue"),
        pl.col("Response").cast(pl.Int64).alias("response"),
    )

    dedup = frame.unique(subset=["customer_id"], keep="first", maintain_order=True)
    duplicate_ids = raw_rows - dedup.height

    frame = dedup.with_columns(
        (
            pl.col("mnt_wines")
            + pl.col("mnt_fruits")
            + pl.col("mnt_meat")
            + pl.col("mnt_fish")
            + pl.col("mnt_sweet")
            + pl.col("mnt_gold")
        ).alias("total_spend"),
        (
            pl.col("num_web_purchases")
            + pl.col("num_catalog_purchases")
            + pl.col("num_store_purchases")
        ).alias("total_purchases"),
        (pl.col("kid_home") + pl.col("teen_home")).alias("children"),
        (pl.col("kid_home") + pl.col("teen_home") + 1).alias("household_size"),
        pl.when(pl.col("birth_year").is_between(1901, 2014))
        .then(2014 - pl.col("birth_year"))
        .otherwise(None)
        .alias("age"),
        pl.col("education")
        .replace_strict(
            {
                "Basic": "Basic",
                "2n Cycle": "2nd Cycle",
                "Graduation": "Graduate",
                "Master": "Master",
                "PhD": "PhD",
            },
            default="Other",
        )
        .alias("education_level"),
        pl.col("marital_status")
        .replace_strict(
            {
                "Single": "Single",
                "Married": "Married",
                "Together": "Together",
                "Divorced": "Other",
                "Widow": "Other",
                "Alone": "Other",
                "Absurd": "Other",
                "YOLO": "Other",
            },
            default="Other",
        )
        .alias("marital_group"),
    )

    meta = {
        "raw_rows": raw_rows,
        "duplicate_customer_ids": duplicate_ids,
        "notes": "Semicolon-delimited CSV; Income has gaps and must be filtered by income metrics.",
    }
    return frame, meta


def views_customer_personality(conn: duckdb.DuckDBPyConnection) -> None:
    conn.execute(
        """
        CREATE VIEW campaign_responses AS
        SELECT customer_id, 1 AS campaign_no, accepted_cmp1 AS accepted FROM customers
        UNION ALL SELECT customer_id, 2, accepted_cmp2 FROM customers
        UNION ALL SELECT customer_id, 3, accepted_cmp3 FROM customers
        UNION ALL SELECT customer_id, 4, accepted_cmp4 FROM customers
        UNION ALL SELECT customer_id, 5, accepted_cmp5 FROM customers
        """
    )
    conn.execute(
        """
        CREATE VIEW category_spend AS
        SELECT customer_id, 'Wines' AS category, mnt_wines AS amount FROM customers
        UNION ALL SELECT customer_id, 'Fruits', mnt_fruits FROM customers
        UNION ALL SELECT customer_id, 'Meat', mnt_meat FROM customers
        UNION ALL SELECT customer_id, 'Fish', mnt_fish FROM customers
        UNION ALL SELECT customer_id, 'Sweets', mnt_sweet FROM customers
        UNION ALL SELECT customer_id, 'Gold', mnt_gold FROM customers
        """
    )


# ---------------------------------------------------------------------------
# Online Retail II
# ---------------------------------------------------------------------------


def _read_excel_sheets(raw: Path) -> list[pl.DataFrame]:
    """Read every non-empty sheet (the UCI workbook ships one sheet per year)."""
    import fastexcel

    workbook = fastexcel.read_excel(str(raw))
    frames: list[pl.DataFrame] = []
    for name in workbook.sheet_names:
        frame = workbook.load_sheet(name).to_polars()
        if frame.height:
            frames.append(frame)
    return frames


def load_online_retail_ii(raw: Path) -> tuple[pl.DataFrame, dict[str, Any]]:
    frames = []
    for frame in _read_excel_sheets(raw):
        columns = {name.strip(): name for name in frame.columns}
        rename = {}
        for canonical, candidates in {
            "invoice_no": ["Invoice", "InvoiceNo", "Invoice No"],
            "stock_code": ["StockCode", "Stock Code"],
            "description": ["Description"],
            "quantity": ["Quantity"],
            "invoice_ts": ["InvoiceDate", "Invoice Date"],
            "unit_price": ["Price", "UnitPrice", "Unit Price"],
            "customer_id": ["Customer ID", "CustomerID", "Customer Id"],
            "country": ["Country"],
        }.items():
            for candidate in candidates:
                if candidate in columns:
                    rename[columns[candidate]] = canonical
                    break
        frames.append(frame.rename(rename))
    frame = pl.concat(frames, how="vertical_relaxed")

    def as_text(column: str) -> pl.Expr:
        # Excel may hand back numeric ids as floats ("536365.0"); strip the
        # trailing .0 but keep alphanumeric codes such as "C536379" intact.
        return pl.col(column).cast(pl.Utf8, strict=False).str.replace(r"\.0$", "").alias(column)

    frame = frame.select(
        as_text("invoice_no"),
        as_text("stock_code"),
        pl.col("description").cast(pl.Utf8, strict=False).alias("description"),
        pl.col("quantity").cast(pl.Int64, strict=False).alias("quantity"),
        pl.col("invoice_ts").cast(pl.Datetime, strict=False).alias("invoice_ts"),
        pl.col("unit_price").cast(pl.Float64, strict=False).alias("unit_price"),
        as_text("customer_id"),
        pl.col("country").cast(pl.Utf8, strict=False).alias("country"),
    ).filter(pl.col("invoice_ts").is_not_null())

    before = frame.height
    frame = frame.unique(maintain_order=True)
    duplicates = before - frame.height
    null_customers = frame.filter(pl.col("customer_id").is_null()).height

    codes = _sql_list(NON_PRODUCT_CODES)
    frame = frame.with_columns(
        (pl.col("quantity") * pl.col("unit_price")).round(2).alias("line_revenue"),
        pl.col("invoice_no").str.starts_with("C").fill_null(False).alias("is_cancelled"),
        (
            pl.col("description").is_not_null()
            & pl.col("stock_code").is_not_null()
            & ~pl.col("stock_code").is_in(list(NON_PRODUCT_CODES))
            & ~pl.col("stock_code").str.starts_with("gift_").fill_null(False)
        ).alias("is_product"),
        pl.col("invoice_ts").dt.date().alias("order_date"),
        pl.col("invoice_ts").dt.truncate("1mo").alias("order_month"),
    )

    meta = {
        "raw_rows": before,
        "duplicate_rows": duplicates,
        "null_customer_rows": null_customers,
        "sheets": len(frames),
        "notes": (
            "Two annual sheets concatenated; exact duplicate rows removed. "
            "C-prefixed invoices are cancellations, negative quantity is a return, "
            "non-product stock codes are excluded from product metrics."
        ),
        "non_product_codes": sorted(NON_PRODUCT_CODES),
    }
    return frame, meta


def views_online_retail_ii(conn: duckdb.DuckDBPyConnection) -> None:
    conn.execute(
        """
        CREATE VIEW customer_rfm AS
        WITH base AS (
            SELECT
                customer_id,
                max(invoice_ts) AS last_ts,
                count(DISTINCT invoice_no) AS f_orders,
                round(sum(line_revenue), 2) AS m_spend
            FROM order_items
            WHERE customer_id IS NOT NULL
              AND quantity > 0
              AND NOT is_cancelled
              AND is_product
            GROUP BY customer_id
        ),
        anchor AS (SELECT max(invoice_ts) AS a FROM order_items)
        SELECT
            customer_id,
            date_diff('day', last_ts, a) AS r_days,
            f_orders,
            m_spend,
            -- Stable tie-breakers keep RFM scores/segments deterministic across
            -- connections and LIMIT/pushdown plans.
            6 - ntile(5) OVER (ORDER BY date_diff('day', last_ts, a) ASC, customer_id) AS r_score,
            ntile(5) OVER (ORDER BY f_orders DESC, m_spend DESC, customer_id) AS f_score,
            ntile(5) OVER (ORDER BY m_spend DESC, f_orders DESC, customer_id) AS m_score
        FROM base CROSS JOIN anchor
        """
    )
    conn.execute(
        """
        CREATE VIEW customer_segments AS
        SELECT
            *,
            CASE
                WHEN r_score >= 4 AND f_score >= 4 THEN 'Champions'
                WHEN r_score >= 4 AND f_score >= 2 THEN 'Loyal'
                WHEN r_score >= 3 AND f_score <= 2 THEN 'Promising'
                WHEN r_score <= 2 AND f_score >= 3 THEN 'At Risk'
                ELSE 'Hibernating'
            END AS segment
        FROM customer_rfm
        """
    )
    cohort_columns = ",\n            ".join(
        f"""CASE
                WHEN date_diff('month', s.cohort_month, a.max_month) >= {offset}
                THEN COALESCE(max(CASE WHEN x.month_offset = {offset} THEN x.returning END), 0)
                ELSE NULL
            END AS retained_m{offset}"""
        for offset in range(1, 13)
    )
    conn.execute(
        f"""
        CREATE VIEW cohort_retention AS
        WITH first_purchase AS (
            SELECT customer_id, min(invoice_ts) AS first_ts
            FROM order_items
            WHERE customer_id IS NOT NULL
              AND quantity > 0
              AND NOT is_cancelled
              AND is_product
            GROUP BY customer_id
        ),
        cohorts AS (
            SELECT customer_id, date_trunc('month', first_ts) AS cohort_month
            FROM first_purchase
        ),
        sizes AS (
            SELECT cohort_month, count(*) AS cohort_size
            FROM cohorts
            GROUP BY cohort_month
        ),
        activity AS (
            SELECT
                c.cohort_month,
                o.customer_id,
                date_diff('month', c.cohort_month, date_trunc('month', o.invoice_ts)) AS month_offset
            FROM order_items o
            JOIN cohorts c USING (customer_id)
            WHERE o.customer_id IS NOT NULL
              AND o.quantity > 0
              AND NOT o.is_cancelled
              AND o.is_product
            GROUP BY 1, 2, 3
        ),
        activity_counts AS (
            SELECT cohort_month, month_offset, count(DISTINCT customer_id) AS returning
            FROM activity
            WHERE month_offset >= 1
            GROUP BY 1, 2
        ),
        anchor AS (
            SELECT date_trunc('month', max(invoice_ts)) AS max_month FROM order_items
        )
        SELECT
            s.cohort_month,
            s.cohort_size,
            {cohort_columns}
        FROM sizes s
        CROSS JOIN anchor a
        LEFT JOIN activity_counts x ON x.cohort_month = s.cohort_month
        GROUP BY s.cohort_month, s.cohort_size, a.max_month
        ORDER BY s.cohort_month
        """
    )


# ---------------------------------------------------------------------------
# Build + profile
# ---------------------------------------------------------------------------


def _column_profile(conn: duckdb.DuckDBPyConnection, relation: str) -> list[dict[str, Any]]:
    columns = conn.execute(f"DESCRIBE {relation}").fetchall()
    total = conn.execute(f"SELECT count(*) FROM {relation}").fetchone()[0]
    profile: list[dict[str, Any]] = []
    for name, dtype, *_ in columns:
        quoted = '"' + name.replace('"', '""') + '"'
        nulls = conn.execute(f"SELECT count(*) FROM {relation} WHERE {quoted} IS NULL").fetchone()[0]
        distinct = conn.execute(f"SELECT count(DISTINCT {quoted}) FROM {relation}").fetchone()[0]
        if distinct <= 30:
            samples = [
                str(row[0])
                for row in conn.execute(
                    f"SELECT {quoted}, count(*) AS n FROM {relation} "
                    f"WHERE {quoted} IS NOT NULL GROUP BY 1 "
                    f"ORDER BY n DESC, {quoted} LIMIT 10"
                ).fetchall()
            ]
        else:
            samples = [
                str(row[0])
                for row in conn.execute(
                    f"SELECT DISTINCT {quoted} FROM {relation} WHERE {quoted} IS NOT NULL LIMIT 3"
                ).fetchall()
            ]
        profile.append(
            {
                "name": name,
                "type": dtype,
                "nulls": int(nulls),
                "null_ratio": round(nulls / total, 4) if total else 0.0,
                "distinct": int(distinct),
                "samples": [sample[:60] for sample in samples],
                "is_constant": bool(total and distinct <= 1),
            }
        )
    return profile


def build_template(
    dataset_id: str,
    table: str,
    frame: pl.DataFrame,
    view_builder,
    meta: dict[str, Any],
    source: str,
    license_text: str,
) -> dict[str, Any]:
    parquet_path = SETTINGS.prepared_dir / f"{dataset_id}.parquet"
    duck_path = SETTINGS.prepared_dir / f"{dataset_id}.duckdb"
    frame.write_parquet(parquet_path, compression="zstd")

    if duck_path.exists():
        duck_path.unlink()
    conn = duckdb.connect(str(duck_path))
    conn.execute(f"CREATE TABLE {table} AS SELECT * FROM read_parquet(?)", [str(parquet_path)])
    view_builder(conn)

    total = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    anchor = conn.execute(
        f"SELECT max({meta['anchor_field']}) FROM {table}"
    ).fetchone()[0]
    anchor_date = anchor.date().isoformat() if hasattr(anchor, "date") else str(anchor)
    columns = _column_profile(conn, table)
    conn.close()

    return {
        "id": dataset_id,
        "table": table,
        "rows": int(total),
        "columns": columns,
        "anchor": anchor_date,
        "source": source,
        "license": license_text,
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "parquet": parquet_path.name,
        "duckdb": duck_path.name,
        "duckdb_bytes": duck_path.stat().st_size,
        **{k: v for k, v in meta.items() if k != "anchor_field"},
    }


def prepare_customer_personality(raw: Path) -> dict[str, Any]:
    frame, meta = load_customer_personality(raw)
    meta["anchor_field"] = "signup_date"
    meta["raw_sha256"] = _sha256(raw)
    record = build_template(
        "customer_personality",
        "customers",
        frame,
        views_customer_personality,
        meta,
        source="Kaggle Customer Personality Analysis (imakash3011), mirrored CSV",
        license_text="Kaggle dataset; see source page for terms. Not redistributed.",
    )
    record["views"] = ["campaign_responses", "category_spend"]
    return record


def prepare_online_retail_ii(raw: Path) -> dict[str, Any]:
    frame, meta = load_online_retail_ii(raw)
    meta["anchor_field"] = "invoice_ts"
    meta["raw_sha256"] = _sha256(raw)
    record = build_template(
        "online_retail_ii",
        "order_items",
        frame,
        views_online_retail_ii,
        meta,
        source="UCI Machine Learning Repository #502 (Online Retail II)",
        license_text="CC BY 4.0 — Daqing Chen, 2012, UCI ML Repository",
    )
    record["views"] = ["customer_rfm", "customer_segments", "cohort_retention"]
    return record


def load_manifest() -> dict[str, Any]:
    if MANIFEST.exists():
        return json.loads(MANIFEST.read_text(encoding="utf-8"))
    return {"datasets": {}}


def write_manifest(datasets: dict[str, Any]) -> None:
    MANIFEST.write_text(
        json.dumps({"datasets": datasets}, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def prepare_all(a_csv: Path | None = None, skip_existing: bool = True) -> dict[str, Any]:
    """Build every dataset whose raw file is present. Missing raw files are skipped."""
    datasets = load_manifest().get("datasets", {})
    built: list[str] = []

    retail_raw = SETTINGS.raw_dir / "online_retail_ii" / "online_retail_II.xlsx"
    if retail_raw.exists() and not (skip_existing and (SETTINGS.prepared_dir / "online_retail_ii.duckdb").exists()):
        datasets["online_retail_ii"] = prepare_online_retail_ii(retail_raw)
        built.append("online_retail_ii")

    marketing_raw = a_csv or SETTINGS.raw_dir / "customer_personality" / "marketing_campaign.csv"
    if marketing_raw.exists() and not (skip_existing and (SETTINGS.prepared_dir / "customer_personality.duckdb").exists()):
        datasets["customer_personality"] = prepare_customer_personality(Path(marketing_raw))
        built.append("customer_personality")

    write_manifest(datasets)
    return {"built": built, "datasets": sorted(datasets)}


if __name__ == "__main__":  # pragma: no cover - manual entry point
    print(json.dumps(prepare_all(skip_existing=False), ensure_ascii=False, indent=2))
