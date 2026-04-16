"""
Unified cache layer with Valkey (Memorystore) and in-memory backends.

When VALKEY_HOST is set, uses GCP Memorystore for Redis/Valkey so cache
is shared across all pods. Falls back to a bounded in-memory LRU cache
for local development or when Valkey is unavailable.
"""
import json
import os
import time
from collections import OrderedDict
from typing import Any, Optional

from loguru import logger

# ── Constants ────────────────────────────────────────────────────────────────
DEFAULT_TTL = 300          # 5 minutes
CACHE_MAX_SIZE = 500       # in-memory fallback max entries
CACHE_KEY_PREFIX = "fc:"   # namespace prefix to avoid collisions

# ── Valkey / Redis async client ──────────────────────────────────────────────
_valkey_available = False
try:
    import redis.asyncio as aioredis
    _valkey_available = True
except ImportError:
    logger.info("redis-py not installed — using in-memory cache only")

VALKEY_HOST = os.getenv("VALKEY_HOST", "")
VALKEY_PORT = int(os.getenv("VALKEY_PORT", "6379"))
VALKEY_AUTH = os.getenv("VALKEY_AUTH", "")
VALKEY_DB = int(os.getenv("VALKEY_DB", "0"))


# ── In-memory fallback ──────────────────────────────────────────────────────

class BoundedTTLCache:
    """LRU cache with TTL expiry and bounded size. Single-process only."""

    def __init__(self, maxsize: int = CACHE_MAX_SIZE, default_ttl: float = DEFAULT_TTL):
        self._data: OrderedDict = OrderedDict()
        self._maxsize = maxsize
        self._default_ttl = default_ttl

    async def get(self, key: str) -> Optional[Any]:
        entry = self._data.get(key)
        if entry is None:
            return None
        value, expires_at = entry
        if time.monotonic() < expires_at:
            self._data.move_to_end(key)
            return value
        del self._data[key]
        return None

    async def set(self, key: str, value: Any, ttl: float = None) -> None:
        if key in self._data:
            del self._data[key]
        elif len(self._data) >= self._maxsize:
            self._data.popitem(last=False)  # evict oldest
        self._data[key] = (value, time.monotonic() + (ttl or self._default_ttl))

    async def delete(self, key: str) -> None:
        self._data.pop(key, None)

    async def close(self) -> None:
        pass


# ── Valkey-backed cache ─────────────────────────────────────────────────────

class ValkeyCache:
    """Cache backed by GCP Memorystore for Redis/Valkey. Shared across all pods."""

    def __init__(self):
        kwargs = {
            "host": VALKEY_HOST,
            "port": VALKEY_PORT,
            "db": VALKEY_DB,
            "decode_responses": True,
            "socket_connect_timeout": 5,
            "socket_timeout": 3,
            "retry_on_timeout": True,
            "health_check_interval": 30,
        }
        if VALKEY_AUTH:
            kwargs["password"] = VALKEY_AUTH

        self._pool = aioredis.ConnectionPool(**kwargs)
        self._client = aioredis.Redis(connection_pool=self._pool)
        self._default_ttl = DEFAULT_TTL
        logger.info(f"ValkeyCache connecting to {VALKEY_HOST}:{VALKEY_PORT}")

    async def get(self, key: str) -> Optional[Any]:
        try:
            raw = await self._client.get(f"{CACHE_KEY_PREFIX}{key}")
            if raw is None:
                return None
            return json.loads(raw)
        except Exception as e:
            logger.warning(f"Valkey GET failed for {key}: {e}")
            return None

    async def set(self, key: str, value: Any, ttl: float = None) -> None:
        try:
            ex = int(ttl or self._default_ttl)
            await self._client.set(
                f"{CACHE_KEY_PREFIX}{key}",
                json.dumps(value, default=str),
                ex=ex,
            )
        except Exception as e:
            logger.warning(f"Valkey SET failed for {key}: {e}")

    async def delete(self, key: str) -> None:
        try:
            await self._client.delete(f"{CACHE_KEY_PREFIX}{key}")
        except Exception as e:
            logger.warning(f"Valkey DELETE failed for {key}: {e}")

    async def close(self) -> None:
        try:
            await self._pool.disconnect()
        except Exception:
            pass


# ── Session storage (for multi-pod auth) ────────────────────────────────────

SESSION_KEY_PREFIX = "fc:session:"


class ValkeySessionStore:
    """Session token storage backed by Redis/Valkey. Shared across pods."""

    def __init__(self, client, ttl: int = 86400):
        self._client = client
        self._ttl = ttl

    async def create(self, token: str) -> None:
        try:
            await self._client.set(f"{SESSION_KEY_PREFIX}{token}", "1", ex=self._ttl)
        except Exception as e:
            logger.warning(f"Session create failed: {e}")

    async def verify(self, token: str) -> bool:
        if not token:
            return False
        try:
            return bool(await self._client.exists(f"{SESSION_KEY_PREFIX}{token}"))
        except Exception as e:
            logger.warning(f"Session verify failed: {e}")
            return False

    async def revoke(self, token: str) -> None:
        try:
            await self._client.delete(f"{SESSION_KEY_PREFIX}{token}")
        except Exception as e:
            logger.warning(f"Session revoke failed: {e}")


class InMemorySessionStore:
    """Fallback session store for single-pod / local dev."""

    def __init__(self, ttl: int = 86400):
        self._sessions: dict[str, float] = {}
        self._ttl = ttl

    async def create(self, token: str) -> None:
        self._sessions[token] = time.monotonic()
        if len(self._sessions) % 50 == 0:
            self._sweep()

    async def verify(self, token: str) -> bool:
        if not token or token not in self._sessions:
            return False
        if time.monotonic() - self._sessions[token] > self._ttl:
            self._sessions.pop(token, None)
            return False
        return True

    async def revoke(self, token: str) -> None:
        self._sessions.pop(token, None)

    def _sweep(self) -> None:
        now = time.monotonic()
        expired = [t for t, ts in self._sessions.items() if now - ts > self._ttl]
        for t in expired:
            self._sessions.pop(t, None)


# ── Factory ──────────────────────────────────────────────────────────────────

_cache_instance = None
_session_store_instance = None


def get_cache():
    """Get the cache singleton. Uses Valkey if available, else in-memory."""
    global _cache_instance
    if _cache_instance is not None:
        return _cache_instance

    if _valkey_available and VALKEY_HOST:
        try:
            _cache_instance = ValkeyCache()
            logger.info("Using ValkeyCache (GCP Memorystore)")
        except Exception as e:
            logger.warning(f"Failed to init ValkeyCache, falling back to in-memory: {e}")
            _cache_instance = BoundedTTLCache()
    else:
        if not VALKEY_HOST:
            logger.info("VALKEY_HOST not set — using in-memory cache")
        _cache_instance = BoundedTTLCache()

    return _cache_instance


def get_session_store():
    """Get the session store singleton. Uses Valkey if available, else in-memory."""
    global _session_store_instance
    if _session_store_instance is not None:
        return _session_store_instance

    if _valkey_available and VALKEY_HOST:
        try:
            cache = get_cache()
            if isinstance(cache, ValkeyCache):
                _session_store_instance = ValkeySessionStore(cache._client)
                logger.info("Using ValkeySessionStore (shared across pods)")
            else:
                _session_store_instance = InMemorySessionStore()
        except Exception as e:
            logger.warning(f"Failed to init ValkeySessionStore: {e}")
            _session_store_instance = InMemorySessionStore()
    else:
        _session_store_instance = InMemorySessionStore()

    return _session_store_instance
