"""
ForestWatch — Thread-Safe TTL Cache for GEE Map IDs & Hot PNG Tiles (Task T1)

Eliminates redundant GEE ``getMapId()`` calls during map pans/zooms by:
1. Caching ``getMapId`` tokens with a 45-minute TTL (GEE tokens expire in ~1-2 hours).
2. Serializing concurrent cache-miss ``getMapId()`` calls per layer/params key
   (single-flight) so 20-50 simultaneous tile requests trigger only one GEE call.
3. Optionally caching rendered PNG tile bytes in a size-bounded LRU+TTL cache.

Runs in: Local (in-memory backend cache; no direct GEE dependency).
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Callable, Dict, Generic, Hashable, Optional, Tuple, TypeVar

K = TypeVar("K", bound=Hashable)
V = TypeVar("V")

DEFAULT_MAP_ID_TTL_SECONDS = 45 * 60  # 45 minutes
DEFAULT_TILE_TTL_SECONDS = 60 * 60    # 60 minutes


@dataclass
class _CacheEntry(Generic[V]):
    value: V
    expires_at: float
    size_bytes: int = 0


class TTLCache(Generic[K, V]):
    """Thread-safe bounded LRU cache with per-entry monotonic TTL and single-flight loader."""

    def __init__(
        self,
        max_entries: int = 1024,
        default_ttl_seconds: float = DEFAULT_MAP_ID_TTL_SECONDS,
        max_bytes: Optional[int] = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_entries <= 0:
            raise ValueError("max_entries must be positive")
        if default_ttl_seconds <= 0:
            raise ValueError("default_ttl_seconds must be positive")

        self.max_entries = max_entries
        self.default_ttl_seconds = float(default_ttl_seconds)
        self.max_bytes = max_bytes
        self._clock = clock

        self._lock = threading.RLock()
        self._entries: OrderedDict[K, _CacheEntry[V]] = OrderedDict()
        self._inflight_locks: Dict[K, threading.Lock] = {}
        self._inflight_waiters: Dict[K, int] = {}
        self._total_bytes = 0

        self._hits = 0
        self._misses = 0
        self._evictions = 0
        self._expirations = 0

    def _is_expired(self, entry: _CacheEntry[V], now: float) -> bool:
        return now >= entry.expires_at

    def _remove_key_locked(self, key: K) -> None:
        removed = self._entries.pop(key, None)
        if removed is not None:
            self._total_bytes = max(0, self._total_bytes - removed.size_bytes)

    def _evict_if_needed_locked(self) -> None:
        while len(self._entries) > self.max_entries or (
            self.max_bytes is not None
            and self._total_bytes > self.max_bytes
            and len(self._entries) > 0
        ):
            _, removed = self._entries.popitem(last=False)
            self._total_bytes = max(0, self._total_bytes - removed.size_bytes)
            self._evictions += 1

    def get(self, key: K) -> Optional[V]:
        """Return cached value if present and unexpired, else None."""
        now = self._clock()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                self._misses += 1
                return None
            if self._is_expired(entry, now):
                self._remove_key_locked(key)
                self._expirations += 1
                self._misses += 1
                return None
            self._entries.move_to_end(key)
            self._hits += 1
            return entry.value

    def set(
        self,
        key: K,
        value: V,
        ttl_seconds: Optional[float] = None,
        size_bytes: int = 0,
    ) -> V:
        """Store value with optional custom TTL and byte size accounting."""
        ttl = self.default_ttl_seconds if ttl_seconds is None else float(ttl_seconds)
        if ttl <= 0:
            raise ValueError("ttl_seconds must be positive")
        expires_at = self._clock() + ttl
        with self._lock:
            if key in self._entries:
                self._remove_key_locked(key)
            self._entries[key] = _CacheEntry(
                value=value, expires_at=expires_at, size_bytes=max(0, size_bytes)
            )
            self._total_bytes += max(0, size_bytes)
            self._entries.move_to_end(key)
            self._evict_if_needed_locked()
        return value

    def get_or_set(
        self,
        key: K,
        factory: Callable[[], V],
        ttl_seconds: Optional[float] = None,
        size_fn: Optional[Callable[[V], int]] = None,
    ) -> V:
        """Return cached value or invoke factory once per key across concurrent threads."""
        cached = self.get(key)
        if cached is not None:
            return cached

        with self._lock:
            key_lock = self._inflight_locks.get(key)
            if key_lock is None:
                key_lock = threading.Lock()
                self._inflight_locks[key] = key_lock
            self._inflight_waiters[key] = self._inflight_waiters.get(key, 0) + 1

        try:
            with key_lock:
                # Double-check after acquiring per-key lock; another thread may have populated it.
                now = self._clock()
                with self._lock:
                    entry = self._entries.get(key)
                    if entry is not None and not self._is_expired(entry, now):
                        self._entries.move_to_end(key)
                        self._hits += 1
                        return entry.value

                value = factory()
                size_bytes = size_fn(value) if size_fn is not None else 0
                return self.set(key, value, ttl_seconds=ttl_seconds, size_bytes=size_bytes)
        finally:
            with self._lock:
                remaining = self._inflight_waiters.get(key, 0) - 1
                if remaining <= 0:
                    self._inflight_waiters.pop(key, None)
                    if self._inflight_locks.get(key) is key_lock:
                        self._inflight_locks.pop(key, None)
                else:
                    self._inflight_waiters[key] = remaining

    def invalidate(self, key: K) -> bool:
        """Remove a single key from the cache. Returns True if it existed."""
        with self._lock:
            existed = key in self._entries
            self._remove_key_locked(key)
            return existed

    def purge_expired(self) -> int:
        """Remove all expired entries and return count purged."""
        now = self._clock()
        purged = 0
        with self._lock:
            expired_keys = [
                k for k, entry in self._entries.items() if self._is_expired(entry, now)
            ]
            for k in expired_keys:
                self._remove_key_locked(k)
                self._expirations += 1
                purged += 1
        return purged

    def clear(self) -> None:
        """Clear all entries and reset byte count."""
        with self._lock:
            self._entries.clear()
            self._total_bytes = 0

    def stats(self) -> Dict[str, Any]:
        """Return cache utilization and hit/miss counters."""
        with self._lock:
            total_requests = self._hits + self._misses
            hit_rate = (self._hits / total_requests) if total_requests > 0 else 0.0
            return {
                "size": len(self._entries),
                "max_entries": self.max_entries,
                "total_bytes": self._total_bytes,
                "max_bytes": self.max_bytes,
                "ttl_seconds": self.default_ttl_seconds,
                "hits": self._hits,
                "misses": self._misses,
                "expirations": self._expirations,
                "evictions": self._evictions,
                "hit_rate": round(hit_rate, 4),
            }

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

    def __contains__(self, key: K) -> bool:
        return self.get(key) is not None


class MapIdCache:
    """Specialized TTL cache for Google Earth Engine ``getMapId`` responses."""

    def __init__(
        self,
        ttl_seconds: float = DEFAULT_MAP_ID_TTL_SECONDS,
        max_entries: int = 256,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._cache: TTLCache[Tuple[Any, ...], Dict[str, Any]] = TTLCache(
            max_entries=max_entries,
            default_ttl_seconds=ttl_seconds,
            clock=clock,
        )

    @staticmethod
    def make_key(layer: str, **params: Any) -> Tuple[Any, ...]:
        """Build a canonical hashable cache key for a layer and its query parameters."""
        normalized_params = tuple(sorted((k, str(v)) for k, v in params.items()))
        return (layer, normalized_params)

    @staticmethod
    def _normalize_map_id(raw: Dict[str, Any]) -> Dict[str, Any]:
        mapid = raw["mapid"]
        token = raw.get("token", "")
        tile_fetcher = raw.get("tile_fetcher")
        url_format = getattr(tile_fetcher, "url_format", None)
        if not url_format:
            url_format = (
                f"https://earthengine.googleapis.com/map/{mapid}/{{z}}/{{x}}/{{y}}"
                + (f"?token={token}" if token else "")
            )
        return {
            "mapid": mapid,
            "token": token,
            "tile_url_template": url_format,
        }

    def get_or_create_map_id(
        self,
        layer: str,
        factory: Callable[[], Dict[str, Any]],
        ttl_seconds: Optional[float] = None,
        **params: Any,
    ) -> Dict[str, Any]:
        """Return cached normalized map ID info or invoke ``factory`` once on miss/expiry."""
        key = self.make_key(layer, **params)
        return self._cache.get_or_set(
            key,
            factory=lambda: self._normalize_map_id(factory()),
            ttl_seconds=ttl_seconds,
        )

    @staticmethod
    def format_tile_url(map_info: Dict[str, Any], z: int, x: int, y: int) -> str:
        """Render an XYZ tile URL from cached map ID metadata."""
        return str(map_info["tile_url_template"]).format(z=z, x=x, y=y)

    def invalidate_layer(self, layer: str, **params: Any) -> bool:
        """Invalidate a cached map ID entry."""
        return self._cache.invalidate(self.make_key(layer, **params))

    def clear(self) -> None:
        self._cache.clear()

    def stats(self) -> Dict[str, Any]:
        return self._cache.stats()


class TileByteCache:
    """Bounded LRU + TTL cache for hot PNG tile bytes."""

    def __init__(
        self,
        ttl_seconds: float = DEFAULT_TILE_TTL_SECONDS,
        max_entries: int = 2048,
        max_bytes: int = 128 * 1024 * 1024,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._cache: TTLCache[Tuple[Any, ...], bytes] = TTLCache(
            max_entries=max_entries,
            default_ttl_seconds=ttl_seconds,
            max_bytes=max_bytes,
            clock=clock,
        )

    @staticmethod
    def make_key(layer: str, z: int, x: int, y: int, **params: Any) -> Tuple[Any, ...]:
        normalized_params = tuple(sorted((k, str(v)) for k, v in params.items()))
        return (layer, normalized_params, z, x, y)

    def get_tile(self, layer: str, z: int, x: int, y: int, **params: Any) -> Optional[bytes]:
        return self._cache.get(self.make_key(layer, z, x, y, **params))

    def get_or_set_tile(
        self,
        layer: str,
        z: int,
        x: int,
        y: int,
        factory: Callable[[], bytes],
        ttl_seconds: Optional[float] = None,
        **params: Any,
    ) -> bytes:
        key = self.make_key(layer, z, x, y, **params)
        return self._cache.get_or_set(
            key,
            factory=factory,
            ttl_seconds=ttl_seconds,
            size_fn=len,
        )

    def set_tile(
        self,
        data: bytes,
        layer: str,
        z: int,
        x: int,
        y: int,
        ttl_seconds: Optional[float] = None,
        **params: Any,
    ) -> bytes:
        key = self.make_key(layer, z, x, y, **params)
        return self._cache.set(key, data, ttl_seconds=ttl_seconds, size_bytes=len(data))

    def clear(self) -> None:
        self._cache.clear()

    def stats(self) -> Dict[str, Any]:
        return self._cache.stats()


class TileServerCache:
    """Combined map ID + PNG byte cache facade for the tile server."""

    def __init__(
        self,
        map_id_ttl_seconds: float = DEFAULT_MAP_ID_TTL_SECONDS,
        tile_ttl_seconds: float = DEFAULT_TILE_TTL_SECONDS,
        max_map_ids: int = 256,
        max_tiles: int = 2048,
        max_tile_bytes: int = 128 * 1024 * 1024,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.map_ids = MapIdCache(
            ttl_seconds=map_id_ttl_seconds, max_entries=max_map_ids, clock=clock
        )
        self.tiles = TileByteCache(
            ttl_seconds=tile_ttl_seconds,
            max_entries=max_tiles,
            max_bytes=max_tile_bytes,
            clock=clock,
        )

    def get_or_set_map_id(
        self,
        layer: str,
        factory: Callable[[], Dict[str, Any]],
        ttl_seconds: Optional[float] = None,
        **params: Any,
    ) -> Dict[str, Any]:
        return self.map_ids.get_or_create_map_id(
            layer, factory=factory, ttl_seconds=ttl_seconds, **params
        )

    def get_or_set_tile(
        self,
        layer: str,
        z: int,
        x: int,
        y: int,
        factory: Callable[[], bytes],
        ttl_seconds: Optional[float] = None,
        **params: Any,
    ) -> bytes:
        return self.tiles.get_or_set_tile(
            layer, z, x, y, factory=factory, ttl_seconds=ttl_seconds, **params
        )

    def stats(self) -> Dict[str, Any]:
        return {
            "map_ids": self.map_ids.stats(),
            "tiles": self.tiles.stats(),
        }

    def clear(self) -> None:
        self.map_ids.clear()
        self.tiles.clear()


default_tile_cache = TileServerCache()
