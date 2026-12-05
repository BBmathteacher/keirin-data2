import json
from fractions import Fraction
from itertools import product
from pathlib import Path
import unittest

from scoring.a12.oracle import comparable, expected, bank_reference
from scoring.a12.engine import bank_score
from scoring.s_official.engine import score_race, RULES
from scoring.seven.metrics import MODELS, GROUPS, TICKETS, band, display, normalize_score, summarize, wilson
from scoring.v22.official.engine import evaluate_bank as challenge_bank
from scoring.a12.banks import build_version as build_methods_bank
from scoring.seven.bank_review import BANK_PATHS
from scoring.v22.official.banks import build_version as build_challenge_bank, period_for
from test_a12_official import annotation, banks, riders, set_value
from test_formal_scoring import CUTOFF


class OfficialS(unittest.TestCase):
    def calculate(self, rows, note=None, registry=None):
        note = annotation(race_type="Ｓ級予選") if note is None else note
        registry = banks() if registry is None else registry
        result = score_race(rows, CUTOFF, registry, note)
        self.assertEqual(comparable(result), expected(rows, CUTOFF, registry, note, s_grade=True))
        return result

    def rows(self, model="escape", tied=False):
        rows = riders(model, tied)
        for row in rows:
            car = row["car_number"]
            set_value(rows, car, grade="S1" if car % 2 else "S2",
                      score=row["features"]["score"]["value"]+15)
        return rows

    def test_s_models_reach_maximum_with_ties_and_unique_ranks(self):
        for method, tied in product(("escape","makuri","sashi"), (False,True)):
            with self.subTest(method=method,tied=tied):
                result = self.calculate(self.rows(method,tied))["models"][method]["winner"]
                self.assertEqual((result["score"],result["raw_sum"]), (115,115))
                self.assertEqual(result["items"]["pair_rank"]["points"], 0 if tied else 5)
        combos = [95+(10 if a==1 else 5 if a==2 else 0)+max(-10,15-5*b)+5*({a,b}=={1,2})
                  for a,b in product(range(1,10),repeat=2)]
        self.assertEqual(max(combos),115)

    def test_scope_and_conditions(self):
        for meeting in ("F2","G1"):
            self.assertEqual(self.calculate(self.rows(),annotation(meeting=meeting))["integrated"]["status"],"excluded")
        self.assertEqual(self.calculate(self.rows(),annotation(contest=True))["integrated"]["reason"],"direct_contest_confirmed")
        self.assertEqual(self.calculate(self.rows(),annotation(contest=None))["integrated"]["status"],"unscored")
        self.assertEqual(self.calculate(self.rows(),annotation(race_type="Ｓ級特予選"))["integrated"]["status"],"unscored")
        rows=self.rows()
        for car in range(1,7):
            set_value(rows,car,line=f"1:{car}")
        self.assertEqual(self.calculate(rows)["integrated"]["reason"],"no_rival_line")

    def test_s_rate_and_score_thresholds(self):
        cases = [
            (1,"top3","lead_top3",[(49.99,0),(50,10),(50.01,10),(52.99,10),(53,11),(80,20),(100,20)]),
            (1,"win","lead_win",[(24.99,0),(25,10),(27.99,10),(28,11),(55,20),(100,20)]),
            (2,"top3","partner_top3",[(0,5),(35,5),(46.99,9),(47,9),(47.01,10),(50,10),(53,11),(65,15)]),
            (1,"score","lead_score_bonus",[(104.99,0),(105,5),(105.01,5)]),
            (2,"score","partner_score_bonus",[(104.99,0),(105,5),(105.01,5)]),
        ]
        for car,field,item,points in cases:
            for value,want in points:
                with self.subTest(item=item, value=value):
                    rows=self.rows()
                    set_value(rows,car,**{field:value})
                    result=self.calculate(rows)["models"]["escape"]["winner"]
                    self.assertEqual(result["items"][item]["points"],want)

    def test_s_rival_threshold_independence_and_cap(self):
        for win,base,extra in [(30,0,0),(30.01,-5,0),(34.99,-5,0),(35,-5,-1),
                               (54.99,-5,-4),(55,-5,-5),(90,-5,-5)]:
            rows=self.rows()
            set_value(rows,5,win=win)
            result=self.calculate(rows)["models"]["escape"]["winner"]
            self.assertEqual((result["items"]["rival_win"]["points"],result["items"]["rival_win_extra"]["points"]),
                             (base,extra))

    def test_bank_research_cutoff_keeps_pre_race_and_publication_times_separate(self):
        self.assertEqual(period_for("2026-12"), ("2026-09-01", "2026-11-30"))
        self.assertEqual(period_for("2027-01"), ("2026-10-01", "2026-12-31"))
        publication = "2026-12-05T12:00:00+09:00"
        context = dict(venue_code="01", race_date="2026-12-03", cutoff="2026-12-03T10:00:00+09:00")
        entry = dict(rank=1, bottom_rank=30, winner_count=10, wins=5, points=15, overlap=False)
        registry = [dict(version="2026-12", period_start="2026-09-01", period_end="2026-11-30",
                         available_at=publication, venues={"01": entry | {"points": 20}},
                         methods={"escape": {"01": entry}})]
        for lookup, points in ((challenge_bank, 20), (lambda ctx, bank, **kw:
                                                        bank_score(ctx, bank, "escape", **kw), 15)):
            self.assertTrue(lookup(context, registry)["inputs"]["missing"])
            retrospective = lookup(context, registry, research_bank_cutoff=publication)
            self.assertEqual(retrospective["points"], points)
            self.assertEqual(retrospective["inputs"]["available_at"], publication)
            self.assertTrue(lookup(context | {"race_date": "2026-11-30"}, registry,
                                   research_bank_cutoff=publication)["inputs"]["missing"])

    def test_december_bank_registry_rebuilds_from_pinned_evidence(self):
        source = Path(__file__).parent / "scoring/seven/evidence/2026-12/bank_characteristics.json"
        for group, directory in zip(("challenge", "a12", "s"), BANK_PATHS, strict=True):
            with self.subTest(group=group):
                stored = json.loads((directory / "2026-12.json").read_text(encoding="utf-8"))
                published = stored["available_at"]
                if group == "challenge":
                    rebuilt = build_challenge_bank(source, "2026-12", published_at=published)
                else:
                    settings = {"rules": RULES} if group == "s" else {}
                    rebuilt = build_methods_bank(source, "2026-12", group=group, published_at=published, **settings)
                self.assertEqual(rebuilt, stored)

    def test_s_banks_use_s_rank_and_cutoff(self):
        path=Path(__file__).parent/"scoring/s_official/banks/2026-11.json"
        version=json.loads(path.read_text())
        self.assertEqual(version["group"],"s")
        for model in RULES["models"]:
            self.assertEqual(len(version["methods"][model]),26)
            for venue in version["methods"][model]:
                ctx=dict(venue_code=venue,race_date="2026-12-05",cutoff="2026-12-05T10:00:00+09:00")
                got=bank_score(ctx,[version],model,rules=RULES)
                self.assertEqual((got["points"],*(got["inputs"][k] for k in ("version","missing","overlap"))),
                                 bank_reference([version],model,venue,ctx["race_date"],ctx["cutoff"]))
            self.assertTrue(bank_score(ctx|{"cutoff":"2026-12-03T10:00:00+09:00"},[version],model,
                                       rules=RULES)["inputs"]["missing"])


