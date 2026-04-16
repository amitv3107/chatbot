"""Load Flipkart fashion dataset into Cloud SQL (ecommerce-fk).

Usage:
    # Start Cloud SQL Proxy first:
    cloud-sql-proxy "voicebot-pipecat-007:us-central1:ecommerce-fk" --port=5433
    # Then run:
    python infra/load_flipkart.py
"""

import json
import re
import psycopg2
from psycopg2.extras import execute_values

DB_CONFIG = {
    "host": "127.0.0.1",
    "port": 5433,
    "dbname": "ecommerce",
    "user": "postgres",
    "password": "voicebot_admin_password",
}

DATA_PATH = "D:/vb2/gemini_live_pipecat/data/flipkart_fashion_products_dataset.json"

CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS products (
    id              SERIAL PRIMARY KEY,
    pid             TEXT UNIQUE NOT NULL,
    title           TEXT NOT NULL,
    brand           TEXT,
    category        TEXT,
    sub_category    TEXT,
    description     TEXT,
    actual_price    NUMERIC(10,2),
    selling_price   NUMERIC(10,2),
    discount        TEXT,
    average_rating  NUMERIC(3,1),
    seller          TEXT,
    out_of_stock    BOOLEAN DEFAULT FALSE,
    url             TEXT,
    images          JSONB,
    product_details JSONB,
    crawled_at      TEXT,
    embedding       vector(768)
);
"""

INDEXES = [
    "CREATE INDEX IF NOT EXISTS idx_products_category ON products (category);",
    "CREATE INDEX IF NOT EXISTS idx_products_sub_category ON products (sub_category);",
    "CREATE INDEX IF NOT EXISTS idx_products_brand ON products (brand);",
    "CREATE INDEX IF NOT EXISTS idx_products_selling_price ON products (selling_price);",
    "CREATE INDEX IF NOT EXISTS idx_products_actual_price ON products (actual_price);",
    "CREATE INDEX IF NOT EXISTS idx_products_average_rating ON products (average_rating);",
    "CREATE INDEX IF NOT EXISTS idx_products_out_of_stock ON products (out_of_stock);",
    "CREATE INDEX IF NOT EXISTS idx_products_title_trgm ON products USING GIN (title gin_trgm_ops);",
    "CREATE INDEX IF NOT EXISTS idx_products_description_trgm ON products USING GIN (description gin_trgm_ops);",
    "CREATE INDEX IF NOT EXISTS idx_products_brand_trgm ON products USING GIN (brand gin_trgm_ops);",
]


def parse_price(val):
    """Parse '2,999' or '921' → Decimal-compatible float."""
    if not val:
        return None
    cleaned = re.sub(r"[^\d.]", "", str(val))
    try:
        return float(cleaned)
    except ValueError:
        return None


def parse_rating(val):
    if not val:
        return None
    try:
        return float(val)
    except ValueError:
        return None


def flatten_product_details(details):
    """Convert [{k: v}, ...] list to {k: v, ...} dict."""
    if not details or not isinstance(details, list):
        return None
    merged = {}
    for d in details:
        if isinstance(d, dict):
            merged.update(d)
    return json.dumps(merged) if merged else None


def main():
    print("Loading dataset...")
    with open(DATA_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    print(f"  {len(data)} records loaded from JSON")

    conn = psycopg2.connect(**DB_CONFIG)
    conn.autocommit = True
    cur = conn.cursor()

    # Drop and recreate for clean load
    cur.execute("DROP TABLE IF EXISTS products CASCADE;")
    print("Creating table...")
    cur.execute(CREATE_TABLE)

    # Prepare rows
    print("Preparing rows...")
    rows = []
    for r in data:
        rows.append((
            r.get("pid"),
            r.get("title"),
            r.get("brand"),
            r.get("category"),
            r.get("sub_category"),
            r.get("description"),
            parse_price(r.get("actual_price")),
            parse_price(r.get("selling_price")),
            r.get("discount"),
            parse_rating(r.get("average_rating")),
            r.get("seller"),
            r.get("out_of_stock", False),
            r.get("url"),
            json.dumps(r.get("images")) if r.get("images") else None,
            flatten_product_details(r.get("product_details")),
            r.get("crawled_at"),
        ))

    # Bulk insert
    print(f"Inserting {len(rows)} rows...")
    BATCH = 5000
    for i in range(0, len(rows), BATCH):
        batch = rows[i : i + BATCH]
        execute_values(
            cur,
            """INSERT INTO products
               (pid, title, brand, category, sub_category, description,
                actual_price, selling_price, discount, average_rating,
                seller, out_of_stock, url, images, product_details, crawled_at)
               VALUES %s
               ON CONFLICT (pid) DO NOTHING""",
            batch,
            page_size=BATCH,
        )
        print(f"  Inserted batch {i // BATCH + 1} ({min(i + BATCH, len(rows))}/{len(rows)})")

    # Create indexes
    print("Creating indexes...")
    for idx_sql in INDEXES:
        cur.execute(idx_sql)
        print(f"  {idx_sql.split('idx_')[1].split(' ')[0]}")

    # Verify
    cur.execute("SELECT COUNT(*) FROM products;")
    count = cur.fetchone()[0]
    print(f"\nDone! {count} rows in products table.")

    cur.execute("SELECT category, COUNT(*) FROM products GROUP BY category ORDER BY COUNT(*) DESC;")
    print("\nCategory breakdown:")
    for cat, cnt in cur.fetchall():
        print(f"  {cat}: {cnt}")

    cur.close()
    conn.close()


if __name__ == "__main__":
    main()
