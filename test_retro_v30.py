"""December research store: cards captured after the start are scored apart (never as pre-race), with and
without the bank adjustment as independent runs, and re-scored identically from the store."""
import json
from pathlib import Path
import tempfile
import unittest

from backtest import retro_v30 as rv
from scoring.seven import replay
from test_scoring_v30 import bank, division_max, note


def observed(rows):
    return [dict(r, record_type="observed_racecard", eligibility="observed_after_start",
                 captured_at="2026-12-13T09:00:00+09:00") for r in rows]


def makuri_pre_race():
    rows = division_max("makuri")
    for row in rows:
        row["features"]["escape"]["value"] = 0
    return rows


def makuri_rows():
    return observed(makuri_pre_race())


def entries_document(rows):
    first = rows[0]
    return {"format": rv.FORMAT_ENTRIES, "day": first["race_date"], "failed_entries": 0,
            "quality": {"races": 1, "riders": len(rows)}, "collection": {},
            "races": [{"race_date": first["race_date"], "venue_code": first["venue_code"],
                       "race_number": first["race_number"], "capture_id": first["capture_id"],
                       "captured_at": first["captured_at"], "scheduled_start_at": first["scheduled_start_at"],
                       "capture_kind": "after_start", "snapshot": "observed_racecard.json", "rows": rows,
                       "annotation": {"group": "a12", **note()}, "missing_items": {}}]}


class Snapshot(unittest.TestCase):
    def test_production_freeze_ignores_cards_captured_after_the_start(self):
        with tempfile.TemporaryDirectory() as folder:
            race = Path(folder) / "2026-12-08" / "01" / "01"
            race.mkdir(parents=True)
            (race / "observed_racecard.json").write_text(json.dumps(makuri_rows()), encoding="utf-8")
            self.assertEqual(replay.freeze_v30([Path(folder)], {}, {"a" * 64: note()}, {}, bank()), [])
            research = rv.freeze_cards(Path(folder), {}, {"a" * 64: note()}, {}, bank(), "observed_racecard.json")
            (race / "pre_race_snapshot.json").write_text(json.dumps(makuri_pre_race()), encoding="utf-8")
            (race / "observed_racecard.json").unlink()
            production = replay.freeze_v30([Path(folder)], {}, {"a" * 64: note()}, {}, bank())
        self.assertEqual(len(research), 1)
        # Same engine result as the production freeze of the same rows.
        self.assertEqual(research[0]["audit"]["integrated"], production[0]["audit"]["integrated"])


class Results(unittest.TestCase):
    def test_results_are_packed_in_the_official_results_format(self):
        common = dict(race_date="2026-12-07", venue_code="43", race_number=9, captured_at="2026-12-13T00:00:00+00:00",
                      capture_id="a" * 64, source_sha256="b" * 64)
        with tempfile.TemporaryDirectory() as folder:
            race = Path(folder) / "n" / "2026-12-07" / "43" / "09"
            race.mkdir(parents=True)
            (race / "official_result.json").write_text(json.dumps([
                common | dict(record_type="official_result", car_number=3, place=1, place_status="placed",
                              winning_technique="捲"),
                common | dict(record_type="official_result", car_number=1, place=2, place_status="placed",
                              winning_technique=None)]))
            (race / "payout.json").write_text(json.dumps([
                common | dict(record_type="payout", ticket_type="2車複", combination="1=3", status="ok", yen=410)]))
            rv.pack_results("2026-12-07", Path(folder) / "n", Path(folder) / "r.json.gz")
            stored = rv.read_gz(Path(folder) / "r.json.gz")
        (row,) = stored["races"]
        self.assertEqual((row["race_date"], row["venue_code"], row["race_number"]), ("2026-12-07", "43", 9))
        self.assertEqual((stored["failed"], row["status"], row["complete_ticket_types"]), ({}, "final", ["2車複"]))
        self.assertEqual([p["cars"] for p in row["payouts"]], [[1, 3]])


