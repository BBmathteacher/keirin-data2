"""Ver.3.0 monthly bank update: daily winner counts, storage rules and monthly versions (synthetic data)."""
from fractions import Fraction
import json
from pathlib import Path
import tempfile
import unittest

from daily_ops import bank_counts, bank_seed, bank_store, bank_verify
from scoring.v30 import bank_monthly
from scoring.v30.banks import load_registry, points_for

HEAD = "<tr><th>着</th><th>枠番</th><th>車番</th><th>選手名</th><th>着差</th><th>上り</th><th>決</th><th>SB</th></tr>"


def page(name, rows):
    body = "".join(f"<tr><td>{p}</td><td>1</td><td>{c}</td><td>x</td><td></td><td>11.0</td><td>{m}</td><td></td></tr>"
                   for p, c, m in rows)
    return (f'<html><span class="Race_Name">{name}</span><table id="All_Result_Table">{HEAD}{body}</table></html>').encode()


def raw(folder, pages, status="ok"):
    detail = Path(folder) / "detail_raw"
    detail.mkdir(parents=True)
    manifest = []
    for n, (venue, content) in enumerate(pages, 1):
        internal = f"{venue}20261208" + "01" + f"{n:02d}"
        if content is None:
            manifest.append({"race_id": internal, "record_type": "official_result", "status": "error"})
            continue
        (detail / f"{internal}.html").write_bytes(content)
        manifest.append({"race_id": internal, "record_type": "official_result", "status": "raw_only_unverified"})
    (detail / "manifest.json").write_text(json.dumps(manifest))
    (Path(folder) / "collection_status.json").write_text(json.dumps({"result": status, "detail_failed": 0, "list_failed": 0}))
    return Path(folder)


class Counts(unittest.TestCase):
    def test_men_only_dead_heat_and_missing_methods(self):
        with tempfile.TemporaryDirectory() as folder:
            doc = bank_counts.count(raw(folder, [
                ("43", page("Ａ級 特予選", [("1着", 2, "捲"), ("2着", 1, "マ")])),
                ("43", page("Ｓ級 決勝", [("1着", 3, "逃"), ("1着", 5, "差")])),   # dead heat: two winners
                ("43", page("Ａ級チャレンジ 一般", [("1着", 4, "ク")])),             # other label
                ("43", page("Ｌ級ガールズ 予選", [("1着", 1, "逃")])),               # excluded
                ("24", page("Ａ級 一般", [])),                                       # no winner (cancelled)
            ]), "2026-12-08")
        self.assertEqual(doc["venues"], {"43": {"races": 3, "winners": 4, "escape": 1, "makuri": 1, "sashi": 1,
                                                "other": 1}})
        self.assertEqual(doc["excluded"], {"girls": 1, "no_winner": 1})
        self.assertTrue(doc["complete"])

    def test_unpublished_method_or_failed_fetch_is_incomplete_not_zero(self):
        with tempfile.TemporaryDirectory() as folder:
            doc = bank_counts.count(raw(folder, [("43", page("Ａ級 一般", [("1着", 2, "")])), ("43", None)]), "2026-12-08")
        self.assertEqual(doc["venues"], {})
        self.assertEqual(doc["excluded"], {"fetch_failed": 1, "method_unpublished": 1})
        self.assertFalse(doc["complete"])


class FakeStore:
    def __init__(self):
        self.docs, self.writes = {}, 0

    def read(self, path):
        found = self.docs.get(path)
        return {"payload": json.loads(found), "updateTime": "t"} if found else None

    def write(self, path, payload, prior):
        if (prior is None) != (path not in self.docs):
            raise RuntimeError("precondition failed")
        self.docs[path], self.writes = json.dumps(payload), self.writes + 1

    def names(self, collection):
        return sorted(p.rsplit("/", 1)[-1] for p in self.docs if p.startswith(collection + "/"))


