"""Read-only, aggregate-only retrospective audit of official pre-race v3.0 records."""
import json, math
from collections import Counter, defaultdict
from datetime import datetime, date, timedelta
from statistics import mean

RANKS = ("SS", "S", "A")
KINDS = ("ワイド", "2車複")
MAXIMUM = {"challenge":115,"a12_escape":115,"a12_makuri":105,"a12_sashi":110,"s_escape":115,"s_makuri":105,"s_sashi":110}

def key(r): return (r["venue_code"], r["race_number"])
def rows(doc): return (doc or {}).get("races", [])
def index(doc):
    found = {}
    for r in rows(doc):
        if key(r) in found: raise ValueError("duplicate race")
        found[key(r)] = r
    return found
def time(s): return datetime.fromisoformat(s.replace("Z","+00:00"))
def num(v): return type(v) in (int,float) and math.isfinite(v)
def same_time(a,b):
    try: return time(a)==time(b)
    except (ValueError, TypeError, AttributeError): return False
def valid_before(r):
    try: return time(r["captured_at"]) <= time(r["scoring"]["scored_at"]) < time(r["scheduled_start_at"])
    except (KeyError, TypeError, ValueError, AttributeError): return False

class Metrics:
    def __init__(self):
        self.outcomes = defaultdict(Counter)
        self.features = defaultdict(lambda: defaultdict(list))
    def add(self, group, state, features):
        self.outcomes[group][state]+=1
        if state in ("hit","miss"):
            for k,v in features.items():
                if num(v): self.features[group][(state,k)].append(v)
    def report(self):
        return {g: {"counts":dict(c), "features":{state:{name:[len(v),round(mean(v),3)] for (s,name),v in self.features[g].items() if s==state} for state in ("hit","miss")}} for g,c in self.outcomes.items()}

def features(row, source, internal, pair, places):
    a=row["analysis"]; model=a["model"]["name"]; s=row["scoring"]
    out={"score_100":s["score"]*100/MAXIMUM[model], "bank":a["bank_adjustment"]}
    for e in a.get("breakdown",[]): out["points:"+e["label"]]=e["points"]
    # pre-race source only if capture identity matches (legacy public row may embed it).
    riders=a.get("riders",[]); lines=a.get("lines") or []
    linked = bool(internal and source and source.get("capture_id") and source["capture_id"]==internal.get("capture_id") and same_time(internal.get("captured_at"),row.get("captured_at")))
    if linked:
        if source.get("riders_status")=="ok": riders=source.get("riders") or riders
        if source.get("lines_status")=="ok": lines=source.get("lines") or lines
    selected=set(pair)
    actual={r["car_number"]:r.get("stats",{}) for r in riders}
    allcars=set(actual)
    groups=[set(l["cars"]) for l in lines]
    flat=[c for l in lines for c in l["cars"]]
    if flat and len(flat)==len(set(flat)) and set(flat)==allcars and selected<=allcars:
        out["line_available"]=1
        g=[g for g in groups if g&selected]
        out["same_line"]=int(len(g)==1)
        out["line_count"]=len(groups)
        out["selected_line_size"]=len(set.union(*g))
        out["longest_line"]=max(map(len,groups))
        if 1 in places.values():
            winner=next(c for c,p in places.items() if p==1)
            out["winner_outside_selected_lines"]=int(winner not in set.union(*g))
    else: out["line_available"]=0
    out["rider_available"]=int(bool(actual) and selected<=allcars and all(actual[c] for c in selected))
    for k in ("score","win","top2","top3","escape","makuri","sashi","mark","S","H","B"):
        vals=[actual.get(c,{}).get(k) for c in pair]
        if all(map(num,vals)):
            out["pair_avg:"+k]=mean(vals)
            out["pair_gap:"+k]=abs(vals[0]-vals[1])
            field=[actual[c].get(k) for c in allcars-selected]
            if field and all(map(num,field)):
                out["pair_vs_field:"+k]=min(vals)-max(field)
    # axis/partner roles must be identical captured pair and official model/score.
    ia=(internal or {}).get("analysis") or {}; ip=ia.get("pair") or []
    if linked and ia.get("model")==a["model"] and set(ip)==selected and len(ip)==2 and (internal.get("scoring") or {}).get("score")==s["score"]:
        if all(c in places for c in ip):
            out["axis_place"]=places[ip[0]]
            out["partner_place"]=places[ip[1]]
    return out

