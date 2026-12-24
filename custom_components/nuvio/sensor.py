"""Sensor platform for Nuvio Sync & Remote."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import NuvioDataUpdateCoordinator, NuvioProfile


def _build_device_info(entry: ConfigEntry) -> DeviceInfo:
    """Build shared DeviceInfo so entities appear under an expandable device."""
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name=entry.title or "Nuvio Sync",
        manufacturer="Nuvio",
        model="Nuvio Sync & Remote",
        entry_type=DeviceEntryType.SERVICE,
    )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Nuvio sensor entities from a config entry."""
    coordinator: NuvioDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]

    entities: list[SensorEntity] = [NuvioProfilesSensor(coordinator, entry)]
    for profile in coordinator.data.profiles:
        entities.append(NuvioContinueWatchingSensor(coordinator, entry, profile))

    async_add_entities(entities)


class NuvioProfilesSensor(
    CoordinatorEntity[NuvioDataUpdateCoordinator], SensorEntity
):
    """Sensor exposing the list of Nuvio profiles for dashboard selectors."""

    _attr_has_entity_name = True
    _attr_icon = "mdi:account-group"

    def __init__(
        self,
        coordinator: NuvioDataUpdateCoordinator,
        entry: ConfigEntry,
    ) -> None:
        """Initialize the profiles sensor."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_profiles"
        self._attr_name = "Nuvio Profiles"
        self._attr_device_info = _build_device_info(entry)
        self.entity_id = "sensor.nuvio_profiles"

    @property
    def native_value(self) -> int:
        """Return the number of detected profiles."""
        return len(self.coordinator.data.profiles)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose lightweight profile metadata for dashboard selectors."""
        profiles_list = [
            {
                "profile_id": p.profile_id,
                "profile_index": p.profile_index,
                "name": p.name,
                "slug": p.slug,
                "entity_id": f"sensor.nuvio_continue_watching_{p.slug}",
            }
            for p in self.coordinator.data.profiles
        ]
        return {
            "profiles": profiles_list,
            "profile_names": [p.name for p in self.coordinator.data.profiles],
        }


class NuvioContinueWatchingSensor(
    CoordinatorEntity[NuvioDataUpdateCoordinator], SensorEntity
):
    """Dedicated Continue Watching sensor for a single Nuvio profile."""

    _attr_has_entity_name = True
    _attr_icon = "mdi:television-play"

    def __init__(
        self,
        coordinator: NuvioDataUpdateCoordinator,
        entry: ConfigEntry,
        profile: NuvioProfile,
    ) -> None:
        """Initialize a per-profile Continue Watching sensor."""
        super().__init__(coordinator)
        self._profile = profile
        self._attr_unique_id = f"{entry.entry_id}_cw_{profile.profile_id}"
        self._attr_name = f"Nuvio Continue Watching {profile.name}"
        self._attr_device_info = _build_device_info(entry)
        self.entity_id = f"sensor.nuvio_continue_watching_{profile.slug}"

    @property
    def native_value(self) -> int:
        """Return count of Continue Watching items for this profile."""
        items = self.coordinator.data.items_by_profile.get(
            self._profile.profile_id, []
        )
        return len(items)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return lightweight items list and profile metadata."""
        items = self.coordinator.data.items_by_profile.get(
            self._profile.profile_id, []
        )
        return {
            "profile_id": self._profile.profile_id,
            "profile_index": self._profile.profile_index,
            "profile_name": self._profile.name,
            "items": items,
        }
