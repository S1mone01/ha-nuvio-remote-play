"""Unit tests for Nuvio Sync & Remote integration."""

from __future__ import annotations

import asyncio
import importlib
import re
import sys
import types
import unittest
from unittest.mock import AsyncMock, MagicMock


def _install_stubs() -> None:
    """Install minimal stubs for aiohttp and homeassistant so tests run standalone."""
    if "aiohttp" not in sys.modules:
        aiohttp_mod = types.ModuleType("aiohttp")

        class ClientError(Exception):
            pass

        class ClientTimeout:
            def __init__(self, total: int = 20) -> None:
                self.total = total

        aiohttp_mod.ClientError = ClientError
        aiohttp_mod.ClientTimeout = ClientTimeout
        aiohttp_mod.ClientSession = MagicMock
        sys.modules["aiohttp"] = aiohttp_mod

    if "homeassistant" not in sys.modules:
        ha = types.ModuleType("homeassistant")
        sys.modules["homeassistant"] = ha

        for sub in (
            "config_entries",
            "core",
            "exceptions",
            "helpers",
            "helpers.aiohttp_client",
            "helpers.config_validation",
            "helpers.storage",
            "helpers.update_coordinator",
            "util",
        ):
            mod = types.ModuleType(f"homeassistant.{sub}")
            sys.modules[f"homeassistant.{sub}"] = mod

        class ConfigEntry:
            def __init__(self, data: dict, options: dict | None = None, entry_id: str = "e1") -> None:
                self.data = data
                self.options = options or {}
                self.entry_id = entry_id

        sys.modules["homeassistant.config_entries"].ConfigEntry = ConfigEntry
        sys.modules["homeassistant.core"].HomeAssistant = MagicMock
        sys.modules["homeassistant.core"].ServiceCall = MagicMock

        class HomeAssistantError(Exception):
            pass

        class ConfigEntryAuthFailed(HomeAssistantError):
            pass

        sys.modules["homeassistant.exceptions"].HomeAssistantError = HomeAssistantError
        sys.modules["homeassistant.exceptions"].ConfigEntryAuthFailed = ConfigEntryAuthFailed

        cv = sys.modules["homeassistant.helpers.config_validation"]
        cv.string = str
        cv.entity_id = str

        sys.modules["homeassistant.helpers.aiohttp_client"].async_get_clientsession = MagicMock()

        class Store:
            def __init__(self, hass, version, key) -> None:
                self.hass = hass
                self.version = version
                self.key = key

            async def async_load(self):
                return None

            async def async_save(self, data):
                return None

        sys.modules["homeassistant.helpers.storage"].Store = Store

        class UpdateFailed(Exception):
            pass

        class DataUpdateCoordinator:
            def __init__(self, hass, logger, *, name, update_interval) -> None:
                self.hass = hass
                self.logger = logger
                self.name = name
                self.update_interval = update_interval

            def __class_getitem__(cls, item):
                return cls

        uc = sys.modules["homeassistant.helpers.update_coordinator"]
        uc.DataUpdateCoordinator = DataUpdateCoordinator
        uc.UpdateFailed = UpdateFailed

        def slugify(text: str) -> str:
            return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")

        sys.modules["homeassistant.util"].slugify = slugify


_install_stubs()

nuvio_init = importlib.import_module("custom_components.nuvio.__init__")
nuvio_api = importlib.import_module("custom_components.nuvio.api")
nuvio_cache = importlib.import_module("custom_components.nuvio.cache")
nuvio_coord = importlib.import_module("custom_components.nuvio.coordinator")