def audit(store,get,outcome,start,end):
    report={"start":start,"end":end,"days":{}, "excluded":Counter(), "rank":{}, "both":defaultdict(Counter)}
    metrics=Metrics(); models=Metrics(); compact=defaultdict(Counter); post=defaultdict(Counter)
    d=date.fromisoformat(start)
    while d<=date.fromisoformat(end):
        day=d.isoformat(); d+=timedelta(days=1)
        public=get(store,"kr_analytics_daily_v1/"+day)
        internal=index(get(store,"kr_admin_v1/internal_daily/days/"+day))
        source=index(get(store,"kr_admin_v1/source_detail/days/"+day))
        results=index(get(store,"kr_analytics_results_v1/"+day))
        daily=Counter(public=len(rows(public)), internal=len(internal), results=len(results), final=sum(r.get("status")=="final" for r in results.values()))
        published=index(public)
        for k,r in internal.items():
            if k not in published and (r.get("scoring") or {}).get("rank") in RANKS:
                daily["high_rank_internal_only"]+=1
        for k,r in published.items():
            s=r.get("scoring") or {}; a=r.get("analysis") or {}; rank=s.get("rank")
            if rank not in RANKS: continue
            if (a.get("model") or {}).get("version")!="3.0": report["excluded"]["other_version"]+=1; continue
            if s.get("status")!="official_scored" or s.get("final_score_allowed") is not True or not valid_before(r):
                report["excluded"]["pre_race_unverified"]+=1; continue
            model=a["model"]["name"]
            if model not in MAXIMUM: report["excluded"]["unknown_model"]+=1; continue
            daily[rank]+=1
            result=results.get(k)
            places={p["car_number"]:p["place"] for p in (result or {}).get("places",[]) if p.get("status")=="placed"}
            race_states={}
            for kind in KINDS:
                tickets=[t for t in a.get("tickets",[]) if t.get("kind")==kind]
                if len(tickets)!=1 or len(set(tickets[0].get("cars",[])))!=2:
                    state="missing_or_multiple_ticket"; f={}
                else:
                    pair=tickets[0]["cars"]
                    state,_=outcome(kind,pair,result)
                    f=features(r,source.get(k),internal.get(k),pair,places) if state in ("hit","miss") else {}
                    if state=="miss" and all(c in places for c in pair):
                        limit=3 if kind=="ワイド" else 2
                        post[rank+"|"+kind]["both_out" if all(places[c]>limit for c in pair) else "one_out"]+=1
                    elif state=="miss": post[rank+"|"+kind]["place_unknown"]+=1
                race_states[kind]=state
                metrics.add(rank+"|"+kind,state,f)
                models.add(model+"|"+kind,state,f)
                compact[rank+"|"+model+"|"+kind][state]+=1
            states=list(race_states.values())
            report["both"][rank]["/".join(states)]+=1
        report["days"][day]=dict(daily)
    report["rank"]=metrics.report()
    # Model metrics retain score, bank, and breakdown, but omit potentially unwieldy unneeded fields.
    report["model"]=models.report()
    report["rank_model"]=dict(compact)
    report["miss_placement"]=dict(post)
    return report

def selftest():
    # Synthetic fixtures check exact rank, version and timing filters, join guard, missing result accounting.
    pair=[1,2]
    r={"venue_code":"01","race_number":1,"captured_at":"2026-12-10T09:00:00+09:00","scheduled_start_at":"2026-12-10T11:00:00+09:00","scoring":{"rank":"A","status":"official_scored","final_score_allowed":True,"scored_at":"2026-12-10T10:00:00+09:00","score":90},"analysis":{"model":{"name":"challenge","version":"3.0"},"tickets":[{"kind":k,"cars":pair} for k in KINDS],"riders":[{"car_number":i} for i in range(1,4)],"bank_adjustment":0,"breakdown":[]}}
    i={"venue_code":"01","race_number":1,"captured_at":r["captured_at"],"capture_id":"x"}
    s={"venue_code":"01","race_number":1,"capture_id":"x","lines_status":"ok","riders_status":"ok","lines":[{"cars":[1,2]},{"cars":[3]}],"riders":[{"car_number":i,"stats":{"score":90-i}} for i in range(1,4)]}
    f=features(r,s,i,pair,{1:1,2:4,3:2})
    assert f["same_line"]==1 and f["line_available"]==1 and f["pair_avg:score"]==88.5
    assert features(r,dict(s,capture_id="wrong"),i,pair,{})["line_available"]==0
    def get(_,path): return {"races":[r]} if "daily_v1" in path else {"races":[i]} if "internal_daily" in path else {"races":[s]} if "source_detail" in path else None
    result=audit(None,get,lambda kind,pair,result:("no_result",None),"2026-12-10","2026-12-10")
    assert result["rank"]["A|ワイド"]["counts"]=={"no_result":1}
    print("synthetic checks passed")

if __name__=="__main__":
    import sys
    if "--test" in sys.argv: selftest()
    else:
        from daily_ops.bank_store import Store
        from backtest.stored_v30 import get,outcome
        class ReadOnly:
            def __init__(self): self.store=Store()
            def request(self,path): return self.store.request(path,method="GET")
        try:
            report=audit(ReadOnly(),get,outcome,"2026-12-01","2026-12-19")
            with open(sys.argv[1],"w",encoding="utf-8") as f: json.dump(report,f,ensure_ascii=False,separators=(",",":"))
        except Exception as exc:
            print("audit failed:",type(exc).__name__); raise SystemExit(1)
