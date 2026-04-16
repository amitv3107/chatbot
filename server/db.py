"""
E-commerce database layer.
Connects to Cloud SQL PostgreSQL via Cloud SQL Python Connector.
Per-request connections with retry and query caching.
"""
import asyncio
import os
import re
import time
from contextlib import asynccontextmanager
from typing import Optional, List, Dict, Any

from loguru import logger
from cache import get_cache

# ── Constants ────────────────────────────────────────────────────────────────
DB_CONNECT_TIMEOUT = 10
MAX_RETRIES = 2
RETRY_DELAY = 0.5
POOL_MAX_SIZE = 5

DB_AVAILABLE = False
try:
    import asyncpg
    from google.cloud.sql.connector import create_async_connector
    DB_AVAILABLE = True
except ImportError:
    logger.warning("DB deps not installed (asyncpg / cloud-sql-python-connector). DB tools will be unavailable.")

# ── Config from environment ──────────────────────────────────────────────────
INSTANCE = os.getenv(
    "DB_INSTANCE_CONNECTION_NAME",
    "voicebot-pipecat-007:us-central1:voicebot-db-replica-us",
)
DB_NAME = os.getenv("DB_NAME", "ecommerce")
DB_USER = os.getenv("DB_USER", "postgres")
DB_PASSWORD = os.getenv("DB_PASSWORD")

# ── Module-level state ───────────────────────────────────────────────────────
_connector: Optional[Any] = None
_connector_lock: Optional[asyncio.Lock] = None
_conn_pool: Optional[asyncio.Queue] = None
_cache = get_cache()


# ── Connection helpers ────────────────────────────────────────────────────────

def _get_connector_lock() -> asyncio.Lock:
    global _connector_lock
    if _connector_lock is None:
        _connector_lock = asyncio.Lock()
    return _connector_lock


async def _get_or_create_connector():
    global _connector
    lock = _get_connector_lock()
    async with lock:
        if _connector is None:
            _connector = await create_async_connector()
            logger.info("Created reusable Cloud SQL Connector")
        return _connector


async def _safe_close(conn) -> None:
    try:
        await conn.close()
    except Exception:
        pass


async def _create_conn() -> Any:
    if not DB_AVAILABLE:
        raise RuntimeError("DB deps not installed")
    kwargs: Dict[str, Any] = {"user": DB_USER, "db": DB_NAME}
    if DB_PASSWORD:
        kwargs["password"] = DB_PASSWORD
    else:
        kwargs["enable_iam_auth"] = True
    logger.debug(f"DB connecting to {INSTANCE} as {DB_USER}")
    connector = await _get_or_create_connector()
    conn = await asyncio.wait_for(
        connector.connect_async(INSTANCE, "asyncpg", **kwargs),
        timeout=DB_CONNECT_TIMEOUT,
    )
    logger.debug("DB connection established")
    return conn


def _get_pool() -> asyncio.Queue:
    global _conn_pool
    if _conn_pool is None:
        _conn_pool = asyncio.Queue(maxsize=POOL_MAX_SIZE)
    return _conn_pool


@asynccontextmanager
async def _get_conn():
    """Get a DB connection from pool, or create a new one."""
    pool = _get_pool()
    conn = None
    conn_ok = True

    try:
        conn = pool.get_nowait()
        if conn.is_closed():
            conn = None
    except asyncio.QueueEmpty:
        pass

    if conn is None:
        for attempt in range(1, MAX_RETRIES + 2):
            try:
                conn = await _create_conn()
                break
            except (OSError, asyncio.TimeoutError, RuntimeError) as e:
                if attempt <= MAX_RETRIES:
                    logger.warning(f"DB connection attempt {attempt}/{MAX_RETRIES} failed: {e}, retrying...")
                    await asyncio.sleep(RETRY_DELAY * attempt)
                else:
                    global _connector
                    _connector = None
                    raise

    try:
        yield conn
    except Exception:
        conn_ok = False
        raise
    finally:
        if conn:
            if conn_ok and not conn.is_closed():
                try:
                    pool.put_nowait(conn)
                except asyncio.QueueFull:
                    await _safe_close(conn)
            else:
                await _safe_close(conn)