def day_doc(day, complete=True, venues=None):
    return {"format": "kr_bank_counts_v1", "day": day, "complete": complete, "excluded": {}, "collection": {},
            "venues": venues if venues is not None else {}}


class Storage(unittest.TestCase):
    def test_day_is_replaced_only_by_an_equally_complete_document(self):
        store = FakeStore()
        self.assertEqual(bank_store.put_counts(store, day_doc("2026-12-08", False)), "saved")
        self.assertEqual(bank_store.put_counts(store, day_doc("2026-12-08", True)), "saved")
        self.assertEqual(bank_store.put_counts(store, day_doc("2026-12-08", True)), "unchanged")
        self.assertEqual(bank_store.put_counts(store, day_doc("2026-12-08", False)), "kept_complete")
        self.assertEqual(store.writes, 2)

    def test_backfill_keeps_any_stored_complete_day(self):
        store = FakeStore()
        bank_store.put_counts(store, day_doc("2026-12-01", True, {"43": {"races": 1}}))
        newer = day_doc("2026-12-01", True, {"43": {"races": 2}})
        self.assertEqual(bank_store.put_counts(store, newer, keep_existing=True), "kept_complete")
        self.assertEqual(json.loads(store.docs["kr_admin_v1/bank_counts/days/2026-12-01"])["venues"]["43"]["races"], 1)
        self.assertEqual(bank_store.put_counts(store, day_doc("2026-12-02", False), keep_existing=True), "saved")
        self.assertEqual(bank_store.put_counts(store, day_doc("2026-12-02", True), keep_existing=True), "saved")

    def test_versions_are_written_once(self):
        store = FakeStore()
        self.assertEqual(bank_store.put_version(store, {"month": "2027-03", "x": 1}), "saved")
        self.assertEqual(bank_store.put_version(store, {"month": "2027-03", "x": 2}), "exists")
        self.assertEqual(json.loads(store.docs["kr_admin_v1/bank_versions/v30/2027-03"])["x"], 1)
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(bank_store.fetch_versions(store, Path(folder)), ["2027-03"])


class Seed(unittest.TestCase):
    def test_stored_ledger_days_match_the_counts_of_the_2026_12_version(self):
        data = bank_seed.ledger()
        october = [d for d in bank_monthly.days(*bank_monthly.period("2027-01")) if d < "2026-12-01"]
        docs = [bank_seed.count(data, day) for day in october]
        self.assertEqual(len(docs), 61)
        self.assertTrue(all(d["complete"] and d["format"] == bank_counts.FORMAT for d in docs))
        races = sum(v["races"] for d in docs for v in d["venues"].values())
        cancelled = sum(d["excluded"].get("no_winner", 0) for d in docs)
        ok = sum(1 for r in data["races"] if "2026-10-01" <= r["date"] <= "2026-11-30" and r["status"] == "ok")
        self.assertEqual(races, ok)
        self.assertEqual(sum(d["excluded"].get("girls", 0) for d in docs) + races + cancelled,
                         sum(1 for r in data["races"] if "2026-10-01" <= r["date"] <= "2026-11-30"))
        for day in ("2026-09-30", "2026-12-01"):  # September stays with the 2026-12 version; December is fetched
            self.assertRaises(ValueError, bank_seed.count, data, day)


class Verify(unittest.TestCase):
    def test_reports_missing_incomplete_inconsistent_and_ledger_differences(self):
        data = bank_seed.ledger()
        store = FakeStore()
        for day in ("2026-11-29", "2026-11-30"):
            bank_store.put_counts(store, bank_seed.count(data, day))
        report = bank_verify.verify(store, "2026-11-29", "2026-11-30", data)
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["by_month"]["2026-11"]["days"], 2)
        changed = bank_seed.count(data, "2026-11-30")
        code = next(iter(changed["venues"]))
        changed["venues"][code]["escape"] += 1
        changed["venues"][code]["winners"] += 1
        store.docs[f"{bank_store.COUNTS}/2026-11-30"] = json.dumps(changed)
        bank_store.put_counts(store, day_doc("2026-12-01", False, {"43": {"races": 2, "winners": 1, "escape": 1,
                                                                         "makuri": 0, "sashi": 0, "other": 0}}))
        report = bank_verify.verify(store, "2026-11-28", "2026-12-01", data)
        self.assertFalse(report["ok"])
        self.assertEqual((report["missing"], report["incomplete"], report["inconsistent_days"],
                          report["ledger_mismatch_days"]), (["2026-11-28"], ["2026-12-01"], ["2026-12-01"], ["2026-11-30"]))


