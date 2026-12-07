"""Project verified official results into a separate demo Firestore collection."""
import argparse
from collections import Counter
from datetime import date
import hashlib
import json
from pathlib import Path
import re

from publish_official import Emulator, key, stamp, unwire, utc_now
from validate_publication import instant

COLLECTION = "kr_analytics_results_v1"
STATUS = "approved_official_results_v1"
TICKETS = {"ワイド": (2, 9, False), "2車複": (2, 9, False), "2車単": (2, 9, True),
           "3連複": (3, 9, False), "3連単": (3, 9, True), "2枠複": (2, 6, False),
           "2枠単": (2, 6, True)}
PLACE = {"placed", "disqualified", "withdrawn", "did_not_finish"}


def number(value, low, high):
    return type(value) is int and low <= value <= high


def combination(value, kind):
    if not isinstance(value, str) or not re.fullmatch(r"[1-9](?:\s*[-－−―ー=＝→]\s*[1-9])+", value):
        raise ValueError("invalid official combination")
    parts = [int(digit) for digit in re.findall(r"[1-9]", value)]
    count, maximum, ordered = TICKETS[kind]
    if len(parts) != count or any(part > maximum for part in parts) or (
            not kind.startswith("2枠") and len(set(parts)) != count):
        raise ValueError("invalid official combination")
    return parts if ordered else sorted(parts)


def check_row(source, name, race, captured, evidence):
    if ((source["race_date"], source["venue_code"], source["race_number"]) != race
            or source["record_type"] != name or instant(source["captured_at"]) != captured
            or (source["capture_id"], source["source_sha256"]) != evidence):
        raise ValueError("mixed race or capture")


def project(record, now):
    day, venue, race = (record[k] for k in ("race_date", "venue_code", "race_number"))
    if not isinstance(day, str) or date.fromisoformat(day).isoformat() != day or (
            not isinstance(venue, str) or not re.fullmatch(r"[0-9]{2}", venue) or not number(race, 1, 12)):
        raise ValueError("invalid result key")
    captured = instant(record["captured_at"])
    if captured > now or record["status"] not in ("final", "cancelled"):
        raise ValueError("result not final or cancelled")
    evidence = record["capture_id"], record["source_sha256"]
    if not all(isinstance(item, str) and re.fullmatch(r"[a-f0-9]{64}", item) for item in evidence):
        raise ValueError("invalid result provenance")
    places, payouts = [], []
    cars, issued = set(), set()
    for source in record["official_result"]:
        check_row(source, "official_result", (day, venue, race), captured, evidence)
        car, place, status = (source[k] for k in ("car_number", "place", "place_status"))
        technique = source.get("winning_technique")
        if not number(car, 1, 9) or car in cars or status not in PLACE or (
                not number(place, 1, 9) if status == "placed" else place is not None):
            raise ValueError("invalid or duplicate rider result")
        if technique is not None and technique not in ("逃", "捲", "差", "マ", "逃げ", "捲り", "まくり",
                                                         "差し", "マーク", "追込", "追込み"):
            raise ValueError("invalid winning technique")
        cars.add(car)
        places.append({"car_number": car, "place": place, "status": status, "technique": technique})
    for source in record["payout"]:
        check_row(source, "payout", (day, venue, race), captured, evidence)
        kind, status, amount = (source[k] for k in ("ticket_type", "status", "yen"))
        if kind not in TICKETS or status not in ("ok", "refund", "not_applicable") or (
                not number(amount, 0, 2**31 - 1) if status == "ok" else
                amount is not None and not number(amount, 0, 2**31 - 1)):
            raise ValueError("invalid payout")
        raw = source["combination"]
        combo = None if raw is None and status != "ok" else combination(raw, kind)
        if status == "not_applicable" and (combo is not None or amount is not None):
            raise ValueError("invalid unavailable payout")
        if combo and not kind.startswith("2枠") and record["status"] == "final" and not set(combo) <= cars:
            raise ValueError("payout references unknown cars")
        identifier = (kind, tuple(combo or []))
        if identifier in issued:
            raise ValueError("duplicate or conflicting payout")
        issued.add(identifier)
        payouts.append({"kind": kind, "status": status, "cars": combo, "yen": amount})
    complete = record["complete_ticket_types"]
    if (not isinstance(complete, list) or not all(isinstance(k, str) and k in TICKETS for k in complete)
            or len(complete) != len(set(complete))):
        raise ValueError("invalid settlement coverage")
    for kind in complete:
        items = [item for item in payouts if item["kind"] == kind]
        if not any(item["status"] == "ok" for item in items) or any(
                item["cars"] is None or item["status"] == "not_applicable" for item in items):
            raise ValueError("settlement marked complete without full payout evidence")
    if record["status"] == "final" and not any(place["place"] == 1 for place in places):
        raise ValueError("final result has no winner")
    if record["status"] == "cancelled" and (places or complete or any(p["status"] == "ok" for p in payouts)):
        raise ValueError("cancelled result has settled placements or wins")
    return day, {"venue_code": venue, "race_number": race, "status": record["status"],
                 "captured_at": stamp(captured), "places": sorted(places, key=lambda p: p["car_number"]),
                 "payouts": sorted(payouts, key=lambda p: (p["kind"], p["cars"] or [])),
                 "complete_ticket_types": sorted(complete)}


