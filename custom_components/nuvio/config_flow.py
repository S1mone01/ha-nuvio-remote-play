"""Config flow for Nuvio Sync & Remote."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import NuvioApiClient, NuvioApiError, NuvioAuthError
from .const import (
    CONF_ACCESS_TOKEN,
    CONF_API_KEY,
    CONF_API_URL,
    CONF_EMAIL,
    CONF_EXPIRES_AT,
    CONF_MAX_ITEMS,
    CONF_MEDIA_PLAYER,
    CONF_PASSWORD,
    CONF_REFRESH_TOKEN,
    CONF_SCAN_INTERVAL,
    CONF_TITLE_LANGUAGE,
    CONF_TMDB_API_KEY,
    DEFAULT_API_KEY,
    DEFAULT_API_URL,
    DEFAULT_MAX_ITEMS,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_TITLE_LANGUAGE,
    DOMAIN,
    MAX_MAX_ITEMS,
    MAX_SCAN_INTERVAL,
    MIN_MAX_ITEMS,
    MIN_SCAN_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)

LANGUAGE_OPTIONS = [
    SelectOptionDict(value="it-IT", label="Italiano (it-IT)"),
    SelectOptionDict(value="en-US", label="English (en-US)"),
    SelectOptionDict(value="es-ES", label="Español (es-ES)"),
    SelectOptionDict(value="fr-FR", label="Français (fr-FR)"),
    SelectOptionDict(value="de-DE", label="Deutsch (de-DE)"),
    SelectOptionDict(value="pt-PT", label="Português (pt-PT)"),
]


def _build_user_schema(defaults: dict[str, Any] | None = None) -> vol.Schema:
    """Build schema for initial user configuration."""
    d = defaults or {}
    return vol.Schema(
        {
            vol.Required(CONF_EMAIL, default=d.get(CONF_EMAIL, "")): TextSelector(
                TextSelectorConfig(type=TextSelectorType.EMAIL)
            ),
            vol.Required(CONF_PASSWORD): TextSelector(
                TextSelectorConfig(type=TextSelectorType.PASSWORD)
            ),
            vol.Optional(
                CONF_API_KEY, default=d.get(CONF_API_KEY, DEFAULT_API_KEY)
            ): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
            vol.Required(
                CONF_API_URL, default=d.get(CONF_API_URL, DEFAULT_API_URL)
            ): TextSelector(TextSelectorConfig(type=TextSelectorType.URL)),
            vol.Required(
                CONF_MEDIA_PLAYER, default=d.get(CONF_MEDIA_PLAYER, vol.UNDEFINED)
            ): EntitySelector(EntitySelectorConfig(domain="media_player")),
            vol.Required(
                CONF_SCAN_INTERVAL,
                default=d.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
            ): NumberSelector(
                NumberSelectorConfig(
                    min=MIN_SCAN_INTERVAL,
                    max=MAX_SCAN_INTERVAL,
                    step=10,
                    unit_of_measurement="s",
                    mode=NumberSelectorMode.BOX,
                )
            ),
            vol.Required(
                CONF_MAX_ITEMS,
                default=d.get(CONF_MAX_ITEMS, DEFAULT_MAX_ITEMS),
            ): NumberSelector(
                NumberSelectorConfig(
                    min=MIN_MAX_ITEMS,
                    max=MAX_MAX_ITEMS,
                    step=1,
                    mode=NumberSelectorMode.BOX,
                )
            ),
            vol.Required(
                CONF_TITLE_LANGUAGE,
                default=d.get(CONF_TITLE_LANGUAGE, DEFAULT_TITLE_LANGUAGE),
            ): SelectSelector(
                SelectSelectorConfig(
                    options=LANGUAGE_OPTIONS,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Optional(
                CONF_TMDB_API_KEY,
                default=d.get(CONF_TMDB_API_KEY, ""),
            ): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
        }
    )


class NuvioConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Nuvio Sync & Remote."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize config flow."""
        self._reauth_entry: ConfigEntry | None = None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return NuvioOptionsFlow(config_entry)

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial configuration step."""
        errors: dict[str, str] = {}

        if user_input is not None:
            email = user_input[CONF_EMAIL].strip()
            password = user_input[CONF_PASSWORD]
            api_url = user_input[CONF_API_URL].strip().rstrip("/")
            api_key = user_input.get(CONF_API_KEY, "").strip()

            await self.async_set_unique_id(f"{api_url}|{email.lower()}")
            self._abort_if_unique_id_configured()

            session = async_get_clientsession(self.hass)
            client = NuvioApiClient(session, api_url=api_url, api_key=api_key)

            try:
                tokens = await client.async_login(email, password)
            except NuvioAuthError:
                errors["base"] = "invalid_auth"
            except NuvioApiError:
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("Unexpected error during Nuvio login")
                errors["base"] = "unknown"
            else:
                entry_data = {
                    CONF_EMAIL: email,
                    CONF_API_URL: api_url,
                    CONF_API_KEY: api_key,
                    CONF_MEDIA_PLAYER: user_input[CONF_MEDIA_PLAYER],
                    CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL]),
                    CONF_MAX_ITEMS: int(user_input[CONF_MAX_ITEMS]),
                    CONF_TITLE_LANGUAGE: user_input[CONF_TITLE_LANGUAGE],
                    CONF_TMDB_API_KEY: user_input.get(CONF_TMDB_API_KEY, "").strip(),
                    CONF_ACCESS_TOKEN: tokens.access_token,
                    CONF_REFRESH_TOKEN: tokens.refresh_token,
                    CONF_EXPIRES_AT: tokens.expires_at,
                }
                return self.async_create_entry(
                    title=f"Nuvio ({email})",
                    data=entry_data,
                )

        return self.async_show_form(
            step_id="user",
            data_schema=_build_user_schema(user_input),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: dict[str, Any]
    ) -> ConfigFlowResult:
        """Handle reauthentication when refresh_token expires."""
        self._reauth_entry = self.hass.config_entries.async_get_entry(
            self.context["entry_id"]
        )
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Prompt user for password to reauthenticate."""
        errors: dict[str, str] = {}
        assert self._reauth_entry is not None
        email = self._reauth_entry.data[CONF_EMAIL]
        api_url = self._reauth_entry.data.get(CONF_API_URL, DEFAULT_API_URL)
        api_key = self._reauth_entry.data.get(CONF_API_KEY, "")

        if user_input is not None:
            session = async_get_clientsession(self.hass)
            client = NuvioApiClient(session, api_url=api_url, api_key=api_key)
            try:
                tokens = await client.async_login(email, user_input[CONF_PASSWORD])
            except NuvioAuthError:
                errors["base"] = "invalid_auth"
            except NuvioApiError:
                errors["base"] = "cannot_connect"
            else:
                new_data = {
                    **self._reauth_entry.data,
                    CONF_ACCESS_TOKEN: tokens.access_token,
                    CONF_REFRESH_TOKEN: tokens.refresh_token,
                    CONF_EXPIRES_AT: tokens.expires_at,
                }
                self.hass.config_entries.async_update_entry(
                    self._reauth_entry, data=new_data
                )
                await self.hass.config_entries.async_reload(self._reauth_entry.entry_id)
                return self.async_abort(reason="reauth_successful")

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PASSWORD): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    )
                }
            ),
            description_placeholders={"email": email},
            errors=errors,
        )


