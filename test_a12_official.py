from fractions import Fraction
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scoring.a12.banks import build_version, publish
from scoring.a12.engine import MODELS, bank_score, integrate, phase_points, score_race
from scoring.a12.oracle import bank_reference, comparable, expected
from scoring.a12.replay import band, evaluate, freeze
from test_challenge_v22 import a3
from test_formal_scoring import CUTOFF


def riders(model="escape", tied=False):
    values = [(91, 65, 95, 7, 7, 3), (91 if tied else 90, 35, 75, 3, 3, 7),
              (86, 25, 60, 1, 1, 1), (84, 18, 50, 2, 2, 2),
              (80, 20, 55, 1, 3, 3), (79, 12, 48, 1, 2, 1)]
    if model == "sashi":
        values[0], values[1] = values[1][:3]+(3, 3, 2), values[0][:3]+(7, 7, 8)
    return [a3(n, grade="A2" if n%2 else "A1", score=s, win=w, top3=t, escape=e, makuri=m, sashi=d,
               line=f"1:{n}" if n<=4 else f"2:{n-4}")
            for n,(s,w,t,e,m,d) in enumerate(values,1)]


def set_value(rows, car, **values):
    for k,v in values.items():
        rows[car-1]["features"][k] = {"value":v,"status":"ok" if v is not None else "not_published"}


def annotation(**overrides):
    return {"capture_id":"a"*64,"source_sha256":"b"*64,"meeting":"F1","race_type":"A級予選",
            "contest":False,"evidence":"synthetic fixed pre-race context"} | overrides


def banks():
    venue = {f"{n:02d}":{"wins":26-n,"winner_count":30,"rank":n,"bottom_rank":26-n,
                         "points":15 if n<=4 else 10 if n<=9 else 5 if n<=12 else -10 if n>=19 else 0,
                         "overlap":False} for n in range(1,26)}
    return [{"version":"2026-11","available_at":CUTOFF,"period_end":"2026-11-30",
             "methods":{m:dict(venue) for m in MODELS}}]


