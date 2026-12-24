"""The Nuvio Sync & Remote integration for Home Assistant."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import CinemetaClient, NuvioApiClient, TmdbClient
from .cache import MetadataCache
from .const import (
    ATTR_CONTENT_ID,
    ATTR_CONTENT_TYPE,
    ATTR_ENTITY_ID,
    ATTR_EPISODE,
    ATTR_NAME,
    ATTR_SEASON,
    ATTR_VIDEO_ID,
    CONF_API_KEY,
    CONF_API_URL,
    CONF_MEDIA_PLAYER,
    CONF_TMDB_API_KEY,
    DEFAULT_API_URL,
    DOMAIN,
    NUVIO_TV_COMPONENT,
    NUVIO_TV_INTENT_FLAGS,
    PLATFORMS,
    SERVICE_PLAY_ITEM,
)
from .coordinator import NuvioDataUpdateCoordinator

_LOGGER = logging.getLogger(__name__)

PLAY_ITEM_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_CONTENT_ID): cv.string,
        vol.Required(ATTR_CONTENT_TYPE): vol.In(["movie", "series"]),
        vol.Optional(ATTR_VIDEO_ID): cv.string,
        vol.Optional(ATTR_NAME): cv.string,
        vol.Optional(ATTR_SEASON): vol.Coerce(int),
        vol.Optional(ATTR_EPISODE): vol.Coerce(int),
        vol.Optional(ATTR_ENTITY_ID): cv.entity_id,
    }
)


def _escape_adb_double_quoted(value: str) -> str:
    """Escape a string for safe inclusion inside double quotes in an ADB shell command."""
    return (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("$", "\\$")
        .replace("`", "\\`")
    )


def build_adb_play_command(
    *,
    content_id: str,
    content_type: str,
    video_id: str | None = None,
    name: str | None = None,
    season: int | None = None,
    episode: int | None = None,
) -> str:
    """Build the exact Android intent ADB command for Nuvio TV MainActivity."""
    resolved_video_id = (video_id or "").strip()
    if not resolved_video_id:
        if content_type == "series" and season is not None and episode is not None:
            resolved_video_id = f"{content_id}:{season}:{episode}"
        else:
            resolved_video_id = content_id

    parts = [
        f"am start -n {NUVIO_TV_COMPONENT}",
        f"-f {NUVIO_TV_INTENT_FLAGS}",
        f'--es contentId "{_escape_adb_double_quoted(content_id)}"',
        f'--es contentType "{_escape_adb_double_quoted(content_type)}"',
        f'--es videoId "{_escape_adb_double_quoted(resolved_video_id)}"',
    ]

    if season is not None:
        parts.append(f"--ei season {int(season)}")
    if episode is not None:
        parts.append(f"--ei episode {int(episode)}")

    parts.append("--es launchMode stream")

    title = (name or content_id).strip()
    parts.append(f'--es name "{_escape_adb_double_quoted(title)}"')

    return " ".join(parts)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Nuvio Sync & Remote from a config entry."""
    session = async_get_clientsession(hass)
    api_url = entry.data.get(CONF_API_URL, DEFAULT_API_URL)
    api_key = entry.data.get(CONF_API_KEY, "")
    tmdb_key = entry.options.get(
        CONF_TMDB_API_KEY, entry.data.get(CONF_TMDB_API_KEY, "")
    )

    api_client = NuvioApiClient(session, api_url=api_url, api_key=api_key)
    cinemeta_client = CinemetaClient(session)
    tmdb_client = TmdbClient(session, api_key=str(tmdb_key)) if tmdb_key else None

    cache = MetadataCache(hass)
    await cache.async_load()

    coordinator = NuvioDataUpdateCoordinator(
        hass,
        entry,
        api=api_client,
        cinemeta=cinemeta_client,
        cache=cache,
        tmdb=tmdb_client,
    )
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    _register_services(hass)
    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload config entry when options are updated."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
        if not hass.data[DOMAIN]:
            hass.services.async_remove(DOMAIN, SERVICE_PLAY_ITEM)
    return unload_ok


def _resolve_default_media_player(hass: HomeAssistant) -> str | None:
    """Find the configured media_player entity_id from loaded Nuvio entries."""
    for entry in hass.config_entries.async_entries(DOMAIN):
        target = entry.options.get(
            CONF_MEDIA_PLAYER, entry.data.get(CONF_MEDIA_PLAYER)
        )
        if target:
            return str(target)
    return None


def _register_services(hass: HomeAssistant) -> None:
    """Register the nuvio.play_item service if not already registered."""
    if hass.services.has_service(DOMAIN, SERVICE_PLAY_ITEM):
        return

    async def async_handle_play_item(call: ServiceCall) -> None:
        """Handle nuvio.play_item service call by sending ADB intent."""
        data: dict[str, Any] = call.data
        target_entity = data.get(ATTR_ENTITY_ID) or _resolve_default_media_player(hass)
        if not target_entity:
            raise HomeAssistantError(
                "No target media_player entity_id provided or configured in Nuvio"
            )

        adb_cmd = build_adb_play_command(
            content_id=data[ATTR_CONTENT_ID],
            content_type=data[ATTR_CONTENT_TYPE],
            video_id=data.get(ATTR_VIDEO_ID),
            name=data.get(ATTR_NAME),
            season=data.get(ATTR_SEASON),
            episode=data.get(ATTR_EPISODE),
        )
        _LOGGER.debug("Sending Nuvio ADB command to %s: %s", target_entity, adb_cmd)

        await hass.services.async_call(
            "androidtv",
            "adb_command",
            {
                "entity_id": target_entity,
                "command": adb_cmd,
            },
            blocking=True,
        )

    hass.services.async_register(
        DOMAIN,
        SERVICE_PLAY_ITEM,
        async_handle_play_item,
        schema=PLAY_ITEM_SCHEMA,
    )
