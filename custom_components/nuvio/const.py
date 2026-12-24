"""Constants for the Nuvio Sync & Remote integration."""

from __future__ import annotations

DOMAIN = "nuvio"

DEFAULT_API_URL = "https://api.nuvio.tv"
DEFAULT_API_KEY = "sb_publishable_1Clq8rlTVACkdcZuqr6_AD__xUUC_EN"
DEFAULT_CINEMETA_URL = "https://v3-cinemeta.strem.io"
DEFAULT_TMDB_URL = "https://api.themoviedb.org/3"
DEFAULT_TITLE_LANGUAGE = "it-IT"
DEFAULT_SCAN_INTERVAL = 300  # seconds
MIN_SCAN_INTERVAL = 30
MAX_SCAN_INTERVAL = 3600
DEFAULT_MAX_ITEMS = 20
MIN_MAX_ITEMS = 1
MAX_MAX_ITEMS = 100

# Config & data keys
CONF_API_URL = "api_url"
CONF_API_KEY = "api_key"
CONF_EMAIL = "email"
CONF_PASSWORD = "password"
CONF_MEDIA_PLAYER = "media_player_entity_id"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_MAX_ITEMS = "max_items"
CONF_TITLE_LANGUAGE = "title_language"
CONF_TMDB_API_KEY = "tmdb_api_key"
CONF_ACCESS_TOKEN = "access_token"
CONF_REFRESH_TOKEN = "refresh_token"
CONF_EXPIRES_AT = "expires_at"

# Service names & fields
SERVICE_PLAY_ITEM = "play_item"
ATTR_CONTENT_ID = "content_id"
ATTR_CONTENT_TYPE = "content_type"
ATTR_VIDEO_ID = "video_id"
ATTR_NAME = "name"
ATTR_SEASON = "season"
ATTR_EPISODE = "episode"
ATTR_ENTITY_ID = "entity_id"

# Nuvio Android TV package & activity
NUVIO_TV_COMPONENT = "com.nuvio.tv/.MainActivity"
NUVIO_TV_INTENT_FLAGS = "0x14000000"

# Cache settings
CACHE_STORAGE_KEY = "nuvio.metadata_cache"
CACHE_STORAGE_VERSION = 1
CACHE_TTL_SECONDS = 7 * 24 * 3600  # 7 days

PLATFORMS = ["sensor", "select"]
