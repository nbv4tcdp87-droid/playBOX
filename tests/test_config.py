from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from playbox.config import (
    valid_max_volume_percent,
    DEFAULT_SLEEP_TIMER_MINUTES,
    LIBRARY_SORT_AUTHOR,
    LIBRARY_SORT_TITLE,
    MAX_SLEEP_TIMER_MINUTES,
    SCREEN_SAVER_PLAYBOX,
    SCREEN_SAVER_CLOCK,
    AppConfig,
    PodcastConfig,
    config_path,
    load_config,
    save_config,
    saved_auth_tokens,
    update_auth_tokens,
    valid_library_sort_mode,
    valid_sleep_timer_minutes,
)


class ConfigTest(unittest.TestCase):
    def test_library_sort_defaults_to_title_and_validates_modes(self) -> None:
        self.assertEqual(AppConfig().library_sort_mode, LIBRARY_SORT_TITLE)
        self.assertEqual(valid_library_sort_mode(LIBRARY_SORT_AUTHOR), LIBRARY_SORT_AUTHOR)
        self.assertEqual(valid_library_sort_mode("unknown"), LIBRARY_SORT_TITLE)

    def test_config_saves_library_sort_mode(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.dict("os.environ", {"PLAYBOX_CONFIG_DIR": temp_dir}, clear=False):
                save_config(AppConfig(library_sort_mode=LIBRARY_SORT_AUTHOR))

                self.assertEqual(load_config().library_sort_mode, LIBRARY_SORT_AUTHOR)

    def test_config_saves_refresh_token_and_rotates_matching_login(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.dict("os.environ", {"PLAYBOX_CONFIG_DIR": temp_dir}, clear=False):
                save_config(
                    AppConfig(
                        server_url="https://books.example.com",
                        token="old-access",
                        refresh_token="old-refresh",
                        username="playbox",
                    )
                )

                updated = update_auth_tokens(
                    "https://books.example.com/",
                    "playbox",
                    "new-access",
                    "new-refresh",
                )

                self.assertTrue(updated)
                self.assertEqual(saved_auth_tokens("https://books.example.com", "playbox"), (
                    "new-access",
                    "new-refresh",
                ))

    def test_token_rotation_cannot_overwrite_a_different_login(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.dict("os.environ", {"PLAYBOX_CONFIG_DIR": temp_dir}, clear=False):
                save_config(
                    AppConfig(
                        server_url="https://books.example.com",
                        token="current-access",
                        refresh_token="current-refresh",
                        username="another-user",
                    )
                )

                updated = update_auth_tokens(
                    "https://books.example.com",
                    "playbox",
                    "stale-access",
                    "stale-refresh",
                )

                self.assertFalse(updated)
                self.assertEqual(load_config().token, "current-access")

    def test_config_dir_environment_override_is_used_for_load_and_save(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.dict("os.environ", {"PLAYBOX_CONFIG_DIR": temp_dir}, clear=False):
                save_config(AppConfig(server_url="https://books.example.com", token="token", username="playbox"))

                path = Path(temp_dir) / "config.json"
                self.assertEqual(config_path(), path)
                self.assertTrue(path.exists())
                self.assertEqual(load_config().username, "playbox")
                self.assertTrue(load_config().control_click_enabled)

    def test_config_saves_control_click_setting(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.dict("os.environ", {"PLAYBOX_CONFIG_DIR": temp_dir}, clear=False):
                save_config(AppConfig(control_click_enabled=False))

                self.assertFalse(load_config().control_click_enabled)

    def test_spoken_navigation_is_disabled_by_default_and_can_be_saved(self) -> None:
        self.assertFalse(AppConfig().spoken_navigation_enabled)
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.dict("os.environ", {"PLAYBOX_CONFIG_DIR": temp_dir}, clear=False):
                save_config(AppConfig(spoken_navigation_enabled=True))

                self.assertTrue(load_config().spoken_navigation_enabled)

    def test_config_saves_screen_saver_mode(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.dict("os.environ", {"PLAYBOX_CONFIG_DIR": temp_dir}, clear=False):
                save_config(AppConfig(screen_saver_mode=SCREEN_SAVER_CLOCK))

                self.assertEqual(load_config().screen_saver_mode, SCREEN_SAVER_CLOCK)

    def test_sleep_timer_is_disabled_by_default(self) -> None:
        config = AppConfig()

        self.assertFalse(config.sleep_timer_enabled)
        self.assertEqual(config.sleep_timer_minutes, DEFAULT_SLEEP_TIMER_MINUTES)

    def test_config_saves_sleep_timer_settings(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.dict("os.environ", {"PLAYBOX_CONFIG_DIR": temp_dir}, clear=False):
                save_config(AppConfig(sleep_timer_enabled=True, sleep_timer_minutes=45))
                config = load_config()

        self.assertTrue(config.sleep_timer_enabled)
        self.assertEqual(config.sleep_timer_minutes, 45)

    def test_sleep_timer_minutes_are_validated(self) -> None:
        self.assertEqual(valid_sleep_timer_minutes("not-a-number"), DEFAULT_SLEEP_TIMER_MINUTES)
        self.assertEqual(valid_sleep_timer_minutes(0), 1)
        self.assertEqual(valid_sleep_timer_minutes(999), MAX_SLEEP_TIMER_MINUTES)

    def test_config_saves_podcasts(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.dict("os.environ", {"PLAYBOX_CONFIG_DIR": temp_dir}, clear=False):
                save_config(
                    AppConfig(
                        podcasts=[
                            PodcastConfig(
                                url="https://podcasts.apple.com/us/podcast/example/id123",
                                title="Example Show",
                                author="Example Parent",
                                feed_url="https://feeds.example.com/show.xml",
                                book_id="podcast:apple:123",
                            )
                        ]
                    )
                )

                podcast = load_config().podcasts[0]

        self.assertEqual(podcast.title, "Example Show")
        self.assertEqual(podcast.author, "Example Parent")
        self.assertEqual(podcast.feed_url, "https://feeds.example.com/show.xml")
        self.assertEqual(podcast.book_id, "podcast:apple:123")

    def test_old_config_without_podcast_setting_starts_empty(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "config.json"
            path.write_text('{"server_url": "https://books.example.com"}', encoding="utf-8")
            with patch.dict("os.environ", {"PLAYBOX_CONFIG_DIR": temp_dir}, clear=False):
                podcasts = load_config().podcasts

        self.assertEqual(podcasts, [])

    def test_saved_empty_podcast_list_is_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "config.json"
            path.write_text('{"podcasts": []}', encoding="utf-8")
            with patch.dict("os.environ", {"PLAYBOX_CONFIG_DIR": temp_dir}, clear=False):
                self.assertEqual(load_config().podcasts, [])

    def test_config_falls_back_to_playbox_screen_saver_for_unknown_mode(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "config.json"
            path.write_text('{"screen_saver_mode": "unknown"}', encoding="utf-8")
            with patch.dict("os.environ", {"PLAYBOX_CONFIG_DIR": temp_dir}, clear=False):
                self.assertEqual(load_config().screen_saver_mode, SCREEN_SAVER_PLAYBOX)

    def test_a_config_saved_with_the_removed_screen_saver_options_still_loads(self) -> None:
        # "books" (moving book titles) and the dim level only did anything on the old OLED and are gone.
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "config.json"
            path.write_text('{"screen_saver_mode": "books", "screen_saver_dim_percent": 25}', encoding="utf-8")
            with patch.dict("os.environ", {"PLAYBOX_CONFIG_DIR": temp_dir}, clear=False):
                config = load_config()
                self.assertEqual(config.screen_saver_mode, SCREEN_SAVER_PLAYBOX)
                self.assertFalse(hasattr(config, "screen_saver_dim_percent"))
                save_config(config)
                self.assertNotIn("screen_saver_dim_percent", path.read_text(encoding="utf-8"))


class MaximumVolumeSettingTest(unittest.TestCase):
    def test_there_is_no_limit_until_one_is_chosen(self) -> None:
        self.assertEqual(AppConfig().max_volume_percent, 100)

    def test_a_written_value_never_becomes_louder_than_it_says(self) -> None:
        for written, read in ((60, 60), ("45", 45), (72, 70), (3, 20), (500, 100), ("loud", 100), (None, 100), (float("inf"), 100)):
            self.assertEqual(valid_max_volume_percent(written), read, written)

    def test_the_limit_is_saved_and_read_back(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict("os.environ", {"PLAYBOX_CONFIG_PATH": str(Path(directory) / "config.json")}):
                save_config(AppConfig(max_volume_percent=55))

                self.assertEqual(load_config().max_volume_percent, 55)


if __name__ == "__main__":
    unittest.main()