# ── Public query functions ────────────────────────────────────────────────────

async def search_products(
    query: str,
    category: Optional[str] = None,
    max_price: Optional[float] = None,
    limit: int = 5,
) -> List[Dict]:
    """Search products by keyword, category, and price range."""
    try:
        async with _get_conn() as conn:
            conds: List[str] = []
            params: List[Any] = []
            i = 1

            if query:
                conds.append(f"(LOWER(name) LIKE ${i} OR LOWER(category) LIKE ${i} OR LOWER(brand) LIKE ${i})")
                params.append(f"%{query.lower()}%")
                i += 1
            if category:
                conds.append(f"LOWER(category) LIKE ${i}")
                params.append(f"%{category.lower()}%")
                i += 1
            if max_price is not None:
                conds.append(f"retail_price <= ${i}")
                params.append(max_price)
                i += 1

            if not conds:
                return []

            where = f"WHERE {' AND '.join(conds)}"
            rows = await conn.fetch(
                f"SELECT id, name, retail_price, category, brand, department "
                f"FROM products {where} ORDER BY retail_price ASC LIMIT {limit}",
                *params,
            )
            results = [dict(r) for r in rows]

            # Fuzzy fallback: try singular form (e.g. "cribs" -> "crib")
            if not results and query and query.endswith('s') and len(query) > 3:
                params[0] = f"%{query[:-1].lower()}%"
                rows = await conn.fetch(
                    f"SELECT id, name, retail_price, category, brand, department "
                    f"FROM products {where} ORDER BY retail_price ASC LIMIT {limit}",
                    *params,
                )
                results = [dict(r) for r in rows]

            return results
    except Exception as e:
        logger.error(f"search_products error: {e}")
        return []


async def get_product_details(product_id: str) -> Optional[Dict]:
    """Fetch full details for a specific product by ID."""
    try:
        async with _get_conn() as conn:
            rows = await conn.fetch(
                "SELECT id, name, retail_price, category, brand, department, sku "
                "FROM products WHERE id = $1 LIMIT 1",
                int(product_id),
            )
            return dict(rows[0]) if rows else None
    except Exception as e:
        logger.error(f"get_product_details error: {e}")
        return None


async def check_stock(product_id: str) -> Dict:
    """Check inventory availability for a product."""
    try:
        async with _get_conn() as conn:
            rows = await conn.fetch(
                "SELECT SUM(quantity) AS total_qty, SUM(reserved) AS total_reserved, "
                "COUNT(DISTINCT warehouse) AS num_warehouses "
                "FROM inventory WHERE product_id = $1",
                int(product_id),
            )
            if rows and rows[0]["total_qty"] is not None:
                total = int(rows[0]["total_qty"] or 0)
                reserved = int(rows[0]["total_reserved"] or 0)
                return {
                    "product_id": product_id,
                    "in_stock": (total - reserved) > 0,
                    "quantity": total,
                    "available": total - reserved,
                    "warehouses": int(rows[0]["num_warehouses"]),
                }
            return {"product_id": product_id, "in_stock": False, "quantity": 0, "message": "Product not found in inventory"}
    except Exception as e:
        logger.error(f"check_stock error: {e}")
        return {"product_id": product_id, "in_stock": None, "message": f"Error checking stock: {str(e)}"}


async def get_order_status(order_id: str) -> Optional[Dict]:
    """Get status and details of a specific order."""
    try:
        async with _get_conn() as conn:
            rows = await conn.fetch(
                "SELECT order_id, user_id, status, num_of_item, "
                "created_at, shipped_at, delivered_at, returned_at "
                "FROM orders WHERE order_id = $1 LIMIT 1",
                int(order_id),
            )
            return dict(rows[0]) if rows else None
    except Exception as e:
        logger.error(f"get_order_status error: {e}")
        return None


