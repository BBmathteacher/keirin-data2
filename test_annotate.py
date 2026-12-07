"""Automatic annotations from the pre-race racecard (synthetic pages only)."""
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest

from daily_ops.annotate import annotate, compare

HEADER = ["予 想", "好 気 合", "総 評", "枠 番", "車 番", "選手名 府県/年齢/期別", "級 班", "脚 質", "ギヤ 倍数",
          "競走得点", "選手コメント", "前回出走レースの成績"]


def page(grade="Ｆ２", title="A級特予選", line=((1, 2), (3,))):
    markers = "<span class='icon_p space'></span>".join(
        "".join(f"<span class='icon_p'><span class='p00{car}'>{car}</span></span>" for car in group)
        for group in line)
    return ("<meta charset='utf-8'><p class='raceinfo_contents-title'>"
            f"<span class='icon_grade'>{grade}</span></p><div class='racecard_header'>"
            f"<h2 class='title'>見出し<span class='status'>{title}</span></h2></div><div class='racecard_footer-contents'>"
            f"<div class='line_position'>{markers}</div></div>").encode()


class Fixture:
    def __init__(self, root):
        self.root = Path(root)
        self.raw = self.root / "raw" / "detail_raw"
        self.raw.mkdir(parents=True)
        self.norm = self.root / "normalized"

    def race(self, number, html, said, grade="A1", cars=(1, 2, 3)):
        (self.raw / f"{number}.html").write_bytes(html)
        # Like the saved pages: a sub-header row, and rows shifted where the bracket cell spans rows.
        rows = [["", "", str(c), "選手 東京/30/100", grade, "逃", "3.92", "85.33", said.get(c, ""), "", "", "", ""]
                if c % 2 else ["", "", "1", str(c), "選手 東京/30/100", grade, "逃", "3.92", "85.33",
                               said.get(c, ""), "", "", "", ""] for c in cars]
        table = [HEADER, ["1", "2", "3", "4"], *rows, ["【誘導員】"]]
        (self.raw / f"{number}.json").write_text(json.dumps([table], ensure_ascii=False), encoding="utf-8")
        folder = self.norm / "2026-12-20" / "28" / str(number)
        folder.mkdir(parents=True)
        capture = f"capture-{number}"
        rows = [dict(race_date="2026-12-20", venue_code="28", race_number=number, capture_id=capture,
                     source_sha256=sha256(html).hexdigest(), car_number=c, withdrawn=False,
                     features={"grade": {"value": grade, "status": "measured"}}) for c in cars]
        (folder / "pre_race_snapshot.json").write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        return capture


class AnnotateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.f = Fixture(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def run_all(self, overrides=None):
        return annotate(self.f.root / "raw", self.f.norm, overrides)

    def test_meeting_race_type_and_no_contest_when_everything_was_read(self):
        capture = self.f.race(1, page(), {1: "自力で", 2: "1番の番手", 3: "単騎で"})
        notes, pending = self.run_all()
        note = notes["a12"][capture]
        self.assertEqual((note["meeting"], note["race_type"], note["contest"]), ("F2", "A級特予選", False))
        self.assertEqual(set(note), {"capture_id", "source_sha256", "meeting", "race_type", "contest", "evidence"})
        self.assertIn("自動抽出", note["evidence"])
        self.assertEqual(pending, [])

    def test_explicit_contest_is_true(self):
        capture = self.f.race(1, page(), {1: "自力", 2: "3番とジカ競り", 3: "番手で"})
        self.assertIs(self.run_all()[0]["a12"][capture]["contest"], True)

    def test_vague_or_missing_material_is_unconfirmed(self):
        vague = self.f.race(1, page(), {1: "自力", 2: "競りも辞さない", 3: "単騎"})
        missing = self.f.race(2, page(), {1: "自力", 2: "", 3: "単騎"})
        no_line = self.f.race(3, page(line=((1, 2),)), {1: "a", 2: "b", 3: "c"})
        notes, pending = self.run_all()
        for capture in (vague, missing, no_line):
            self.assertIsNone(notes["a12"][capture]["contest"])
        self.assertEqual([p["unconfirmed"] for p in pending], [["contest"]] * 3)

    def test_groups_and_challenge_schema(self):
        s = self.f.race(1, page(grade="Ｆ１", title="S級準決勝"), {1: "a", 2: "b", 3: "c"}, grade="S1")
        c = self.f.race(2, page(title="A級チャレンジ予選"), {1: "a", 2: "b", 3: "c"}, grade="A3")
        notes, _ = self.run_all()
        self.assertEqual(notes["s"][s]["race_type"], "S級準決勝")
        self.assertEqual(notes["s"][s]["meeting"], "F1")
        self.assertEqual(notes["challenge"][c], {k: notes["challenge"][c][k] for k in
                         ("capture_id", "source_sha256", "race_type", "contest", "evidence")})
        self.assertEqual(notes["challenge"][c]["race_type"], "予選")
        self.assertEqual(notes["a12"], {})

    def test_administrator_override_and_validation(self):
        capture = self.f.race(1, page(), {1: "自力", 2: "競りも", 3: "単騎"})
        notes, pending = self.run_all({capture: {"contest": False, "confirmed_by": "admin", "reason": "並び確定"}})
        self.assertIs(notes["a12"][capture]["contest"], False)
        self.assertIn("管理者確認(admin)", notes["a12"][capture]["evidence"])
        self.assertEqual(pending, [])
        with self.assertRaises(ValueError):
            self.run_all({capture: {"contest": "no", "confirmed_by": "admin", "reason": "x"}})
        with self.assertRaises(ValueError):
            self.run_all({capture: {"contest": False, "reason": "x"}})
        with self.assertRaises(ValueError):
            self.run_all({"unknown": {"contest": False, "confirmed_by": "admin", "reason": "x"}})

    def test_compare_counts_agreement_and_opposites(self):
        capture = self.f.race(1, page(), {1: "a", 2: "b", 3: "c"})
        notes, _ = self.run_all()
        reference = {"a12": {capture: dict(notes["a12"][capture], contest=True)}}
        report = compare(notes, reference)["a12"]
        self.assertEqual((report["shared"], report["meeting_agree"], report["contest_opposite"]), (1, 1, 1))


if __name__ == "__main__":
    unittest.main()
