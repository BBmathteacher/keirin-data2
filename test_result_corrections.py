"""決まり手 correction candidates: only a missing label is filled, and only when everything else agrees."""
import sys
from pathlib import Path
import unittest

from daily_ops import result_corrections as rc

sys.path.insert(0, str(Path(__file__).parent / "kp-analytics" / "firestore-review"))
from publish_official import unwire, wire  # noqa: E402


def row(number, techniques=(None, None, None), yen=320, status="final"):
    places = [{"car_number": car, "place": car, "status": "placed"} for car in (1, 2, 3)]
    for place, label in zip(places, techniques):
        if label is not ...:
            place["technique"] = label
    return {"venue_code": "45", "race_number": number, "status": status, "captured_at": "2026-12-09T12:00:00Z",
            "places": places, "payouts": [{"kind": "ワイド", "status": "ok", "cars": [1, 2], "yen": yen}],
            "complete_ticket_types": ["ワイド"]}


STORED = {"schema_version": "1", "race_date": "2026-12-09", "publication_status": "approved_official_results_v1",
          "races": [row(1, (..., ..., ...)), row(2), row(3), row(4, ("逃", None, None))]}


def keyed(document):
    """The stored form: race_keys are {venue_code, race_number} maps in race order."""
    return document | {"race_keys": [{"venue_code": r["venue_code"], "race_number": r["race_number"]}
                                      for r in document["races"]]}


class Classify(unittest.TestCase):
    def test_classes(self):
        fresh = {("45", 1): row(1, ("捲", "マ", None)) | {"captured_at": "later"},
                 ("45", 2): row(2), ("45", 3): row(3, ("差", None, None), yen=330),
                 ("45", 4): row(4, ("捲", None, None))}
        report = rc.compare(STORED, fresh)
        self.assertEqual(report["races_by_class"], {"identical": ["45/2"], "other_difference": ["45/3", "45/4"],
                                                    "technique_only": ["45/1"]})
        self.assertEqual(report["labels_to_fill"], {"捲": 1, "マ": 1})
        self.assertEqual(report["places_without_label_after"], 1)
        self.assertEqual(rc.classify(row(5), None), "not_in_fresh")

    def test_correction_fills_only_missing_labels_and_keeps_every_other_field(self):
        fresh = {("45", 1): row(1, ("捲", "マ", None)) | {"captured_at": "later"}, ("45", 2): row(2)}
        document = rc.corrected(STORED, fresh)
        first = document["races"][0]
        self.assertEqual([p.get("technique") for p in first["places"]], ["捲", "マ", None])
        self.assertEqual(first["captured_at"], "2026-12-09T12:00:00Z")  # the stored capture stays
        self.assertEqual(document["races"][1:], STORED["races"][1:])


class FakeResults:
    def __init__(self, document):
        self.prior = {"fields": wire(document)["mapValue"]["fields"], "updateTime": "t0"}
        self.commits = []

    def get(self, day):
        return 200, self.prior

    def commit(self, day, data, prior):
        assert prior is self.prior
        self.commits.append(data)
        return 200, {}


class FakeArchive:
    def __init__(self):
        self.docs = {}

    def read(self, path):
        return self.docs.get(path)

    def write(self, path, payload, prior):
        assert prior is None and path not in self.docs
        self.docs[path] = payload


