"""DataUpdateCoordinator for Nuvio Sync & Remote."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
import logging
import time
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import slugify

from .api import CinemetaClient, NuvioApiClient, NuvioApiError, NuvioAuthError, TmdbClient
from .cache import MetadataCache
from .const import (
    CONF_ACCESS_TOKEN,
    CONF_EXPIRES_AT,
    CONF_MAX_ITEMS,
    CONF_REFRESH_TOKEN,
    CONF_SCAN_INTERVAL,
    CONF_TITLE_LANGUAGE,
    DEFAULT_MAX_ITEMS,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_TITLE_LANGUAGE,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

TOKEN_REFRESH_MARGIN_SECONDS = 120


@dataclass(slots=True)
class NuvioProfile:
    """Normalized Nuvio user profile."""

    profile_id: str
    profile_index: int | str
    name: str
    slug: str


@dataclass(slots=True)
class NuvioCoordinatorData:
    """Data snapshot returned by NuvioDataUpdateCoordinator."""

    profiles: list[NuvioProfile]
    items_by_profile: dict[str, list[dict[str, Any]]]


class NuvioDataUpdateCoordinator(DataUpdateCoordinator[NuvioCoordinatorData]):
    """Coordinator that syncs Nuvio profiles, watch progress, and 16:9 thumbnails."""

    config_entry: ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: ConfigEntry,
        api: NuvioApiClient,
        cinemeta: CinemetaClient,
        cache: MetadataCache,
        tmdb: TmdbClient | None = None,
    ) -> None:
        """Initialize the coordinator."""
        scan_interval = int(
            config_entry.options.get(
                CONF_SCAN_INTERVAL,
                config_entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
            )
        )
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{config_entry.entry_id}",
            update_interval=timedelta(seconds=scan_interval),
        )
        self.config_entry = config_entry
        self.api = api
        self.cinemeta = cinemeta
        self.tmdb = tmdb
        self.cache = cache
        self._known_profile_ids: set[str] = set()
        self.active_profile_name: str | None = None
        self.max_items = int(
            config_entry.options.get(
                CONF_MAX_ITEMS,
                config_entry.data.get(CONF_MAX_ITEMS, DEFAULT_MAX_ITEMS),
            )
        )
        self.title_language = str(
            config_entry.options.get(
                CONF_TITLE_LANGUAGE,
                config_entry.data.get(CONF_TITLE_LANGUAGE, DEFAULT_TITLE_LANGUAGE),
            )
        )

    async def _async_ensure_valid_token(self, force_refresh: bool = False) -> str:
        """Return a valid access_token, refreshing via refresh_token if needed."""
        data = self.config_entry.data
        access_token = str(data.get(CONF_ACCESS_TOKEN, ""))
        refresh_token = str(data.get(CONF_REFRESH_TOKEN, ""))
        expires_at = float(data.get(CONF_EXPIRES_AT, 0))

        if (
            not force_refresh
            and access_token
            and time.time() < expires_at - TOKEN_REFRESH_MARGIN_SECONDS
        ):
            return access_token

        if not refresh_token:
            raise ConfigEntryAuthFailed("Missing Nuvio refresh_token; reauthentication required")

        try:
            tokens = await self.api.async_refresh_token(refresh_token)
        except NuvioAuthError as err:
            raise ConfigEntryAuthFailed(f"Nuvio token refresh failed: {err}") from err
        except NuvioApiError as err:
            raise UpdateFailed(f"Failed to refresh Nuvio token: {err}") from err

        new_data = {
            **data,
            CONF_ACCESS_TOKEN: tokens.access_token,
            CONF_REFRESH_TOKEN: tokens.refresh_token,
            CONF_EXPIRES_AT: tokens.expires_at,
        }
        self.hass.config_entries.async_update_entry(self.config_entry, data=new_data)
        return tokens.access_token

    async def _async_update_data(self) -> NuvioCoordinatorData:
        """Fetch profiles and watch progress from Nuvio, resolving 16:9 thumbnails."""
        access_token = await self._async_ensure_valid_token()

        try:
            raw_profiles = await self.api.async_get_profiles(access_token)
        except NuvioAuthError:
            access_token = await self._async_ensure_valid_token(force_refresh=True)
            try:
                raw_profiles = await self.api.async_get_profiles(access_token)
            except NuvioAuthError as err:
                raise ConfigEntryAuthFailed(f"Nuvio auth failed: {err}") from err
        except NuvioApiError as err:
            raise UpdateFailed(f"Error fetching Nuvio profiles: {err}") from err

        profiles = _normalize_profiles(raw_profiles)
        if self.active_profile_name is None and profiles:
            self.active_profile_name = profiles[0].name

        # Per-refresh in-memory Cinemeta response map to avoid duplicate calls in one cycle
        cinemeta_cycle_cache: dict[tuple[str, str], dict[str, Any] | None] = {}
        items_by_profile: dict[str, list[dict[str, Any]]] = {}

        for profile in profiles:
            try:
                raw_items = await self.api.async_get_watch_progress(
                    access_token, profile.profile_index
                )
            except NuvioApiError as err:
                _LOGGER.warning(
                    "Failed to fetch watch progress for profile %s: %s",
                    profile.name,
                    err,
                )
                raw_items = []

            resolved_items: list[dict[str, Any]] = []
            # Sort most recently watched first
            sorted_raw = sorted(
                raw_items,
                key=lambda x: _safe_float(
                    x.get("updated_at") or x.get("last_watched") or 0
                ),
                reverse=True,
            )

            seen_content_ids: set[str] = set()
            for raw_item in sorted_raw:
                if len(resolved_items) >= self.max_items:
                    break
                content_id = str(raw_item.get("content_id") or "").strip()
                if not content_id or content_id in seen_content_ids:
                    continue
                seen_content_ids.add(content_id)

                resolved = await self._async_resolve_item(
                    raw_item, profile.profile_id, cinemeta_cycle_cache
                )
                if resolved is not None:
                    resolved_items.append(resolved)

            items_by_profile[profile.profile_id] = resolved_items

        await self.cache.async_save_if_dirty()

        current_ids = {p.profile_id for p in profiles}
        if self._known_profile_ids and current_ids - self._known_profile_ids:
            _LOGGER.info("New Nuvio profiles detected; reloading integration")
            self.hass.async_create_task(
                self.hass.config_entries.async_reload(self.config_entry.entry_id)
            )
        self._known_profile_ids = current_ids

        return NuvioCoordinatorData(
            profiles=profiles,
            items_by_profile=items_by_profile,
        )

    async def _async_resolve_item(
        self,
        raw: dict[str, Any],
        profile_id: str,
        cinemeta_cycle_cache: dict[tuple[str, str], dict[str, Any] | None],
    ) -> dict[str, Any] | None:
        """Resolve a watch progress entry into a lightweight dict with 16:9 thumbnail."""
        content_id = str(raw.get("content_id") or "").strip()
        if not content_id:
            return None

        raw_type = str(raw.get("content_type") or "").strip().lower()
        season = _safe_int(raw.get("season"))
        episode = _safe_int(raw.get("episode"))
        if raw_type in ("series", "tv", "show"):
            content_type = "series"
        elif raw_type == "movie":
            content_type = "movie"
        else:
            content_type = "series" if (season is not None and episode is not None) else "movie"

        video_id = str(raw.get("video_id") or "").strip()
        if not video_id:
            if content_type == "series" and season is not None and episode is not None:
                video_id = f"{content_id}:{season}:{episode}"
            else:
                video_id = content_id

        progress = _compute_progress(raw)
        is_completed = raw.get("completed") is True or progress >= 100.0

        if is_completed:
            if content_type != "series":
                return None
            meta = await self._async_get_cinemeta_cached(
                "series", content_id, cinemeta_cycle_cache
            )
            next_ep = _find_next_episode(meta, season=season, episode=episode)
            if next_ep is None:
                return None
            season = next_ep["season"]
            episode = next_ep["episode"]
            video_id = next_ep["video_id"] or f"{content_id}:{season}:{episode}"
            progress = 0.0
            direct_thumb = None
            episode_title = ""

        name = str(raw.get("name") or raw.get("title") or "").strip()
        if not is_completed:
            episode_title = str(
                raw.get("episode_title") or raw.get("episode_name") or ""
            ).strip()

        # Priority (a): Direct thumbnail from Nuvio watch progress
        if not is_completed:
            direct_thumb = (
                raw.get("thumbnail")
                or raw.get("episode_thumbnail")
                or raw.get("still")
                or None
            )
        direct_bg = raw.get("background") or None

        thumbnail: str | None = str(direct_thumb) if direct_thumb else None

        if content_type == "series":
            cached_ep = self.cache.get(
                content_id, season, episode, lang=self.title_language
            )
            needs_tmdb = self.tmdb is not None and (
                cached_ep is None or not cached_ep.get("tmdb_checked")
            )
            if cached_ep is None or needs_tmdb:
                if cached_ep is None:
                    meta = await self._async_get_cinemeta_cached(
                        "series", content_id, cinemeta_cycle_cache
                    )
                    cached_ep = _extract_series_episode_meta(
                        meta, video_id=video_id, season=season, episode=episode
                    )
                if self.tmdb is not None:
                    loc = await self.tmdb.async_get_localized_meta(
                        "series",
                        content_id,
                        self.title_language,
                        season=season,
                        episode=episode,
                    )
                    if loc.get("name"):
                        cached_ep["localized_name"] = loc["name"]
                    if loc.get("episode_title"):
                        cached_ep["localized_episode_title"] = loc["episode_title"]
                    if not cached_ep.get("thumbnail") and loc.get("thumbnail"):
                        cached_ep["thumbnail"] = loc["thumbnail"]
                    if not cached_ep.get("background") and loc.get("background"):
                        cached_ep["background"] = loc["background"]
                    cached_ep["tmdb_checked"] = True
                else:
                    cached_ep["tmdb_checked"] = False
                self.cache.set(
                    content_id, cached_ep, season, episode, lang=self.title_language
                )

            if cached_ep.get("localized_name"):
                name = str(cached_ep["localized_name"])
            elif not name and cached_ep.get("series_name"):
                name = str(cached_ep["series_name"])

            if cached_ep.get("localized_episode_title"):
                episode_title = str(cached_ep["localized_episode_title"])
            elif not episode_title and cached_ep.get("episode_title"):
                episode_title = str(cached_ep["episode_title"])

            # Priority (b): Cinemeta episode thumbnail
            if not thumbnail and cached_ep.get("thumbnail"):
                thumbnail = str(cached_ep["thumbnail"])
            # Priority (c): Cinemeta series 16:9 background -> Nuvio background
            if not thumbnail:
                thumbnail = (
                    cached_ep.get("background")
                    or (str(direct_bg) if direct_bg else None)
                )
        else:
            # Movies always use 16:9 background (or direct thumbnail if Nuvio gave one)
            cached_movie = self.cache.get(content_id, lang=self.title_language)
            needs_tmdb = self.tmdb is not None and (
                cached_movie is None or not cached_movie.get("tmdb_checked")
            )
            if cached_movie is None or needs_tmdb:
                if cached_movie is None:
                    meta = await self._async_get_cinemeta_cached(
                        "movie", content_id, cinemeta_cycle_cache
                    )
                    cached_movie = {
                        "name": str(meta.get("name") or "") if meta else "",
                        "background": (meta.get("background") if meta else None),
                    }
                if self.tmdb is not None:
                    loc = await self.tmdb.async_get_localized_meta(
                        "movie", content_id, self.title_language
                    )
                    if loc.get("name"):
                        cached_movie["localized_name"] = loc["name"]
                    if not cached_movie.get("background") and loc.get("background"):
                        cached_movie["background"] = loc["background"]
                    cached_movie["tmdb_checked"] = True
                else:
                    cached_movie["tmdb_checked"] = False
                self.cache.set(content_id, cached_movie, lang=self.title_language)

            if cached_movie.get("localized_name"):
                name = str(cached_movie["localized_name"])
            elif not name and cached_movie.get("name"):
                name = str(cached_movie["name"])

            if not thumbnail:
                thumbnail = (
                    cached_movie.get("background")
                    or (str(direct_bg) if direct_bg else None)
                )

        return {
            "content_id": content_id,
            "content_type": content_type,
            "video_id": video_id,
            "season": season,
            "episode": episode,
            "name": name or content_id,
            "episode_title": episode_title or None,
            "thumbnail": thumbnail,
            "progress": progress,
            "profile_id": profile_id,
        }

    async def _async_get_cinemeta_cached(
        self,
        content_type: str,
        content_id: str,
        cycle_cache: dict[tuple[str, str], dict[str, Any] | None],
    ) -> dict[str, Any] | None:
        """Fetch Cinemeta metadata once per (content_type, content_id) per refresh."""
        key = (content_type, content_id)
        if key not in cycle_cache:
            cycle_cache[key] = await self.cinemeta.async_get_meta(
                content_type, content_id
            )
        return cycle_cache[key]


def _normalize_profiles(raw_profiles: list[dict[str, Any]]) -> list[NuvioProfile]:
    """Normalize raw Nuvio profile records and ensure unique slugs."""
    profiles: list[NuvioProfile] = []
    used_slugs: set[str] = set()

    for idx, raw in enumerate(raw_profiles, start=1):
        profile_index = raw.get("profile_index")
        if profile_index is None:
            profile_index = raw.get("profile_id") or raw.get("id") or idx

        profile_id = str(raw.get("id") or raw.get("profile_id") or profile_index)
        name = str(raw.get("name") or f"Profilo {profile_index}").strip()
        base_slug = slugify(name) or f"profilo_{idx}"
        slug = base_slug
        if slug in used_slugs:
            slug = f"{base_slug}_{profile_index}"
        used_slugs.add(slug)

        profiles.append(
            NuvioProfile(
                profile_id=profile_id,
                profile_index=profile_index,
                name=name,
                slug=slug,
            )
        )
    return profiles


def _extract_series_episode_meta(
    meta: dict[str, Any] | None,
    *,
    video_id: str,
    season: int | None,
    episode: int | None,
) -> dict[str, Any]:
    """Extract episode thumbnail, episode_title, series_name, and 16:9 background from Cinemeta."""
    if not meta:
        return {}

    series_name = str(meta.get("name") or "").strip()
    background = meta.get("background")
    ep_thumbnail: str | None = None
    ep_title: str = ""

    videos = meta.get("videos")
    if isinstance(videos, list):
        matched_video: dict[str, Any] | None = None
        for video in videos:
            if not isinstance(video, dict):
                continue
            if video_id and str(video.get("id") or "") == video_id:
                matched_video = video
                break
            v_season = _safe_int(video.get("season"))
            v_episode = _safe_int(video.get("episode"))
            if (
                season is not None
                and episode is not None
                and v_season == season
                and v_episode == episode
            ):
                matched_video = video
                break

        if matched_video is not None:
            ep_thumbnail = matched_video.get("thumbnail") or None
            ep_title = str(
                matched_video.get("name") or matched_video.get("title") or ""
            ).strip()

    return {
        "series_name": series_name,
        "background": background,
        "thumbnail": ep_thumbnail,
        "episode_title": ep_title,
    }


def _find_next_episode(
    meta: dict[str, Any] | None,
    *,
    season: int | None,
    episode: int | None,
) -> dict[str, Any] | None:
    """Find the next episode after (season, episode) in Cinemeta videos."""
    if not meta or season is None or episode is None:
        return None
    videos = meta.get("videos")
    if not isinstance(videos, list):
        return None

    ordered: list[tuple[int, int, str]] = []
    for video in videos:
        if not isinstance(video, dict):
            continue
        v_s = _safe_int(video.get("season"))
        v_e = _safe_int(video.get("episode"))
        if v_s is None or v_e is None or v_s < 1 or v_e < 1:
            continue
        ordered.append((v_s, v_e, str(video.get("id") or "")))

    ordered.sort(key=lambda item: (item[0], item[1]))
    for v_s, v_e, v_id in ordered:
        if (v_s, v_e) > (season, episode):
            return {"season": v_s, "episode": v_e, "video_id": v_id}
    return None


def _compute_progress(raw: dict[str, Any]) -> float:
    """Compute playback progress percentage (0.0 - 100.0)."""
    if raw.get("progress") is not None:
        return round(_safe_float(raw["progress"]), 1)
    position = _safe_float(raw.get("position") or 0)
    duration = _safe_float(raw.get("duration") or 0)
    if duration > 0 and position >= 0:
        pct = min(100.0, max(0.0, (position / duration) * 100.0))
        return round(pct, 1)
    return 0.0


def _safe_int(val: Any) -> int | None:
    """Safely convert value to int or return None."""
    if val is None or val == "":
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def _safe_float(val: Any) -> float:
    """Safely convert value to float or return 0.0."""
    if val is None or val == "":
        return 0.0
    try:
        return float(val)
    except (TypeError, ValueError):
        return 0.0