async def get_customer_orders(identifier: str, limit: int = 5) -> List[Dict]:
    """Get recent orders for a customer by email."""
    try:
        async with _get_conn() as conn:
            rows = await conn.fetch(
                "SELECT o.order_id, o.status, o.num_of_item, "
                "o.created_at, o.shipped_at, o.delivered_at, o.returned_at, "
                "u.email AS customer_email, u.first_name AS customer_name "
                "FROM orders o JOIN users u ON o.user_id = u.id "
                "WHERE LOWER(u.email) = $1 "
                "ORDER BY o.created_at DESC NULLS LAST LIMIT $2",
                identifier.lower(), limit,
            )
            return [dict(r) for r in rows]
    except Exception as e:
        logger.error(f"get_customer_orders error: {e}")
        return []


async def get_categories() -> List[str]:
    """Return distinct product categories. Cached with TTL."""
    cached = await _cache.get("categories")
    if cached is not None:
        return cached

    try:
        async with _get_conn() as conn:
            rows = await conn.fetch(
                "SELECT DISTINCT category FROM products "
                "WHERE category IS NOT NULL ORDER BY category"
            )
            result = [r["category"] for r in rows]
            await _cache.set("categories", result)
            return result
    except Exception as e:
        logger.error(f"get_categories error: {e}")
        return []


async def get_recommendations(
    category: Optional[str] = None,
    budget: Optional[float] = None,
    limit: int = 3,
) -> List[Dict]:
    """Get product recommendations. Cached with TTL."""
    cache_key = f"recommendations:{category or ''}:{budget or ''}:{limit}"
    cached = await _cache.get(cache_key)
    if cached is not None:
        return cached

    try:
        async with _get_conn() as conn:
            conds: List[str] = []
            params: List[Any] = []
            i = 1
            if category:
                conds.append(f"LOWER(category) LIKE ${i}")
                params.append(f"%{category.lower()}%")
                i += 1
            if budget is not None:
                conds.append(f"retail_price <= ${i}")
                params.append(budget)
                i += 1

            where = f"WHERE {' AND '.join(conds)}" if conds else ""
            rows = await conn.fetch(
                f"SELECT id, name, retail_price, category, brand, department "
                f"FROM products {where} ORDER BY id LIMIT {limit}",
                *params,
            )
            result = [dict(r) for r in rows]
            await _cache.set(cache_key, result)
            return result
    except Exception as e:
        logger.error(f"get_recommendations error: {e}")
        return []


# ── User & Order functions ──────────────────────────────────────────────────

async def get_user_by_email(email: str) -> Optional[Dict]:
    """Lookup a user by email."""
    try:
        async with _get_conn() as conn:
            rows = await conn.fetch(
                "SELECT id, first_name, last_name, email FROM users "
                "WHERE LOWER(email) = $1 LIMIT 1",
                email.lower(),
            )
            return dict(rows[0]) if rows else None
    except Exception as e:
        logger.error(f"get_user_by_email error: {e}")
        return None


async def get_or_create_user(email: str) -> Optional[Dict]:
    """Lookup a user by email. If not found, auto-create."""
    user = await get_user_by_email(email)
    if user:
        return user
    try:
        async with _get_conn() as conn:
            prefix = email.split("@")[0].replace(".", " ").replace("_", " ").replace("-", " ")
            name_part = re.sub(r'\d+$', '', prefix).strip()
            parts = name_part.split()
            first_name = parts[0].capitalize() if parts else "Customer"
            last_name = parts[1].capitalize() if len(parts) > 1 else ""

            rows = await conn.fetch("SELECT COALESCE(MAX(id), 0) + 1 AS next_id FROM users")
            next_id = int(rows[0]["next_id"])

            await conn.execute(
                "INSERT INTO users (id, first_name, last_name, email, age, gender, city, country, created_at) "
                "VALUES ($1, $2, $3, $4, 0, 'U', 'Unknown', 'India', NOW())",
                next_id, first_name, last_name, email.lower(),
            )
            logger.info(f"Auto-created user {next_id} for email {email}")
            return {"id": next_id, "first_name": first_name, "last_name": last_name, "email": email.lower()}
    except Exception as e:
        logger.error(f"get_or_create_user error: {e}")
        return None


