from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from collection.archive_inventory import inventory


class ArchiveInventoryTest(unittest.TestCase):
    def test_shared_listing_deduplicates_and_dates_follow_meeting_day(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            html = """
            <a href="/kokura/racecard/81202611280300/">Day 3</a>
            <a href="/kokura/racecard/81202611280300/?duplicate=1">Duplicate</a>
            <a href="/kokura/racecard/81202611280100/">Out of range</a>
            <a href="https://example.com/gifu/racecard/43202611300100/">Foreign host</a>
            """
            paths = [root / f"{index}.zip" for index in range(3)]
            for path in paths[:2]:
                with ZipFile(path, "w") as archive:
                    archive.writestr("response.html", html)
            paths[-1].write_bytes(b"invalid zip")
            result = inventory(paths, date(2026, 11, 29), date(2026, 11, 30))

        self.assertEqual(result["meeting_days_observed"], 1)
        self.assertEqual(result["meeting_day_links_observed"][0]["race_date"], "2026-11-30")
        self.assertEqual(result["days_without_listing_links_in_inputs"], ["2026-11-29"])
        self.assertEqual(result["listings_with_distinct_sha256"], 1)
        self.assertEqual(result["archives"][0]["detail_html_members"], 0)
        self.assertIn("error", result["archives"][-1])
        self.assertIsNone(result["national_target_races"])
