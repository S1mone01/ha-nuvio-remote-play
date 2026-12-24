"""Select platform for switching the active Nuvio profile in dashboards."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import NuvioDataUpdateCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Nuvio profile selector."""
    coordinator: NuvioDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([NuvioProfileSelect(coordinator, entry)])


class NuvioProfileSelect(
    CoordinatorEntity[NuvioDataUpdateCoordinator], SelectEntity
):
    """Select entity to switch the active Nuvio profile on dashboards."""

    _attr_has_entity_name = True
    _attr_icon = "mdi:account-switch"

    def __init__(
        self,
        coordinator: NuvioDataUpdateCoordinator,
        entry: ConfigEntry,
    ) -> None:
        """Initialize the profile select entity."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_active_profile"
        self._attr_name = "Nuvio Active Profile"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title or "Nuvio Sync",
            manufacturer="Nuvio",
            model="Nuvio Sync & Remote",
            entry_type=DeviceEntryType.SERVICE,
        )
        self.entity_id = "select.nuvio_active_profile"

    @property
    def options(self) -> list[str]:
        """Return available profile names."""
        return [p.name for p in self.coordinator.data.profiles]

    @property
    def current_option(self) -> str | None:
        """Return the currently selected profile name."""
        names = self.options
        if not names:
            return None
        if self.coordinator.active_profile_name in names:
            return self.coordinator.active_profile_name
        return names[0]

    async def async_select_option(self, option: str) -> None:
        """Change the active profile."""
        self.coordinator.active_profile_name = option
        self.async_write_ha_state()