class SevenMetrics(unittest.TestCase):
    def fixture(self):
        base=dict(race_date="2026-12-03",venue_code="01",race_number=1)
        prediction=base|dict(group="s_escape",model_id="s_escape",score=115,lead=1,partner=2,
                             scheduled_start_at="2026-12-03T12:00:00+09:00")
        source=base|dict(schema_version="1",capture_id="a"*64,source_sha256="b"*64,
                         captured_at="2026-12-03T12:20:00+09:00",
                         source_url="https://keirin.kdreams.jp/fake/racedetail/0120261203010001/")
        results=[source|dict(record_type="official_result",place_status="placed",place=i,car_number=i)
                 for i in (1,2,3)]
        dividends=[source|dict(record_type="payout",combination_kind="car",ticket_type=t,
                               status="ok",combination=c,yen=y)
                   for t,c,y in [("ワイド","1=2",200),("ワイド","1=3",140),("ワイド","2=3",120),
                                 ("2車複","1=2",500),("2車単","1-2",800)]]
        return prediction,results,dividends

    def test_exact_conversion_bands_and_nil(self):
        self.assertEqual(len(MODELS),7)
        for model, maximum in MODELS.items():
            self.assertEqual(normalize_score(model, maximum),100)
            self.assertEqual(band(normalize_score(model,maximum)),19)
            self.assertIsNone(normalize_score(model,None))
        for k in range(1,20):
            self.assertEqual(band(Fraction(5*k)-Fraction(1,100000)),k-1)
            self.assertEqual(band(Fraction(5*k)),k)
        self.assertEqual(display(Fraction(1255,1000)),"1.26")
        self.assertEqual(normalize_score("a12_escape",1),Fraction(20,23))
        with self.assertRaises(ValueError):
            normalize_score("s_escape",116)

    def test_valid_ticket_rates_return_and_directions(self):
        p,res,pay=self.fixture()
        bands,tickets,_=summarize([p],res,pay)
        self.assertEqual((len(bands),len(tickets)),(len(GROUPS)*20,len(GROUPS)*20*len(TICKETS)))
        chosen={r["ticket"]:r for r in tickets if r["group"]=="s_escape" and r["band"]==19}
        expected_returns={"wide":200,"quinella":500,"exacta_forward":800,"exacta_reverse":0}
        for name, amount in expected_returns.items():
            row=chosen[name]
            self.assertEqual((row["valid"],row["return_pct"],row["hit_pct"]),(1,amount,100 if amount else 0))
        self.assertEqual(wilson(0,0),(None,None))
        lower,upper=wilson(1,1)
        self.assertAlmostEqual(lower,20.6549,places=3)
        self.assertAlmostEqual(upper,100)

    def test_missing_refund_explicit_and_incomplete_payouts(self):
        p,res,pay=self.fixture()
        cases=[
            ([],pay,"result_missing_result"),
            (res,[],"payout_missing"),
            (res,pay[:1],"payout_result_mismatch"),
            (res,pay+[pay[0]|{"status":"refund"}],"refund"),
            (res,pay+[pay[0]|{"status":"refund","combination":None}],"refund_scope_unknown"),
            (res,[row|{"capture_id":"c"*64} for row in pay],"payout_missing"),
        ]
        for results,dividends,reason in cases:
            _,tickets,audit=summarize([p],results,dividends)
            self.assertEqual(audit[0]["wide_status"],reason)
            selected=next(r for r in tickets if r["group"]=="s_escape" and r["band"]==19 and r["ticket"]=="wide")
            self.assertEqual(selected["valid"],0)
            self.assertIsNone(selected["hit_pct"])
            self.assertIsNone(selected["return_pct"])
        with self.assertRaises(ValueError):
            summarize([p,p],res,pay)
