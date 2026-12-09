"""Scoring Ver.3.0: maxima, boundaries, safety conditions, bank rankings and independent recalculation."""
from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path
import random
import unittest

from scoring.v30 import engine, oracle
from scoring.v30.banks import EVIDENCE, build, load_registry, points_for

CUTOFF = "2026-12-08T11:30:00+09:00"
ROOT = Path(__file__).parent


def car(n, line, grade="A1", **values):
    base = dict(grade=grade, score=80, win=10, top3=30, escape=0, makuri=0, sashi=0, mark=0, term=100,
                first=5, second=3, third=2, other=10, line=line)
    features = {k: {"value": v, "status": "ok" if v is not None else "not_published"}
                for k, v in (base | values).items()}
    return {"schema_version": "1", "record_type": "pre_race_snapshot", "eligibility": "verified_pre_race",
            "race_date": "2026-12-08", "venue_code": "01", "race_number": 1,
            "source_url": "https://keirin.netkeiba.com/race/entry/?race_id=202612080101",
            "captured_at": "2026-12-08T11:00:00+09:00", "scheduled_start_at": "2026-12-08T12:00:00+09:00",
            "capture_id": "a" * 64, "source_sha256": "b" * 64, "parser_version": "test",
            "car_number": n, "withdrawn": False, "features": features}


def bank(rank=1, venue="01"):
    row = {"rank": rank, "points": points_for(rank), "ratio": "1/2"}
    return [{"version": "test", "available_at": "2026-12-05T21:11:51+09:00", "period_end": "2026-11-30",
             "ranges": engine.RULES["bank"]["ranges"],
             "methods": {m: {venue: row} for m in ("escape", "makuri", "sashi")}}]


def note(division="a12", **overrides):
    base = {"capture_id": "a" * 64, "source_sha256": "b" * 64, "race_type": "予選", "contest": False,
            "evidence": "synthetic"}
    if division != "challenge":
        base["meeting"] = "F1"
    return base | overrides


def set_values(rows, n, **values):
    for k, v in values.items():
        rows[n - 1]["features"][k] = {"value": v, "status": "ok" if v is not None else "not_published"}


def division_max(method, grade="A1"):
    s = grade.startswith("S")
    big = 120 if s else 100
    key = {"escape": "escape", "makuri": "makuri", "sashi": "sashi"}[method]
    front = dict(score=big, win=60, top3=100, escape=9 if method != "makuri" else 3)
    front["makuri"] = 9 if method == "makuri" else 0
    back = dict(score=big - 5, win=60, top3=90, sashi=9 if method == "sashi" else 0)
    rows = [car(1, "1:1", grade, **front), car(2, "1:2", grade, **back),
            car(3, "1:3", grade), car(4, "1:4" if method != "makuri" else "3:1", grade),
            car(5, "2:1", grade), car(6, "2:2", grade)]
    if key == "sashi":
        set_values(rows, 1, escape=3)
    return rows


def challenge_max():
    rows = [car(1, "1:1", "A3", term=125, escape=9, top3=90, win=65, score=70),
            car(2, "1:2", "A3", score=95, top3=80, mark=12),
            car(3, "1:3", "A3"), car(4, "1:4", "A3"),
            car(5, "2:1", "A3", win=40), car(6, "2:2", "A3"), car(7, "2:3", "A3")]
    return rows


class Base(unittest.TestCase):
    def division(self, rows, division="a12", registry=None, **note_values):
        n = note(division, **note_values)
        result = engine.score_division(division, rows, CUTOFF, registry or bank(), n)
        oracle.compare(result, rows, division, n)
        return result

    def challenge(self, rows, registry=None, **note_values):
        n = note("challenge", **note_values)
        result = engine.score_challenge(rows, CUTOFF, registry or bank(), n)
        oracle.compare(result, rows, "challenge", n)
        return result

    def items(self, winner):
        return {k: v["points"] for k, v in winner["items"].items()}


