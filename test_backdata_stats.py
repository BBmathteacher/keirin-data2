"""Research statistics for BACK DATA: aggregates only, built from the stored files, saved only to the
administrator-only research document and never to the official collections."""
import json
import tempfile
import unittest
from pathlib import Path

from backtest import backdata_stats as bs
from backtest import research_stats_store as rs
from backtest.retro_v30 import write_gz

DAY = "2026-12-10"
STAKES = {"SS": 2000, "S": 2000, "A": 1000, "B": 500}


def result(lead, partner, wide=200, quinella=600):
    return {"race_date": DAY, "venue_code": "28", "race_number": 1, "status": "final",
            "complete_ticket_types": ["ワイド", "2車複"],
            "places": [{"car_number": lead, "place": 1, "status": "placed"},
                       {"car_number": partner, "place": 2, "status": "placed"}],
            "payouts": [{"kind": "ワイド", "status": "ok", "cars": sorted([lead, partner]), "yen": wide},
                        {"kind": "2車複", "status": "ok", "cars": sorted([lead, partner]), "yen": quinella}]}


def scores(rank, applied=True):
    bank = {"condition": "escape ratio competition rank" if applied else "bank_unavailable_at_cutoff", "points": 0}
    race = {"race_date": DAY, "venue_code": "28", "race_number": 1, "status": "scored", "rank": rank,
            "model_id": "a12_escape", "lead": 1, "partner": 2}
    other = {"race_date": DAY, "venue_code": "28", "race_number": 2, "status": "excluded", "rank": None,
             "model_id": None, "lead": None, "partner": None}
    candidate = {"status": "scored", "item_audit": json.dumps({"bank": bank})}
    return {"races": [race, other], "candidates": [candidate]}


def month(root, ranks=("B", "B", "B", "A", "ランク外", "ランク外"), applied=True, official=False):
    store = Path(root) / "2026-12"
    rows = [{"withdrawn": False, "features": {"line": {"status": "ok"}, "score": {"status": "missing"}}}]
    write_gz(store / "entries" / f"{DAY}.json.gz", {"day": DAY, "quality": {"races": 3, "riders": 21, "annotated": 2},
                                                     "races": [{"rows": rows}, {"rows": []}]})
    write_gz(store / ("results_official" if official else "results") / f"{DAY}.json.gz",
             {"races": [result(1, 2)]})
    for (label, series), rank in zip(bs.CONDITIONS, ranks):
        write_gz(store / "series" / series / f"{label}.json.gz", scores(rank, applied and label != "0"))
    return store


def build(store):
    return bs.build(store, "c0ffee", "code", "2026-12-13T18:30:00+09:00", STAKES)


class Statistics(unittest.TestCase):
    def test_rows_coverage_and_conditions(self):
        with tempfile.TemporaryDirectory() as root:
            document = build(month(root))
        rows = {(r[1], r[2], r[4]): r for r in document["rows"]}
        self.assertEqual(rows[("100", "B", "ワイド")][5:], [1, 1, 1, 200])
        self.assertEqual(rows[("100", "B", "2車複")][5:], [1, 1, 1, 600])
        self.assertEqual(rows[("50", "A", "ワイド")][2], "A")
        self.assertEqual({r[1] for r in document["rows"]}, {"timeline", "100", "75", "50", "25", "0"})
        self.assertFalse(document["series"]["timeline"]["future_information"])
        self.assertTrue(document["series"]["sensitivity"]["future_information"])
        self.assertIn("未来情報", document["notes"]["sensitivity"])
        self.assertEqual(document["coverage"], [[DAY, 3, 21, 2, 1, 1, 1, 1, 0, 1]])
        self.assertTrue(document["bank_effect"])
        self.assertEqual(document["bank_applied"]["0"]["bank_applied"], 0)
        self.assertIn("発走後", document["notes"]["after_start"])

    def test_no_bank_version_for_the_month_is_stated(self):
        with tempfile.TemporaryDirectory() as root:
            document = build(month(root, ranks=("B",) * 6, applied=False))
        self.assertFalse(document["bank_effect"])
        self.assertIn("適用されない", document["notes"]["timeline"])

    def test_official_results_are_used(self):
        with tempfile.TemporaryDirectory() as root:
            document = build(month(root, official=True))
        self.assertEqual(document["coverage"][0][5], 1)
        self.assertEqual(sum(r[7] for r in document["rows"] if r[1] == "100"), 2)

    def test_no_single_race_or_rider_data(self):
        with tempfile.TemporaryDirectory() as root:
            document = build(month(root))
        text = json.dumps(document, ensure_ascii=False)
        for key in ("lead", "partner", "car_number", "venue_code", "race_number", "places", "payouts"):
            self.assertNotIn(f'"{key}"', text)
        self.assertRaises(ValueError, bs.check, document | {"extra": {"lead": 1}})
        self.assertRaises(ValueError, bs.check, document | {"rows": [[DAY, "100", "B", "a12_escape", "ワイド", 1, 1, 2, 0]]})

    def test_missing_condition_is_refused(self):
        with tempfile.TemporaryDirectory() as root:
            store = month(root)
            (store / "series" / "sensitivity" / "50.json.gz").unlink()
            self.assertRaises(FileNotFoundError, build, store)


class FakeStore:
    def __init__(self):
        self.documents, self.writes = {}, []

    def read(self, path):
        found = self.documents.get(path)
        return {"payload": json.loads(found), "updateTime": "t"} if found else None

    def write(self, path, payload, prior):
        self.writes.append(path)
        self.documents[path] = rs.packed(payload)[0]


class Store(unittest.TestCase):
    def setUp(self):
        with tempfile.TemporaryDirectory() as root:
            self.document = build(month(root))

    def test_only_the_research_document_is_written(self):
        store = FakeStore()
        self.assertEqual(rs.put(store, self.document), ("saved", "kr_admin_v1/research_stats/months/2026-12"))
        self.assertEqual(store.writes, ["kr_admin_v1/research_stats/months/2026-12"])
        self.assertEqual(rs.put(store, self.document)[0], "unchanged")
        newer = self.document | {"generated_at": "2026-12-14T00:00:00+09:00"}
        self.assertEqual(rs.put(store, newer)[0], "replaced")
        self.assertRaises(ValueError, rs.put, store, self.document)  # older never replaces newer
        self.assertTrue(all(p.startswith("kr_admin_v1/research_stats/months/") for p in store.writes))

    def test_dry_run_writes_nothing(self):
        store = FakeStore()
        self.assertEqual(rs.put(store, self.document, dry_run=True)[0], "dry_run")
        self.assertEqual(store.writes, [])

    def test_only_research_documents_are_accepted(self):
        for change in ({"schema_version": "1"}, {"label": "正式"}, {"month": "latest"}):
            self.assertRaises(ValueError, rs.put, FakeStore(), self.document | change)

    def test_official_collections_are_not_named(self):
        source = Path(rs.__file__).read_text(encoding="utf-8")
        code = source.split('"""', 2)[2]
        self.assertNotIn("kr_analytics_daily_v1", code)
        self.assertNotIn("kr_analytics_results_v1", code)


if __name__ == "__main__":
    unittest.main()
