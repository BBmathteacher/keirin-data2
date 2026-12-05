"""Independent literal arithmetic and decisions for the A1/A2 specification."""
from collections import defaultdict
from datetime import datetime
from fractions import Fraction as Q
from unicodedata import normalize

NAMES = ("escape", "makuri", "sashi")
ROUND = dict.fromkeys(("予選", "特予選"), 10) | dict.fromkeys(("一般", "特一般", "選抜"), 5) | dict.fromkeys(
    ("特選", "初日特選", "初特選", "準決勝", "決勝"), 0)


def get(row, k):
    info = row["features"].get(k, {})
    trusted = info.get("status") == "ok" or (
        info.get("status") == "derived" and info.get("input_capture_id") == row["capture_id"]
        and info.get("parser_version") == row["parser_version"] and info.get("method"))
    value = info.get("value") if trusted else None
    return Q(str(value)) if type(value) in (int, float) else value


def bank_reference(registry, model, code, day, cutoff):
    available = [v for v in registry if v["period_end"] < day
                 and datetime.fromisoformat(v["available_at"]) <= datetime.fromisoformat(cutoff)]
    if not available:
        return (0, None, True, False)
    key = max((v["period_end"], datetime.fromisoformat(v["available_at"])) for v in available)
    choice = [v for v in available if (v["period_end"], datetime.fromisoformat(v["available_at"])) == key]
    if len(choice) > 1:
        return (None, None, True, False)
    version = choice[0]
    rates = {c: Q(r["wins"], r["winner_count"]) for c, r in version["methods"][model].items()}
    if code not in rates:
        return (0, version["version"], True, False)
    upper = sorted(rates.values(), reverse=True).index(rates[code])
    lower = sorted(rates.values()).index(rates[code])
    bonus = 15 if upper < 4 else 10 if upper < 9 else 5 if upper < 12 else 0
    overlap = bool(bonus and lower < 7)
    return (0 if overlap else -10 if lower < 7 else bonus, version["version"], False, overlap)