class Store(unittest.TestCase):
    def test_score_modes_are_independent_labelled_and_reproducible(self):
        document = entries_document(makuri_rows())
        with_bank = rv.score_mode([document], True)
        without = rv.score_mode([document], False)
        (race,), (plain,) = with_bank["races"], without["races"]
        self.assertEqual((race["capture_kind"], race["bank_before_available"]), ("after_start", False))
        self.assertEqual(race["captured_at"], "2026-12-13T09:00:00+09:00")  # the real capture time is kept
        self.assertEqual(race["model_id"], plain["model_id"])
        self.assertTrue(with_bank["candidates"])
        self.assertTrue(all(c["capture_kind"] == "after_start" and c["item_audit"] for c in with_bank["candidates"]))
        bank_items = [json.loads(c["item_audit"])["bank"] for c in without["candidates"] if c["status"] == "scored"]
        self.assertTrue(all(i["points"] == 0 and i["inputs"]["missing"] for i in bank_items))
        with tempfile.TemporaryDirectory() as folder:
            store = Path(folder)
            rv.write_gz(store / "entries" / "2026-12-08.json.gz", document)
            self.assertEqual(rv.score(store), 0)
            summary = json.loads((store / "scores" / "summary.json").read_text("utf-8"))
            self.assertTrue(summary["bank"]["reproduced_from_store"] and summary["no_bank"]["reproduced_from_store"])
            self.assertEqual(rv.verify(store), 0)
            lead, partner = int(race["lead"]), int(race["partner"])
            result = {"race_date": "2026-12-08", "venue_code": "01", "race_number": 1, "status": "final",
                      "complete_ticket_types": ["ワイド", "2車複"],
                      "places": [{"car_number": lead, "place": 1, "status": "placed"},
                                 {"car_number": partner, "place": 2, "status": "placed"}],
                      "payouts": [{"kind": "ワイド", "status": "ok", "cars": sorted([lead, partner]), "yen": 200},
                                  {"kind": "2車複", "status": "ok", "cars": sorted([lead, partner]), "yen": 600}]}
            rv.write_gz(store / "results" / "2026-12-08.json.gz", {"format": rv.FORMAT_RESULTS, "races": [result]})
            report = rv.analyze(store, None)
        flat = report["modes"]["bank"]["performance"]["flat_100"][f"rank:{race['rank']}"]
        self.assertEqual((flat["ワイド"]["hits"], flat["2車複"]["returned"]), (1, 600))
        self.assertEqual(report["modes"]["bank"]["coverage"]["with_result"], 1)
        month = report["modes"]["bank"]["performance"]["flat_100"]["month:2026-12"]
        self.assertEqual(month["ワイド"]["hits"], 1)
        self.assertEqual(sum(report["bank_transitions"].values()), 1)


class NominalTimeIsResearchOnly(unittest.TestCase):
    """The nominal cutoff (start - 1 s) exists only in memory for the engine call. It never replaces the real
    capture time, never reaches the store, and no production path can use it."""

    def test_stored_rows_keep_their_real_capture_and_outputs_keep_both_times_apart(self):
        import copy
        document = entries_document(makuri_rows())
        before = copy.deepcopy(document)
        engine_rows, cutoff, bank_cutoff = rv.engine_view(document["races"][0]["rows"])
        self.assertEqual(document, before)  # the adapter returns new rows; the stored rows are untouched
        start = document["races"][0]["scheduled_start_at"]
        self.assertLess(rv.datetime.fromisoformat(cutoff), rv.datetime.fromisoformat(start))
        self.assertEqual(bank_cutoff, "2026-12-13T09:00:00+09:00")  # the real capture time
        self.assertTrue(all(r["captured_at"] == cutoff for r in engine_rows))
        scored = rv.score_mode([document], True)
        self.assertEqual(document, before)
        for race in scored["races"]:
            self.assertEqual(race["capture_kind"], "after_start")
            self.assertEqual(race["captured_at"], "2026-12-13T09:00:00+09:00")
            self.assertNotEqual(race["engine_cutoff"], race["captured_at"])
            self.assertLess(rv.datetime.fromisoformat(race["engine_cutoff"]),
                            rv.datetime.fromisoformat(race["scheduled_start_at"]))
        self.assertTrue(all(c["capture_kind"] == "after_start" for c in scored["candidates"]))
        self.assertEqual(scored["format"], rv.FORMAT_SCORES)

    def test_the_production_engine_still_refuses_cards_captured_after_the_start(self):
        from scoring.formal import snapshot_context
        rows = makuri_rows()
        with self.assertRaisesRegex(ValueError, "verified pre-race"):
            snapshot_context(rows, rows[0]["captured_at"])
        relabelled = [dict(r, record_type="pre_race_snapshot", eligibility="verified_pre_race") for r in rows]
        with self.assertRaisesRegex(ValueError, "before scheduled start"):
            snapshot_context(relabelled, relabelled[0]["captured_at"])  # the real (late) time is refused

    def test_no_production_path_imports_or_invokes_the_research_adapter(self):
        root = Path(__file__).parent
        production = [*root.glob("daily_ops/*.py"), *root.glob("scoring/**/*.py"), *root.glob("collection/*.py"),
                      *root.glob("kp-analytics/firestore-review/*.py"), *root.glob("kp-analytics/*.mjs"),
                      *root.glob(".github/workflows/kr-*.yml")]
        self.assertTrue(production)
        defining = root / "collection" / "netkeirin_collect.py"  # defines the flag (default off)
        for path in production:
            text = path.read_text(encoding="utf-8")
            words = ("retro_v30", "engine_view", "freeze_cards") + (
                () if path == defining else ("--include-started", "include_started=True"))
            for word in words:
                self.assertFalse(word in text, f"{path.relative_to(root)} uses {word}")
        self.assertIn("include_started=False", defining.read_text(encoding="utf-8"))
        daily = (root / ".github/workflows/kr-daily-ops.yml").read_text(encoding="utf-8")
        self.assertIn("python -m collection.netkeirin_collect", daily)  # the daily collector skips started races


if __name__ == "__main__":
    unittest.main()