class ResultStore(Emulator):
    collection = COLLECTION
    writer_claim = "kr_emulator_results"

    def append(self, day, row):
        for _ in range(4):
            code, prior = self.get(day)
            if code not in (200, 404):
                return "read_failed"
            old = unwire({"mapValue": {"fields": prior["fields"]}}) if code == 200 else None
            if old and (old.get("publication_status") != STATUS or old.get("race_date") != day
                        or not isinstance(old.get("races"), list)):
                return "existing_document_incompatible"
            rows = old["races"] if old else []
            previous = next((item for item in rows if key(item) == key(row)), None)
            if previous is not None:
                return "already_saved" if previous == row else "conflicting_existing_result"
            rows = rows + [row]
            data = {"schema_version": "1", "race_date": day, "publication_status": STATUS,
                    "races": rows, "race_keys": [key(item) for item in rows]}
            code, response = self.commit(day, data, prior if old else None)
            if code == 200:
                return "saved"
            if code == 503 or response.get("error", {}).get("status") in (
                    "ABORTED", "FAILED_PRECONDITION", "ALREADY_EXISTS", "UNAVAILABLE"):
                continue
            return "commit_rejected"
        return "retry_exhausted"


def publish(raw, approved_sha256, store=None):
    if hashlib.sha256(raw).hexdigest() != approved_sha256:
        raise ValueError("result export differs from approval")
    export = json.loads(raw)
    if export.get("format") != "kr_approved_results_export_v1" or not isinstance(export.get("races"), list):
        raise ValueError("invalid result export")
    audit, rows = [], []
    for index, record in enumerate(export["races"], 1):
        try:
            day, row = project(record, utc_now())
        except (KeyError, TypeError, ValueError) as error:
            audit.append({"row": index, "reason": str(error)})
        else:
            rows.append((index, (day, row["venue_code"], row["race_number"]), row))
    duplicates = Counter(race for _, race, _ in rows)
    for index, race, row in rows:
        if duplicates[race] != 1:
            reason = "duplicate_input_result"
        else:
            reason = store.append(race[0], row) if store else "would_save"
        audit.append({"row": index, "race_key": race, "reason": reason})
    counts = Counter(row["reason"] for row in audit)
    return {"finished_at": stamp(utc_now()), "processed": len(audit), "saved": counts["saved"],
            "counts_by_reason": counts, "rows": sorted(audit, key=lambda item: item["row"])}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact", type=Path, required=True)
    parser.add_argument("--approved-sha256", required=True)
    parser.add_argument("--write-emulator", action="store_true")
    parser.add_argument("--write-production", action="store_true", help="kr-publisher, administrator-only data")
    args = parser.parse_args()
    if args.write_production:
        from production_store import production
        target = production(ResultStore)()
    else:
        target = ResultStore() if args.write_emulator else None
    print(json.dumps(publish(args.artifact.read_bytes(), args.approved_sha256, target), ensure_ascii=False, indent=2))