class Maxima(Base):
    def test_every_model_reaches_its_declared_maximum(self):
        self.assertEqual(engine.MAXIMA, {"challenge": 115, "a12_escape": 115, "a12_makuri": 105, "a12_sashi": 110,
                                         "s_escape": 115, "s_makuri": 105, "s_sashi": 110})
        result = self.challenge(challenge_max())
        self.assertEqual((result["status"], result["score"], result["selected_car_number"]), ("scored", 115, 1))
        for division, grade in (("a12", "A1"), ("s", "S1")):
            for method in ("escape", "makuri", "sashi"):
                with self.subTest(division=division, method=method):
                    state = self.division(division_max(method, grade), division)["models"][method]
                    self.assertEqual(state["winner"]["score"], engine.MAXIMA[f"{division}_{method}"],
                                     self.items(state["winner"]))

    def test_item_maxima_add_up_to_the_model_maxima(self):
        # Positive item ceilings from the specification table (先頭・番手・ライン・バンク・種別).
        sections = {"challenge": (35, 45, 10, 15, 10), "escape": (45, 35, 10, 15, 10),
                    "makuri": (45, 35, 0, 15, 10), "sashi": (35, 45, 5, 15, 10)}
        self.assertEqual(sum(sections["challenge"]), engine.MAXIMA["challenge"])
        for method in ("escape", "makuri", "sashi"):
            for division in ("a12", "s"):
                self.assertEqual(sum(sections[method]), engine.MAXIMA[f"{division}_{method}"])
        sashi = self.items(self.division(division_max("sashi"))["models"]["sashi"]["winner"])
        self.assertEqual(sashi["lead_top3"] + sashi["lead_win"] + sashi["lead_rank"] + sashi["lead_score_bonus"], 35)
        self.assertEqual(sashi["method_most"] + sashi["second_top3"] + sashi["second_win"] + sashi["second_rank"]
                         + sashi["second_score_bonus"], 45)