class TestAdbCommandBuilder(unittest.TestCase):
    """Test ADB intent command construction."""

    def test_series_command_exact_format(self) -> None:
        cmd = nuvio_init.build_adb_play_command(
            content_id="tt42127457",
            content_type="series",
            video_id="tt42127457:1:4",
            season=1,
            episode=4,
            name='Episode "Four" $1',
        )
        self.assertIn("am start -n com.nuvio.tv/.MainActivity -f 0x14000000", cmd)
        self.assertIn('--es contentId "tt42127457"', cmd)
        self.assertIn('--es contentType "series"', cmd)
        self.assertIn('--es videoId "tt42127457:1:4"', cmd)
        self.assertIn("--ei season 1", cmd)
        self.assertIn("--ei episode 4", cmd)
        self.assertIn("--es launchMode stream", cmd)
        self.assertIn('--es name "Episode \\"Four\\" \\$1"', cmd)

    def test_movie_command_no_season_episode(self) -> None:
        cmd = nuvio_init.build_adb_play_command(
            content_id="tt0133093",
            content_type="movie",
            name="The Matrix",
        )
        self.assertNotIn("--ei season", cmd)
        self.assertNotIn("--ei episode", cmd)
        self.assertIn('--es videoId "tt0133093"', cmd)
        self.assertIn('--es name "The Matrix"', cmd)


class TestProfilesAndCache(unittest.TestCase):
    """Test profile normalization and metadata cache."""

    def test_normalize_profiles_unique_slugs(self) -> None:
        profiles = nuvio_coord._normalize_profiles(
            [
                {"id": "uuid-1", "profile_index": 1, "name": "Simone"},
                {"id": "uuid-2", "profile_index": 2, "name": "Famiglia Casa"},
                {"id": "uuid-3", "profile_index": 3, "name": "Simone"},
            ]
        )
        self.assertEqual([p.slug for p in profiles], ["simone", "famiglia_casa", "simone_3"])

    def test_cache_shared_key_and_expiry(self) -> None:
        cache = nuvio_cache.MetadataCache(hass=None, ttl_seconds=60)
        cache.set("tt1396482", {"thumbnail": "https://ep.jpg"}, season=1, episode=2)
        hit = cache.get("tt1396482", season=1, episode=2)
        self.assertIsNotNone(hit)
        self.assertEqual(hit["thumbnail"], "https://ep.jpg")
        self.assertIsNone(cache.get("tt1396482", season=1, episode=3))