class Monthly(unittest.TestCase):
    def test_repository_months_are_never_rebuilt(self):
        for month in ("2026-11", "2026-12"):
            self.assertEqual(bank_monthly.build_version(month, {}, "x"), (None, {"month": month, "status": "repository_version"}))

    def documents(self, month, venues):
        start, end = bank_monthly.period(month)
        return {d: day_doc(d, venues=venues if d == start.isoformat() else {}) for d in bank_monthly.days(start, end)}

    def test_period_is_the_three_previous_calendar_months(self):
        self.assertEqual([d.isoformat() for d in bank_monthly.period("2027-01")], ["2026-10-01", "2026-12-31"])
        self.assertEqual([d.isoformat() for d in bank_monthly.period("2027-03")], ["2026-12-01", "2027-02-28"])

    def test_incomplete_coverage_builds_nothing(self):
        docs = self.documents("2027-03", {})
        docs["2027-01-15"] = None
        version, summary = bank_monthly.build_version("2027-03", docs, "2027-03-01T09:17:00+09:00")
        self.assertIsNone(version)
        self.assertEqual((summary["status"], summary["missing_days"]), ("insufficient_coverage", 1))
        docs["2027-01-15"] = day_doc("2027-01-15", complete=False)
        self.assertEqual(bank_monthly.build_version("2027-03", docs, "x")[1]["incomplete_days"], 1)

    def test_rankings_use_exact_ratios_and_load_as_a_registry_version(self):
        venues = {f"{n:02d}": {"races": 40, "winners": 40, "escape": 40 - n, "makuri": n, "sashi": 0, "other": 0}
                  for n in range(1, 39)}
        venues["40"] = {"races": 3, "winners": 3, "escape": 1, "makuri": 1, "sashi": 1, "other": 0}
        version, summary = bank_monthly.build_version("2027-03", self.documents("2027-03", venues),
                                                      "2027-03-01T09:17:00+09:00")
        self.assertEqual(summary["status"], "built")
        escape = version["methods"]["escape"]
        self.assertEqual((escape["01"]["rank"], escape["01"]["points"]), (1, 15))
        self.assertEqual(Fraction(escape["40"]["ratio"]), Fraction(1, 3))
        sashi = version["methods"]["sashi"]
        self.assertEqual({r["rank"] for r in sashi.values()}, {1, 2})  # 39 venues tie at 0 (measured 0, not missing)
        self.assertEqual(sashi["01"]["points"], points_for(2))
        venues["41"] = dict(venues["40"])
        venues["42"] = {"races": 50, "winners": 50, "escape": 0, "makuri": 0, "sashi": 50, "other": 0}
        wide, summary = bank_monthly.build_version("2027-03", self.documents("2027-03", venues), "x")
        self.assertEqual((summary["status"], summary["ranked_venues"]["escape"]), ("built", 41))
        last = max(wide["methods"]["escape"].values(), key=lambda r: r["rank"])
        self.assertEqual((last["rank"], last["points"]), (41, -10))  # venue 42: 0/50 escape, below 40 others
        self.assertEqual(wide["methods"]["escape"]["42"], last)
        self.assertEqual({r["points"] for r in wide["methods"]["escape"].values() if r["rank"] >= 35}, {-10})
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "2027-03.json").write_text(json.dumps(version))
            self.assertEqual(len(load_registry([folder])), 1)


if __name__ == "__main__":
    unittest.main()