async def place_order(user_id: int, items: List[Dict]) -> Dict:
    """Place an order transactionally."""
    try:
        async with _get_conn() as conn:
            async with conn.transaction():
                for item in items:
                    pid = int(item["product_id"])
                    qty = int(item["quantity"])
                    rows = await conn.fetch(
                        "SELECT COALESCE(SUM(quantity - reserved), 0) AS available "
                        "FROM inventory WHERE product_id = $1", pid,
                    )
                    available = int(rows[0]["available"]) if rows else 0
                    if available < qty:
                        return {"error": f"Insufficient stock for product {pid}. Available: {available}, requested: {qty}"}

                rows = await conn.fetch("SELECT COALESCE(MAX(order_id), 0) + 1 AS next_id FROM orders")
                order_id = int(rows[0]["next_id"])
                total_items = sum(int(item["quantity"]) for item in items)

                await conn.execute(
                    "INSERT INTO orders (order_id, user_id, status, payment_mode, payment_status, "
                    "dispatch_tat, estimated_delivery, created_at, num_of_item) "
                    "VALUES ($1, $2, 'Processing', 'PREPAID', 'Confirmed', "
                    "NOW() + INTERVAL '3 days', NOW() + INTERVAL '7 days', NOW(), $3)",
                    order_id, user_id, total_items,
                )

                # Get next order_items id (id is plain int8, not serial)
                item_id_rows = await conn.fetch("SELECT COALESCE(MAX(id), 0) AS max_id FROM order_items")
                next_item_id = int(item_id_rows[0]["max_id"]) + 1

                for item in items:
                    pid = int(item["product_id"])
                    qty = int(item["quantity"])
                    price_rows = await conn.fetch(
                        "SELECT retail_price FROM products WHERE id = $1", pid,
                    )
                    sale_price = float(price_rows[0]["retail_price"]) if price_rows else 0.0

                    for _ in range(qty):
                        await conn.execute(
                            "INSERT INTO order_items (id, order_id, user_id, product_id, sale_price, "
                            "status, product_status, product_type, created_at) "
                            "VALUES ($1, $2, $3, $4, $5, 'Processing', 'CONFIRMED', 'physical', NOW())",
                            next_item_id, order_id, user_id, pid, sale_price,
                        )
                        next_item_id += 1

                    # Reserve inventory
                    wh_rows = await conn.fetch(
                        "SELECT id, quantity - reserved AS available FROM inventory "
                        "WHERE product_id = $1 AND quantity - reserved > 0 ORDER BY quantity - reserved DESC",
                        pid,
                    )
                    remaining = qty
                    for wh in wh_rows:
                        if remaining <= 0:
                            break
                        reserve_amt = min(remaining, int(wh["available"]))
                        await conn.execute(
                            "UPDATE inventory SET reserved = reserved + $1, updated_at = NOW() WHERE id = $2",
                            reserve_amt, wh["id"],
                        )
                        remaining -= reserve_amt

                return {"order_id": order_id, "status": "processing", "items_count": total_items}
    except Exception as e:
        logger.error(f"place_order error: {e}")
        return {"error": f"Failed to place order: {str(e)}"}


