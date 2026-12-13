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
        self.assertEqual(sum(report["bank_transitions"].values()), 1)


if __name__ == "__main__":
    unittest.main()
