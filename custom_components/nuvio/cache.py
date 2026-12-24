"""Shared in-memory and persistent metadata cache for Nuvio."""

from __future__ import annotations

import time
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import CACHE_STORAGE_KEY, CACHE_STORAGE_VERSION, CACHE_TTL_SECONDS


def make_cache_key(
    content_id: str,
    season: int | None = None,
    episode: int | None = None,
    lang: str = "",
) -> str:
    """Build a normalized cache key for content_id + season + episode + lang."""
    s = "" if season is None else str(season)
    e = "" if episode is None else str(episode)
    return f"{content_id}|{s}|{e}|{lang}"


class MetadataCache:
    """In-memory + disk-backed cache shared across all Nuvio profiles."""

    def __init__(
        self,
        hass: HomeAssistant | None = None,
        ttl_seconds: int = CACHE_TTL_SECONDS,
    ) -> None:
        """Initialize the metadata cache."""
        self._ttl = ttl_seconds
        self._data: dict[str, dict[str, Any]] = {}
        self._dirty = False
        self._store: Store[dict[str, dict[str, Any]]] | None = (
            Store(hass, CACHE_STORAGE_VERSION, CACHE_STORAGE_KEY)
            if hass is not None
            else None
        )

    async def async_load(self) -> None:
        """Load cached metadata from Home Assistant storage."""
        if self._store is None:
            return
        loaded = await self._store.async_load()
        if isinstance(loaded, dict):
            now = time.time()
            self._data = {
                k: v
                for k, v in loaded.items()
                if isinstance(v, dict) and now - float(v.get("ts", 0)) < self._ttl
            }

    def get(
        self,
        content_id: str,
        season: int | None = None,
        episode: int | None = None,
        lang: str = "",
    ) -> dict[str, Any] | None:
        """Return cached entry if present and not expired."""
        key = make_cache_key(content_id, season, episode, lang)
        entry = self._data.get(key)
        if entry is None:
            return None
        if time.time() - float(entry.get("ts", 0)) >= self._ttl:
            self._data.pop(key, None)
            self._dirty = True
            return None
        return entry

    def set(
        self,
        content_id: str,
        value: dict[str, Any],
        season: int | None = None,
        episode: int | None = None,
        lang: str = "",
    ) -> None:
        """Store metadata entry in memory and mark cache dirty."""
        key = make_cache_key(content_id, season, episode, lang)
        self._data[key] = {**value, "ts": time.time()}
        self._dirty = True

    async def async_save_if_dirty(self) -> None:
        """Persist cache to disk if modified."""
        if not self._dirty or self._store is None:
            return
        await self._store.async_save(self._data)
        self._dirty = False
