"""Generate inventory/stock data for all products in the ecommerce DB.

Creates an `inventory` table and populates it with synthetic stock data.
Ensures at least 1 product per category has stock > 0.

Usage:
    cloud-sql-proxy "voicebot-pipecat-007:asia-south1:voicebot-db" --port=5435
    python infra/generate_inventory.py
"""

import io
import random
import time
from datetime import datetime, timedelta

import psycopg2

DB_CONFIG = {
    "host": "127.0.0.1",
    "port": 5435,
    "dbname": "ecommerce",
    "user": "postgres",
    "password": "voicebot_admin_password",
}

BATCH_SIZE = 10_000


def copy_rows(cur, table, columns, rows, label=""):
    """Bulk load using COPY FROM with StringIO."""
    buf = io.StringIO()
    for row in rows:
        line = "\t".join(
            "\\N" if v is None else str(v).replace("\t", " ").replace("\n", " ").replace("\\", "\\\\")
            for v in row
        )
        buf.write(line + "\n")
    buf.seek(0)
    cur.copy_from(buf, table, columns=columns, null="\\N")
    if label:
        print(f"  {label}")


def main():
    conn = psycopg2.connect(**DB_CONFIG)
    conn.autocommit = False
    cur = conn.cursor()

    # ── Create inventory table ──
    print("Creating inventory table...")
    cur.execute("""
        DROP TABLE IF EXISTS inventory CASCADE;
        CREATE TABLE inventory (
            id              SERIAL PRIMARY KEY,
            product_id      BIGINT NOT NULL REFERENCES products(id),
            quantity         INT NOT NULL DEFAULT 0,
            reserved         INT NOT NULL DEFAULT 0,
            warehouse        VARCHAR(50) NOT NULL DEFAULT 'WH-CENTRAL',
            last_restocked   TIMESTAMP,
            updated_at       TIMESTAMP DEFAULT NOW(),
            UNIQUE(product_id, warehouse)
        );
        CREATE INDEX idx_inventory_product_id ON inventory(product_id);
        CREATE INDEX idx_inventory_quantity ON inventory(quantity);
    """)
    conn.commit()
    print("  Done")

    # ── Fetch all products with their categories ──
    print("\nFetching products...")
    cur.execute("SELECT id, category FROM products ORDER BY id")
    products = cur.fetchall()
    print(f"  Found {len(products):,} products")

    # Group by category to ensure at least 1 in-stock per category
    by_category = {}
    for pid, cat in products:
        by_category.setdefault(cat, []).append(pid)

    # Track which products are guaranteed in-stock (at least 1 per category)
    guaranteed_in_stock = set()
    for cat, pids in by_category.items():
        # Pick at least 1 (up to 3) products per category to guarantee in stock
        count = min(max(1, len(pids) // 100), 3)
        for pid in random.sample(pids, count):
            guaranteed_in_stock.add(pid)

    print(f"  Guaranteed in-stock: {len(guaranteed_in_stock)} products across {len(by_category)} categories")

    # ── Generate inventory data ──
    print("\nGenerating inventory data...")
    warehouses = ["WH-MUMBAI", "WH-DELHI", "WH-BANGALORE", "WH-CHENNAI", "WH-KOLKATA"]

    columns = ("product_id", "quantity", "reserved", "warehouse", "last_restocked", "updated_at")
    batch = []
    total = 0
    in_stock_count = 0
    t0 = time.time()

    for pid, cat in products:
        # Each product gets 1-2 warehouse entries
        num_warehouses = random.choices([1, 2], weights=[70, 30], k=1)[0]
        selected_warehouses = random.sample(warehouses, num_warehouses)

        for wh in selected_warehouses:
            if pid in guaranteed_in_stock:
                # Guaranteed in-stock: 5-200 units
                qty = random.randint(5, 200)
            else:
                # ~80% chance of being in stock, ~20% out of stock
                if random.random() < 0.80:
                    qty = random.randint(1, 150)
                else:
                    qty = 0

            reserved = random.randint(0, min(qty, 5)) if qty > 0 else 0

            # Last restocked within the past 90 days (or None if out of stock)
            if qty > 0:
                restocked = datetime.now() - timedelta(
                    days=random.randint(0, 90),
                    hours=random.randint(0, 23),
                )
                restocked_str = restocked.strftime("%Y-%m-%d %H:%M:%S")
                in_stock_count += 1
            else:
                restocked_str = None

            updated = datetime.now() - timedelta(
                hours=random.randint(0, 48),
                minutes=random.randint(0, 59),
            )

            batch.append((pid, qty, reserved, wh, restocked_str, updated.strftime("%Y-%m-%d %H:%M:%S")))
            total += 1

        if len(batch) >= BATCH_SIZE:
            copy_rows(cur, "inventory", columns, batch, f"Inventory: {total:,} rows")
            batch = []

    if batch:
        copy_rows(cur, "inventory", columns, batch, f"Inventory: {total:,} rows")
    conn.commit()

    elapsed = time.time() - t0
    print(f"  Inserted {total:,} inventory rows in {elapsed:.1f}s")
    print(f"  In-stock entries: {in_stock_count:,} / {total:,}")

    # ── Verify ──
    print("\n=== Verification ===")
    cur.execute("SELECT COUNT(*) FROM inventory")
    print(f"  Total inventory rows: {cur.fetchone()[0]:,}")

    cur.execute("SELECT COUNT(DISTINCT product_id) FROM inventory WHERE quantity > 0")
    print(f"  Products in stock: {cur.fetchone()[0]:,}")

    cur.execute("SELECT COUNT(DISTINCT product_id) FROM inventory WHERE quantity = 0")
    print(f"  Products out of stock (all warehouses): {cur.fetchone()[0]:,}")

    cur.execute("""
        SELECT p.category, COUNT(DISTINCT i.product_id) AS in_stock
        FROM inventory i
        JOIN products p ON p.id = i.product_id
        WHERE i.quantity > 0
        GROUP BY p.category
        ORDER BY p.category
    """)
    print("\nIn-stock products per category:")
    for cat, cnt in cur.fetchall():
        print(f"  {cat}: {cnt:,}")

    cur.execute("SELECT warehouse, SUM(quantity) AS total_qty, COUNT(*) AS entries FROM inventory GROUP BY warehouse ORDER BY warehouse")
    print("\nStock by warehouse:")
    for wh, total_qty, entries in cur.fetchall():
        print(f"  {wh}: {total_qty:,} units across {entries:,} entries")

    cur.close()
    conn.close()
    print("\nDone!")


if __name__ == "__main__":
    main()
