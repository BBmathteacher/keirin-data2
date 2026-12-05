"""Research adapter smoke test, with the pinned official source tree."""
import csv
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
import os


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


@unittest.skipUnless(os.environ.get("KR_STEP7_REFERENCE"), "requires pinned release worktree")
class ResearchBacktest(unittest.TestCase):
    def test_quality_b_reference_scoring_and_digest_gate(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            command = [sys.executable, "-m", "research.november_backtest",
                       "--reference", os.environ["KR_STEP7_REFERENCE"]]
            ledger, cards, results, payouts = [], [], [], []
            for race, group, grade, rider, label in (
                    (1, "challenge", "F2", "A3", "チャレンジ予選"),
                    (2, "a12", "F2", "A1", "Ａ級予選"),
                    (3, "s", "F1", "S1", "Ｓ級予選")):
                identity = dict(race_date="2026-11-03", venue_code="48", race_number=race)
                ledger.append(identity | dict(rider_group=group, grade=grade, race_class=label, cancelled=False,
                                              scheduled_start_at="2026-11-03T15:00:00+09:00"))
                acquisition = dict(source_url="https://example.test/result", source_sha256="b"*64,
                                   retrieved_at="2026-11-30T12:00:00+09:00")
                for car in range(1, 5):
                    cards.append(identity | dict(car_number=car, name=f"選手{car}", listed_riders=4,
                        score=100-car, term=125 if car == 1 else 100, escape=6 if car == 1 else 0,
                        makuri=0, sashi=0, mark=1, win=30 if car == 1 else 5, top3=70,
                        first=4, second=3, third=3, other=5, direct_contest="", quality="B",
                        rider_class=rider, line=1 if car < 4 else 2, line_position=car if car < 4 else 1,
                        source_url=f"https://keirin.netkeiba.com/race/entry/?race_id=2026110348{race:02}",
                        source_sha256="a"*64, retrieved_at="2026-11-30T12:00:00+09:00"))
                    results.append(identity | acquisition | dict(car_number=car, name=f"選手{car}",
                                                                 place=car, place_status="placed"))
                for ticket, pairs in (("ワイド", ["1=2", "1=3", "2=3"]), ("2車複", ["1=2"]), ("2車単", ["1-2"])):
                    payouts.extend(identity | acquisition | dict(ticket_type=ticket, combination=pair,
                                   payout_status="paid", yen=200) for pair in pairs)
            for name, rows in (("races", ledger), ("cards", cards)):
                write_csv(root / (name + ".csv"), rows)
            frozen = root / "frozen.json"
            digest = subprocess.check_output(command + ["freeze", "--ledger", str(root/"races.csv"), "--cards",
                                                       str(root/"cards.csv"), "--out", str(frozen)], text=True).strip()
            data = json.loads(frozen.read_text())
            self.assertEqual(data["independent_matches"], {"ordinary": 3, "conditional_no_contest": 3})
            self.assertTrue(all(r["observed_contest"] is None for r in data["races"]))
            self.assertEqual([r["status"] for r in data["races"][::2]], ["unscored"] * 3)
            self.assertEqual([r["status"] for r in data["races"][1::2]], ["scored"] * 3)
            args = command + ["evaluate", "--frozen", str(frozen), "--outcomes", str(root), "--out", str(root/"report")]
            self.assertNotEqual(subprocess.run(args+["--digest", "bad"], capture_output=True).returncode, 0)
            write_csv(root / "results.csv", results)
            write_csv(root / "payouts.csv", payouts)
            subprocess.run(args+["--digest", digest], check=True)
            with (root/"report/bands.csv").open(encoding="utf-8-sig") as file:
                bands = list(csv.DictReader(file))
            self.assertEqual(len(bands), 2 * 5 * 21 * 4)
            self.assertTrue(all(r["hit_pct"] == "" and r["roi_pct"] == "" for r in bands if r["valid"] == "0"))
            with (root/"report/settlement.csv").open(encoding="utf-8-sig") as file:
                statuses = {(r["ticket"],r["status"]) for r in csv.DictReader(file)}
            self.assertIn(("exacta_forward","hit"), statuses)
            self.assertIn(("exacta_reverse","miss"), statuses)
            site = root / "site-candidate"
            subprocess.run([sys.executable, "-m", "research.november_statistics", "--reference",
                            os.environ["KR_STEP7_REFERENCE"], "--frozen", str(frozen), "--digest", digest,
                            "--outcomes", str(root), "--out", str(site)], check=True)
            candidate = json.loads((site / "statistics-candidate.json").read_text())
            self.assertFalse(candidate["official_statistics_eligible"])
            for models in candidate["conditions"].values():
                self.assertEqual(len(models), 8)
                self.assertTrue(all(len(section["rows"]) == 80 for section in models.values()))
            s_escape = candidate["conditions"]["conditional_no_contest"]["s_escape"]
            self.assertEqual(s_escape["counts"]["scored"], 1)
            self.assertEqual(sum(r["hits"] for r in s_escape["rows"] if r["ticket"] == "exacta_forward"), 1)
            self.assertEqual(sum(r["hits"] for r in s_escape["rows"] if r["ticket"] == "exacta_reverse"), 0)
            self.assertEqual(candidate["conditions"]["ordinary"]["challenge"]["counts"]["unscored"], 1)
