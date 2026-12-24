"""API clients for Nuvio Sync (Supabase) and Cinemeta metadata."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import logging
import time
from typing import Any

import aiohttp

from .const import DEFAULT_API_URL, DEFAULT_CINEMETA_URL, DEFAULT_TMDB_URL

_LOGGER = logging.getLogger(__name__)

REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=20)


class NuvioApiError(Exception):
    """Base exception for Nuvio API errors."""


class NuvioAuthError(NuvioApiError):
    """Raised when authentication or token refresh fails."""


@dataclass(slots=True)
class NuvioTokenPair:
    """Represents Supabase JWT tokens and expiration."""

    access_token: str
    refresh_token: str
    expires_at: float


class NuvioApiClient:
    """Async client for Nuvio Sync Supabase REST & Auth API."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        api_url: str = DEFAULT_API_URL,
        api_key: str = "",
    ) -> None:
        """Initialize the Nuvio API client."""
        self._session = session
        self._api_url = api_url.rstrip("/")
        self._api_key = api_key.strip()

    def _base_headers(self, access_token: str | None = None) -> dict[str, str]:
        """Build common Supabase request headers."""
        headers: dict[str, str] = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if self._api_key:
            headers["apikey"] = self._api_key
        if access_token:
            headers["Authorization"] = f"Bearer {access_token}"
        elif self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        access_token: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> Any:
        """Execute an HTTP request and parse JSON, raising typed errors."""
        url = f"{self._api_url}{path}"
        headers = self._base_headers(access_token)
        try:
            async with self._session.request(
                method,
                url,
                headers=headers,
                json=payload,
                timeout=REQUEST_TIMEOUT,
            ) as resp:
                text = await resp.text()
                if resp.status in (401, 403):
                    raise NuvioAuthError(
                        f"Authentication failed ({resp.status}) on {path}: {text[:200]}"
                    )
                if resp.status == 400 and "/auth/v1/token" in path:
                    raise NuvioAuthError(
                        f"Invalid credentials or refresh token ({resp.status}): {text[:200]}"
                    )
                if resp.status >= 400:
                    raise NuvioApiError(
                        f"Nuvio API error {resp.status} on {path}: {text[:200]}"
                    )
                if not text:
                    return None
                return await resp.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise NuvioApiError(f"Network error calling {path}: {err}") from err

    def _parse_token_response(self, data: dict[str, Any]) -> NuvioTokenPair:
        """Parse Supabase /auth/v1/token response into NuvioTokenPair."""
        access_token = data.get("access_token")
        refresh_token = data.get("refresh_token")
        if not access_token or not refresh_token:
            raise NuvioAuthError("Missing access_token or refresh_token in auth response")

        expires_at = data.get("expires_at")
        if expires_at is not None:
            expires_at_f = float(expires_at)
        else:
            expires_in = float(data.get("expires_in", 3600))
            expires_at_f = time.time() + expires_in

        return NuvioTokenPair(
            access_token=str(access_token),
            refresh_token=str(refresh_token),
            expires_at=expires_at_f,
        )

    async def async_login(self, email: str, password: str) -> NuvioTokenPair:
        """Authenticate with email and password via Supabase Auth."""
        data = await self._request_json(
            "POST",
            "/auth/v1/token?grant_type=password",
            payload={"email": email, "password": password},
        )
        if not isinstance(data, dict):
            raise NuvioAuthError("Unexpected login response format")
        return self._parse_token_response(data)

    async def async_refresh_token(self, refresh_token: str) -> NuvioTokenPair:
        """Refresh access_token using a stored refresh_token."""
        data = await self._request_json(
            "POST",
            "/auth/v1/token?grant_type=refresh_token",
            payload={"refresh_token": refresh_token},
        )
        if not isinstance(data, dict):
            raise NuvioAuthError("Unexpected refresh response format")
        return self._parse_token_response(data)

    async def async_get_profiles(self, access_token: str) -> list[dict[str, Any]]:
        """Fetch all profiles configured on the Nuvio account."""
        data = await self._request_json(
            "POST",
            "/rest/v1/rpc/sync_pull_profiles",
            access_token=access_token,
            payload={},
        )
        if data is None:
            return []
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
        if isinstance(data, dict) and isinstance(data.get("profiles"), list):
            return [item for item in data["profiles"] if isinstance(item, dict)]
        raise NuvioApiError(f"Unexpected profiles payload: {type(data).__name__}")

    async def async_get_watch_progress(
        self,
        access_token: str,
        profile_id: int | str,
    ) -> list[dict[str, Any]]:
        """Fetch watch progress items for a specific profile."""
        data = await self._request_json(
            "POST",
            "/rest/v1/rpc/sync_pull_watch_progress",
            access_token=access_token,
            payload={"p_profile_id": profile_id},
        )
        if data is None:
            return []
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            return [item for item in data["items"] if isinstance(item, dict)]
        raise NuvioApiError(f"Unexpected watch progress payload: {type(data).__name__}")


