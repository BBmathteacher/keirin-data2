"""Synthetic fixture tests for public scoring adaptation and archive diagnosis."""
from copy import deepcopy
from hashlib import sha256
import csv
import io
import json
from pathlib import Path
import tempfile
import unittest

from archived_pair_audit import audit
from seven_public_adapter import adapt, rank_of
from validate_publication import STATS, instant


DAY = "2026-12-03"
CAPTURE = "1" * 64
SOURCE = "2" * 64
CATALOG = "3" * 64
KEY = dict(race_date=DAY, venue_code="01", race_number=1)
STAMP = DAY + "T01:00:00Z"
START = DAY + "T03:00:00Z"
IDS = KEY | dict(capture_id=CAPTURE, model_id="challenge", model_version="2.2")


def csv_bytes(records):
    buf = io.StringIO()
    csv_out = csv.DictWriter(buf, fieldnames=records[0].keys())
    csv_out.writeheader()
    csv_out.writerows(records)
    return buf.getvalue().encode()


def fixture(raw=44, exact="110/3", rounded="36.67"):
    final = IDS | dict(group="all_final", status="scored", adopted_models='["challenge"]', lead=1, partner=2,
                      cutoff=STAMP, scheduled_start_at=START, score=raw)
    normalized = final | dict(group="challenge", model_maximum=120, conversion_version="1.0",
                              normalized_exact=exact, normalized_display=rounded)
    riders = [dict(car_number=car, grade="A3", name=name,
                   stats={field: 0 for field in STATS}) for car, name in enumerate(("甲", "乙"), 1)]
    rows = [KEY | dict(capture_id=CAPTURE, source_sha256=SOURCE, captured_at=STAMP,
        scheduled_start_at=START, car_number=r["car_number"], record_type="pre_race_snapshot",
        eligibility="verified_pre_race", features={field: dict(status="ok", value=value) for field, value in
        (r["stats"] | {"name": r["name"], "grade": r["grade"]}).items()}) for r in riders]
    display = dict(riders=riders, lines=[{"cars":[1,2]}], tickets=[{"kind":"ワイド","cars":[1,2]}],
                   breakdown=[{"label":"試験","points":raw}], bank_adjustment=0, selection_reason="試験用固定値")
    evidence = IDS | dict(source_sha256=SOURCE, catalog_sha256=CATALOG, venue_name="試験場", grade="A3",
                          period="day", rank=rank_of(exact), scored_at=DAY + "T01:20:00Z", display=display)
    final, normalized = csv_bytes([final]), csv_bytes([normalized])
    reviewed = dict(final_sha256=sha256(final).hexdigest(), normalized_sha256=sha256(normalized).hexdigest(),
                    source_mode="strict",
                    races=[evidence], approved_models=[{"name":"challenge","version":"2.2","catalog_sha256":CATALOG}])
    return final, normalized, reviewed, rows


class Adapter(unittest.TestCase):
    def run_case(self, fixture_data):
        return adapt(*fixture_data, now=instant(DAY + "T02:00:00Z"))

    def test_verified_projection_and_conversion(self):
        artifact, audit = self.run_case(fixture())
        record, = artifact["records"]
        self.assertEqual(audit["converted"], 1)
        self.assertEqual((record["score"], record["score_100"]), (44, 36.67))
        self.assertEqual(record["display"]["riders"][0]["stats"]["H"], 0)
        self.assertEqual(record["captured_at"], STAMP)

    def test_zero_score_and_rejected_wrong_normalization(self):
        record, = self.run_case(fixture(0, "0", "0.00"))[0]["records"]
        self.assertEqual((record["score"], record["score_100"]), (0, 0))
        artifact, audit = self.run_case(fixture(44, "110/3", "36.66"))
        self.assertFalse(artifact["records"])
        self.assertEqual(audit["excluded"], {"normalized score verification failed":1})

    def test_approved_rank_must_follow_rank_policy(self):
        for raw, exact, rounded, rank in ((96, "80", "80.00", "SS"), (90, "75", "75.00", "S"),
                                          (84, "70", "70.00", "A"), (72, "60", "60.00", "B"),
                                          (71, "355/6", "59.17", "ランク外")):
            with self.subTest(raw=raw):
                record, = self.run_case(fixture(raw, exact, rounded))[0]["records"]
                self.assertEqual(record["rank"], rank)
        data = fixture(96, "80", "80.00")
        data[2]["races"][0]["rank"] = "S"
        self.assertEqual(self.run_case(data)[1]["excluded"], {"approved rank differs from rank policy": 1})

    def test_refuses_missing_feature_and_forged_display(self):
        # Schema 2 (approved 2026-12-07): a gap in the capture is published only as null with its reason.
        data = fixture()
        data[3][0]["features"]["H"] = {"status":"not_published","value":None}
        self.assertIn("missing value differs from capture:H", self.run_case(data)[1]["excluded"])
        rider = data[2]["races"][0]["display"]["riders"][0]
        rider["stats"]["H"], rider["missing"] = None, {"H": "not_published"}
        bundle, audit = self.run_case(data)
        self.assertEqual(audit["excluded"], {})
        self.assertEqual(bundle["records"][0]["display"]["riders"][0]["missing"], {"H": "not_published"})
        data = fixture()
        data[3][0]["features"]["H"] = {"status":None,"value":None}
        self.assertIn("missing pre-race feature:H", self.run_case(data)[1]["excluded"])
        data = fixture()
        data[2]["races"][0]["display"]["riders"][0]["stats"]["H"] = 1
        self.assertIn("approved display differs from capture:H", self.run_case(data)[1]["excluded"])

    def test_rejects_unapproved_source_and_result_leak(self):
        data = fixture()
        review = data[2].copy()
        review["races"] = []
        self.assertEqual(self.run_case((*data[:2],review,data[3]))[1]["excluded"], {"missing publication approval":1})
        review["source_mode"] = "retrospective"
        with self.assertRaisesRegex(ValueError,"strict timeline"):
            self.run_case((*data[:2],review,data[3]))
        late = deepcopy(data[3])
        late[0]["record_type"] = "official_result"
        self.assertIn("pre-race snapshot evidence differs", self.run_case((*data[:3],late))[1]["excluded"])
        with self.assertRaisesRegex(ValueError,"CSV digest"):
            self.run_case((data[0] + b" ", *data[1:]))

    def test_bad_final_race_key_does_not_drop_unrelated_valid_row(self):
        final, normalized, reviewed, snapshots = fixture()
        good, = csv.DictReader(io.StringIO(final.decode()))
        final = csv_bytes([good, good | {"race_number":"invalid"}])
        reviewed["final_sha256"] = sha256(final).hexdigest()
        _, audit = self.run_case((final, normalized, reviewed, snapshots))
        self.assertEqual(audit["converted"], 1)
        self.assertEqual(audit["excluded"], {"invalid final race key":1})

    def test_archive_only_exact_race_and_driver_keys_join(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, _, _, pre = fixture()
            (root/"pre_race_snapshot.json").write_text(json.dumps(pre + [pre[0] | {"race_number":2}]))
            official = [r | dict(captured_at=START, capture_id="4"*64, record_type="official_result") for r in pre]
            (root/"official_result.json").write_text(json.dumps(official + [official[0] | {"race_number":3}]))
            self.assertEqual(audit(root)["causes"], {"joined":1,"missing_official_result":1,"missing_verified_pre_race":1})
            (root/"official_result.json").write_text(json.dumps([official[0]]))
            self.assertEqual(audit(root)["causes"]["rider_keys_differ"], 1)


if __name__ == "__main__":
    unittest.main()
