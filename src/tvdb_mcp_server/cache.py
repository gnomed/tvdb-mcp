"""Simple in-memory TTL cache for TVDB API responses.

Designed for a low-traffic single-user service. Entries expire after a fixed
TTL (default 12 hours). A background task periodically sweeps expired entries
so they don't linger indefinitely after their TTL passes.

The cache supports a configurable maximum size in bytes. When the size limit
is exceeded, expired entries are evicted first, then the least recently used
entries until the cache is back under the limit.
"""

import asyncio
import json
import logging
import time
from collections import OrderedDict
from typing import Any

_logger = logging.getLogger(__name__)

DEFAULT_TTL = 43200  # 12 hours
DEFAULT_CLEANUP_INTERVAL = 3600  # 1 hour
DEFAULT_MAX_SIZE_BYTES = 250 * 1024 * 1024  # 250 MB


class TtlCache:
    """In-memory cache with TTL, periodic cleanup, and optional size limit.

    Not thread-safe (designed for single-user asyncio usage). Entries expire
    after the configured TTL. A background task periodically sweeps expired
    entries. When the cache exceeds max_size_bytes, expired entries are
    evicted first, then the least recently used entries.

    Uses OrderedDict for O(1) LRU eviction.

    Args:
        ttl: Time-to-live in seconds. Defaults to 43200 (12 hours).
        cleanup_interval: How often to sweep expired entries, in seconds.
            Defaults to 3600 (1 hour).
        max_size_bytes: Maximum cache size in bytes. When exceeded, LRU entries
            are evicted. Defaults to 250 MB.
    """

    def __init__(
        self,
        ttl: int = DEFAULT_TTL,
        cleanup_interval: int = DEFAULT_CLEANUP_INTERVAL,
        max_size_bytes: int = DEFAULT_MAX_SIZE_BYTES,
    ) -> None:
        self._ttl = ttl
        self._cleanup_interval = cleanup_interval
        self._max_size_bytes = max_size_bytes
        # OrderedDict: key -> (timestamp, value, size)
        # Most recently accessed items are moved to the end.
        self._entries: OrderedDict[str, tuple[float, Any, int]] = OrderedDict()
        self._current_size = 0
        self._cleanup_task: asyncio.Task | None = None
        self._running = False

    def configure(
        self,
        ttl: int | None = None,
        cleanup_interval: int | None = None,
        max_size_bytes: int | None = None,
    ) -> None:
        """Reconfigure the cache at runtime.

        Args:
            ttl: New TTL in seconds.
            cleanup_interval: New cleanup interval in seconds.
            max_size_bytes: New maximum size in bytes.
        """
        if ttl is not None:
            self._ttl = ttl
        if cleanup_interval is not None:
            self._cleanup_interval = cleanup_interval
        if max_size_bytes is not None:
            self._max_size_bytes = max_size_bytes
        _logger.info(
            "Cache reconfigured: ttl=%ds, cleanup_interval=%ds, max_size_bytes=%d",
            self._ttl,
            self._cleanup_interval,
            self._max_size_bytes,
        )

    async def start(self) -> None:
        """Start the background cleanup task."""
        if self._running:
            return
        self._running = True
        self._cleanup_task = asyncio.create_task(self._cleanup_loop())
        _logger.info(
            "Cache cleanup task started (interval=%ds, ttl=%ds, max_size=%dMB)",
            self._cleanup_interval,
            self._ttl,
            self._max_size_bytes // (1024 * 1024),
        )

    async def stop(self) -> None:
        """Stop the background cleanup task."""
        if not self._running:
            return
        self._running = False
        if self._cleanup_task is not None:
            self._cleanup_task.cancel()
            try:
                await self._cleanup_task
            except asyncio.CancelledError:
                pass
            self._cleanup_task = None
        _logger.info("Cache cleanup task stopped")

    def get(self, key: str) -> Any | None:
        """Retrieve a cached value, or None if missing or expired."""
        entry = self._entries.get(key)
        if entry is None:
            return None
        timestamp, value, size = entry
        if time.time() - timestamp > self._ttl:
            # Expired — remove and report miss
            self._remove(key, size)
            return None
        # Move to end (most recently used)
        self._entries.move_to_end(key)
        return value

    def set(self, key: str, value: Any) -> None:
        """Store a value in the cache, evicting old entries if needed."""
        size = self._estimate_size(value)

        # If replacing an existing key, subtract its old size first
        existing = self._entries.get(key)
        if existing is not None:
            self._remove(key, existing[2])

        # Check if we need to evict to make room
        if self._current_size + size > self._max_size_bytes:
            self._evict_to_fit(size)

        self._entries[key] = (time.time(), value, size)
        self._entries.move_to_end(key)
        self._current_size += size

    def _remove(self, key: str, size: int) -> None:
        """Remove an entry and update size tracking."""
        if key in self._entries:
            del self._entries[key]
            self._current_size -= size

    def _estimate_size(self, value: Any) -> int:
        """Estimate the memory size of a cached value.

        For JSON-serializable data, estimate using the serialized JSON size.
        For other types, fall back to sys.getsizeof.
        """
        try:
            serialized = json.dumps(value)
            return len(serialized.encode("utf-8"))
        except (TypeError, ValueError):
            import sys

            return sys.getsizeof(value)

    def _evict_to_fit(self, needed: int) -> None:
        """Evict entries until there's room for 'needed' bytes.

        Strategy:
        1. First, evict expired entries.
        2. Then, evict least recently used entries (front of OrderedDict).
        """
        target_size = self._current_size + needed - self._max_size_bytes

        # First pass: evict expired entries
        now = time.time()
        expired_keys = [
            (key, size) for key, (timestamp, _value, size) in self._entries.items() if now - timestamp > self._ttl
        ]
        for key, size in expired_keys:
            self._remove(key, size)
            target_size -= size
            if target_size <= 0:
                return

        if target_size <= 0:
            return

        # Second pass: evict LRU entries (oldest access at front)
        evicted = 0
        while target_size > 0 and self._entries:
            key = next(iter(self._entries))
            _, value, size = self._entries[key]
            self._remove(key, size)
            target_size -= size
            evicted += 1

        if evicted > 0:
            _logger.info(
                "Cache eviction: removed %d LRU entries to fit new entry (needed %d bytes, freed %d bytes)",
                evicted,
                needed,
                self._current_size + needed - target_size,
            )

    def clear(self) -> None:
        """Clear all cached entries."""
        self._entries.clear()
        self._current_size = 0
        _logger.info("Cache cleared")

    def size(self) -> int:
        """Return the number of entries in the cache."""
        return len(self._entries)

    def byte_size(self) -> int:
        """Return the approximate byte size of all cached entries."""
        return self._current_size

    async def _cleanup_loop(self) -> None:
        """Periodically sweep expired entries."""
        while self._running:
            try:
                await asyncio.sleep(self._cleanup_interval)
                self._sweep()
            except asyncio.CancelledError:
                break
            except Exception:
                _logger.exception("Error during cache cleanup sweep")

    def _sweep(self) -> None:
        """Remove all expired entries."""
        now = time.time()
        expired_keys = [
            (key, size) for key, (timestamp, _value, size) in self._entries.items() if now - timestamp > self._ttl
        ]
        for key, size in expired_keys:
            self._remove(key, size)
        if expired_keys:
            _logger.info("Cache sweep: removed %d expired entries", len(expired_keys))


# Module-level singleton
tvdb_cache = TtlCache()