class Boundaries(Base):
    def lead(self, method="escape", division="a12", **values):
        rows = division_max(method, "S1" if division == "s" else "A1")
        set_values(rows, 1, **values)
        return self.items(self.division(rows, division)["models"][method]["winner"])

    def test_lead_top3_and_win(self):
        for value, points in ((0, 0), (45, 9), (45.01, 10), (50, 10), (54.99, 10), (55, 11), (75, 15), (100, 15)):
            self.assertEqual(self.lead(top3=value)["lead_top3"], points, value)
        for value, points in ((40, 9), (45, 10), (49.99, 10), (70, 15)):
            self.assertEqual(self.lead(division="s", top3=value)["lead_top3"], points, value)
        # steps are truncated toward zero (existing convention): 25.01-34.99 stay at the base
        for value, points in ((19.99, 0), (20, 3), (24.99, 4), (25, 4), (25.01, 5), (30, 5), (34.99, 5), (35, 6), (55, 10), (90, 10)):
            self.assertEqual(self.lead(win=value)["lead_win"], points, value)
        for value, points in ((14.99, 0), (15, 3), (25, 5), (30, 6)):
            self.assertEqual(self.lead(division="s", win=value)["lead_win"], points, value)

    def test_score_threshold_and_ranks(self):
        self.assertEqual(self.lead(score=Decimal("89.99"))["lead_score_bonus"], 0)
        self.assertEqual(self.lead(score=90)["lead_rank"], 8)  # only the partner (95) is higher
        self.assertEqual(self.lead(division="s", score=Decimal("109.99"))["lead_score_bonus"], 0)
        self.assertEqual(self.lead(division="s", score=110)["lead_score_bonus"], 5)
        rows = division_max("escape")
        for n, score in ((3, 99), (4, 98), (5, 89), (6, 88)):
            set_values(rows, n, score=score)
        for score, rank_points in ((100, 10), (98.5, 8), (97, 6), (90, 4), (88.5, 2), (50, 0)):
            set_values(rows, 1, score=score)
            winner = self.division(rows)["models"]["escape"]["winner"]
            self.assertEqual(self.items(winner)["lead_rank"], rank_points, score)

    def test_second_rank_excludes_the_lead_and_top3_steps(self):
        rows = division_max("escape")
        set_values(rows, 2, score=50)
        for n, score in ((3, 99), (4, 60)):
            set_values(rows, n, score=score)
        self.assertEqual(self.items(self.division(rows)["models"]["escape"]["winner"])["second_rank"], 0)
        set_values(rows, 3, score=40)
        set_values(rows, 5, score=40)
        set_values(rows, 6, score=40)
        # without the lead: car 4 (60) first, car 2 (50) second
        self.assertEqual(self.items(self.division(rows)["models"]["escape"]["winner"])["second_rank"], 10)
        for value, points in ((30, 0), (41.99, 4), (42, 4), (44.99, 5), (45, 5), (47.99, 5), (48, 6), (100, 15)):
            rows = division_max("escape")
            set_values(rows, 2, top3=value)
            self.assertEqual(self.items(self.division(rows)["models"]["escape"]["winner"])["second_top3"], points, value)

    def test_sashi_win_table(self):
        for value, points in ((60, 5), (40, 5), (39.99, 4), (35, 4), (30, 3), (25, 2), (20, 1), (19.99, 0)):
            rows = division_max("sashi")
            set_values(rows, 1, win=value)
            set_values(rows, 2, win=value)
            items = self.items(self.division(rows)["models"]["sashi"]["winner"])
            self.assertEqual((items["lead_win"], items["second_win"]), (points, points), value)
        rows = division_max("sashi", "S1")
        set_values(rows, 1, win=15)
        self.assertEqual(self.items(self.division(rows, "s")["models"]["sashi"]["winner"])["lead_win"], 1)

    def test_rival_win_counts_only_the_highest_rider(self):
        for value, points in ((35, 0), (35.01, -5), (39.99, -5), (40, -6), (55, -9), (60, -10), (100, -10)):
            rows = division_max("escape")
            set_values(rows, 5, win=value)
            set_values(rows, 6, win=value)
            self.assertEqual(self.items(self.division(rows)["models"]["escape"]["winner"])["rival_win"], points, value)
        rows = division_max("escape", "S1")
        set_values(rows, 5, win=Decimal("30.01"))
        self.assertEqual(self.items(self.division(rows, "s")["models"]["escape"]["winner"])["rival_win"], -5)
        rows = challenge_max()
        for value, points in ((40, 0), (40.01, -5), (45, -6), (65, -10)):
            set_values(rows, 5, win=value)
            self.assertEqual(self.items(self.challenge(rows)["candidates"][0])["rival_win"], points, value)

    def test_rival_rank_one_including_ties(self):
        rows = division_max("escape")
        set_values(rows, 5, score=100)
        self.assertEqual(self.items(self.division(rows)["models"]["escape"]["winner"])["rival_rank"], -5)

    def test_line_sizes(self):
        expected = {"escape": {2: 0, 3: 5, 4: 10, 5: 10}, "makuri": {2: 0, 3: 0, 4: 0}, "sashi": {2: 0, 3: 5, 4: 5}}
        for method, table in expected.items():
            for size, points in table.items():
                rows = division_max(method)
                for n in range(3, 7):
                    set_values(rows, n, line=f"1:{n}" if n <= size else f"2:{n - size}")
                if size >= 5:
                    rows.append(car(7, "2:1"))
                    set_values(rows, 6, line="2:2")
                state = self.division(rows)["models"][method]
                self.assertEqual(self.items(state["winner"])["main_size"], points, (method, size))
        for method in ("makuri", "sashi"):
            for longest, points in ((2, 0), (3, -5), (4, -10)):
                rows = division_max(method)
                set_values(rows, 3, line="1:3")
                set_values(rows, 4, line="2:3" if longest >= 3 else "1:4")
                if method == "makuri":
                    set_values(rows, 4, line="2:3" if longest >= 3 else "3:1")
                if longest == 4:
                    rows.append(car(7, "2:4"))
                state = self.division(rows)["models"][method]
                self.assertEqual(state["status"], "scored")  # 4車以上でも対象外にしない
                self.assertEqual(self.items(state["winner"])["rival_size"], points, (method, longest))
        rows = division_max("escape")
        rows.append(car(7, "2:3"))
        rows.append(car(8, "2:4"))
        self.assertEqual(self.items(self.division(rows)["models"]["escape"]["winner"])["rival_size"], 0)

    def test_challenge_items(self):
        result = self.challenge(challenge_max())
        items = self.items(result["candidates"][0])
        self.assertEqual((items["second_rank"], items["second_top3"], items["second_mark"]), (15, 20, 10))
        rows = challenge_max()
        set_values(rows, 5, term=125)
        set_values(rows, 6, term=129)
        set_values(rows, 7, escape=12)
        items = self.items(self.challenge(rows)["candidates"][0])
        self.assertEqual((items["rival_young"], items["lead_escape_rank"]), (-10, 0))
        self.assertNotIn("rival_escape", items)  # 別線の逃げ回数による減点は廃止
        for value, points in ((50, 10), (52.99, 10), (53, 11), (47, 9), (20, 0), (100, 20)):
            rows = challenge_max()
            set_values(rows, 2, top3=value)
            self.assertEqual(self.items(self.challenge(rows)["candidates"][0])["second_top3"], points, value)

    def test_race_types(self):
        for label, points in (("予選", 10), ("特予選", 10), ("一般", 5), ("特一般", 5), ("選抜", 5), ("準決勝", 0),
                              ("特選", 0), ("初日特選", 0), ("決勝", 0), ("A級予選", 10)):
            state = self.division(division_max("escape"), race_type=label)["models"]["escape"]
            self.assertEqual(self.items(state["winner"])["race_type"], points, label)
        self.assertEqual(self.items(self.challenge(challenge_max(), race_type="準決勝")["candidates"][0])["race_type"], 5)
        held = self.division(division_max("escape"), race_type="不明")
        self.assertEqual(held["integrated"]["reason"], "race_type_unknown")