class TestCoordinatorResolution(unittest.IsolatedAsyncioTestCase):
    """Test coordinator token refresh, thumbnail priority chain, and shared cache."""

    async def test_thumbnail_priority_and_shared_cache_across_profiles(self) -> None:
        hass = MagicMock()
        hass.config_entries = MagicMock()
        entry = sys.modules["homeassistant.config_entries"].ConfigEntry(
            data={
                "access_token": "expired_tok",
                "refresh_token": "ref_tok_1",
                "expires_at": 0,  # forces refresh
            }
        )

        api = MagicMock()
        api.async_refresh_token = AsyncMock(
            return_value=nuvio_api.NuvioTokenPair(
                access_token="fresh_tok",
                refresh_token="ref_tok_2",
                expires_at=9999999999.0,
            )
        )
        api.async_get_profiles = AsyncMock(
            return_value=[
                {"id": "p1", "profile_index": 1, "name": "Simone"},
                {"id": "p2", "profile_index": 2, "name": "Famiglia"},
            ]
        )

        # Profile 1 watches:
        # 1) Series with NO direct thumb -> Cinemeta episode thumb (priority b)
        # 2) Series with NO direct thumb & NO episode thumb -> Cinemeta background (priority c)
        # 3) Movie -> Cinemeta background (16:9)
        # Profile 2 watches same episode as Profile 1 -> must hit shared cache!
        async def fake_progress(token, profile_id):
            if profile_id == 1:
                return [
                    {
                        "content_id": "tt0903747",
                        "content_type": "series",
                        "video_id": "tt0903747:1:1",
                        "season": 1,
                        "episode": 1,
                        "position": 600,
                        "duration": 1200,
                        "updated_at": 300,
                    },
                    {
                        "content_id": "tt0944947",
                        "content_type": "series",
                        "video_id": "tt0944947:1:2",
                        "season": 1,
                        "episode": 2,
                        "position": 300,
                        "duration": 1200,
                        "updated_at": 200,
                    },
                    {
                        "content_id": "tt0133093",
                        "content_type": "movie",
                        "position": 1000,
                        "duration": 2000,
                        "updated_at": 100,
                    },
                ]
            return [
                {
                    "content_id": "tt0903747",
                    "content_type": "series",
                    "video_id": "tt0903747:1:1",
                    "season": 1,
                    "episode": 1,
                    "thumbnail": "https://nuvio.direct/thumb.jpg",
                    "position": 100,
                    "duration": 1000,
                    "updated_at": 500,
                }
            ]

        api.async_get_watch_progress = AsyncMock(side_effect=fake_progress)

        cinemeta = MagicMock()

        async def fake_cinemeta(content_type, content_id):
            if content_id == "tt0903747":
                return {
                    "name": "Breaking Bad",
                    "background": "https://img.metahub/bg/tt0903747.jpg",
                    "videos": [
                        {
                            "id": "tt0903747:1:1",
                            "season": 1,
                            "episode": 1,
                            "name": "Pilot",
                            "thumbnail": "https://ep.metahub/tt0903747/1/1.jpg",
                        },
                        {
                            "id": "tt0903747:1:2",
                            "season": 1,
                            "episode": 2,
                            "name": "Cat's in the Bag...",
                            "thumbnail": None,
                        },
                    ],
                }
            if content_id == "tt0944947":
                return {
                    "name": "Game of Thrones",
                    "background": "https://img.metahub/bg/tt0944947.jpg",
                    "videos": [
                        {
                            "id": "tt0944947:1:2",
                            "season": 1,
                            "episode": 2,
                            "name": "The Kingsroad",
                            "thumbnail": None,
                        },
                    ],
                }
            if content_id == "tt0133093":
                return {
                    "name": "The Matrix",
                    "background": "https://img.metahub/bg/tt0133093.jpg",
                }
            return None

        cinemeta.async_get_meta = AsyncMock(side_effect=fake_cinemeta)
        cache = nuvio_cache.MetadataCache(hass=None)

        coordinator = nuvio_coord.NuvioDataUpdateCoordinator(
            hass, entry, api=api, cinemeta=cinemeta, cache=cache
        )
        result = await coordinator._async_update_data()

        # Token was refreshed and persisted
        api.async_refresh_token.assert_awaited_once_with("ref_tok_1")
        hass.config_entries.async_update_entry.assert_called_once()

        # Cinemeta called only once per unique title across all items/profiles
        self.assertEqual(cinemeta.async_get_meta.await_count, 3)

        p1_items = result.items_by_profile["p1"]
        self.assertEqual(len(p1_items), 3)
        # Priority (b) episode thumbnail
        self.assertEqual(p1_items[0]["thumbnail"], "https://ep.metahub/tt0903747/1/1.jpg")
        self.assertEqual(p1_items[0]["episode_title"], "Pilot")
        self.assertEqual(p1_items[0]["progress"], 50.0)
        # Priority (c) fallback to series 16:9 background
        self.assertEqual(p1_items[1]["thumbnail"], "https://img.metahub/bg/tt0944947.jpg")
        self.assertEqual(p1_items[1]["episode_title"], "The Kingsroad")
        # Movie uses 16:9 background
        self.assertEqual(p1_items[2]["thumbnail"], "https://img.metahub/bg/tt0133093.jpg")
        self.assertEqual(p1_items[2]["name"], "The Matrix")

        # Profile 2 used direct Nuvio thumbnail (priority a)
        p2_items = result.items_by_profile["p2"]
        self.assertEqual(p2_items[0]["thumbnail"], "https://nuvio.direct/thumb.jpg")

        # Verify exact lightweight attribute keys
        expected_keys = {
            "content_id",
            "content_type",
            "video_id",
            "season",
            "episode",
            "name",
            "episode_title",
            "thumbnail",
            "progress",
            "profile_id",
        }
        self.assertEqual(set(p1_items[0].keys()), expected_keys)

    async def test_max_items_limit(self) -> None:
        hass = MagicMock()
        hass.config_entries = MagicMock()
        entry = sys.modules["homeassistant.config_entries"].ConfigEntry(
            data={
                "access_token": "tok",
                "refresh_token": "ref",
                "expires_at": 9999999999.0,
                "max_items": 2,
            }
        )
        api = MagicMock()
        api.async_get_profiles = AsyncMock(
            return_value=[{"id": "p1", "profile_index": 1, "name": "Simone"}]
        )
        api.async_get_watch_progress = AsyncMock(
            return_value=[
                {"content_id": "tt1", "content_type": "movie", "updated_at": 10},
                {"content_id": "tt2", "content_type": "movie", "updated_at": 30},
                {"content_id": "tt3", "content_type": "movie", "updated_at": 20},
            ]
        )
        cinemeta = MagicMock()
        cinemeta.async_get_meta = AsyncMock(return_value=None)
        cache = nuvio_cache.MetadataCache(hass=None)

        coordinator = nuvio_coord.NuvioDataUpdateCoordinator(
            hass, entry, api=api, cinemeta=cinemeta, cache=cache
        )
        result = await coordinator._async_update_data()
        items = result.items_by_profile["p1"]
        self.assertEqual(len(items), 2)
        self.assertEqual([i["content_id"] for i in items], ["tt2", "tt3"])

    async def test_localized_titles_with_tmdb(self) -> None:
        hass = MagicMock()
        hass.config_entries = MagicMock()
        entry = sys.modules["homeassistant.config_entries"].ConfigEntry(
            data={
                "access_token": "tok",
                "refresh_token": "ref",
                "expires_at": 9999999999.0,
                "title_language": "it-IT",
            }
        )
        api = MagicMock()
        api.async_get_profiles = AsyncMock(
            return_value=[{"id": "p1", "profile_index": 1, "name": "Simone"}]
        )
        api.async_get_watch_progress = AsyncMock(
            return_value=[
                {
                    "content_id": "tt0944947",
                    "content_type": "series",
                    "season": 1,
                    "episode": 1,
                    "updated_at": 100,
                }
            ]
        )
        cinemeta = MagicMock()
        cinemeta.async_get_meta = AsyncMock(
            return_value={
                "name": "Game of Thrones",
                "background": "https://img.metahub/got.jpg",
                "videos": [
                    {
                        "id": "tt0944947:1:1",
                        "season": 1,
                        "episode": 1,
                        "name": "Winter Is Coming",
                        "thumbnail": "https://ep.metahub/got_1_1.jpg",
                    }
                ],
            }
        )
        tmdb = MagicMock()
        tmdb.async_get_localized_meta = AsyncMock(
            return_value={
                "name": "Il Trono di Spade",
                "episode_title": "L'inverno sta arrivando",
                "background": None,
                "thumbnail": None,
            }
        )
        cache = nuvio_cache.MetadataCache(hass=None)

        coordinator = nuvio_coord.NuvioDataUpdateCoordinator(
            hass, entry, api=api, cinemeta=cinemeta, cache=cache, tmdb=tmdb
        )
        result = await coordinator._async_update_data()
        item = result.items_by_profile["p1"][0]
        self.assertEqual(item["name"], "Il Trono di Spade")
        self.assertEqual(item["episode_title"], "L'inverno sta arrivando")
        self.assertEqual(item["thumbnail"], "https://ep.metahub/got_1_1.jpg")

        # Verify that a stale cache entry without TMDB gets upgraded once TMDB is enabled
        cache.set(
            "tt0944947",
            {"series_name": "Game of Thrones", "episode_title": "Winter Is Coming", "tmdb_checked": False},
            season=1,
            episode=2,
            lang="it-IT",
        )
        api.async_get_watch_progress = AsyncMock(
            return_value=[
                {
                    "content_id": "tt0944947",
                    "content_type": "series",
                    "season": 1,
                    "episode": 2,
                    "updated_at": 200,
                }
            ]
        )
        tmdb.async_get_localized_meta = AsyncMock(
            return_value={
                "name": "Il Trono di Spade",
                "episode_title": "La strada del re",
                "background": None,
                "thumbnail": None,
            }
        )
        result2 = await coordinator._async_update_data()
        item2 = result2.items_by_profile["p1"][0]
        self.assertEqual(item2["episode_title"], "La strada del re")

    async def test_dedup_exclude_100_and_up_next(self) -> None:
        hass = MagicMock()
        hass.config_entries = MagicMock()
        entry = sys.modules["homeassistant.config_entries"].ConfigEntry(
            data={
                "access_token": "tok",
                "refresh_token": "ref",
                "expires_at": 9999999999.0,
            }
        )
        api = MagicMock()
        api.async_get_profiles = AsyncMock(
            return_value=[{"id": "p1", "profile_index": 1, "name": "Simone"}]
        )
        # 1) Series A: S01E02 at 100% (newest, updated_at=500) + S01E01 at 40% (older, updated_at=100)
        #    -> Must dedup and advance to S01E03 (progress 0.0)!
        # 2) Series B: S01E02 at 100% (last aired episode, updated_at=400) + S01E01 at 50% (older, updated_at=50)
        #    -> Must be excluded completely (no fallback to S01E01)!
        # 3) Movie C: at 100% -> Must be excluded!
        api.async_get_watch_progress = AsyncMock(
            return_value=[
                {
                    "content_id": "ttSeriesA",
                    "content_type": "series",
                    "season": 1,
                    "episode": 2,
                    "position": 1000,
                    "duration": 1000,
                    "updated_at": 500,
                },
                {
                    "content_id": "ttSeriesA",
                    "content_type": "series",
                    "season": 1,
                    "episode": 1,
                    "position": 400,
                    "duration": 1000,
                    "updated_at": 100,
                },
                {
                    "content_id": "ttSeriesB",
                    "content_type": "series",
                    "season": 1,
                    "episode": 2,
                    "position": 1000,
                    "duration": 1000,
                    "updated_at": 400,
                },
                {
                    "content_id": "ttSeriesB",
                    "content_type": "series",
                    "season": 1,
                    "episode": 1,
                    "position": 500,
                    "duration": 1000,
                    "updated_at": 50,
                },
                {
                    "content_id": "ttMovieC",
                    "content_type": "movie",
                    "position": 3600,
                    "duration": 3600,
                    "updated_at": 300,
                },
            ]
        )
        cinemeta = MagicMock()

        async def fake_meta(content_type, content_id):
            if content_id == "ttSeriesA":
                return {
                    "name": "Series A",
                    "background": "https://bg/a.jpg",
                    "videos": [
                        {"id": "ttSeriesA:1:1", "season": 1, "episode": 1, "name": "Ep 1"},
                        {"id": "ttSeriesA:1:2", "season": 1, "episode": 2, "name": "Ep 2"},
                        {
                            "id": "ttSeriesA:1:3",
                            "season": 1,
                            "episode": 3,
                            "name": "Ep 3 Next",
                            "thumbnail": "https://ep/a_1_3.jpg",
                        },
                    ],
                }
            if content_id == "ttSeriesB":
                return {
                    "name": "Series B",
                    "background": "https://bg/b.jpg",
                    "videos": [
                        {"id": "ttSeriesB:1:1", "season": 1, "episode": 1, "name": "Ep 1"},
                        {"id": "ttSeriesB:1:2", "season": 1, "episode": 2, "name": "Finale"},
                    ],
                }
            return None

        cinemeta.async_get_meta = AsyncMock(side_effect=fake_meta)
        cache = nuvio_cache.MetadataCache(hass=None)

        coordinator = nuvio_coord.NuvioDataUpdateCoordinator(
            hass, entry, api=api, cinemeta=cinemeta, cache=cache
        )
        result = await coordinator._async_update_data()
        items = result.items_by_profile["p1"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["content_id"], "ttSeriesA")
        self.assertEqual(items[0]["season"], 1)
        self.assertEqual(items[0]["episode"], 3)
        self.assertEqual(items[0]["video_id"], "ttSeriesA:1:3")
        self.assertEqual(items[0]["progress"], 0.0)
        self.assertEqual(items[0]["episode_title"], "Ep 3 Next")
        self.assertEqual(items[0]["thumbnail"], "https://ep/a_1_3.jpg")


if __name__ == "__main__":
    unittest.main()