async def process_return(order_id: int, user_id: int) -> Dict:
    """Process a return for a delivered order."""
    try:
        async with _get_conn() as conn:
            async with conn.transaction():
                rows = await conn.fetch(
                    "SELECT order_id, status, user_id FROM orders WHERE order_id = $1 LIMIT 1",
                    order_id,
                )
                if not rows:
                    return {"error": f"Order {order_id} not found."}
                order = dict(rows[0])
                if order["user_id"] != user_id:
                    return {"error": "This order does not belong to the specified customer."}
                if order["status"].lower() not in ("delivered", "complete"):
                    return {"error": f"Order {order_id} cannot be returned. Current status: {order['status']}. Only delivered/completed orders can be returned."}

                await conn.execute(
                    "UPDATE orders SET status = 'Returned', returned_at = NOW() WHERE order_id = $1",
                    order_id,
                )
                await conn.execute(
                    "UPDATE order_items SET status = 'Returned' WHERE order_id = $1",
                    order_id,
                )

                item_rows = await conn.fetch(
                    "SELECT product_id, COUNT(*) AS qty FROM order_items WHERE order_id = $1 GROUP BY product_id",
                    order_id,
                )
                for item in item_rows:
                    pid = item["product_id"]
                    qty = int(item["qty"])
                    wh_rows = await conn.fetch(
                        "SELECT id, reserved FROM inventory WHERE product_id = $1 AND reserved > 0 ORDER BY reserved DESC",
                        pid,
                    )
                    remaining = qty
                    for wh in wh_rows:
                        if remaining <= 0:
                            break
                        release_amt = min(remaining, int(wh["reserved"]))
                        await conn.execute(
                            "UPDATE inventory SET reserved = reserved - $1, updated_at = NOW() WHERE id = $2",
                            release_amt, wh["id"],
                        )
                        remaining -= release_amt

                return {"order_id": order_id, "status": "returned", "message": "Return processed successfully."}
    except Exception as e:
        logger.error(f"process_return error: {e}")
        return {"error": f"Failed to process return: {str(e)}"}


# ── SOP-related queries ──────────────────────────────────────────────────────

async def get_order_full_details(order_id: str) -> Optional[Dict]:
    """Fetch order with SOP decision columns."""
    try:
        async with _get_conn() as conn:
            rows = await conn.fetch(
                "SELECT order_id, user_id, status, num_of_item, created_at, "
                "shipped_at, delivered_at, returned_at, "
                "payment_mode, payment_status, dispatch_tat, estimated_delivery "
                "FROM orders WHERE order_id = $1 LIMIT 1",
                int(order_id),
            )
            return dict(rows[0]) if rows else None
    except Exception as e:
        logger.error(f"get_order_full_details error: {e}")
        return None


async def get_order_items_details(order_id: str) -> List[Dict]:
    """Fetch order items with SOP columns and product names."""
    try:
        async with _get_conn() as conn:
            rows = await conn.fetch(
                "SELECT oi.id, oi.product_id, oi.status, oi.sale_price, "
                "oi.product_status, oi.cancel_reason, oi.product_type, "
                "oi.refund_amount, oi.refund_mode, "
                "p.name AS product_name, "
                "COUNT(*) OVER (PARTITION BY oi.product_id) AS quantity "
                "FROM order_items oi "
                "LEFT JOIN products p ON oi.product_id = p.id "
                "WHERE oi.order_id = $1 ORDER BY oi.id",
                int(order_id),
            )
            if not rows:
                return []
            seen = {}
            for r in rows:
                pid = r["product_id"]
                if pid not in seen:
                    d = dict(r)
                    d["quantity"] = int(r["quantity"])
                    seen[pid] = d
            return list(seen.values())
    except Exception as e:
        logger.error(f"get_order_items_details error: {e}")
        return []


async def get_complaint_for_order(order_id: str) -> Optional[Dict]:
    """Fetch the latest open complaint for an order."""
    try:
        async with _get_conn() as conn:
            rows = await conn.fetch(
                "SELECT id, order_id, user_id, complaint_type, created_at, "
                "resolved_at, worked_upon_count, contact_count_7d "
                "FROM complaints "
                "WHERE order_id = $1 AND resolved_at IS NULL "
                "ORDER BY created_at DESC LIMIT 1",
                int(order_id),
            )
            return dict(rows[0]) if rows else None
    except Exception as e:
        logger.error(f"get_complaint_for_order error: {e}")
        return None


# ── Customer list & profile (for UI) ──────────────────────────────────────