class CinemetaClient:
    """Async client for Stremio Cinemeta metadata."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        base_url: str = DEFAULT_CINEMETA_URL,
    ) -> None:
        """Initialize the Cinemeta client."""
        self._session = session
        self._base_url = base_url.rstrip("/")

    async def async_get_meta(
        self, content_type: str, content_id: str
    ) -> dict[str, Any] | None:
        """Fetch Cinemeta metadata JSON for a movie or series."""
        imdb_id = extract_imdb_id(content_id)
        if not imdb_id:
            return None

        media_type = "series" if content_type == "series" else "movie"
        url = f"{self._base_url}/meta/{media_type}/{imdb_id}.json"
        try:
            async with self._session.get(url, timeout=REQUEST_TIMEOUT) as resp:
                if resp.status == 404:
                    return None
                if resp.status >= 400:
                    _LOGGER.debug(
                        "Cinemeta returned HTTP %s for %s/%s",
                        resp.status,
                        media_type,
                        imdb_id,
                    )
                    return None
                data = await resp.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
            _LOGGER.debug("Cinemeta fetch failed for %s: %s", imdb_id, err)
            return None

        if not isinstance(data, dict):
            return None
        meta = data.get("meta")
        return meta if isinstance(meta, dict) else None


def extract_imdb_id(content_id: str | None) -> str | None:
    """Extract an IMDb ID (tt...) from content_id if present."""
    if not content_id:
        return None
    raw = str(content_id).strip()
    if raw.startswith("tt"):
        return raw.split(":", 1)[0]
    return None


def extract_tmdb_id(content_id: str | None) -> str | None:
    """Extract a numeric TMDB ID from content_id like tmdb:550 if present."""
    if not content_id:
        return None
    raw = str(content_id).strip()
    if raw.startswith("tmdb:"):
        return raw.split(":", 1)[1].split(":", 1)[0]
    return None


class TmdbClient:
    """Async client for TMDB localized titles and fallback 16:9 images."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        api_key: str,
        base_url: str = DEFAULT_TMDB_URL,
    ) -> None:
        """Initialize the TMDB client (supports v3 api_key or v4 Bearer token)."""
        self._session = session
        self._api_key = api_key.strip()
        self._base_url = base_url.rstrip("/")

    async def _get_json(
        self, path: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any] | None:
        """Execute a GET request to TMDB."""
        if not self._api_key:
            return None
        query = dict(params or {})
        headers = {"Accept": "application/json"}
        if self._api_key.startswith("eyJ"):
            headers["Authorization"] = f"Bearer {self._api_key}"
        else:
            query["api_key"] = self._api_key

        url = f"{self._base_url}{path}"
        try:
            async with self._session.get(
                url, headers=headers, params=query, timeout=REQUEST_TIMEOUT
            ) as resp:
                if resp.status >= 400:
                    _LOGGER.debug("TMDB returned HTTP %s on %s", resp.status, path)
                    return None
                data = await resp.json(content_type=None)
                return data if isinstance(data, dict) else None
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
            _LOGGER.debug("TMDB request failed on %s: %s", path, err)
            return None

    async def async_get_localized_meta(
        self,
        content_type: str,
        content_id: str,
        language: str,
        season: int | None = None,
        episode: int | None = None,
    ) -> dict[str, str | None]:
        """Fetch localized title, episode_title, and 16:9 fallback images from TMDB."""
        if not self._api_key:
            return {}

        tmdb_id = extract_tmdb_id(content_id)
        imdb_id = extract_imdb_id(content_id)
        title: str | None = None
        episode_title: str | None = None
        backdrop: str | None = None
        still: str | None = None

        if tmdb_id:
            endpoint = "tv" if content_type == "series" else "movie"
            info = await self._get_json(f"/{endpoint}/{tmdb_id}", {"language": language})
            if info:
                title = info.get("name") or info.get("title")
                if info.get("backdrop_path"):
                    backdrop = f"https://image.tmdb.org/t/p/w780{info['backdrop_path']}"
        elif imdb_id:
            found = await self._get_json(
                f"/find/{imdb_id}",
                {"external_source": "imdb_id", "language": language},
            )
            if found:
                key = "tv_results" if content_type == "series" else "movie_results"
                results = found.get(key)
                if isinstance(results, list) and results:
                    first = results[0]
                    if isinstance(first, dict):
                        tmdb_id = str(first.get("id") or "")
                        title = first.get("name") or first.get("title")
                        if first.get("backdrop_path"):
                            backdrop = f"https://image.tmdb.org/t/p/w780{first['backdrop_path']}"

        if (
            content_type == "series"
            and tmdb_id
            and season is not None
            and episode is not None
        ):
            ep_info = await self._get_json(
                f"/tv/{tmdb_id}/season/{season}/episode/{episode}",
                {"language": language},
            )
            if ep_info:
                episode_title = ep_info.get("name") or None
                if ep_info.get("still_path"):
                    still = f"https://image.tmdb.org/t/p/w780{ep_info['still_path']}"

        return {
            "name": title,
            "episode_title": episode_title,
            "background": backdrop,
            "thumbnail": still,
        }