class OfficialA12Tests(unittest.TestCase):
    def both(self, rows=None, note=None, registry=None):
        rows=riders() if rows is None else rows
        note=annotation() if note is None else note
        registry=banks() if registry is None else registry
        result=score_race(rows,CUTOFF,registry,note)
        self.assertEqual(comparable(result),expected(rows,CUTOFF,registry,note))
        return result

    def test_all_three_models_reach_115_tied_and_untied(self):
        for model,tied in product(MODELS,(False,True)):
            with self.subTest(model=model,tied=tied):
                result=self.both(riders(model,tied))["models"][model]
                expected_lead = 2 if model=="sashi" else 1
                expected_partner = 1 if model=="sashi" else 2
                self.assertEqual((result["winner"]["lead"],result["winner"]["partner"],
                                  result["winner"]["score"],result["winner"]["raw_sum"]),
                                 (expected_lead,expected_partner,115,115))
                points={k:i["points"] for k,i in result["winner"]["items"].items()}
                self.assertEqual(points["pair_rank"],0 if tied else 5)
                self.assertEqual(points["partner_rank"],10 if tied else 5)
        # Enumerate ranks independently of the engine. The other positive components
        # total 95, leaving a maximum of 20 for rider ranks plus the pair bonus.
        combinations={(a,b):95+{1:10,2:5}.get(a,0)+max(-10,15-5*b)+5*({a,b}=={1,2})
                      for a,b in product(range(1,10),repeat=2)}
        self.assertEqual(max(combinations.values()),115)

    def test_reversed_rank_pair_bonus(self):
        rows=riders()
        set_value(rows,1,score=90)
        set_value(rows,2,score=91)
        w=self.both(rows)["models"]["escape"]["winner"]
        self.assertEqual((w["items"]["pair_rank"]["points"],w["score"]),(5,115))

    def test_primary_rate_and_score_steps(self):
        cases = (
            ("top3","lead_top3",[(59.99,0),(60,10),(60.01,10),(62.99,10),(63,11),(63.01,11),(89.99,19),(90,20),(100,20)]),
            ("win","lead_win",[(29.99,0),(30,10),(30.01,10),(32.99,10),(33,11),(33.01,11),(59.99,19),(60,20),(100,20)]),
            ("score","lead_score_bonus",[(89.99,0),(90,5),(90.01,5)]),
        )
        for field,item,values in cases:
            for value,points in values:
                with self.subTest(field=field,value=value):
                    rows=riders()
                    set_value(rows,1,**{field:value})
                    self.assertEqual(self.both(rows)["models"]["escape"]["winner"]["items"][item]["points"],points)

    def test_partner_rate_points_and_rank_table(self):
        for value,points in [(0,5),(44.99,5),(45,5),(45.01,6),(56.99,9),(57,9),(57.01,10),
                              (59.99,10),(60,10),(60.01,10),(62.99,10),(63,11),(74.99,14),(75,15),(100,15)]:
            with self.subTest(value=value):
                rows=riders()
                set_value(rows,2,top3=value)
                self.assertEqual(self.both(rows)["models"]["escape"]["winner"]["items"]["partner_top3"]["points"],points)
        for score,points in [(91,10),(90.01,5),(90,5),(89.99,5),(85,0),(82,-5),(78,-10)]:
            rows=riders()
            set_value(rows,2,score=score)
            w=self.both(rows)["models"]["escape"]["winner"]
            self.assertEqual((w["items"]["partner_rank"]["points"],w["items"]["partner_score_bonus"]["points"]),
                             (points,5 if score>=90 else 0))

    def test_escape_requires_five_and_three_car_lead(self):
        for n,escape in product((1,2,3,4),(4,5,6)):
            rows=riders()
            for k in range(1,7):
                set_value(rows,k,line=f"1:{k}" if k<=n else f"2:{k-n}")
            set_value(rows,1,escape=escape)
            state=self.both(rows)["models"]["escape"]
            self.assertEqual(state["status"]=="scored",n>=3 and escape>=5)

    def test_makuri_three_is_penalty_four_is_exclusion(self):
        rows=riders("makuri")
        set_value(rows,4,line="2:3")
        winner=self.both(rows)["models"]["makuri"]["winner"]
        self.assertEqual(winner["items"]["rival_three"]["points"],-10)
        set_value(rows,3,line="2:4")
        result=self.both(rows)["models"]["makuri"]
        self.assertEqual(result["candidates"][0]["reason"],"rival_line_too_long")

    def test_sashi_support_or_and_rival_rules(self):
        for e,m,eligible in [(2,2,False),(3,2,True),(2,3,True),(3,None,True),(None,2,None)]:
            rows=riders("sashi")
            set_value(rows,1,escape=e,makuri=m)
            result=self.both(rows)["models"]["sashi"]
            self.assertEqual(result["status"],"unscored" if eligible is None else "scored" if eligible else "excluded")
        rows=riders("sashi")
        set_value(rows,4,line="2:3")
        set_value(rows,5,makuri=5)
        w=self.both(rows)["models"]["sashi"]["winner"]
        self.assertEqual((w["items"]["rival_three"]["points"],w["items"]["rival_method"]["points"]),(-5,-5))
        set_value(rows,3,line="2:4")
        self.assertEqual(self.both(rows)["models"]["sashi"]["candidates"][1]["reason"],"rival_line_too_long")

    def test_multiple_rival_win_hits_not_doubled_and_capped(self):
        for w,hits,extra in [(39.99,0,0),(40,0,0),(40.01,-10,0),(44.99,-10,0),(45,-10,-2),
                             (64.99,-10,-8),(65,-10,-10),(100,-10,-10)]:
            rows=riders()
            set_value(rows,5,win=w,escape=5,score=96)
            set_value(rows,6,win=w,escape=6,score=96)
            result=self.both(rows)["models"]["escape"]
            lead=result["candidates"][0]
            items=lead["items"]
            self.assertEqual((items["rival_win"]["points"],items["rival_win_extra"]["points"]),(hits,extra))
            self.assertEqual((items["rival_rank"]["points"],items["rival_method"]["points"]),(-5,-10))

    def test_phase_and_scope(self):
        for phase,points in [("Ａ級予選",10),("特予選",10),("一般",5),("特一般",5),("選抜",5),
                             ("特選",0),("初日特選",0),("準決勝",0),("決勝",0),("不明",None)]:
            self.assertEqual(phase_points(phase),points)
            result=self.both(note=annotation(meeting="F2",race_type=phase))
            self.assertEqual(result["integrated"]["status"],"unscored" if points is None else "scored")
        self.assertEqual(self.both(note=annotation(meeting="G1"))["integrated"]["status"],"excluded")
        self.assertEqual(self.both(note=annotation(meeting=None))["integrated"]["status"],"unscored")
        rows=riders()
        set_value(rows,1,grade="S1")
        self.assertEqual(self.both(rows)["integrated"]["reason"],"outside_a12_f1_f2")

    def test_contest_no_rivals_and_missing_line(self):
        self.assertEqual(self.both(note=annotation(contest=True))["integrated"]["reason"],"direct_contest_confirmed")
        self.assertEqual(self.both(note=annotation(contest=None))["integrated"]["reason"],"direct_contest_unknown")
        rows=riders()
        set_value(rows,6,line=None)
        self.assertEqual(self.both(rows)["integrated"]["reason"],"line_unknown")
        for n in range(1,7):
            set_value(rows,n,line=f"1:{n}")
        self.assertEqual(self.both(rows)["integrated"]["reason"],"no_rival_line")

    def test_missing_does_not_become_zero_or_silently_choose_next_model(self):
        rows=riders()
        set_value(rows,1,makuri=None)
        r=self.both(rows)
        self.assertEqual((r["models"]["escape"]["status"],r["models"]["makuri"]["status"],
                          r["integrated"]["status"]),("scored","unscored","unscored"))
        set_value(rows,1,makuri=0)
        self.assertEqual(self.both(rows)["models"]["makuri"]["status"],"excluded")

    def test_negative_raw_preserved(self):
        rows=riders("sashi")
        set_value(rows,2,score=66,win=0,top3=0)
        set_value(rows,1,score=65,win=10,top3=0)
        set_value(rows,5,score=100,win=90,makuri=10)
        set_value(rows,6,score=101,win=90,makuri=10)
        c=self.both(rows,note=annotation(race_type="決勝"),registry=[])["models"]["sashi"]["winner"]
        self.assertEqual(c["score"],0)
        self.assertLess(c["raw_sum"],0)

    def test_multiple_model_ties_use_unordered_pairs(self):
        def m(lead,partner,score=88):
            return {"status":"scored","winner":{"lead":lead,"partner":partner,"score":score}}
        value=integrate({"escape":m(1,2),"makuri":m(1,2,87),"sashi":m(2,1)})
        self.assertEqual((value["reason"],value["representative"],value["models"]),
                         ("same_pair_tie","escape",["escape","sashi"]))
        value=integrate({"escape":m(1,2),"makuri":m(3,4),"sashi":m(2,1)})
        self.assertEqual((value["status"],value["winner"]),("rejected",None))

    def test_multiple_candidates_are_compared_within_model(self):
        rows=riders()
        set_value(rows,4,line="2:3")
        set_value(rows,5,escape=8,makuri=8,score=91,top3=95,win=65)
        set_value(rows,6,score=90,top3=75)
        state=self.both(rows)["models"]["escape"]
        scored=[c for c in state["candidates"] if c["status"]=="scored"]
        self.assertEqual(len(scored),2)
        self.assertEqual(state["winner"]["lead"],1)

    def test_real_bank_all_methods_and_point_boundaries(self):
        path=Path(__file__).parent/"scoring/a12/banks/2026-11.json"
        version=json.loads(path.read_text())
        for model in MODELS:
            self.assertEqual(len(version["methods"][model]),33)
            for venue in version["methods"][model]:
                ctx={"venue_code":venue,"race_date":"2026-12-05","cutoff":"2026-12-05T11:00:00+09:00"}
                got=bank_score(ctx,[version],model)
                self.assertEqual((got["points"],*(got["inputs"][k] for k in ("version","missing","overlap"))),
                                 bank_reference([version],model,venue,ctx["race_date"],ctx["cutoff"]))
        for venue,points in [(4,15),(5,10),(9,10),(10,5),(12,5),(13,0),(18,0),(19,-10)]:
            self.assertEqual(bank_score({"venue_code":f"{venue:02d}","race_date":"2026-12-03","cutoff":CUTOFF},
                                        banks(),"escape")["points"],points)
        context={"venue_code":"01","race_date":"2026-12-03","cutoff":"2026-12-03T11:29:59+09:00"}
        self.assertTrue(bank_score(context,banks(),"escape")["inputs"]["missing"])

    def test_monthly_bank_overlap_history_and_zero_denominator(self):
        with TemporaryDirectory() as tmp:
            p=Path(tmp)/"data.json"
            source=[{"group":"a12","bank_code":f"{i:02d}","period_start":"2026-10-01","period_end":"2026-12-31",
                     "available_at":"2027-01-01T09:01:00+09:00","statistics_status":"complete","winner_count":20,
                     "escape_wins":i,"makuri_wins":5,"sashi_wins":15-i} for i in range(1,14)]
            p.write_text(json.dumps(source))
            published="2027-01-01T10:00:00+09:00"
            snap=build_version(p,"2027-01",published_at=published)
            self.assertEqual(snap["available_at"],published)
            self.assertEqual((snap["methods"]["makuri"]["01"]["points"],snap["methods"]["makuri"]["01"]["overlap"]),(0,True))
            self.assertEqual(snap["methods"]["escape"]["13"]["points"],15)
            publish(Path(tmp)/"history","2027-01",snap)
            with self.assertRaises(FileExistsError):
                publish(Path(tmp)/"history","2027-01",snap)
            source[0]["winner_count"]=0
            p.write_text(json.dumps(source))
            with self.assertRaises(ValueError):
                build_version(p,"2027-01",published_at=published)

    def test_pre_race_guard_and_empty_join(self):
        for field,value in [("record_type","official_result"),("captured_at","2026-12-03T12:01:00+09:00"),
                            ("source_url",riders()[0]["source_url"]+"?pageType=SHOW_RESULT")]:
            with self.assertRaises(ValueError):
                score_race([row|{field:value} for row in riders()],CUTOFF,banks(),annotation())
        result=self.both()
        summary,_=evaluate([{"division":"a12","audit":result}],[])
        self.assertEqual(summary["integrated"]["unmatched"],1)
        self.assertIsNone(summary["integrated"]["bands"]["110+"]["lead_win_rate"])
        self.assertEqual([band(x) for x in (69,70,79,80,90,100,110)],
                         ["<70","70–79","70–79","80–89","90–99","100–109","110+"])

    def test_future_archives_freeze_before_join_and_record_both_sources(self):
        rows = riders()
        with TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "pre_race_snapshot.json").write_text(json.dumps(rows))
            notes = {rows[0]["capture_id"]: annotation()}
            frozen = freeze([path], notes, [], challenge_notes={})
            without_notes = freeze([path], {}, banks(), challenge_notes={})
        self.assertEqual(without_notes[0]["audit"]["integrated"]["reason"], "grade_or_meeting_unknown")
        source = rows[0]
        common = dict(schema_version="1", record_type="official_result",
                      race_date=source["race_date"], venue_code=source["venue_code"],
                      race_number=source["race_number"], source_url=source["source_url"] + "?pageType=result",
                      captured_at="2026-12-03T12:20:00+09:00", capture_id="c"*64,
                      source_sha256="d"*64, place_status="placed")
        results = [common | {"car_number": car, "place": place} for car, place in ((1, 1), (2, 2))]
        summary, audit = evaluate(frozen, [results[0], *results])
        match = next(row for row in audit if row["model"] == "integrated")
        self.assertEqual(summary["integrated"]["bands"]["100–109"]["pair_top2_rate"], 1)
        self.assertEqual((match["outcome"], match["pre_capture_id"], match["partner_result_capture_id"]),
                         ("matched", "a"*64, "c"*64))
        amended = results[0] | {"capture_id": "e"*64, "place": 3}
        summary, _ = evaluate(frozen, [*results, amended])
        self.assertEqual(summary["integrated"]["unmatched_reasons"], {"ambiguous_result": 1})
        early = results[0] | {"captured_at": "2026-12-03T11:59:00+09:00"}
        summary, _ = evaluate(frozen, [early, results[1]])
        self.assertEqual(summary["integrated"]["unmatched_reasons"], {"invalid_result": 1})