class Safety(Base):
    def test_missing_is_not_zero(self):
        rows = division_max("escape")
        set_values(rows, 1, escape=None)
        self.assertEqual(self.division(rows)["models"]["escape"]["status"], "unscored")
        set_values(rows, 1, escape=0)
        state = self.division(rows)["models"]["escape"]
        self.assertEqual((state["status"], state["candidates"][0]["reason"]), ("excluded", "method_below_minimum"))
        rows = division_max("escape")
        set_values(rows, 5, win=None)
        self.assertEqual(self.division(rows)["models"]["escape"]["status"], "unscored")

    def test_direct_contest_and_line(self):
        self.assertEqual(self.division(division_max("escape"), contest=True)["integrated"]["reason"],
                         "direct_contest_confirmed")
        self.assertEqual(self.division(division_max("escape"), contest=None)["integrated"]["status"], "unscored")
        self.assertEqual(self.challenge(challenge_max(), contest=True)["status"], "excluded")
        rows = division_max("escape")
        set_values(rows, 3, line=None)
        self.assertEqual(self.division(rows)["integrated"]["reason"], "line_unknown")

    def test_single_rider_is_never_a_candidate(self):
        rows = division_max("escape")
        set_values(rows, 1, line="3:1")
        state = self.division(rows)["models"]["escape"]
        self.assertNotIn(1, [c["lead"] for c in state["candidates"] if c["status"] == "scored"])

    def test_result_pages_and_other_originals_are_refused(self):
        with self.assertRaises(ValueError):
            engine.score_division("a12", division_max("escape"), CUTOFF, bank(), note(capture_id="c" * 64))

    def test_bank_missing_or_not_yet_available(self):
        state = self.division(division_max("escape"), registry=bank(venue="99"))["models"]["escape"]
        self.assertEqual(state["winner"]["items"]["bank"]["points"], 0)
        self.assertTrue(state["winner"]["items"]["bank"]["inputs"]["missing"])
        early = engine.score_division("a12", division_max("escape"), CUTOFF, bank(), note(),
                                      research_bank_cutoff="2026-12-05T21:00:00+09:00")
        self.assertEqual(early["models"]["escape"]["winner"]["items"]["bank"]["condition"], "bank_unavailable_at_cutoff")


class Integration(Base):
    def test_highest_100_point_score_wins_across_models(self):
        rows = division_max("escape")
        set_values(rows, 1, makuri=9, top3=80)
        result = self.division(rows)
        values = {m: Fraction(result["integrated"]["normalized"][m]) for m in result["integrated"]["normalized"]}
        best = max(values, key=values.get)
        self.assertEqual(result["integrated"]["representative"], best)
        escape, makuri = (result["models"][m]["winner"]["score"] for m in ("escape", "makuri"))
        self.assertGreater(escape, makuri)
        self.assertEqual(best, "makuri" if Fraction(makuri, 105) > Fraction(escape, 115) else "escape")


