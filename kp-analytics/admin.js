(() => {
  if (document.querySelector('meta[name="analytics-mode"]')) {
    window.adminJobs = () => '<p>GitHub にログインし、リポジトリの書き込み権限で一括実行します。</p>' +
      '<a class="plain" href="https://github.com/BBmathteacher/keirin-data2/actions/workflows/publish-analytics.yml">GitHub Actions で一括実行</a>';
    return;
  }
  let token = "";
  let selected = "";
  let timer;
  let lastPublished;
  const actions = {collect: "データ収集", analyze: "研究用分析・監査",
    publish: "Firebase保存・画面反映", all: "一括実行", retry: "失敗工程を再実行"};
  const states = {running: "実行中", succeeded: "完了", failed: "失敗"};
  const format = new Intl.DateTimeFormat("ja-JP", {
    timeZone: "Asia/Tokyo", dateStyle: "medium", timeStyle: "medium",
  });
  const time = value => value ? format.format(new Date(value)) + " JST" : "—";
  const current = () => document.getElementById("admin-jobs");
  async function request(body) {
    const reply = await fetch("/api/admin/runs", {
      method: body ? "POST" : "GET",
      headers: {"Authorization": "Bearer " + token, "Content-Type": "application/json"},
      body: body ? JSON.stringify(body) : undefined,
    });
    const result = await reply.json();
    if (reply.status === 401) token = "";
    if (!reply.ok) throw new Error(result.error);
    return result;
  }

  function render(root, history) {
    const list = root.querySelector("#job-selection");
    if (!history.runs.some(run => run.id === selected)) selected = history.runs[0]?.id || "";
    list.replaceChildren(...history.runs.map(run => new Option(run.target + " " + run.id, run.id)));
    list.value = selected;
    const run = history.runs.find(item => item.id === selected);
    const events = run?.events || [];
    const done = stage => events.some(event => event.stage === stage && event.status === "succeeded");
    const allowed = {collect: true, all: true, retry: events.at(-1)?.status === "failed",
      analyze: done("collect") && !done("analyze"), publish: done("analyze") && !done("publish")};
    for (const button of root.querySelectorAll("[data-action]")) {
      button.disabled = history.busy || !allowed[button.dataset.action];
    }
    root.querySelector("#job-progress").textContent = history.busy ? "工程実行中" : "待機中";
    root.querySelector("tbody").replaceChildren(...events.map(event => {
      const row = document.createElement("tr");
      const count = event.count == null ? "—" :
        event.count + {collect:" レース", analyze:" 行", publish:" 文書"}[event.stage];
      for (const value of [actions[event.stage], states[event.status], time(event.started),
        time(event.finished), count, event.error || "—"]) {
        row.insertCell().textContent = value;
      }
      return row;
    }));
  }

  async function refresh() {
    clearTimeout(timer);
    const root = current();
    if (!root || !token) return;
    try {
      const history = await request();
      if (root !== current() || !token) return;
      render(root, history);
      if (history.busy) timer = setTimeout(refresh, 2000);
      const published = history.runs.find(run => run.events.at(-1)?.stage === "publish" &&
        run.events.at(-1)?.status === "succeeded")?.id;
      if (published && published !== lastPublished) {
        lastPublished = published;
        window.analyticsRefresh?.();
      }
    } catch (error) {
      root.querySelector("#job-feedback").textContent = error.message;
      root.querySelectorAll("[data-action]").forEach(button => { button.disabled = true; });
    }
  }

  window.adminJobs = () => '<div id="admin-jobs"><form id="admin-auth">' +
    '<label>管理者トークン <input type="password" name="token" required autocomplete="off"></label> ' +
    '<button class="plain">認証</button> <button type="button" class="plain" id="admin-logout">認証解除</button></form>' +
    '<p id="job-feedback" role="status"></p><p id="job-progress"></p>' +
    '<label>収集対象日 <input id="job-date" type="date"></label> ' +
    Object.entries(actions).map(([key, label]) =>
      '<button class="plain" data-action="' + key + '" disabled>' + label + '</button>').join(" ") +
    '<h3>実行履歴</h3><label>表示する実行 <select id="job-selection"></select></label>' +
    '<div class="tablewrap"><table><thead><tr><th>工程</th><th>状況</th><th>開始</th><th>終了</th>' +
    '<th>処理件数</th><th>エラー</th></tr></thead><tbody></tbody></table></div></div>';

  document.addEventListener("analytics:rendered", refresh);
  document.addEventListener("submit", event => {
    if (event.target.id !== "admin-auth") return;
    event.preventDefault();
    token = new FormData(event.target).get("token");
    event.target.reset();
    current().querySelector("#job-feedback").textContent = "";
    refresh();
  });
  document.addEventListener("change", event => {
    if (event.target.id !== "job-selection") return;
    selected = event.target.value;
    refresh();
  });
  document.addEventListener("click", async event => {
    const root = current();
    if (!root || !root.contains(event.target)) return;
    if (event.target.id === "admin-logout") {
      token = "";
      selected = "";
      clearTimeout(timer);
      window.render();
      return;
    }
    const action = event.target.dataset.action;
    if (!action || !token) return;
    const feedback = root.querySelector("#job-feedback");
    root.querySelectorAll("[data-action]").forEach(button => { button.disabled = true; });
    try {
      const target = root.querySelector("#job-date").value;
      const data = await request(action === "all" || action === "collect"
        ? {action, ...(target ? {target} : {})} : {action, run_id: selected});
      selected = data.run_id;
      feedback.textContent = "受け付けました。";
    } catch (error) {
      feedback.textContent = error.message;
    }
    refresh();
  });
})();
