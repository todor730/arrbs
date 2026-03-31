from __future__ import annotations

import unittest

from browser import BrowserManager
from config import BrowserConfig


class BrowserAttachTests(unittest.TestCase):
    def test_build_launch_kwargs_include_profile_directory(self) -> None:
        manager = BrowserManager(
            BrowserConfig(
                headless=False,
                executable_path=r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                user_data_dir=r"D:\Browsers\SportmarketProfile",
                profile_directory="Profile 7",
            )
        )
        kwargs = manager._build_launch_kwargs()
        self.assertEqual(kwargs["executable_path"], r"C:\Program Files\Google\Chrome\Application\chrome.exe")
        self.assertIn("--profile-directory=Profile 7", kwargs["args"])

    def test_urls_match_exact_path_when_query_missing_on_one_side(self) -> None:
        manager = BrowserManager(BrowserConfig())
        self.assertTrue(
            manager._urls_match(
                "https://pro.sportmarket.com/sportsbook/football/AU/10002376/2026-03-31,10079270,10028568",
                "https://pro.sportmarket.com/sportsbook/football/AU/10002376/2026-03-31,10079270,10028568?origin=sportsbook",
            )
        )

    def test_urls_do_not_match_when_paths_differ(self) -> None:
        manager = BrowserManager(BrowserConfig())
        self.assertFalse(
            manager._urls_match(
                "https://pro.sportmarket.com/sportsbook/football/AU/10002376/2026-03-31,10079270,10028568",
                "https://pro.sportmarket.com/sportsbook/football/AU/10002376/2026-03-31,10079270,99999999",
            )
        )


if __name__ == "__main__":
    unittest.main()
