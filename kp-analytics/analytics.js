(() => {
  const labels = {
    research_partial: "研究用分析", missing_data: "入力データ欠損", rules_incomplete: "研究条件の一部が未確定",
    result_excluded: "結果掲載済み", late_snapshot: "発走予定時刻以降に取得",
    unverified: "取得時点未確認", verified_pre_race: "発走前に取得",
    snapshot_not_verified: "発走前の取得を確認できない", invalid_timestamp: "取得時刻が無効",
    meeting_not_confirmed_f1: "対象のF1開催を確認できない", audit_failed: "数値・データ監査で除外",
    invalid_input: "入力値エラー", out_of_scope: "研究対象外", descriptive: "記述統計", descriptive_only: "記述統計",
    challenge_escape: "チャレンジ・逃げ", a_escape: "A級・逃げ", a_makuri: "A級・捲り",
    a_sashi: "A級・差し", s_escape: "S級・逃げ", s_makuri: "S級・捲り", s_sashi: "S級・差し",
    score: "競走得点", term: "期別", escape: "逃げ", makuri: "捲り", sashi: "差し",
    mark: "マーク", win: "勝率", top3: "3連対率", B: "バック回数",
    line_missing: "検証済みラインなし", rate_mismatch: "率の検算不一致",
    rate_unavailable: "率の検算不能", duplicate_car: "車番重複",
  };
  const staticMode = Boolean(document.querySelector('meta[name="analytics-mode"]'));
  const escape = value => String(value ?? "").replace(/[&<>"']/g,
    ch => ({"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"})[ch]);
  const label = value => escape(labels[value] || value);
  const date = new Intl.DateTimeFormat("ja-JP", {
    timeZone: "Asia/Tokyo", dateStyle: "medium", timeStyle: "medium",
  });
  const time = value => value && Number.isFinite(Date.parse(value))
    ? escape(date.format(new Date(value))) + " JST" : "未取得";
  const table = (head, body) => '<div class="tablewrap"><table><thead><tr>' +
    head.map(name => '<th scope="col">' + name + "</th>").join("") +
    "</tr></thead><tbody>" + body + "</tbody></table></div>";
  const row = values => "<tr>" + values.map(value => "<td>" + value + "</td>").join("") + "</tr>";
  const list = values => values.map(label).join("、");
  const share = value => value === "" || value == null || !Number.isFinite(Number(value))
    ? "欠損" : escape((Number(value) * 100).toFixed(1)) + "%";

  let data;
  let state = "loading";

  function loadingMessage() {
    return {loading: "分析結果を取得しています。", empty: "表示できる分析結果がありません。",
      error: "分析結果を取得できませんでした。時間をおいて再読み込みしてください。"}[state];
  }

  function status() {
    if (state !== "ready") return '<p role="status">' + loadingMessage() + "</p>";
    const counts = data.counts || data.audit;
    return '<dl><dt>取得件数</dt><dd>' + escape(counts.collected_races) + " レース・" +
      escape(counts.collected_rows) + ' 行</dd><dt>処理状況</dt><dd>処理完了（研究用）</dd><dt>データ取得時刻（最新）</dt><dd>' +
      time(data.captured_at) + "</dd><dt>最終更新時刻</dt><dd>" + time(data.published_at) + "</dd></dl>";
  }

  function results() {
    if (state !== "ready") return status();
    if (!data.races.length) return '<p role="status">表示できるレースがありません。</p>';
    return data.races.map(race => {
      const snapshots = race.snapshots.map(item => row([
        escape(item.car), ...(staticMode ? [] : [label(item.status)]),
        list(item.missing) || "欠損なし",
      ])).join("");
      const models = race.models.map(item => row([
        escape(item.car), label(item.model), label(item.status),
        list(item.missing) || "入力欠損なし", list(item.unresolved) || "—",
      ])).join("");
      const descriptive = race.descriptive.map(item => row([
        escape(item.car), escape(item.grade), label(item.status),
        ...["escape_share", "makuri_share", "sashi_share", "mark_share"].map(key => share(item[key])),
      ])).join("");
      const lines = race.lines.filter(group => group.length)
        .map(group => group.map(escape).join("－")).join(" ／ ");
      return '<details class="stage"><summary><strong>' + escape(race.name || "レース名未取得") +
        '</strong> <span class="muted">' + escape(race.id) + " ｜ " + time(race.start) +
        "</span></summary><p>発走予定 " + time(race.start) + "</p><p>ライン構成（原本の並び予想） " +
        (lines || "未取得") + "</p>" +
        (race.flags?.length ? "<p>監査 " + list(race.flags) + "</p>" : "") +
        "<h3>研究モデルの評価状況</h3>" +
        (models ? table(["車番", "モデル", "状況", "欠損", "未解決項目"], models)
          : "<p>モデル評価対象なし</p>") +
        (descriptive ? "<h3>決まり手構成比</h3>" +
          table(["車番", "級班", "状況", "逃げ", "捲り", "差し", "マーク"], descriptive) : "") +
        (staticMode ? "<h3>欠損</h3>" : "<h3>取得時点・欠損</h3>") +
        table(staticMode ? ["車番", "欠損項目"] : ["車番", "状況", "欠損項目"], snapshots) + "</details>";
    }).join("");
  }

  function audit() {
    if (state !== "ready") return status();
    if (staticMode) return "<p>実行履歴と監査集計は GitHub Actions で確認してください。</p>";
    const item = data.audit;
    const reasons = Object.entries(item.reasons).map(([key, count]) => row([label(key), escape(count)])).join("");
    return table(["区分", "件数"], [
      ["収集レース数", item.collected_races], ["収集行数", item.collected_rows],
      ["分析対象行数", item.analysed], ["除外行数", item.excluded],
    ].map(values => row(values.map(escape))).join("")) +
      "<h3>除外理由</h3>" + (reasons ? table(["理由", "行数"], reasons) : "<p>該当なし</p>");
  }

  window.analyticsView = {status, results, audit};
  window.render();
  window.analyticsRefresh = () => fetch(staticMode ? "./latest.json" : "/api/analytics/latest", {cache: "no-store"})
    .then(response => {
      if (!response.ok) throw new Error("analytics unavailable");
      return response.json();
    })
    .then(result => {
      data = result.run;
      state = data ? "ready" : "empty";
    })
    .catch(() => { state = "error"; })
    .finally(() => {
      // Preserve in-progress entries and operation controls on the admin page.
      const adminStatus = document.getElementById("admin-public-status");
      if (adminStatus) {
        adminStatus.innerHTML = status();
        document.getElementById("admin-public-audit").innerHTML = audit();
      } else {
        window.render();
      }
    });
  window.analyticsRefresh();
})();
