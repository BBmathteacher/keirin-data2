"""Evaluate the Ver.2.0 candidate against offline originals, outside formal scoring."""

import argparse
import gzip
from hashlib import sha256
import json
from pathlib import Path
import plistlib
from urllib.parse import urlsplit
from zipfile import BadZipFile, ZipFile

from bs4 import BeautifulSoup

from collection.kdreams import identity, normalize
from collection.replay import raw_tables, structured, timestamp
from collection.safari_results import parse_html, web_resource


def inspect_result(html, metadata, webarchive=None):
    try:
        source = metadata["source_url"]
        key, finishes, payouts = parse_html(html, source)
        if metadata["race_id"] != "_".join((key[0].replace("-", ""), *key[1:])):
            raise ValueError("recorded race ID disagrees with result URL")
        if metadata["data_type"] != "result":
            raise ValueError("acquisition record is not a result record")

        digest = sha256(html).hexdigest()
        for field, actual in (("sha256", digest), ("original_bytes", len(html))):
            if metadata.get(field) is not None and metadata[field] != actual:
                raise ValueError(f"acquisition record disagrees on {field}")
        stamp, http = metadata.get("retrieved_at"), metadata.get("http_status")
        acquired = timestamp(stamp)
        if stamp is not None and acquired is None:
            raise ValueError("result acquisition timestamp is invalid")
        if http is not None and (type(http) is not int or not 200 <= http < 300):
            raise ValueError("recorded HTTP status does not indicate success")
        missing = [field for field in ("retrieved_at", "http_status", "acquisition_method",
                                                "sha256", "original_bytes")
                   if not metadata.get(field)]
        if webarchive is None:
            quality = "C"
            missing.append("webarchive")
        else:
            archive_html, archive_url = web_resource(webarchive)
            if archive_html != html or archive_url != source:
                raise ValueError("WebArchive main resource disagrees with HTML or source URL")
            quality = "B" if missing else "A"

        return dict(quality=quality, missing_acquisition=missing, race_key=key, source_url=source,
                    source_sha256=digest, retrieved_at=stamp, http_status=http,
                    finishes=finishes, payouts=payouts)
    except (ValueError, TypeError, KeyError, plistlib.InvalidFileException) as error:
        return dict(quality="D", reason=str(error))


def join_saved_pre_race(result, detail_dir, race_id):
    if result["quality"] not in ("A", "B"):
        return dict(research_status="excluded", research_matches=0,
                    reason="result quality must be A or B")

    try:
        key = tuple(identity(race_id).values())
        if tuple(result["race_key"]) != key:
            raise ValueError("pre-race and result race keys differ")
        manifest = json.loads((detail_dir / "manifest.json").read_bytes())
        entries = [entry for entry in manifest if entry["race_id"] == race_id]
        if len(entries) != 1 or entries[0].get("status") == "error":
            raise ValueError("expected one successful pre-race archive entry")
        entry = entries[0]
        if urlsplit(entry["source"]).path != urlsplit(result["source_url"]).path:
            raise ValueError("pre-race and result source paths differ")
        html = (detail_dir / (race_id + ".html")).read_bytes()
        for field, expected in (("sha256", sha256(html).hexdigest()), ("original_bytes", len(html))):
            if entry.get(field) is not None and entry[field] != expected:
                raise ValueError(f"pre-race original disagrees with manifest on {field}")
        page = BeautifulSoup(html, "html.parser", from_encoding="utf-8")
        records, issues = structured(entry, key, html, page, raw_tables(page))
        pre = records["pre_race_snapshot"]
        if issues or not pre:
            raise ValueError("pre-race original is not eligible")
        captured = timestamp(result["retrieved_at"])
        if captured and captured < timestamp(pre[0]["scheduled_start_at"]):
            raise ValueError("result acquisition predates scheduled start")

        starters = {row["car_number"]: row for row in pre}
        finishes = {row["car_number"]: row for row in result["finishes"]}
        if starters.keys() != finishes.keys():
            raise ValueError("pre-race and result cars differ")
        joined = []
        for car, before in sorted(starters.items()):
            finish = finishes[car]
            name = before["features"]["name"]["value"]
            if not name or "".join(normalize(name).split()) != finish["name"]:
                raise ValueError(f"rider name differs for car {car}")
            joined.append(finish | {"result_quality": result["quality"]})
    except (ValueError, OSError, KeyError, TypeError) as error:
        return dict(research_status="excluded", research_matches=0, reason=str(error))

    return dict(research_status="matched", research_matches=len(joined), joins=joined,
                pre_race_sha256=pre[0]["source_sha256"], pre_race_source_url=pre[0]["source_url"],
                pre_race_captured_at=pre[0]["captured_at"], scheduled_start_at=pre[0]["scheduled_start_at"])


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--result-zip", type=Path, required=True)
    cli.add_argument("--pre-race-detail", type=Path, required=True)
    cli.add_argument("--race-id", required=True)
    args = cli.parse_args()
    try:
        key = tuple(identity(args.race_id).values())
        basename = "_".join((key[0].replace("-", ""), *key[1:]))
        with ZipFile(args.result_zip) as bundle:
            names = bundle.namelist()
            html_name, metadata_name = f"{basename}.html.gz", f"{basename}.json"
            if any(names.count(name) != 1 for name in (html_name, metadata_name)) or names.count("source.webarchive") > 1:
                raise ValueError("result ZIP has missing or ambiguous members")
            html = gzip.decompress(bundle.read(html_name))
            metadata = json.loads(bundle.read(metadata_name))
            webarchive = bundle.read("source.webarchive") if "source.webarchive" in names else None
        result = inspect_result(html, metadata, webarchive)
    except (BadZipFile, OSError, ValueError, EOFError) as error:
        result = dict(quality="D", reason=str(error))
    joined = join_saved_pre_race(result, args.pre_race_detail, args.race_id)
    print(json.dumps({"standard": "2.0-candidate", "result": result, "research": joined},
                     ensure_ascii=False, indent=2))
    return int(joined["research_status"] != "matched")


if __name__ == "__main__":
    raise SystemExit(main())
