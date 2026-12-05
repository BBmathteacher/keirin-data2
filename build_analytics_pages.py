"""Build a static, credential-free ANALYTICS preview from verified artifacts."""
import argparse
import json
from pathlib import Path
import shutil
import re

from analytics_pipeline_export import canonical_json
from serve_analytics import RESEARCH_TEMPLATE, ROOT, view_document

STATIC_MODE = '<meta name="analytics-mode" content="static">'
SOURCE_ASSETS = ("analytics.js", "admin.js", "assets/banner.png")


def public_snapshot(artifacts):
    status = json.loads((artifacts / "status.json").read_text(encoding="utf-8"))
    doc = json.loads((artifacts / "readback.json").read_text(encoding="utf-8"))
    payload = json.loads((artifacts / "payload.json").read_text(encoding="utf-8"))
    if (status["status"] != "verified" or doc["run_id"] != status["run_id"] or
            canonical_json(doc["payload"]) != canonical_json(payload)):
        raise ValueError("A matching verified Firestore readback is required")
    view = view_document(doc, status["run_id"])
    # Public Pages receives the existing display projection without admin totals.
    audit = view.pop("audit")
    view["counts"] = {key: audit[key] for key in ("collected_races", "collected_rows")}
    for race in view["races"]:
        race.pop("flags")
        race["snapshots"] = [{key: row[key] for key in ("car", "missing")}
                             for row in race["snapshots"]]
    return {"run": view}


def build(artifacts, destination):
    snapshot = public_snapshot(artifacts)
    destination.mkdir(parents=True, exist_ok=False)
    for filename in SOURCE_ASSETS:
        target = destination / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / filename, target)
    index = destination / "index.html"
    html = (ROOT / RESEARCH_TEMPLATE).read_text(encoding="utf-8")
    index.write_text(html.replace("</head>", STATIC_MODE + "</head>", 1), encoding="utf-8")
    (destination / "latest.json").write_text(canonical_json(snapshot) + "\n", encoding="utf-8")


def replace_once(html, old, new):
    if html.count(old) != 1:
        raise ValueError("Current Pages template differs from the reviewed layout")
    return html.replace(old, new, 1)


def pages_template(html):
    replacements = {
        "</head>": STATIC_MODE + "<style>details.stage{display:block}details summary{cursor:pointer}</style></head>",
        "実データ未接続": "研究用分析",
        "開催別・ランク別": "レース別の研究結果",
        "${panel('本日のランク別集計',ranks())}": "${panel('最新の研究分析',analytics().status())}",
        "empty('データ連携・自動実行は未実装')": "analytics().status()",
        "const select=(label": "const analytics=()=>window.analyticsView || {status:()=>'',results:()=>''};\nconst select=(label",
        '<script type="module">': '<script src="admin.js"></script><script src="analytics.js"></script><script type="module">',
        "UI試作版：実データ・実行機能は未接続です。": "研究用分析を表示しています。",
        "管理者認証済み。実行APIは未接続です。": "管理者認証済み。実行権限は GitHub が確認します。",
    }
    for old, new in replacements.items():
        html = replace_once(html, old, new)
    cases = {
        1: "a=panel('処理状況',analytics().status());b=admin?panel('管理者実行',window.adminJobs?.() || ''):'';",
        2: "a=panel('研究用分析',analytics().status());c=panel('レース一覧',analytics().results());",
        3: "a=panel('分析状況',analytics().status());c=panel('レース一覧',analytics().results());",
        4: """a=panel('集計期間',filters(select('期間',['本日','過去7日','過去30日','累積'])));b=panel('成績概要',metrics(['的中率','回収率','件数']));c=panel('成績の推移','<div class="chart">実績データ未登録</div>');""",
    }
    for index, panels in cases.items():
        html, changed = re.subn(rf"^case {index}:.*break;$", f"case {index}:{panels}break;", html,
                                flags=re.MULTILINE)
        if changed != 1:
            raise ValueError(f"Current Pages template differs at view {index}")
    return html


def build_pages_site(artifacts, base, destination):
    panel = base / "kp-analytics"
    config = json.loads((panel / "auth-config.json").read_text(encoding="utf-8"))
    web_fields = {"apiKey", "appId", "authDomain", "databaseURL", "measurementId",
                  "messagingSenderId", "projectId", "storageBucket"}
    if (set(config) != {"adminUid", "firebase"} or not isinstance(config["adminUid"], str)
            or not isinstance(config["firebase"], dict)
            or set(config["firebase"]) - web_fields
            or not all(isinstance(value, str) for value in config["firebase"].values())):
        raise ValueError("Invalid public Firebase web configuration")
    html = pages_template((panel / "index.html").read_text(encoding="utf-8"))
    # The Pages artifact includes only the reviewed public files and the display snapshot.
    if destination.exists():
        raise FileExistsError(destination)
    build(artifacts, destination / "kp-analytics")
    shutil.copyfile(base / "index.html", destination / "index.html")
    shutil.copyfile(panel / "auth-config.json", destination / "kp-analytics" / "auth-config.json")
    live_banner = panel / "assets" / "banner.png"
    shutil.copyfile(live_banner, destination / "kp-analytics" / "assets" / "banner.png")
    for rank in ("a", "b", "s", "ss"):
        path = f"assets/rank-{rank}.png"
        shutil.copyfile(panel / path, destination / "kp-analytics" / path)
    (destination / "kp-analytics" / "index.html").write_text(html, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", required=True, type=Path, help="Verified firebase directory")
    parser.add_argument("--out", required=True, type=Path, help="New static site directory")
    parser.add_argument("--site-base", type=Path, help="Reviewed Pages source checkout")
    args = parser.parse_args()
    if args.site_base:
        build_pages_site(args.artifacts, args.site_base, args.out)
    else:
        build(args.artifacts, args.out)


if __name__ == "__main__":
    main()