class Apply(unittest.TestCase):
    def test_previous_document_is_archived_before_the_conditional_replace(self):
        stored = keyed(STORED | {"races": STORED["races"][:2]})
        results, archive = FakeResults(stored), FakeArchive()
        fresh = {("45", 1): row(1, ("捲", "マ", None)), ("45", 2): row(2)}
        self.assertEqual(rc.apply(results, archive, "2026-12-09", fresh, "45", "now"), "saved")
        (path, saved), = archive.docs.items()
        self.assertTrue(path.startswith(rc.REVISIONS + "/2026-12-09--"))
        self.assertEqual(saved["previous"], unwire({"mapValue": {"fields": results.prior["fields"]}}))
        self.assertEqual([p.get("technique") for p in results.commits[0]["races"][0]["places"]], ["捲", "マ", None])
        self.assertNotIn("updated_at", results.commits[0])
        self.assertEqual(results.commits[0]["race_keys"], stored["race_keys"])  # the store's key format
        self.assertEqual(saved["reason"], "winning_technique_fill")

    def test_any_other_difference_refuses_the_whole_day(self):
        stored = keyed(STORED | {"races": STORED["races"][:3]})
        results, archive = FakeResults(stored), FakeArchive()
        fresh = {("45", 1): row(1, ("捲", None, None)), ("45", 2): row(2), ("45", 3): row(3, yen=999)}
        self.assertEqual(rc.apply(results, archive, "2026-12-09", fresh, "45", "now"), "refused_other_difference")
        self.assertEqual((archive.docs, results.commits), ({}, []))

    def test_nothing_to_fill_is_unchanged(self):
        stored = keyed(STORED | {"races": [row(2)]})
        results, archive = FakeResults(stored), FakeArchive()
        self.assertEqual(rc.apply(results, archive, "2026-12-09", {("45", 2): row(2)}, "45", "now"), "unchanged")
        self.assertEqual(results.commits, [])

    def test_text_race_keys_are_restored_to_the_store_format_with_the_previous_version_kept(self):
        # 2026-12-12: the first apply wrote race_keys as "45/2" text; races themselves were correct.
        stored = keyed(STORED | {"races": [row(2), row(3)]})
        broken = stored | {"race_keys": ["45/2", "45/3"]}
        results, archive = FakeResults(broken), FakeArchive()
        fresh = {("45", 2): row(2), ("45", 3): row(3)}
        self.assertEqual(rc.apply(results, archive, "2026-12-09", fresh, "45", "now"), "saved")
        (saved,) = archive.docs.values()
        self.assertEqual((saved["reason"], saved["previous"]["race_keys"]), ("race_keys_format", ["45/2", "45/3"]))
        self.assertEqual(results.commits[0]["races"], stored["races"])
        self.assertEqual(results.commits[0]["race_keys"], stored["race_keys"])


if __name__ == "__main__":
    unittest.main()


class InternalFacts(unittest.TestCase):
    def setUp(self):
        from daily_ops import internal_corrections as ic
        self.ic = ic
        old = {"venue_code": "45", "venue_name": None, "grade": None, "period": None, "captured_at": None,
               "scheduled_start_at": "2026-12-09T14:30:00Z", "capture_id": "c", "model_id": None,
               "scoring": {"status": "unscored", "reason": "x", "missing": []}}
        self.internal = {"schema_version": "1", "race_date": "2026-12-09", "publication_status": "internal_all_races_v1",
                         "races": [old | {"race_number": n} for n in (5, 6, 7)] +
                                  [old | {"venue_code": "36", "race_number": 1}], "race_keys": []}
        self.public = {"races": [{"venue_code": "45", "race_number": 6, "period": "midnight"}]}
        self.names = {"45": "豊橋", "36": "小田原"}

    def test_only_exact_facts_are_proposed(self):
        report = self.ic.candidates(self.internal, self.public, self.names)
        self.assertEqual(report["fill"], {"venue_name": 4, "period": 3})
        # No approved race of venue 36: its period stays missing; grade and capture time are never restored.
        self.assertEqual(report["kept_missing"], {"period": 1, "grade": 4, "captured_at": 4})

    def test_conflicting_periods_give_no_evidence(self):
        public = {"races": self.public["races"] + [{"venue_code": "45", "race_number": 7, "period": "night"}]}
        self.assertEqual(self.ic.candidates(self.internal, public, self.names)["fill"], {"venue_name": 4})

    def test_apply_archives_then_replaces_conditionally(self):
        class Store(FakeResults):
            checked = []

            def check(self, document):
                self.checked.append(document)
        store, archive = Store(self.internal), FakeArchive()
        self.assertEqual(self.ic.apply(store, archive, self.public, self.names, "2026-12-09", "now"), "saved")
        self.assertEqual(len(archive.docs), 1)
        rows = store.commits[0]["races"]
        self.assertEqual([(r["venue_name"], r["period"], r["grade"], r["captured_at"]) for r in rows[:3]],
                         [("豊橋", "midnight", None, None)] * 3)
        self.assertEqual(store.checked, store.commits)