class NuvioOptionsFlow(OptionsFlow):
    """Handle options flow for Nuvio Sync & Remote."""

    def __init__(self, config_entry: ConfigEntry) -> None:
        """Initialize options flow."""
        self._config_entry = config_entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage TV target and polling interval."""
        if user_input is not None:
            return self.async_create_entry(
                title="",
                data={
                    CONF_MEDIA_PLAYER: user_input[CONF_MEDIA_PLAYER],
                    CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL]),
                    CONF_MAX_ITEMS: int(user_input[CONF_MAX_ITEMS]),
                    CONF_TITLE_LANGUAGE: user_input[CONF_TITLE_LANGUAGE],
                    CONF_TMDB_API_KEY: user_input.get(CONF_TMDB_API_KEY, "").strip(),
                },
            )

        current_tv = self._config_entry.options.get(
            CONF_MEDIA_PLAYER,
            self._config_entry.data.get(CONF_MEDIA_PLAYER),
        )
        current_interval = self._config_entry.options.get(
            CONF_SCAN_INTERVAL,
            self._config_entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
        )
        current_max_items = self._config_entry.options.get(
            CONF_MAX_ITEMS,
            self._config_entry.data.get(CONF_MAX_ITEMS, DEFAULT_MAX_ITEMS),
        )
        current_lang = self._config_entry.options.get(
            CONF_TITLE_LANGUAGE,
            self._config_entry.data.get(CONF_TITLE_LANGUAGE, DEFAULT_TITLE_LANGUAGE),
        )
        current_tmdb = self._config_entry.options.get(
            CONF_TMDB_API_KEY,
            self._config_entry.data.get(CONF_TMDB_API_KEY, ""),
        )

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_MEDIA_PLAYER, default=current_tv): EntitySelector(
                        EntitySelectorConfig(domain="media_player")
                    ),
                    vol.Required(
                        CONF_SCAN_INTERVAL, default=current_interval
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=MIN_SCAN_INTERVAL,
                            max=MAX_SCAN_INTERVAL,
                            step=10,
                            unit_of_measurement="s",
                            mode=NumberSelectorMode.BOX,
                        )
                    ),
                    vol.Required(
                        CONF_MAX_ITEMS, default=current_max_items
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=MIN_MAX_ITEMS,
                            max=MAX_MAX_ITEMS,
                            step=1,
                            mode=NumberSelectorMode.BOX,
                        )
                    ),
                    vol.Required(
                        CONF_TITLE_LANGUAGE, default=current_lang
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=LANGUAGE_OPTIONS,
                            mode=SelectSelectorMode.DROPDOWN,
                        )
                    ),
                    vol.Optional(
                        CONF_TMDB_API_KEY, default=current_tmdb
                    ): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
                }
            ),
        )
