from copy import deepcopy
from tempfile import TemporaryDirectory
from pathlib import Path
import json
import subprocess
import sys
import unittest

from scoring.formal import evaluate, load_catalog, validate_model

CUTOFF = "2026-12-03T11:30:00+09:00"


def predicate(field, op, value):
    return {"feature": field, "op": op, "value": value}


# Synthetic numbers exercise the engine. They are not a formal scoring table.
FIXTURE = {
    "version": "test", "status": "approved", "missing_material": [],
    "approval_references": ["synthetic-test-only"],
    "candidate_conditions": [predicate("escape", "ge", 1)],
    "tie_fields": ["escape", "win", "first", "other"],
    "adjustments": [
        {"id": "base", "when": [], "points": 80},
        {"id": "bonus", "when": [predicate({"ratio": ["first", "other"]}, "ge", 1)], "points": 30},
        {"id": "deduction", "when": [predicate("win", "eq", 0)], "points": -10},
    ],
}


def rider(car, escape=1, win=20, first=2, other=2):
    return {
        "schema_version": "1", "record_type": "pre_race_snapshot", "eligibility": "verified_pre_race",
        "race_date": "2026-12-03", "venue_code": "01", "race_number": 1,
        "source_url": "https://keirin.kdreams.jp/test/racedetail/0120261203010001/",
        "captured_at": "2026-12-03T11:00:00+09:00", "scheduled_start_at": "2026-12-03T12:00:00+09:00",
        "capture_id": "a" * 64, "source_sha256": "b" * 64, "parser_version": "test",
        "car_number": car, "withdrawn": False,
        "features": {key: {"value": val, "status": "ok"}
                     for key, val in dict(escape=escape, win=win, first=first, other=other).items()},
    }


class FormalScoringTest(unittest.TestCase):
    def run_model(self, rows, model=FIXTURE, cutoff=CUTOFF):
        return evaluate("fixture", model, rows, cutoff)

    def test_catalog_exposes_eight_separate_held_models(self):
        catalog, digest = load_catalog()
        self.assertEqual(len(catalog["models"]), 8)
        self.assertEqual(len(digest), 64)
        for identifier, model in catalog["models"].items():
            with self.subTest(identifier=identifier):
                result = evaluate(identifier, model, [rider(1)], CUTOFF)
                self.assertEqual((result["status"], result["score"], result["candidates"]), ("held", None, []))

    def test_independent_recalculation_and_highest_candidate(self):
        rows = [rider(3, first=2, other=4), rider(2, win=0), rider(1), rider(4, escape=0)]
        result = self.run_model(rows)
        # Independent integer comparison for positive denominators, with an explicit deduction.
        expected = {row["car_number"]: 80 + 30 * (row["features"]["first"]["value"] >= row["features"]["other"]["value"])
                    - 10 * (row["features"]["win"]["value"] == 0)
                    for row in rows if row["features"]["escape"]["value"] >= 1}
        self.assertEqual(expected, {1: 110, 2: 100, 3: 80})
        self.assertEqual({item["car_number"]: item["score"] for item in result["candidates"]
                          if item["score"] is not None}, expected)
        self.assertEqual(result["selected_car_numbers"], [1])
        self.assertEqual([part["applied_points"] for part in result["candidates"][1]["adjustments"]], [80, 30, -10])
        self.assertEqual(result["candidates"][3]["reason"], "not_a_candidate")

    def test_equal_scores_require_complete_identical_extraction(self):
        accepted = self.run_model([rider(2), rider(1)])
        self.assertEqual((accepted["score"], accepted["selected_car_numbers"]), (110, [1, 2]))
        rejected = self.run_model([rider(1, win=25), rider(2, win=30)])
        self.assertEqual((rejected["status"], rejected["score"], rejected["selected_car_numbers"]),
                         ("rejected", None, []))
        fixture = deepcopy(FIXTURE)
        fixture["tie_fields"].append("H")
        self.assertEqual(self.run_model([rider(1), rider(2)], fixture)["status"], "rejected")

    def test_missing_and_zero_denominator_hold_without_hiding_other_scores(self):
        first = rider(1)
        first["features"]["win"] = {"value": None, "status": "not_published"}
        second = rider(2, other=0)
        result = self.run_model([first, second, rider(3)])
        self.assertEqual(result["status"], "held")
        self.assertIsNone(result["score"])
        self.assertEqual([item["score"] for item in result["candidates"]], [None, None, 110])
        self.assertIsNone(result["candidates"][1]["adjustments"][1]["applied_points"])

    def test_cannot_mix_captures_or_use_results_or_future_observations(self):
        normal = rider(1)
        variants = [
            ([normal, rider(1)], CUTOFF),
            ([normal, rider(2) | {"capture_id": "c" * 64}], CUTOFF),
            ([normal | {"record_type": "official_result"}], CUTOFF),
            ([normal | {"source_url": normal["source_url"] + "?pageType=result"}], CUTOFF),
            ([normal | {"payout": 100}], CUTOFF),
            ([normal | {"features": normal["features"] | {"result": {"value": 1, "status": "ok"}}}], CUTOFF),
            ([normal], "2026-12-03T10:00:00+09:00"),
            ([normal], normal["scheduled_start_at"]),
        ]
        for rows, cutoff in variants:
            with self.subTest(rows=rows, cutoff=cutoff):
                with self.assertRaises(ValueError):
                    self.run_model(rows, cutoff=cutoff)

    def test_110_ceiling_unknown_fields_and_approval_guard(self):
        for change in ("ceiling", "future", "approval"):
            fixture = deepcopy(FIXTURE)
            if change == "ceiling":
                fixture["adjustments"][0]["points"] += 1
            elif change == "future":
                fixture["candidate_conditions"][0]["feature"] = "payout"
            else:
                fixture["approval_references"] = []
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_model(fixture)

    def test_cli_writes_held_audit_without_overwriting(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            capture, output = root / "capture.json", root / "audit.json"
            capture.write_text(json.dumps([rider(1)]), encoding="utf-8")
            command = [sys.executable, "-m", "scoring.formal", "--model", "challenge_a_v22",
                       "--snapshot", str(capture), "--cutoff", CUTOFF, "--out", str(output)]
            subprocess.run(command, check=True, capture_output=True)
            original = output.read_bytes()
            audit = json.loads(original)
            self.assertEqual(audit["reason"], "official_specification_unavailable")
            self.assertEqual(len(audit["catalog_sha256"]), 64)
            self.assertNotEqual(subprocess.run(command, capture_output=True).returncode, 0)
            self.assertEqual(output.read_bytes(), original)