def expected_points(model, f, positions, car, partner, sizes, bank, phase, *, s_grade=False):
    own, other = f[car], f[partner]
    main = positions[car]
    rivals = [n for n in f if n not in main]
    order = sorted((v["score"] for v in f.values()), reverse=True)
    rank = {n: order.index(v["score"])+1 for n, v in f.items()}
    win = max(x["win"] for x in f.values())
    enemy, top3, lead_win, bonus = (30, 50, 25, 105) if s_grade else (40, 60, 30, 90)
    qualified = [n for n in rivals if f[n]["win"] > enemy or f[n]["win"] == win]
    delta = other["top3"] - top3
    rival_method = {"escape": "escape", "sashi": "makuri"}.get(model)
    return {
        "lead_top3": min(20, 10+(own["top3"]-top3)//3) if own["top3"] >= top3 else 0,
        "lead_win": min(20, 10+(own["win"]-lead_win)//3) if own["win"] >= lead_win else 0,
        "lead_rank": {1: 10, 2: 5}.get(rank[car], 0),
        "lead_score_bonus": 5*(own["score"] >= bonus),
        "partner_rank": max(-10, 15-5*rank[partner]),
        "partner_score_bonus": 5*(other["score"] >= bonus),
        "partner_top3": 10 + (1 if delta >= 0 else -1)*min(5,abs(delta)//3),
        "pair_rank": 5*((rank[car], rank[partner]) in ((1,2),(2,1))),
        "main_size": 5*(len(main) >= 4),
        "rival_rank": -5*any(rank[n] == 1 for n in rivals),
        "rival_win": -5*len(qualified),
        "rival_win_extra": -sum(max(0,min(5,(f[n]["win"]-enemy)//5)) for n in qualified),
        "rival_method": -5*sum(f[n][rival_method]>=5 for n in rivals) if rival_method else 0,
        "rival_three": {"escape": 0, "makuri": -10, "sashi": -5}[model] if 3 in sizes else 0,
        "bank": bank, "race_type": phase,
    }


def expected(rows, cutoff, registry, note, *, s_grade=False, research_bank_cutoff=None):
    cars = {r["car_number"]: r for r in rows if not r["withdrawn"]}
    grades = {get(r,"grade") for r in cars.values()}
    meeting = note.get("meeting")
    label = normalize("NFKC", note.get("race_type") or "").strip().removeprefix("S級" if s_grade else "A級").strip()
    phase = None if s_grade and label in {"特予選", "特一般"} else ROUND.get(label)
    groups = defaultdict(list)
    good = True
    for car,row in cars.items():
        value = get(row,"line")
        fields = value.split(":") if isinstance(value,str) else []
        if len(fields) != 2 or any(not p.isascii() or not p.isdecimal() or p[0]=="0" for p in fields):
            good = False
            break
        group,slot = map(int,fields)
        groups[group].append((slot,car))
    lines = [[n for _,n in sorted(seq)] for seq in groups.values()]
    good &= all([k for k,_ in sorted(seq)] == list(range(1,len(seq)+1)) for seq in groups.values())
    stop = None
    allowed = {"S1", "S2", "SS", None} if s_grade else {"A1", "A2", None}
    meetings = ("F1",) if s_grade else ("F1", "F2")
    if not cars or grades - allowed or meeting and meeting not in meetings:
        stop = ("excluded", "outside_s_f1" if s_grade else "outside_a12_f1_f2")
    elif None in grades or not meeting:
        stop = ("unscored","grade_or_meeting_unknown")
    elif note.get("contest") is True:
        stop = ("excluded","direct_contest_confirmed")
    elif not good:
        stop = ("unscored","line_unknown")
    elif len(lines)<2:
        stop = ("excluded","no_rival_line")
    elif note.get("contest") is None:
        stop = ("unscored","direct_contest_unknown")
    elif phase is None:
        stop = ("unscored","race_type_unknown")
    if stop:
        return dict(models={m:(*stop,None,[]) for m in NAMES}, integrated=(*stop,None,[]))
    p = {n:line for line in lines for n in line}
    data = {n:{k:get(row,k) for k in ("score","win","top3",*NAMES)} for n,row in cars.items()}
    by_model = {}
    for model in NAMES:
        entries=[]
        bank,version,absent,overlap = bank_reference(registry,model,rows[0]["venue_code"],rows[0]["race_date"],
                                                         research_bank_cutoff or cutoff)
        for car in sorted(cars):
            main=p[car]
            slot=1 if model=="sashi" else 0
            partner=main[0] if slot else (main[1] if len(main)>1 else None)
            sizes=[len(v) for v in lines if v!=main]
            rival=set(cars)-set(main)
            min_size=3 if model=="escape" else 2
            count=data[car][model]
            skip=None
            missing=[]
            if len(main)<min_size or car!=main[slot]:
                skip="wrong_position_or_short_line"
            elif model!="escape" and max(sizes)>3:
                skip="rival_line_too_long"
            else:
                if model=="sashi":
                    supporting=[data[partner][k] for k in ("escape","makuri")]
                    if not any(v is not None and v>=3 for v in supporting):
                        if None not in supporting:
                            skip="partner_method_below_minimum"
                        else:
                            missing += [f"car_{partner}.{k}" for k in ("escape","makuri") if data[partner][k] is None]
                if skip is None and count is not None and count<5:
                    skip="method_below_minimum"
                if skip is None and count is None:
                    missing.append(f"car_{car}.{model}")
            if skip:
                entries.append((car,partner,"excluded",skip,None,None,{},()))
                continue
            if missing:
                entries.append((car,partner,"unscored","eligibility_unknown",None,None,{},tuple(sorted(missing))))
                continue
            fields=[(n,k) for n in cars for k in ("score","win")]+[(car,"top3"),(partner,"top3")]
            if model!="makuri":
                fields+=[(n,"escape" if model=="escape" else "makuri") for n in rival]
            missing=[f"car_{n}.{k}" for n,k in fields if data[n][k] is None]
            missing += [k for k,v in (("bank",bank),("race_type",phase)) if v is None]
            if missing:
                entries.append((car,partner,"unscored","required_input_missing",None,None,{},tuple(sorted(missing))))
                continue
            points=expected_points(model,data,p,car,partner,sizes,bank,phase,s_grade=s_grade)
            total=sum(points.values())
            entries.append((car,partner,"scored","lower_candidate",max(0,total),total,points,()))
        scored=[e for e in entries if e[2]=="scored"]
        if any(e[2]=="unscored" for e in entries):
            selection=("unscored","candidate_comparison_incomplete",None)
        elif not scored:
            selection=("excluded","no_eligible_candidate",None)
        else:
            best=max(scored,key=lambda e:(e[4],data[e[0]]["top3"],data[e[1]]["top3"],data[e[0]]["score"],-e[0]))
            selection=("scored","model_winner",(best[0],best[1],best[4]))
            entries=[e[:3]+("model_winner",)+e[4:] if e[0]==best[0] else e for e in entries]
        by_model[model]=(*selection,entries)
    candidates={k:v[2] for k,v in by_model.items() if v[2] is not None}
    if any(v[0]=="unscored" for v in by_model.values()):
        final=("unscored","model_comparison_incomplete",None,[])
    elif not candidates:
        final=("excluded","no_eligible_model",None,[])
    else:
        top=max(v[2] for v in candidates.values())
        names=[m for m,v in candidates.items() if v[2]==top]
        if len({tuple(sorted(candidates[m][:2])) for m in names})>1:
            final=("rejected","top_models_have_different_pairs",None,names)
        else:
            final=("scored","same_pair_tie" if len(names)>1 else "highest_model",candidates[names[0]],names)
    return dict(models=by_model,integrated=final)


def comparable(result):
    def selected(state):
        w = state["winner"]
        return (w["lead"],w["partner"],w["score"]) if w else None
    return dict(models={m:(s["status"],s["reason"],selected(s),[
        (e["lead"],e["partner"],e["status"],e["reason"],e["score"],e["raw_sum"],
         {k:v["points"] for k,v in e["items"].items()},tuple(sorted(e["missing"])))
        for e in s["candidates"]]) for m,s in result["models"].items()},
        integrated=(result["integrated"]["status"],result["integrated"]["reason"],
                    selected(result["integrated"]),result["integrated"]["models"]))
