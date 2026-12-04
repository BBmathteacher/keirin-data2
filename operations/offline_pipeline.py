"""Run the research pipeline against saved inputs with restartable local stages."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import fcntl
import json
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
from time import perf_counter

from backtest.engine import digest, encode, evaluate, read_rows, save_report
from backtest.parallel import report
from collection.replay import PARSER_VERSION, replay
from scoring.formal import load_catalog
from operations.coverage import aggregate, write_csv
from operations.library_csv import import_csv

STAGES = ("collect", "normalize", "validate", "store", "score", "reconcile", "display")
VERSION = "2"
SEAL = "complete.json"


def now():
    return datetime.now(timezone.utc).isoformat()


def read_json(path):
    return json.loads(path.read_bytes())


def write_json(path, value):
    with path.open("xb") as handle:
        handle.write(encode(value))


def file_hashes(directory):
    hashes = {}
    for path in sorted(directory.rglob("*")):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise ValueError(f"invalid stage filesystem entry: {path.name}")
        if path.is_file() and path != directory / SEAL:
            hashes[str(path.relative_to(directory))] = digest(path.read_bytes())
    return hashes


def saved_groups(stage):
    return sorted(path for path in stage.glob("source-*") if path.is_dir())


def collect(run, target, config):
    entries = 0
    for index, source_name in enumerate(config["sources"], 1):
        source = Path(source_name)
        if (source / "raw" / "detail_raw").is_dir():
            source = source / "raw"
        detail = source / "detail_raw"
        if detail.is_symlink():
            raise ValueError("archive detail directory cannot be a symlink")
        before = file_hashes(detail)
        manifest = read_rows(detail / "manifest.json")
        if not manifest:
            raise ValueError("empty archive manifest")
        copy = target / f"source-{index:04}" / "detail_raw"
        shutil.copytree(detail, copy)
        if before != file_hashes(copy) or before != file_hashes(detail):
            raise ValueError("archive changed during offline import")
        entries += len(manifest)
    if config["predictions"] is not None:
        path = Path(config["predictions"])
        data = path.read_bytes()
        if digest(data) != config["prediction_sha256"]:
            raise ValueError("prediction evidence hash differs")
        with (target / "predictions.json").open("xb") as handle:
            handle.write(data)
        count = len(read_rows(target / "predictions.json"))
    else:
        count = 0
    for index, source_name in enumerate(config["library_csv"], 1):
        source = Path(source_name)
        data = source.read_bytes()
        with (target / f"library-{index:04}.csv").open("xb") as handle:
            handle.write(data)
        if data != source.read_bytes():
            raise ValueError("CSV changed during offline import")
    return {"archives": len(config["sources"]), "manifest_entries": entries, "prediction_rows": count, "library_csv_files": len(config["library_csv"])}


def normalize(run, target, config):
    counts = {"archives": 0, "saved_races": 0, "archives_with_issues": 0}
    for source in saved_groups(run / "collect"):
        output = target / source.name
        status = replay(source, output)
        totals = read_json(output / "summary.json")["totals"]
        counts["archives"] += 1
        counts["saved_races"] += totals.get("saved_races", 0)
        counts["archives_with_issues"] += bool(status)
    for path in sorted((run / "collect").glob("library-*.csv")):
        result = import_csv(path, target / f"source-{path.stem}")
        counts["saved_races"] += result["saved_races"]
        counts["library_csv_rows"] = counts.get("library_csv_rows", 0) + result["input_rows"]
        counts["library_csv_invalid_rows"] = counts.get("library_csv_invalid_rows", 0) + result["invalid_rows"]
    return counts


def validate(run, target, config):
    value = report(saved_groups(run / "normalize"), target / "diagnostics")
    return {"races": value["race_count"], **value["counts"],
            "unkeyed_input_errors": value["unkeyed_input_errors"]}


def store(run, target, config):
    # Keep every normalized observation, including unmatched records, in a local store.
    for group in saved_groups(run / "normalize"):
        shutil.copytree(group, target / group.name)
    validated = read_json(run / "validate" / "diagnostics" / "report.json")
    counts = {name: validated["counts"][name] for name in
              ("pre_race_riders", "observed_riders", "result_riders")}
    write_json(target / "inventory.json", {"mode": "local", "race_count": validated["race_count"],
                                           "counts": counts, "by_date": validated["by_date"]})
    return counts


def score(run, target, config):
    catalog, catalog_sha = load_catalog()
    predictions = run / "collect" / "predictions.json"
    supplied = len(read_rows(predictions)) if predictions.is_file() else 0
    models = [{"model_id": identifier, "model_version": model["version"], "status": "held",
               "reason": "official_specification_unavailable" if model["status"] == "blocked"
               else "offline_pipeline_does_not_execute_official_models"}
              for identifier, model in catalog["models"].items()]
    write_json(target / "decisions.json", {"catalog_sha256": catalog_sha, "models": models,
                                           "supplied_research_rows": supplied, "scores_generated": 0})
    return {"formal_models_held": len(models), "supplied_research_rows": supplied, "scores_generated": 0}


def reconcile(run, target, config):
    decision = read_json(run / "score" / "decisions.json")
    path = run / "collect" / "predictions.json"
    if decision["supplied_research_rows"]:
        pairing = target / "pairing"
        report(saved_groups(run / "store"), pairing, read_rows(path),
               prediction_digest=config["prediction_sha256"])
        inputs = pairing / "backtest-input"
        if inputs.is_dir():
            result = evaluate((inputs / "frozen.json").read_bytes(), read_rows(inputs / "official_results.json"),
                              (inputs / "frozen.sha256").read_text(encoding="utf-8").strip())
            save_report(target / "research-evaluation", result)
        else:
            result = None
        diagnostics = read_json(pairing / "report.json")
    else:
        diagnostics = read_json(run / "validate" / "diagnostics" / "report.json")
        result = None
    counts = {"paired_races": diagnostics["counts"]["matched"],
              "paired_riders": diagnostics["counts"]["matched_riders"],
              "eligible_research_predictions": diagnostics["eligible_research_predictions"],
              "evaluated_research_predictions": result["summary"]["matched_count"] if result else 0}
    write_json(target / "status.json", counts | {"prediction_exclusions": diagnostics["prediction_exclusions"]})
    return counts


def display(run, target, config):
    inventory = read_json(run / "store" / "inventory.json")
    score_report = read_json(run / "score" / "decisions.json")
    matching = read_json(run / "reconcile" / "status.json")
    write_json(target / "latest.json", {
        "schema_version": "1", "run_id": config["run_id"], "mode": "offline_research",
        "final_score_allowed": False, "race_count": inventory["race_count"],
        "stored": inventory["counts"], "paired_races": matching["paired_races"],
        "paired_riders": matching["paired_riders"],
        "eligible_research_predictions": matching["eligible_research_predictions"],
        "formal_models_held": len(score_report["models"]),
    })
    diagnostics = read_json(run / "validate" / "diagnostics" / "report.json")
    coverage = aggregate(saved_groups(run / "store"), diagnostics)
    write_csv(target / "coverage.csv", coverage)
    write_json(target / "management.json", {"run_id": config["run_id"], "inventory": inventory,
        "reconciliation": matching, "scoring": score_report,
        "coverage": {"denominator": "unique_rider_keys_observed_in_supplied_archives", "groups": coverage},
        "validation": {"reasons": dict(Counter(row["reason"] for row in diagnostics["races"])),
                       "unkeyed_input_errors": diagnostics["unkeyed_input_errors"]}})
    return {"display_records": 1, "management_reports": 1, "coverage_groups": len(coverage)}


TASKS = dict(zip(STAGES, (collect, normalize, validate, store, score, reconcile, display)))


def append_event(run, event):
    with (run / "events.jsonl").open("ab") as handle:
        handle.write(encode(event))


def seal(stage):
    marker = read_json(stage / SEAL)
    if marker["files"] != file_hashes(stage):
        raise ValueError(f"completed stage integrity check failed: {stage.name}")
    return marker


def run_stage(run, stage, config):
    destination = run / stage
    if destination.exists():
        return seal(destination)
    for dependency in STAGES[:STAGES.index(stage)]:
        if not (run / dependency / SEAL).is_file():
            raise ValueError(f"{stage} requires completed stage {dependency}")
        seal(run / dependency)
    started = now()
    clock = perf_counter()
    event = {"run_id": config["run_id"], "stage": stage, "started_at": started}
    append_event(run, event | {"status": "running"})
    try:
        with TemporaryDirectory(prefix=f".{stage}-", dir=run) as temp:
            staged = Path(temp) / "output"
            staged.mkdir()
            counts = TASKS[stage](run, staged, config)
            marker = event | {"status": "success", "finished_at": now(),
                "elapsed_seconds": round(perf_counter() - clock, 6), "counts": counts,
                "files": file_hashes(staged)}
            write_json(staged / SEAL, marker)
            staged.rename(destination)
    except Exception as exc:
        # Only local/offline stages run here. Keep the failure class and a bounded reason.
        append_event(run, event | {"status": "failed", "finished_at": now(),
            "elapsed_seconds": round(perf_counter() - clock, 6), "error_type": type(exc).__name__,
            "reason": str(exc)[:500]})
        raise
    append_event(run, {key: value for key, value in marker.items() if key != "files"})
    return marker


def execute(root, run_id, *, sources=None, library_csv=None, predictions=None, prediction_sha=None, stage=None):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}", run_id):
        raise ValueError("invalid run ID")
    if stage is not None and stage not in TASKS:
        raise ValueError("unknown stage")
    run = root.resolve() / run_id
    if run.is_symlink():
        raise ValueError("run path cannot be a symlink")
    if sources and any(run.is_relative_to(path.resolve()) for path in sources):
        raise ValueError("output must be outside archive inputs")
    if bool(predictions) != bool(prediction_sha):
        raise ValueError("predictions require the previously recorded SHA-256")
    run.mkdir(parents=True, exist_ok=True)
    with (run / ".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("run already active") from None
        path = run / "run.json"
        _, catalog_hash = load_catalog()
        versions = {"schema_version": VERSION, "parser_version": PARSER_VERSION, "catalog_sha256": catalog_hash}
        if path.exists():
            config = read_json(path)
            if any(config.get(key) != value for key, value in versions.items()):
                raise ValueError("run versions changed; use a new run ID")
            if sources is not None and config["sources"] != [str(source.resolve()) for source in sources]:
                raise ValueError("archive inputs differ from the saved run")
            if library_csv is not None and config["library_csv"] != [str(path.resolve()) for path in library_csv]:
                raise ValueError("CSV inputs differ from the saved run")
            if predictions is not None and (config["predictions"] != str(predictions.resolve()) or
                                             config["prediction_sha256"] != prediction_sha):
                raise ValueError("prediction input differs from the saved run")
        else:
            if not (sources or library_csv):
                raise ValueError("provide archived or CSV inputs when creating a run")
            config = versions | {"run_id": run_id, "created_at": now(),
                "sources": [str(source.resolve()) for source in sources or []],
                "library_csv": [str(path.resolve()) for path in library_csv or []],
                "predictions": str(predictions.resolve()) if predictions else None,
                "prediction_sha256": prediction_sha}
            # If the process is interrupted, publish either the complete manifest or none.
            with TemporaryDirectory(prefix=".init-", dir=run) as temp:
                initial = Path(temp) / "run.json"
                write_json(initial, config)
                initial.rename(path)
        return [run_stage(run, name, config) for name in ((stage,) if stage else STAGES)]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--root", type=Path, required=True)
    cli.add_argument("--run-id", required=True)
    cli.add_argument("--raw-dir", type=Path, action="append")
    cli.add_argument("--library-csv", type=Path, action="append")
    cli.add_argument("--predictions", type=Path)
    cli.add_argument("--prediction-sha256")
    cli.add_argument("--stage", choices=STAGES)
    args = cli.parse_args()
    try:
        markers = execute(args.root, args.run_id, sources=args.raw_dir, library_csv=args.library_csv, stage=args.stage,
                          predictions=args.predictions, prediction_sha=args.prediction_sha256)
        print(encode([{key: val for key, val in marker.items() if key != "files"}
                       for marker in markers]).decode(), end="")
    except (ValueError, KeyError, TypeError, OSError, RuntimeError) as exc:
        cli.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