class Banks(unittest.TestCase):
    def test_rankings_match_the_csv_and_the_reference_leaders(self):
        version = build()
        reference = oracle.bank_reference(ROOT / EVIDENCE.replace(".json", ".csv"))
        for method in ("escape", "makuri", "sashi"):
            table = version["methods"][method]
            self.assertEqual(len(table), 39)
            self.assertEqual({c: (r["rank"], r["points"]) for c, r in table.items()}, reference[method])
        leaders = {m: [r for r in version["methods"][m].values() if r["rank"] == 1] for m in ("escape", "makuri", "sashi")}
        for method, name, percent in (("escape", "松戸", "39.26"), ("makuri", "小倉", "38.85"), ("sashi", "松阪", "59.88")):
            (row,) = leaders[method]
            self.assertEqual(row["name"], name)
            self.assertEqual(f"{float(Fraction(row['ratio'])) * 100:.2f}", percent)

    def test_stored_version_is_the_regenerated_one(self):
        stored = json.loads((ROOT / "scoring/v30/banks/2026-12.json").read_text(encoding="utf-8"))
        self.assertEqual(stored, build())
        self.assertEqual(len(load_registry()), 1)

    def test_rank_table(self):
        for rank, points in ((1, 15), (3, 15), (4, 12), (6, 12), (7, 9), (9, 9), (10, 6), (12, 6), (13, 3), (15, 3),
                             (16, 0), (29, 0), (30, -5), (34, -5), (35, -10), (39, -10), (40, -10), (41, -10), (60, -10)):
            self.assertEqual(points_for(rank), points, rank)
            self.assertEqual(oracle.bank_points(rank), points, rank)
        for bad in (0, -1, 1.5):
            self.assertRaises(ValueError, points_for, bad)

    def test_missing_venues_are_not_ranked_as_zero(self):
        rows = [r for r in json.loads((ROOT / EVIDENCE).read_text(encoding="utf-8")) if r["group"] == "men"]
        missing = {r["bank_code"] for r in rows if not r["winner_count"]}
        self.assertEqual(len(missing), 4)
        for table in build()["methods"].values():
            self.assertFalse(missing & set(table))


class Randomized(Base):
    """Engine and independent recalculation agree on random races (all scored outcomes compared)."""

    def test_random_races(self):
        rng = random.Random(20261209)
        scored = 0
        for index in range(600):
            division = rng.choice(("a12", "s", "challenge"))
            grade = {"a12": "A1", "s": "S2", "challenge": "A3"}[division]
            count = rng.randint(5, 9)
            sizes, left = [], count
            while left:
                size = min(left, rng.choice((1, 2, 2, 3, 3, 4)))
                sizes.append(size)
                left -= size
            if len(sizes) < 2:
                continue
            rows, n = [], 1
            for g, size in enumerate(sizes, 1):
                for slot in range(1, size + 1):
                    rows.append(car(n, f"{g}:{slot}", grade, score=Decimal(rng.randint(6000, 12000)) / 100,
                                    win=Decimal(rng.randint(0, 7000)) / 100, top3=Decimal(rng.randint(0, 10000)) / 100,
                                    escape=rng.randint(0, 12), makuri=rng.randint(0, 12), sashi=rng.randint(0, 12),
                                    mark=rng.randint(0, 15), term=rng.choice((100, 117, 125, 127, 129)),
                                    first=rng.randint(0, 8), other=rng.randint(0, 8)))
                    n += 1
            race = rng.choice(("予選", "一般", "準決勝", "決勝", "選抜"))
            registry = bank(rank=rng.randint(1, 39))
            if division == "challenge":
                result = self.challenge(rows, registry, race_type=race)
                scored += result["status"] == "scored"
                if result["status"] == "scored":
                    self.assertLessEqual(result["raw_sum"], 115)
            else:
                result = self.division(rows, division, registry, race_type=race)
                for method, state in result["models"].items():
                    for c in state["candidates"]:
                        if c["status"] == "scored":
                            scored += 1
                            self.assertLessEqual(c["raw_sum"], engine.MAXIMA[f"{division}_{method}"])
        self.assertGreater(scored, 300)


if __name__ == "__main__":
    unittest.main()


class Replay(unittest.TestCase):
    def test_freeze_and_normalize_with_ver3_maxima(self):
        import tempfile
        from scoring.seven import replay
        rows = division_max("makuri")
        for row in rows:
            row["features"]["escape"]["value"] = 0
        with tempfile.TemporaryDirectory() as folder:
            race = Path(folder) / "archive" / "2026-12-08" / "01" / "01"
            race.mkdir(parents=True)
            (race / "pre_race_snapshot.json").write_text(json.dumps(rows), encoding="utf-8")
            records = replay.freeze_v30([Path(folder) / "archive"], {}, {"a" * 64: note()}, {}, bank())
            self.assertEqual([r["division"] for r in records], ["a12"])
            self.assertEqual(records[0]["audit"]["integrated"]["representative"], "makuri")
            replay.evaluate(records, [], [], Path(folder) / "out")
            with open(Path(folder) / "out" / "normalized.csv", encoding="utf-8-sig") as handle:
                import csv
                rows_out = {r["group"]: r for r in csv.DictReader(handle)}
        makuri = rows_out["a12_makuri"]
        self.assertEqual((makuri["model_version"], makuri["model_maximum"], makuri["score"], makuri["normalized_exact"]),
                         ("3.0", "105", "105", "100"))
