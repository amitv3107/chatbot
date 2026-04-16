"""Fast bulk migration for SOP columns using set-based SQL (no row-by-row).

Usage:
    cloud-sql-proxy "voicebot-pipecat-007:asia-south1:voicebot-db" --port=5435
    python infra/migrate_sop_bulk.py
"""

import psycopg2
import time

DB_CONFIG = {
    "host": "127.0.0.1",
    "port": 5435,
    "dbname": "ecommerce",
    "user": "postgres",
    "password": "voicebot_admin_password",
}


def main():
    conn = psycopg2.connect(**DB_CONFIG)
    conn.autocommit = False
    cur = conn.cursor()
    t0 = time.time()

    # ── 1. Populate remaining orders (where payment_mode IS NULL) ──
    cur.execute("SELECT COUNT(*) FROM orders WHERE payment_mode IS NULL")
    remaining = cur.fetchone()[0]
    print(f"Orders needing payment_mode: {remaining:,}")

    if remaining > 0:
        print("Populating orders.payment_mode via bulk SQL...")
        # Assign payment modes randomly using modular arithmetic on order_id
        cur.execute("""
            UPDATE orders SET
                payment_mode = CASE
                    WHEN (order_id % 100) < 35 THEN 'COD'
                    WHEN (order_id % 100) < 75 THEN 'PREPAID'
                    WHEN (order_id % 100) < 95 THEN 'MIXED'
                    ELSE 'CHEQUE'
                END,
                payment_status = CASE
                    WHEN status = 'Cancelled' THEN 'Cancelled'
                    WHEN (order_id % 100) < 35 THEN 'COD-CONFIRMED'
                    WHEN (order_id % 100) < 75 THEN
                        CASE WHEN status = 'Processing' AND (order_id % 10) = 7 THEN 'Confirmation Awaited'
                             ELSE 'Confirmed' END
                    WHEN (order_id % 100) < 95 THEN
                        CASE WHEN status = 'Processing' AND (order_id % 10) = 7 THEN 'Confirmation Awaited'
                             ELSE 'Confirmed' END
                    ELSE 'CHEQUE-CONFIRMED'
                END,
                dispatch_tat = created_at + (((order_id % 4) + 2) || ' days')::interval,
                estimated_delivery = created_at + (((order_id % 6) + 5) || ' days')::interval
            WHERE payment_mode IS NULL
        """)
        conn.commit()
        print(f"  Updated {cur.rowcount:,} orders in {time.time()-t0:.1f}s")

    # ── 1a. Fix Confirmation Awaited: re-assign for PREPAID/MIXED Processing orders ──
    # The original migration had a bug: (order_id % 1000) < 5 always fell in the COD range,
    # so zero orders actually got 'Confirmation Awaited'. Fix by using (order_id % 10) = 7.
    cur.execute("SELECT COUNT(*) FROM orders WHERE payment_status = 'Confirmation Awaited'")
    ca_count = cur.fetchone()[0]
    if ca_count == 0:
        print("\nFixing Confirmation Awaited data...")
        cur.execute("""
            UPDATE orders SET payment_status = 'Confirmation Awaited'
            WHERE status = 'Processing'
              AND payment_mode IN ('PREPAID', 'MIXED')
              AND (order_id % 10) = 7
        """)
        conn.commit()
        print(f"  Set {cur.rowcount:,} orders to 'Confirmation Awaited'")
    else:
        print(f"\nConfirmation Awaited orders already exist: {ca_count:,}")

    # ── 1b. Ensure some Processing orders have future dispatch_tat (for within-TAT testing) ──
    print("\nSetting future dispatch_tat for a batch of Processing orders...")
    cur.execute("""
        UPDATE orders SET
            dispatch_tat = NOW() + INTERVAL '3 days',
            estimated_delivery = NOW() + INTERVAL '7 days'
        WHERE order_id IN (
            SELECT order_id FROM orders
            WHERE status = 'Processing'
              AND (order_id % 20) = 0
              AND payment_status NOT IN ('Confirmation Awaited', 'Cancelled')
            LIMIT 500
        )
    """)
    conn.commit()
    print(f"  Updated {cur.rowcount:,} orders with future dispatch_tat")

    # ── 2. Populate order_items.product_status ──
    cur.execute("SELECT COUNT(*) FROM order_items WHERE product_status IS NULL")
    remaining = cur.fetchone()[0]
    print(f"\nOrder items needing product_status: {remaining:,}")

    if remaining > 0:
        t1 = time.time()
        print("Populating order_items via bulk SQL...")
        cur.execute("""
            UPDATE order_items SET
                product_status = CASE
                    WHEN status = 'Cancelled' THEN 'CANCELLED'
                    WHEN status = 'Shipped' THEN 'DISPATCHED'
                    WHEN status IN ('Complete', 'Returned') THEN 'DELIVERED'
                    WHEN status = 'Processing' AND (id % 50) = 0 THEN 'CANCELLATION IN PROCESS'
                    WHEN status = 'Processing' AND (id % 2) = 0 THEN 'WAITING TO BE DISPATCHED'
                    ELSE 'CONFIRMED'
                END,
                cancel_reason = CASE
                    WHEN status = 'Cancelled' THEN
                        CASE
                            WHEN (id % 100) < 40 THEN 'CUSTOMER REQUEST -OCR'
                            WHEN (id % 100) < 75 THEN 'NOT FOUND'
                            ELSE 'DELAY'
                        END
                    ELSE NULL
                END,
                product_type = 'physical',
                refund_amount = CASE
                    WHEN status = 'Cancelled' THEN sale_price
                    ELSE NULL
                END,
                refund_mode = CASE
                    WHEN status = 'Cancelled' THEN
                        CASE
                            WHEN (id % 3) = 0 THEN 'original_payment_source'
                            WHEN (id % 3) = 1 THEN 'cash_refund'
                            ELSE 'club_cash'
                        END
                    ELSE NULL
                END
            WHERE product_status IS NULL
        """)
        conn.commit()
        print(f"  Updated {cur.rowcount:,} items in {time.time()-t1:.1f}s")

    # ── 3. Set club users (~15%) ──
    cur.execute("SELECT COUNT(*) FROM users WHERE is_club_user = TRUE")
    club_count = cur.fetchone()[0]
    if club_count == 0:
        print("\nSetting ~15% of users as club members...")
        cur.execute("UPDATE users SET is_club_user = TRUE WHERE (id % 7) = 0")
        conn.commit()
        print(f"  Set {cur.rowcount:,} club users")
    else:
        print(f"\nClub users already set: {club_count:,}")

    # ── 4. Product flags ──
    cur.execute("SELECT COUNT(*) FROM products WHERE has_assembly = TRUE")
    assembly_count = cur.fetchone()[0]
    if assembly_count == 0:
        print("\nSetting product assembly flags...")
        cur.execute("""
            UPDATE products SET has_assembly = TRUE
            WHERE category IN ('Baby Gear', 'Nursery & Decor') AND (id % 3) = 0
        """)
        conn.commit()
        print(f"  Set {cur.rowcount:,} assembly products")
    else:
        print(f"\nAssembly products already set: {assembly_count:,}")

    # ── 5. Complaints for delayed orders ──
    cur.execute("SELECT COUNT(*) FROM complaints")
    complaint_count = cur.fetchone()[0]
    if complaint_count == 0:
        print("\nGenerating NDWT complaints for delayed orders...")
        cur.execute("""
            INSERT INTO complaints (order_id, user_id, complaint_type, created_at, worked_upon_count, contact_count_7d)
            SELECT
                order_id, user_id, 'NDWT',
                dispatch_tat + ((order_id % 48) || ' hours')::interval,
                (order_id % 6),
                (order_id % 5) + 1
            FROM orders
            WHERE status = 'Processing'
              AND dispatch_tat < NOW()
              AND (order_id % 2) = 0
            LIMIT 5000
        """)
        conn.commit()
        print(f"  Created {cur.rowcount:,} complaints")
    else:
        print(f"\nComplaints already exist: {complaint_count:,}")

    # ── Verify ──
    print(f"\n=== Verification (total time: {time.time()-t0:.1f}s) ===")
    cur.execute("SELECT payment_mode, COUNT(*) FROM orders GROUP BY payment_mode ORDER BY COUNT(*) DESC")
    print("Payment modes:")
    for mode, cnt in cur.fetchall():
        print(f"  {mode}: {cnt:,}")

    cur.execute("SELECT payment_status, COUNT(*) FROM orders GROUP BY payment_status ORDER BY COUNT(*) DESC")
    print("\nPayment statuses:")
    for status, cnt in cur.fetchall():
        print(f"  {status}: {cnt:,}")

    cur.execute("SELECT product_status, COUNT(*) FROM order_items GROUP BY product_status ORDER BY COUNT(*) DESC")
    print("\nProduct statuses:")
    for status, cnt in cur.fetchall():
        print(f"  {status}: {cnt:,}")

    cur.execute("SELECT cancel_reason, COUNT(*) FROM order_items WHERE cancel_reason IS NOT NULL GROUP BY cancel_reason ORDER BY COUNT(*) DESC")
    print("\nCancel reasons:")
    for reason, cnt in cur.fetchall():
        print(f"  {reason}: {cnt:,}")

    # SOP scenario coverage check
    print("\n-- SOP Scenario Coverage --")
    cur.execute("SELECT COUNT(*) FROM orders WHERE payment_status = 'Confirmation Awaited'")
    print(f"  Scenario 1-2 (Confirmation Awaited): {cur.fetchone()[0]:,} orders")
    cur.execute("SELECT COUNT(*) FROM orders WHERE status = 'Processing' AND dispatch_tat >= NOW()")
    print(f"  Scenario 3   (Within dispatch TAT):  {cur.fetchone()[0]:,} orders")
    cur.execute("""
        SELECT COUNT(*) FROM orders o
        WHERE o.status = 'Processing' AND o.dispatch_tat < NOW()
          AND EXISTS (SELECT 1 FROM complaints c WHERE c.order_id = o.order_id AND c.resolved_at IS NULL)
    """)
    print(f"  Scenario 4   (Past TAT + complaint): {cur.fetchone()[0]:,} orders")
    cur.execute("""
        SELECT COUNT(*) FROM orders o
        WHERE o.status = 'Processing' AND o.dispatch_tat < NOW()
          AND NOT EXISTS (SELECT 1 FROM complaints c WHERE c.order_id = o.order_id)
    """)
    print(f"  Scenario 5   (Past TAT + no complaint): {cur.fetchone()[0]:,} orders")
    for pm, cr, label in [
        ('COD', 'CUSTOMER REQUEST -OCR', '6 (COD+OCR)'),
        ('COD', 'NOT FOUND', '7 (COD+NOT FOUND)'),
        ('COD', 'DELAY', '8 (COD+DELAY)'),
        ('PREPAID', 'CUSTOMER REQUEST -OCR', '9 (PREPAID+OCR)'),
        ('PREPAID', 'NOT FOUND', '10 (PREPAID+NOT FOUND)'),
    ]:
        cur.execute("""
            SELECT COUNT(DISTINCT oi.order_id) FROM order_items oi
            JOIN orders o ON oi.order_id = o.order_id
            WHERE oi.product_status = 'CANCELLED' AND o.payment_mode = %s AND oi.cancel_reason = %s
        """, (pm, cr))
        print(f"  Scenario {label}: {cur.fetchone()[0]:,} orders")

    cur.close()
    conn.close()
    print("\nDone!")


if __name__ == "__main__":
    main()