async def get_customers_list(search: str = "", limit: int = 30) -> List[Dict]:
    """Search customers for the selection UI. Returns top matches by order count."""
    try:
        async with _get_conn() as conn:
            if search:
                rows = await conn.fetch(
                    "SELECT u.id, u.first_name, u.last_name, u.email, u.city, u.gender, "
                    "u.is_club_user, COUNT(o.order_id)::int AS order_count "
                    "FROM users u LEFT JOIN orders o ON u.id = o.user_id "
                    "WHERE LOWER(u.first_name) LIKE $1 OR LOWER(u.last_name) LIKE $1 "
                    "OR LOWER(u.email) LIKE $1 OR LOWER(u.city) LIKE $1 "
                    "GROUP BY u.id "
                    "HAVING COUNT(o.order_id) > 0 "
                    "ORDER BY order_count DESC, u.first_name LIMIT $2",
                    f"%{search.lower()}%", limit,
                )
            else:
                rows = await conn.fetch(
                    "SELECT u.id, u.first_name, u.last_name, u.email, u.city, u.gender, "
                    "u.is_club_user, COUNT(o.order_id)::int AS order_count "
                    "FROM users u LEFT JOIN orders o ON u.id = o.user_id "
                    "GROUP BY u.id "
                    "HAVING COUNT(o.order_id) > 0 "
                    "ORDER BY order_count DESC, u.first_name LIMIT $1",
                    limit,
                )
            return [dict(r) for r in rows]
    except Exception as e:
        logger.error(f"get_customers_list error: {e}")
        return []


async def get_customer_profile(email: str) -> Optional[Dict]:
    """Get full customer profile with order history."""
    try:
        async with _get_conn() as conn:
            u_row = await conn.fetchrow(
                "SELECT id, first_name, last_name, email, age, gender, city, country, "
                "is_club_user, created_at FROM users WHERE LOWER(email) = $1",
                email.lower(),
            )
            if not u_row:
                return None
            customer = dict(u_row)

            orders = await conn.fetch(
                "SELECT o.order_id, o.status, o.num_of_item, o.payment_mode, "
                "o.created_at, o.shipped_at, o.delivered_at, o.returned_at "
                "FROM orders o WHERE o.user_id = $1 "
                "ORDER BY o.created_at DESC NULLS LAST LIMIT 20",
                customer["id"],
            )
            customer["orders"] = [dict(o) for o in orders]

            stats = await conn.fetchrow(
                "SELECT COUNT(*) as total_orders, "
                "COUNT(*) FILTER (WHERE LOWER(status) IN ('delivered', 'complete')) as delivered, "
                "COUNT(*) FILTER (WHERE LOWER(status) = 'processing') as pending, "
                "COUNT(*) FILTER (WHERE LOWER(status) = 'returned') as returned "
                "FROM orders WHERE user_id = $1",
                customer["id"],
            )
            if stats:
                customer["stats"] = dict(stats)

            return customer
    except Exception as e:
        logger.error(f"get_customer_profile error: {e}")
        return None


# ── Health check ─────────────────────────────────────────────────────────────

_health_cache: Dict[str, Any] = {"ok": None, "ts": 0.0}

async def check_health() -> bool:
    """DB health check with 5-second result cache to avoid probe storms."""
    if not DB_AVAILABLE:
        return False
    now = time.monotonic()
    if _health_cache["ok"] is not None and now - _health_cache["ts"] < 5.0:
        return _health_cache["ok"]
    try:
        async with _get_conn() as conn:
            await conn.execute("SELECT 1")
        _health_cache.update(ok=True, ts=now)
        return True
    except Exception as e:
        logger.error(f"DB health check failed: {e}")
        _health_cache.update(ok=False, ts=now)
        return False


# ── Shutdown ─────────────────────────────────────────────────────────────────

async def close_db() -> None:
    """Release pooled connections and the Cloud SQL connector."""
    global _connector, _conn_pool
    if _conn_pool:
        while True:
            try:
                conn = _conn_pool.get_nowait()
                await conn.close()
            except asyncio.QueueEmpty:
                break
            except Exception:
                pass
        _conn_pool = None
    if _connector:
        await _connector.close()
        _connector = None
