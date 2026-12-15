"use strict";
// 문제은행 화면 스크립트. app.js의 전역 이름과 겹치지 않도록 전체를 즉시 실행 함수로 감쌉니다.
// 화면은 DB에 직접 접근하지 않고 /api/question-bank/* API만 호출합니다. 사용자·AI 텍스트는 escape 후에만 HTML로 넣습니다.
(() => {
  const root = document.getElementById("qb");
  if (!root) return;

  // ------------------------------------------------------------------ 공통
  const byId = (id) => document.getElementById(id);
  const LABEL = {
    type: { multiple_choice: "객관식", ox: "O/X", short_answer: "단답형", essay: "서술형", mixed: "혼합형" },
    difficulty: { easy: "하", medium: "중", hard: "상", mixed: "혼합" },
    style: { concept: "개념 이해", calculation: "계산", application: "응용", mixed: "혼합" },
    mode: { study: "학습 모드", exam: "시험 모드" },
    source: { document: "자료실", assignment: "과제 문서", lecture: "녹음 전사본" },
    verdict: { correct: "정답", partial: "부분 정답", incorrect: "오답", unanswered: "미응답" },
    review: { pending: "미복습", reviewing: "복습 중", done: "복습 완료" },
    status: { queued: "대기 중", generating: "생성 중", ready: "준비됨", partial: "일부 생성", failed: "생성 실패" },
    concept: { good: "양호", review: "복습 필요", focus: "집중 학습 필요", insufficient: "데이터 부족" },
    kind: { full: "전체", retry_wrong: "틀린 문제", review: "오답 복습" },
  };
  const VERDICT_COLOR = { correct: "green", partial: "amber", incorrect: "red", unanswered: "red" };
  const CONCEPT_COLOR = { good: "green", review: "amber", focus: "red", insufficient: "" };

  function esc(value) {
    return String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  async function call(path, method = "GET", body) {
    const options = { method, headers: {} };
    if (body !== undefined) {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
    let response;
    try {
      response = await fetch(path, options);
    } catch {
      throw Object.assign(new Error("서버에 연결할 수 없어요. 네트워크와 Flask 서버를 확인해 주세요."), { status: 0 });
    }
    if (response.status === 401) {
      location.href = "/login";
      throw new Error("로그인이 필요해요.");
    }
    const data = await response.json().catch(() => null);
    if (!response.ok) throw Object.assign(new Error((data && data.error) || `요청에 실패했어요. (${response.status})`), { status: response.status, data });
    return data;
  }

  function showError(message) {
    const box = byId("qbError");
    box.textContent = message || "";
    box.hidden = !message;
    if (message) box.scrollIntoView({ block: "nearest" });
  }
  function showInfo(message) {
    const box = byId("qbInfo");
    box.textContent = message || "";
    box.hidden = !message;
  }

  // 버튼을 누른 동안 비활성화해서 중복 요청을 막습니다.
  async function busy(button, task) {
    if (button && button.disabled) return;
    if (button) button.disabled = true;
    try {
      return await task();
    } catch (error) {
      showError(error.message);
      throw error;
    } finally {
      if (button) button.disabled = false;
    }
  }

  function uuid() {
    if (crypto.randomUUID) return crypto.randomUUID().replace(/-/g, "");
    return Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");
  }

  function fmtDate(value) {
    if (!value) return "-";
    const d = new Date(value);
    if (Number.isNaN(d.getTime())) return String(value);
    const p = (n) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
  }
  function fmtDuration(sec) {
    if (sec == null) return "-";
    sec = Math.max(0, Math.round(sec));
    const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
    return h ? `${h}시간 ${m}분` : m ? `${m}분 ${s}초` : `${s}초`;
  }
  function fmtClock(sec) {
    sec = Math.max(0, Math.floor(sec));
    const p = (n) => String(n).padStart(2, "0");
    const h = Math.floor(sec / 3600);
    return `${h ? `${h}:` : ""}${p(Math.floor((sec % 3600) / 60))}:${p(sec % 60)}`;
  }
  function fmtPct(value) {
    return value == null ? "-" : `${Math.round(value * 10) / 10}%`;
  }
  function badge(text, color = "") {
    return `<span class="qb-badge ${color}">${esc(text)}</span>`;
  }

  // 수식($…$, $$…$$)과 코드(```…```, `…`)를 렌더링합니다. 나머지 텍스트는 escape합니다.
  function renderMath(tex, display) {
    if (window.katex) {
      try {
        return window.katex.renderToString(tex, { throwOnError: false, displayMode: display, strict: "ignore", trust: false });
      } catch { /* 아래 대체 표시 */ }
    }
    return `<span class="qb-math-fallback">${esc(display ? `$$${tex}$$` : `$${tex}$`)}</span>`;
  }
  function inlineHTML(text) {
    return text.split(/(`[^`\n]+`|\$\$[\s\S]+?\$\$|\$[^$\n]+?\$)/g).map((part, i) => {
      if (i % 2 === 0) return esc(part).replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>").replace(/\n/g, "<br>");
      if (part.startsWith("`")) return `<code>${esc(part.slice(1, -1))}</code>`;
      if (part.startsWith("$$")) return renderMath(part.slice(2, -2), true);
      return renderMath(part.slice(1, -1), false);
    }).join("");
  }
  function rich(text) {
    const parts = String(text ?? "").split(/```[\w+-]*\n?([\s\S]*?)```/g);
    return parts.map((part, i) => (i % 2 ? `<pre><code>${esc(part.replace(/\n$/, ""))}</code></pre>` : inlineHTML(part))).join("");
  }

  // 확인·입력 대화상자
  function dialog({ title, text = "", input = null, ok = "확인" }) {
    const box = byId("qbDialog");
    byId("qbDialogTitle").textContent = title;
    byId("qbDialogText").textContent = text;
    const field = byId("qbDialogInput");
    field.hidden = input === null;
    field.value = input ?? "";
    byId("qbDialogOk").textContent = ok;
    return new Promise((resolve) => {
      const done = (value) => {
        box.close();
        byId("qbDialogCancel").onclick = null;
        byId("qbDialogForm").onsubmit = null;
        resolve(value);
      };
      byId("qbDialogCancel").onclick = () => done(null);
      byId("qbDialogForm").onsubmit = (event) => {
        event.preventDefault();
        done(input === null ? true : field.value);
      };
      box.oncancel = () => done(null);
      box.showModal();
      if (input !== null) field.focus();
    });
  }

  // ------------------------------------------------------------------ 화면 전환 (주소의 # 으로 상태 유지)
  const TAB_OF = { create: "create", progress: "create", sets: "sets", history: "sets", solve: "sets", result: "sets", wrong: "wrong", analysis: "analysis" };
  let leaveView = null;

  function route() {
    const [name, arg] = (location.hash.replace(/^#/, "") || "create").split("/");
    const view = TAB_OF[name] ? name : "create";
    if (leaveView) {
      leaveView();
      leaveView = null;
    }
    showError("");
    showInfo("");
    root.querySelectorAll(".qb-view").forEach((v) => { v.hidden = v.dataset.view !== view; });
    root.querySelectorAll(".qb-tab").forEach((t) => t.setAttribute("aria-selected", String(t.dataset.tab === TAB_OF[view])));
    const handlers = { create: showCreate, progress: showProgress, sets: showSets, history: showHistory, solve: showSolve,
      result: showResult, wrong: showWrong, analysis: showAnalysis };
    handlers[view](arg ? Number(arg) : null);
    window.scrollTo({ top: 0 });
  }
  function go(hash) {
    if (location.hash === hash) route();
    else location.hash = hash;
  }
  root.querySelectorAll(".qb-tab").forEach((tab) => tab.addEventListener("click", () => go(`#${tab.dataset.tab}`)));
  window.addEventListener("hashchange", route);

  // ------------------------------------------------------------------ 1. 문제 생성
  const form = byId("createForm");
  let materials = [];
  const selected = new Map(); // "type:id" → 자료 (Map이라 중복 선택이 생기지 않음)
  let sourceFilter = "all";
  let materialsLoaded = false;

  async function showCreate() {
    if (!materialsLoaded) await loadMaterials();
  }

  async function loadMaterials() {
    try {
      materials = await call("/api/question-bank/sources");
      materialsLoaded = true;
      renderSources();
    } catch (error) {
      byId("sourceList").innerHTML = `<li class="qb-empty">${esc(error.message)}</li>`;
    }
  }

  function visibleMaterials() {
    const q = byId("sourceSearch").value.trim().toLowerCase();
    return materials.filter((m) => (sourceFilter === "all" || m.type === sourceFilter) && (!q || m.title.toLowerCase().includes(q)));
  }

  function renderSources() {
    const list = byId("sourceList");
    const items = visibleMaterials();
    if (!materials.length) {
      list.innerHTML = `<li class="qb-empty"><strong>선택할 학습 자료가 없어요</strong>자료실, 과제 튜터, 수업 녹음 복습에서 자료를 먼저 올려 주세요.</li>`;
    } else if (!items.length) {
      list.innerHTML = `<li class="qb-empty">조건에 맞는 자료가 없어요.</li>`;
    } else {
      list.innerHTML = items.map((m) => {
        const key = `${m.type}:${m.id}`;
        const info = [m.kind_label, m.page_count ? `${m.page_count}${m.page_unit}` : "", m.duration ? fmtDuration(m.duration) : "",
          m.supports_time ? "타임스탬프 있음" : "", m.search_ready ? "검색 준비 완료" : ""].filter(Boolean).join(" · ");
        return `<li><label class="qb-source${m.available ? "" : " disabled"}">
          <input type="checkbox" data-key="${esc(key)}" ${selected.has(key) ? "checked" : ""} ${m.available ? "" : "disabled"}>
          <span><span class="qb-source-title">${esc(m.title)}</span><br><span class="qb-meta">${esc(info)}</span>
          ${m.available ? "" : `<br><span class="danger qb-meta">선택할 수 없음: ${esc(m.reason)}</span>`}</span></label></li>`;
      }).join("");
    }
    renderSelected();
  }

  function renderSelected() {
    byId("selectedCount").textContent = `${selected.size}개 선택`;
    byId("selectedBox").hidden = !selected.size;
    byId("selectedList").innerHTML = [...selected.values()].map((m) => `<li>${esc(m.title)} <span class="qb-meta">(${esc(LABEL.source[m.type])})</span></li>`).join("");
    renderScopeRows();
    renderCreateNotices();
  }

  byId("sourceList").addEventListener("change", (event) => {
    const key = event.target.dataset.key;
    if (!key) return;
    const m = materials.find((x) => `${x.type}:${x.id}` === key);
    if (event.target.checked && m && m.available) selected.set(key, m);
    else selected.delete(key);
    renderSelected();
  });
  byId("sourceSearch").addEventListener("input", renderSources);
  byId("sourceFilters").addEventListener("click", (event) => {
    const chip = event.target.closest("[data-source-filter]");
    if (!chip) return;
    sourceFilter = chip.dataset.sourceFilter;
    byId("sourceFilters").querySelectorAll(".chip").forEach((c) => {
      c.classList.toggle("active", c === chip);
      c.setAttribute("aria-pressed", String(c === chip));
    });
    renderSources();
  });
  byId("selectAll").addEventListener("click", () => {
    visibleMaterials().filter((m) => m.available).forEach((m) => selected.set(`${m.type}:${m.id}`, m));
    renderSources();
  });
  byId("selectNone").addEventListener("click", () => {
    selected.clear();
    renderSources();
  });

  const radio = (name) => (form.querySelector(`input[name="${name}"]:checked`) || {}).value;

  function questionCount() {
    const preset = radio("count_preset");
    return preset === "custom" ? Number(form.count_custom.value) : Number(preset);
  }

  // 혼합 비율 입력
  function syncRatios() {
    form.querySelectorAll(".qb-ratio").forEach((box) => {
      box.hidden = radio(box.dataset.for) !== "mixed";
      const toggle = box.querySelector("[data-ratio-toggle]");
      const inputs = box.querySelector(".qb-ratio-inputs");
      inputs.hidden = !toggle.checked;
      const sum = [...inputs.querySelectorAll("input")].reduce((acc, i) => acc + (Number(i.value) || 0), 0);
      const label = inputs.querySelector(".qb-ratio-sum");
      label.textContent = `합계 ${sum}%${sum === 100 ? "" : " (100%가 되어야 해요)"}`;
      label.classList.toggle("bad", sum !== 100);
    });
  }
  function ratioValue(name) {
    const box = form.querySelector(`.qb-ratio[data-ratio="${name}"]`);
    if (box.hidden || !box.querySelector("[data-ratio-toggle]").checked) return undefined;
    const out = {};
    box.querySelectorAll(".qb-ratio-inputs input").forEach((i) => { out[i.dataset.key] = Number(i.value) || 0; });
    return out;
  }

  function renderScopeRows() {
    const scope = radio("scope");
    byId("scopeKeywords").hidden = scope !== "keywords";
    const perSource = scope === "pages" || scope === "time";
    byId("scopePerSource").hidden = !perSource;
    if (!perSource) return;
    const rows = byId("scopeRows");
    const keep = {};
    rows.querySelectorAll("[data-scope-key]").forEach((r) => {
      keep[r.dataset.scopeKey] = [...r.querySelectorAll("input")].map((i) => i.value);
    });
    const eligible = [...selected.values()].filter((m) => (scope === "pages" ? m.supports_pages : m.supports_time));
    byId("scopePerSourceHelp").textContent = scope === "pages"
      ? "페이지(Word는 구역) 정보가 있는 자료마다 범위를 입력해요. 비워 둔 자료와 페이지 정보가 없는 자료는 전체 범위로 출제해요."
      : "타임스탬프가 있는 녹음 전사본마다 시간 범위(mm:ss)를 입력해요. 비워 둔 자료와 시간 정보가 없는 자료는 전체 범위로 출제해요.";
    rows.innerHTML = eligible.length ? eligible.map((m) => {
      const key = `${m.type}:${m.id}`;
      const [a, b] = keep[key] || ["", ""];
      const hint = scope === "pages" ? `1~${m.page_count}${m.page_unit}` : `0:00~${fmtClock(m.duration || 0)}`;
      return `<div class="qb-scope-row" data-scope-key="${esc(key)}"><span class="qb-scope-title">${esc(m.title)} <span class="qb-meta">(${esc(hint)})</span></span>
        <input class="input" ${scope === "pages" ? 'type="number" min="1"' : 'placeholder="00:00"'} aria-label="시작" value="${esc(a)}"> ~
        <input class="input" ${scope === "pages" ? 'type="number" min="1"' : 'placeholder="10:00"'} aria-label="끝" value="${esc(b)}"></div>`;
    }).join("") : `<p class="muted">선택한 자료 중 ${scope === "pages" ? "페이지 정보가 있는 문서" : "타임스탬프가 있는 녹음 전사본"}가 없어요. 전체 범위로 출제해요.</p>`;
  }

  function renderCreateNotices() {
    const notes = [];
    const count = questionCount();
    if (selected.size && count && count < selected.size) notes.push(`선택한 자료(${selected.size}개)보다 문제 수(${count}개)가 적어서 일부 자료에서는 문제가 나오지 않을 수 있어요.`);
    const style = radio("question_style");
    if (style === "calculation" || style === "mixed") notes.push("계산 문제는 자료에 공식·수치 예시가 있을 때만 만들어요. 근거가 부족하면 다른 방식으로 바꾸고 알려 드려요.");
    const box = byId("createNotices");
    box.innerHTML = notes.map((n) => `<li>${esc(n)}</li>`).join("");
    box.hidden = !notes.length;
  }

  form.addEventListener("change", (event) => {
    if (event.target.name === "count_preset") form.count_custom.hidden = radio("count_preset") !== "custom";
    if (event.target.name === "mode") byId("timeLimitRow").hidden = radio("mode") !== "exam";
    syncRatios();
    if (event.target.name === "scope") renderScopeRows();
    renderCreateNotices();
  });
  form.addEventListener("input", (event) => {
    if (event.target.closest(".qb-ratio")) syncRatios();
    if (event.target.name === "count_custom") renderCreateNotices();
  });

  function buildConfig() {
    const scope = radio("scope");
    const sources = [...selected.values()].map((m) => {
      const item = { type: m.type, id: m.id };
      const row = byId("scopeRows").querySelector(`[data-scope-key="${m.type}:${m.id}"]`);
      if (row && (scope === "pages" || scope === "time")) {
        const [a, b] = [...row.querySelectorAll("input")].map((i) => i.value.trim());
        if (a || b) item.scope = scope === "pages" ? { type: "pages", from: Number(a), to: Number(b) } : { type: "time", from: a, to: b };
      }
      return item;
    });
    const config = {
      title: form.title.value.trim(), sources, question_type: radio("question_type"), difficulty: radio("difficulty"),
      question_count: questionCount(), scope: scope === "keywords" ? "keywords" : scope, question_style: radio("question_style"),
      mode: radio("mode"),
    };
    if (scope === "keywords") config.keywords = form.keywords.value;
    if (config.mode === "exam") config.time_limit_minutes = Number(form.time_limit_minutes.value);
    for (const [name, key] of [["type_ratio", "question_type"], ["difficulty_ratio", "difficulty"], ["style_ratio", "question_style"]]) {
      if (config[key] === "mixed") {
        const value = ratioValue(name);
        if (value) config[name] = value;
      }
    }
    return config;
  }

  function validateConfig(config) {
    if (!config.sources.length) return "학습 자료를 하나 이상 선택해 주세요.";
    if (!Number.isInteger(config.question_count) || config.question_count < 1 || config.question_count > 50) return "문제 개수는 1~50 사이로 입력해 주세요.";
    for (const name of ["type_ratio", "difficulty_ratio", "style_ratio"]) {
      if (config[name] && Object.values(config[name]).reduce((a, b) => a + b, 0) !== 100) return "혼합 비율의 합계가 100%여야 해요.";
    }
    if (config.mode === "exam" && !(config.time_limit_minutes >= 1 && config.time_limit_minutes <= 300)) return "시험 제한 시간은 1~300분으로 입력해 주세요.";
    if (config.scope === "keywords" && !config.keywords.trim()) return "출제할 키워드나 개념을 입력해 주세요.";
    return null;
  }

  // 새로 고침해도 같은 요청으로 인식되도록, 응답을 받기 전까지 요청 키를 sessionStorage에 둡니다.
  const PENDING_KEY = "qb.pendingCreate";
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const errorBox = byId("createError");
    errorBox.hidden = true;
    const config = buildConfig();
    const problem = validateConfig(config);
    if (problem) {
      errorBox.textContent = problem;
      errorBox.hidden = false;
      return;
    }
    const signature = JSON.stringify(config);
    let pending = null;
    try { pending = JSON.parse(sessionStorage.getItem(PENDING_KEY) || "null"); } catch { pending = null; }
    const requestKey = pending && pending.signature === signature ? pending.key : uuid();
    sessionStorage.setItem(PENDING_KEY, JSON.stringify({ key: requestKey, signature }));
    const button = byId("createBtn");
    button.textContent = "요청 중…";
    try {
      const result = await busy(button, () => call("/api/question-bank/sets", "POST", { request_key: requestKey, config }));
      sessionStorage.removeItem(PENDING_KEY);
      go(`#progress/${result.set.id}`);
    } catch (error) {
      if (error.status && error.status < 500) sessionStorage.removeItem(PENDING_KEY);
      errorBox.textContent = error.message;
      errorBox.hidden = false;
      showError("");
    } finally {
      button.textContent = "문제 생성하기";
    }
  });

  // ------------------------------------------------------------------ 생성 진행 상태
  async function showProgress(setId) {
    const view = byId("view-progress");
    let timer = null;
    let stopped = false;
    leaveView = () => { stopped = true; clearTimeout(timer); };
    view.innerHTML = `<section class="card"><p class="muted">불러오는 중…</p></section>`;
    const tick = async () => {
      try {
        const set = await call(`/api/question-bank/sets/${setId}`);
        if (stopped) return;
        renderProgress(view, set);
        if (set.status === "queued" || set.status === "generating") timer = setTimeout(tick, 2000);
      } catch (error) {
        view.innerHTML = `<section class="card"><p class="alert">${esc(error.message)}</p></section>`;
      }
    };
    tick();
  }

  function renderProgress(view, set) {
    const running = set.status === "queued" || set.status === "generating";
    const total = set.progress_total || set.question_count;
    const pct = total ? Math.round((set.saved_count / total) * 100) : 0;
    view.innerHTML = `<section class="card">
      <div class="card-head"><h2>${esc(set.title)}</h2>${badge(LABEL.status[set.status], set.status === "ready" ? "green" : set.status === "failed" ? "red" : "blue")}</div>
      ${running ? `<p class="qb-stage"><span class="spinner" aria-hidden="true"></span><span role="status">${esc(set.stage || "준비 중")}</span></p>` : ""}
      <div class="qb-progress-bar" role="progressbar" aria-valuemin="0" aria-valuemax="${total}" aria-valuenow="${set.saved_count}"><span style="width:${pct}%"></span></div>
      <p class="qb-meta">검증을 통과해 저장한 문항 ${set.saved_count} / ${total} · AI 호출 ${set.llm_calls}회</p>
      ${running ? `<p class="muted qb-help">페이지를 닫거나 새로 고쳐도 생성은 서버에서 계속되고, 중복으로 만들어지지 않아요. 내 문제집에서 다시 확인할 수 있어요.</p>` : ""}
      ${set.notices.length ? `<ul class="qb-notices">${set.notices.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>` : ""}
      ${set.error ? `<p class="alert">${esc(set.error)}</p>` : ""}
      <div class="qb-set-actions">
        ${set.saved_count && !running ? `<button class="btn btn-primary" data-act="start">풀기 시작 (${esc(LABEL.mode[set.mode])})</button>` : ""}
        ${["failed", "partial"].includes(set.status) ? `<button class="btn btn-secondary" data-act="resume">이어서 생성</button>` : ""}
        <button class="btn btn-secondary" data-act="sets">내 문제집으로</button>
      </div></section>`;
    view.querySelector('[data-act="sets"]').onclick = () => go("#sets");
    const start = view.querySelector('[data-act="start"]');
    if (start) start.onclick = () => startSet(set.id, start);
    const resume = view.querySelector('[data-act="resume"]');
    if (resume) resume.onclick = () => busy(resume, async () => {
      await call(`/api/question-bank/sets/${set.id}/resume`, "POST", {});
      route();
    }).catch(() => {});
  }

  async function startSet(setId, button, kind = "full", extra = {}) {
    try {
      const result = await busy(button, () => call(`/api/question-bank/sets/${setId}/attempts`, "POST", { kind, ...extra }));
      go(`#solve/${result.id}`);
    } catch (error) {
      if (error.status === 409 && kind === "full" && !extra.close_open && error.message.includes("진행 중")) {
        showError("");
        const ok = await dialog({ title: "진행 중인 풀이가 있어요", text: "진행 중인 풀이를 지금까지의 답으로 제출(채점)하고 처음부터 새로 시작할까요? 이전 응시 기록은 그대로 남아요.", ok: "제출하고 새로 시작" });
        if (ok) startSet(setId, button, kind, { ...extra, close_open: true });
      }
    }
  }

  // ------------------------------------------------------------------ 2. 내 문제집
  let setsCache = [];
  let setsQuery = "";
  let setsSort = "created";

  async function showSets() {
    const view = byId("view-sets");
    view.innerHTML = `<section class="card"><p class="muted">불러오는 중…</p></section>`;
    try {
      setsCache = await call("/api/question-bank/sets");
      renderSets();
    } catch (error) {
      view.innerHTML = `<section class="card"><p class="alert">${esc(error.message)}</p></section>`;
    }
  }

  function renderSets() {
    const view = byId("view-sets");
    const q = setsQuery.toLowerCase();
    const items = setsCache.filter((s) => !q || s.title.toLowerCase().includes(q) || (s.source_titles || "").toLowerCase().includes(q));
    items.sort((a, b) => (setsSort === "recent"
      ? String(b.last_studied_at || "").localeCompare(String(a.last_studied_at || "")) || String(b.created_at).localeCompare(String(a.created_at))
      : String(b.created_at).localeCompare(String(a.created_at))));
    view.innerHTML = `<section class="card">
      <div class="card-head"><h2>내 문제집</h2><span class="muted">${setsCache.length}개</span></div>
      <div class="qb-toolbar">
        <input class="input qb-search" type="search" id="setSearch" placeholder="문제집 이름·자료 검색" value="${esc(setsQuery)}" aria-label="문제집 검색">
        <select class="input" id="setSort" aria-label="정렬" style="width:auto;margin:0">
          <option value="created" ${setsSort === "created" ? "selected" : ""}>생성 날짜순</option>
          <option value="recent" ${setsSort === "recent" ? "selected" : ""}>최근 학습순</option>
        </select>
      </div>
      ${!setsCache.length ? `<div class="qb-empty"><strong>아직 만든 문제집이 없어요</strong>문제 생성 탭에서 자료를 골라 문제를 만들어 보세요.</div>`
        : !items.length ? `<div class="qb-empty">검색 결과가 없어요.</div>`
        : `<ul class="qb-set-list">${items.map(setRow).join("")}</ul>`}
    </section>`;
    const search = byId("setSearch");
    search.oninput = () => {
      setsQuery = search.value;
      renderSets();
      const again = byId("setSearch");
      again.focus();
      again.setSelectionRange(again.value.length, again.value.length);
    };
    byId("setSort").onchange = (event) => {
      setsSort = event.target.value;
      renderSets();
    };
    view.querySelectorAll("[data-set-act]").forEach((button) => button.addEventListener("click", () => setAction(button)));
  }

  function setRow(s) {
    const open = s.open_attempt;
    const generating = s.status === "queued" || s.status === "generating";
    const progress = open ? `${open.answered}/${open.total} 풀이 중` : "-";
    return `<li class="qb-set" data-id="${s.id}">
      <div class="qb-set-head"><span class="qb-set-title">${esc(s.title)}</span>
        ${s.status !== "ready" ? badge(LABEL.status[s.status], s.status === "failed" ? "red" : s.status === "partial" ? "amber" : "blue") : ""}
        ${badge(LABEL.mode[s.mode], "blue")}${s.mode === "exam" && s.time_limit_minutes ? badge(`${s.time_limit_minutes}분`) : ""}</div>
      <div class="qb-meta">자료: ${esc(s.source_titles || "-")}</div>
      <div class="qb-set-stats">
        <span>생성 ${esc(fmtDate(s.created_at))}</span><span>${s.saved_count}문제</span>
        <span>난이도 ${esc(LABEL.difficulty[s.difficulty])}</span><span>${esc(LABEL.type[s.question_type])}</span>
        <span>진행률 ${esc(progress)}</span><span>최근 점수 ${fmtPct(s.last_score)}</span><span>최고 점수 ${fmtPct(s.best_score)}</span>
        <span>응시 ${s.attempt_count}회</span></div>
      <div class="qb-set-actions">
        ${generating ? `<button class="btn btn-primary btn-sm" data-set-act="progress">진행 상황 보기</button>` : ""}
        ${open ? `<button class="btn btn-primary btn-sm" data-set-act="continue" data-attempt="${open.id}">이어 풀기</button>` : ""}
        ${s.saved_count && !generating ? `<button class="btn ${open ? "btn-secondary" : "btn-primary"} btn-sm" data-set-act="restart">${s.attempt_count || open ? "처음부터 다시 풀기" : "풀기 시작"}</button>` : ""}
        ${["failed", "partial"].includes(s.status) ? `<button class="btn btn-secondary btn-sm" data-set-act="resume">이어서 생성</button>` : ""}
        <button class="btn btn-text btn-sm" data-set-act="history">응시 기록</button>
        <button class="btn btn-text btn-sm" data-set-act="rename">이름 변경</button>
        <button class="btn btn-text btn-sm" data-set-act="duplicate">같은 설정으로 새 문제집</button>
        ${!generating ? `<button class="btn btn-text btn-sm danger" data-set-act="delete">삭제</button>` : ""}
      </div></li>`;
  }

  async function setAction(button) {
    const id = Number(button.closest("[data-id]").dataset.id);
    const set = setsCache.find((s) => s.id === id);
    const act = button.dataset.setAct;
    try {
      if (act === "progress") go(`#progress/${id}`);
      else if (act === "continue") go(`#solve/${button.dataset.attempt}`);
      else if (act === "restart") await startSet(id, button);
      else if (act === "history") go(`#history/${id}`);
      else if (act === "resume") {
        await busy(button, () => call(`/api/question-bank/sets/${id}/resume`, "POST", {}));
        go(`#progress/${id}`);
      } else if (act === "rename") {
        const title = await dialog({ title: "문제집 이름 변경", input: set.title, ok: "저장" });
        if (title === null) return;
        await busy(button, () => call(`/api/question-bank/sets/${id}`, "PATCH", { title: title.trim() }));
        showSets();
      } else if (act === "duplicate") {
        const ok = await dialog({ title: "같은 설정으로 새 문제집", text: "같은 자료와 출제 조건으로 새 문제를 생성해요. AI 호출 비용이 들어요. 계속할까요?", ok: "생성하기" });
        if (!ok) return;
        const result = await busy(button, () => call(`/api/question-bank/sets/${id}/duplicate`, "POST", { request_key: uuid() }));
        go(`#progress/${result.set.id}`);
      } else if (act === "delete") {
        const ok = await dialog({ title: "문제집 삭제", text: `'${set.title}'과(와) 응시 기록, 이 문제집의 오답노트 항목을 모두 삭제할까요? 학습 자료는 지워지지 않아요.`, ok: "삭제" });
        if (!ok) return;
        await busy(button, () => call(`/api/question-bank/sets/${id}`, "DELETE"));
        showSets();
      }
    } catch { /* busy가 오류를 표시함 */ }
  }

  async function showHistory(setId) {
    const view = byId("view-history");
    view.innerHTML = `<section class="card"><p class="muted">불러오는 중…</p></section>`;
    try {
      const [set, rows] = await Promise.all([call(`/api/question-bank/sets/${setId}`), call(`/api/question-bank/sets/${setId}/attempts`)]);
      view.innerHTML = `<section class="card"><div class="card-head"><h2>응시 기록 · ${esc(set.title)}</h2>
        <button class="btn btn-secondary btn-sm" id="historyBack">내 문제집</button></div>
        ${set.sources.some((s) => s.deleted) ? `<p class="qb-meta">삭제된 자료: ${esc(set.sources.filter((s) => s.deleted).map((s) => s.title).join(", "))} (출제 근거 원문은 문제에 남아 있어요)</p>` : ""}
        ${rows.length ? `<div class="qb-table-wrap"><table class="qb-table"><thead><tr><th>시작</th><th>종류</th><th>모드</th><th class="num">문항</th><th class="num">점수</th><th>상태</th><th></th></tr></thead><tbody>
        ${rows.map((a) => `<tr><td>${esc(fmtDate(a.started_at))}</td><td>${esc(LABEL.kind[a.kind])}</td><td>${esc(LABEL.mode[a.mode])}</td><td class="num">${a.question_count}</td>
          <td class="num">${fmtPct(a.score)}</td><td>${a.status === "in_progress" ? "풀이 중" : a.status === "grading" ? "채점 중" : "완료"}</td>
          <td><a href="#${a.status === "in_progress" ? "solve" : "result"}/${a.id}">${a.status === "in_progress" ? "이어 풀기" : "결과 보기"}</a></td></tr>`).join("")}
        </tbody></table></div>` : `<div class="qb-empty">아직 응시 기록이 없어요.</div>`}</section>`;
      byId("historyBack").onclick = () => go("#sets");
    } catch (error) {
      view.innerHTML = `<section class="card"><p class="alert">${esc(error.message)}</p></section>`;
    }
  }

  // ------------------------------------------------------------------ 문제 풀이
  let solve = null; // { state, index, startedAt, timer, deadline, submitting }

  function takeTime() {
    if (!solve) return 0;
    const now = Date.now();
    const seconds = Math.round((now - solve.startedAt) / 1000);
    solve.startedAt = now;
    return Math.min(seconds, 1800);
  }

  async function showSolve(attemptId) {
    const view = byId("view-solve");
    view.innerHTML = `<section class="card"><p class="muted">불러오는 중…</p></section>`;
    let state;
    try {
      state = await call(`/api/question-bank/attempts/${attemptId}`);
    } catch (error) {
      view.innerHTML = `<section class="card"><p class="alert">${esc(error.message)}</p></section>`;
      return;
    }
    if (state.status !== "in_progress") {
      go(`#result/${attemptId}`);
      return;
    }
    solve = { state, index: state.current_index || 0, startedAt: Date.now(), timer: null, deadline: null, submitting: false, drafts: {}, saveTimer: null };
    if (state.mode === "exam" && state.remaining_seconds != null) {
      solve.deadline = Date.now() + state.remaining_seconds * 1000;
      solve.timer = setInterval(tickTimer, 1000);
    }
    const onHide = () => { if (document.visibilityState === "hidden") flushTime(); };
    document.addEventListener("visibilitychange", onHide);
    leaveView = () => {
      if (!solve) return;
      clearInterval(solve.timer);
      flushTime();
      document.removeEventListener("visibilitychange", onHide);
      solve = null;
    };
    renderSolve();
  }

  function flushTime() {
    if (!solve || solve.state.status !== "in_progress") return;
    const item = solve.state.items[solve.index];
    if (!item) return;
    const spent = takeTime();
    if (spent > 0) call(`/api/question-bank/attempts/${solve.state.id}/answers/${item.question.id}`, "PUT", { time_spent: spent, index: solve.index }).catch(() => {});
  }

  function tickTimer() {
    if (!solve || !solve.deadline) return;
    const left = Math.max(0, (solve.deadline - Date.now()) / 1000);
    const el = byId("qbTimer");
    if (el) {
      el.textContent = `남은 시간 ${fmtClock(left)}`;
      el.classList.toggle("low", left <= 60);
    }
    if (left <= 0) submitAttempt(true);
  }

  function answeredState(item) {
    const a = item.answer;
    if (!a) return "";
    if (a.verdict) return a.verdict === "correct" ? "correct" : "wrong";
    const r = a.response;
    return r && (r.index != null || r.value || (r.text || "").trim()) ? "answered" : "";
  }

  function renderSolve() {
    const view = byId("view-solve");
    const { state } = solve;
    const total = state.items.length;
    if (!total) {
      view.innerHTML = `<section class="card"><div class="qb-empty">풀 수 있는 문항이 없어요(문제집이 삭제됐을 수 있어요).</div></section>`;
      return;
    }
    solve.index = Math.max(0, Math.min(solve.index, total - 1));
    const item = state.items[solve.index];
    const exam = state.mode === "exam";
    const done = state.items.filter((i) => answeredState(i)).length;
    view.innerHTML = `
      <section class="card">
        <div class="qb-solve-head">
          <div><h2>${esc(state.set_title)}</h2><span class="qb-meta">${esc(LABEL.mode[state.mode])} · ${esc(LABEL.kind[state.kind])} · ${solve.index + 1} / ${total}번 · ${done}문항 ${exam ? "답함" : "완료"}</span></div>
          ${exam && solve.deadline ? `<span class="qb-timer" id="qbTimer" role="timer" aria-live="off">남은 시간 ${fmtClock((solve.deadline - Date.now()) / 1000)}</span>` : ""}
        </div>
        <div class="qb-progress-bar" style="margin-top:10px"><span style="width:${Math.round((done / total) * 100)}%"></span></div>
        <div class="qb-nav-grid" style="margin-top:12px" aria-label="문제 번호">
          ${state.items.map((it, i) => `<button class="qb-nav-btn ${answeredState(it)} ${i === solve.index ? "current" : ""} ${it.answer && it.answer.flagged ? "flagged" : ""}" data-nav="${i}" aria-label="${i + 1}번${answeredState(it) ? " 답함" : " 미응답"}${it.answer && it.answer.flagged ? " 다시 확인" : ""}">${i + 1}</button>`).join("")}
        </div>
        <div class="qb-legend">${exam ? "<span>파란색: 답함</span><span>흰색: 미응답</span><span>주황 점: 다시 확인</span>" : "<span>초록: 정답</span><span>빨강: 오답</span><span>파랑: 작성 중</span>"}</div>
      </section>
      <section class="card qb-question" id="qbQuestion">${questionHTML(item, exam)}</section>`;
    view.querySelectorAll("[data-nav]").forEach((b) => b.addEventListener("click", () => moveTo(Number(b.dataset.nav))));
    bindQuestion(item, exam);
  }

  function questionHTML(item, exam) {
    const q = item.question;
    const a = item.answer || {};
    const graded = q.revealed && a.verdict;
    const response = solve.drafts[q.id] ?? a.response ?? null;
    let input = "";
    if (q.question_type === "multiple_choice") {
      input = `<ol class="qb-choices">${q.choices.map((c, i) => {
        let cls = response && response.index === i ? "selected" : "";
        if (graded) cls = i === q.answer.index ? "is-answer" : response && response.index === i ? "is-wrong" : "";
        const why = graded && q.choice_explanations ? `<span class="qb-choice-why">${rich(q.choice_explanations[i])}</span>` : "";
        return `<li><button type="button" class="qb-choice ${cls}" data-choice="${i}" ${graded ? "disabled" : ""} aria-pressed="${response && response.index === i}">
          <span class="qb-choice-no">${i + 1}</span><span class="qb-choice-text">${rich(c)}${why}</span></button></li>`;
      }).join("")}</ol>`;
    } else if (q.question_type === "ox") {
      input = `<div class="qb-ox">${["O", "X"].map((v) => {
        let cls = response && response.value === v ? "selected" : "";
        if (graded) cls = v === q.answer.value ? "is-answer" : response && response.value === v ? "is-wrong" : "";
        return `<button type="button" class="qb-choice ${cls}" data-ox="${v}" ${graded ? "disabled" : ""} aria-pressed="${response && response.value === v}">${v}</button>`;
      }).join("")}</div>`;
    } else {
      const text = response ? response.text || "" : "";
      input = q.question_type === "short_answer"
        ? `<input class="input qb-answer-input" id="qbText" maxlength="200" value="${esc(text)}" ${graded ? "disabled" : ""} placeholder="답을 입력하세요" aria-label="답안">`
        : `<textarea class="input qb-answer-input" id="qbText" rows="7" maxlength="5000" ${graded ? "disabled" : ""} placeholder="답안을 서술하세요" aria-label="답안">${esc(text)}</textarea>`;
    }
    const status = a.grading_status;
    const actions = exam ? `
        <div class="qb-group"><button type="button" class="btn btn-secondary" data-act="prev" ${solve.index === 0 ? "disabled" : ""}>이전 문제</button>
          <button type="button" class="btn btn-secondary" data-act="next" ${solve.index === solve.state.items.length - 1 ? "disabled" : ""}>다음 문제</button></div>
        <div class="qb-group"><button type="button" class="btn btn-secondary" data-act="flag">${a.flagged ? "다시 확인 해제" : "다시 확인 표시"}</button>
          <button type="button" class="btn btn-primary" data-act="submit-all">시험 제출</button></div>`
      : `
        <div class="qb-group"><button type="button" class="btn btn-secondary" data-act="prev" ${solve.index === 0 ? "disabled" : ""}>이전 문제</button>
          <button type="button" class="btn btn-secondary" data-act="next" ${solve.index === solve.state.items.length - 1 ? "disabled" : ""}>다음 문제</button></div>
        <div class="qb-group">
          ${!graded && status !== "failed" ? `<button type="button" class="btn btn-secondary" data-act="hint">AI 힌트</button><button type="button" class="btn btn-primary" data-act="submit-one">정답 제출</button>` : ""}
          ${status === "failed" ? `<button type="button" class="btn btn-primary" data-act="regrade">다시 채점</button>` : ""}
          <button type="button" class="btn btn-secondary" data-act="pause">풀이 중단</button>
          <button type="button" class="btn btn-secondary" data-act="finish">풀이 끝내기</button></div>`;
    return `
      <div class="qb-question-meta">${badge(`${solve.index + 1}번`, "blue")}${badge(LABEL.type[q.question_type])}${badge(`난이도 ${LABEL.difficulty[q.difficulty]}`)}${badge(LABEL.style[q.style])}${badge(`${q.points}점`)}
        ${!exam && q.concept ? badge(q.concept) : ""}
        <button type="button" class="btn-text" data-act="bookmark" aria-pressed="${q.bookmarked}">${q.bookmarked ? "★ 북마크됨" : "☆ 북마크"}</button></div>
      <div class="qb-body">${rich(q.body)}</div>
      ${input}
      ${status === "failed" ? `<p class="alert" style="margin-top:12px">채점하지 못했어요(오답으로 처리하지 않았어요). 잠시 뒤 다시 채점해 주세요.${a.feedback && a.feedback.error ? ` (${esc(a.feedback.error)})` : ""}</p>` : ""}
      <div id="qbHint"></div>
      ${graded ? revealHTML(q, a) : ""}
      <div class="qb-solve-actions">${actions}</div>
      ${graded ? chatHTML(q) : ""}`;
  }

  function answerText(q) {
    const a = q.answer || {};
    if (q.question_type === "multiple_choice") return `${a.index + 1}번`;
    if (q.question_type === "ox") return a.value;
    if (q.question_type === "short_answer") return [a.text, ...(a.accepted || [])].join(" / ");
    return a.model_answer;
  }

  function responseText(q, r) {
    if (!r) return "(답하지 않음)";
    if (q.question_type === "multiple_choice") return r.index != null ? `${r.index + 1}번` : "(답하지 않음)";
    if (q.question_type === "ox") return r.value || "(답하지 않음)";
    return (r.text || "").trim() || "(답하지 않음)";
  }

  function evidenceHTML(list) {
    if (!list || !list.length) return "";
    return list.map((e) => {
      const where = e.label || (e.page_number ? `p.${e.page_number}` : "");
      const link = e.href ? `<a href="${esc(e.href)}" target="_blank" rel="noopener">원문 보기</a>` : `<span class="qb-meta">(삭제된 자료: 근거 원문만 남아 있어요)</span>`;
      return `<div class="qb-evidence"><div class="qb-evidence-head"><span>${esc(LABEL.source[e.kind] || "")} · ${esc(e.title)}${where ? ` · ${esc(where)}` : ""}</span>${link}</div>${esc(e.excerpt)}</div>`;
    }).join("");
  }

  function feedbackHTML(a) {
    const f = a.feedback || {};
    let html = "";
    if (f.criteria) {
      html += `<h4>채점 기준별 점수 (${a.earned} / ${a.max_points}점)</h4><ul>${f.criteria.map((c) => `<li>${esc(c.criterion)} — <strong>${c.points} / ${c.max}</strong>${c.comment ? ` · ${esc(c.comment)}` : ""}</li>`).join("")}</ul>`;
      const list = (title, items) => (items && items.length ? `<h4>${title}</h4><ul>${items.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : "");
      html += list("올바르게 설명한 부분", f.correct_parts) + list("누락된 핵심 개념", f.missing_concepts) + list("잘못 이해한 부분", f.misconceptions);
      if (f.improvement) html += `<h4>개선 방향</h4><p>${esc(f.improvement)}</p>`;
    }
    if (f.reason) html += `<p class="qb-meta">AI 판단: ${esc(f.reason)}</p>`;
    if (f.ai_notice) html += `<p class="qb-ai-notice">${esc(f.ai_notice)}</p>`;
    return html;
  }

  function revealHTML(q, a) {
    const verdict = a.verdict;
    return `<div class="qb-reveal ${esc(verdict)}">
      <h3>${esc(LABEL.verdict[verdict] || "")}${a.earned != null ? ` · ${a.earned} / ${a.max_points}점` : ""}</h3>
      <p><strong>내 답:</strong> ${q.question_type === "essay" ? "" : esc(responseText(q, a.response))}</p>
      ${q.question_type === "essay" && a.response ? `<div class="qb-rich">${rich(a.response.text || "")}</div>` : ""}
      <p><strong>${q.question_type === "essay" ? "모범 답안" : "정답"}:</strong></p><div class="qb-rich">${rich(answerText(q))}</div>
      ${q.question_type === "essay" && q.rubric ? `<h4>채점 기준</h4><ul>${q.rubric.map((r) => `<li>${esc(r.criterion)} (${r.points}점)</li>`).join("")}</ul>` : ""}
      ${feedbackHTML(a)}
      <h4>해설</h4><div class="qb-rich">${rich(q.explanation)}</div>
      ${q.evidence && q.evidence.length ? `<details><summary>출제 근거 원문 보기</summary>${evidenceHTML(q.evidence)}</details>` : ""}
    </div>`;
  }

  function chatHTML(q) {
    return `<details class="qb-chat" data-chat="${q.id}"><summary>이 문제에 대해 AI에게 추가 질문하기</summary>
      <div class="chat" id="qbChat${q.id}"><p class="muted">불러오는 중…</p></div>
      <form class="qb-chat-form" data-chat-form="${q.id}"><input class="input" name="question" maxlength="1000" placeholder="예: 2번 선택지가 왜 틀렸는지 더 설명해 줘" aria-label="AI에게 질문">
      <button class="btn btn-primary">질문</button></form>
      <p class="qb-meta">문제의 출제 근거와 내 자료에서 찾은 내용만 근거로 답해요.</p></details>`;
  }

  function bindChat(scope) {
    scope.querySelectorAll("[data-chat]").forEach((box) => {
      box.addEventListener("toggle", async () => {
        if (!box.open || box.dataset.loaded) return;
        box.dataset.loaded = "1";
        const target = byId(`qbChat${box.dataset.chat}`);
        try {
          const messages = await call(`/api/question-bank/questions/${box.dataset.chat}/chat`);
          target.innerHTML = messages.length ? messages.map(bubble).join("") : `<p class="muted">아직 질문이 없어요.</p>`;
        } catch (error) {
          target.innerHTML = `<p class="danger">${esc(error.message)}</p>`;
        }
      });
    });
    scope.querySelectorAll("[data-chat-form]").forEach((f) => f.addEventListener("submit", async (event) => {
      event.preventDefault();
      const text = f.question.value.trim();
      if (!text) return;
      const target = byId(`qbChat${f.dataset.chatForm}`);
      const button = f.querySelector("button");
      if (target.querySelector(".muted")) target.innerHTML = "";
      target.insertAdjacentHTML("beforeend", bubble({ role: "user", content: text }));
      f.question.value = "";
      button.textContent = "답변 중…";
      try {
        const reply = await busy(button, () => call(`/api/question-bank/questions/${f.dataset.chatForm}/ask`, "POST", { question: text }));
        target.insertAdjacentHTML("beforeend", bubble({ role: "assistant", content: reply.content, sources: reply.cited }));
      } catch { /* 표시됨 */ } finally {
        button.textContent = "질문";
      }
    }));
  }

  function bubble(m) {
    const sources = (m.sources || []).map((s) => `<span class="source-chip">${esc(s.id)} ${esc(s.title)}${s.location ? ` ${esc(s.location)}` : s.page_number ? ` p.${s.page_number}` : ""}${s.weak ? " (일치도 낮음)" : ""}</span>`).join("");
    return `<div class="bubble ${m.role === "user" ? "user" : "assistant"}">${esc(m.content)}${sources ? `<div class="sources">${sources}</div>` : ""}</div>`;
  }

  function currentResponse(item) {
    const q = item.question;
    if (q.question_type === "short_answer" || q.question_type === "essay") {
      const field = byId("qbText");
      return { text: field ? field.value : "" };
    }
    return solve.drafts[q.id] ?? (item.answer && item.answer.response) ?? null;
  }

  function saveDraft(item, response, immediate) {
    const q = item.question;
    solve.drafts[q.id] = response;
    item.answer = { ...(item.answer || {}), response, flagged: item.answer ? item.answer.flagged : false };
    clearTimeout(solve.saveTimer);
    const send = () => call(`/api/question-bank/attempts/${solve.state.id}/answers/${q.id}`, "PUT",
      { response, time_spent: takeTime(), index: solve.index }).catch((error) => {
      if (error.status === 409) {
        showError(error.message);
        if (solve && solve.state.mode === "exam") go(`#result/${solve.state.id}`);
      } else showError(`답안을 저장하지 못했어요: ${error.message}`);
    });
    if (immediate) send();
    else solve.saveTimer = setTimeout(send, 700);
  }

  function bindQuestion(item, exam) {
    const box = byId("qbQuestion");
    const q = item.question;
    box.querySelectorAll("[data-choice]").forEach((b) => b.addEventListener("click", () => {
      const response = { index: Number(b.dataset.choice) };
      if (exam) saveDraft(item, response, true);
      else solve.drafts[q.id] = response;
      renderSolve();
    }));
    box.querySelectorAll("[data-ox]").forEach((b) => b.addEventListener("click", () => {
      const response = { value: b.dataset.ox };
      if (exam) saveDraft(item, response, true);
      else solve.drafts[q.id] = response;
      renderSolve();
    }));
    const text = byId("qbText");
    if (text && !text.disabled) {
      text.addEventListener("input", () => {
        solve.drafts[q.id] = { text: text.value };
        if (exam) saveDraft(item, { text: text.value }, false);
      });
      // 학습 모드에서도 작성 중인 답은 저장해 두어 '풀이 중단' 뒤 이어 풀 때 남아 있게 합니다.
      text.addEventListener("change", () => saveDraft(item, { text: text.value }, true));
    }
    const on = (act, handler) => {
      const b = box.querySelector(`[data-act="${act}"]`);
      if (b) b.addEventListener("click", () => handler(b));
    };
    on("prev", () => moveTo(solve.index - 1));
    on("next", () => moveTo(solve.index + 1));
    on("bookmark", (b) => busy(b, async () => {
      const value = !q.bookmarked;
      await call(`/api/question-bank/questions/${q.id}/bookmark`, "PATCH", { bookmarked: value });
      q.bookmarked = value;
      renderSolve();
    }).catch(() => {}));
    on("flag", (b) => busy(b, async () => {
      const value = !(item.answer && item.answer.flagged);
      await call(`/api/question-bank/attempts/${solve.state.id}/answers/${q.id}`, "PUT", { flagged: value });
      item.answer = { ...(item.answer || {}), flagged: value };
      renderSolve();
    }).catch(() => {}));
    on("hint", (b) => busy(b, async () => {
      const result = await call(`/api/question-bank/attempts/${solve.state.id}/hint/${q.id}`);
      byId("qbHint").innerHTML = `<div class="qb-hint"><strong>힌트</strong> ${rich(result.hint)}</div>`;
    }).catch(() => {}));
    on("submit-one", (b) => {
      const response = currentResponse(item);
      b.textContent = q.question_type === "essay" || q.question_type === "short_answer" ? "채점 중…" : "확인 중…";
      busy(b, async () => {
        const result = await call(`/api/question-bank/attempts/${solve.state.id}/answers/${q.id}/submit`, "POST", { response, time_spent: takeTime() });
        delete solve.drafts[q.id];
        item.question = result.question;
        item.answer = result.answer;
        renderSolve();
      }).catch(() => { b.textContent = "정답 제출"; });
    });
    on("regrade", (b) => busy(b, async () => {
      const result = await call(`/api/question-bank/attempts/${solve.state.id}/answers/${q.id}/regrade`, "POST", {});
      item.question = result.question;
      item.answer = result.answer;
      renderSolve();
    }).catch(() => {}));
    on("pause", () => {
      flushTime();
      showInfo("풀이를 중단했어요. 내 문제집에서 이어 풀 수 있어요.");
      go("#sets");
    });
    on("finish", () => submitAttempt(false));
    on("submit-all", () => submitAttempt(false));
    bindChat(box);
  }

  function moveTo(index) {
    if (!solve) return;
    const total = solve.state.items.length;
    if (index < 0 || index >= total || index === solve.index) return;
    const item = solve.state.items[solve.index];
    const spent = takeTime();
    call(`/api/question-bank/attempts/${solve.state.id}/answers/${item.question.id}`, "PUT", { time_spent: spent, index }).catch(() => {});
    solve.index = index;
    renderSolve();
  }

  async function submitAttempt(auto) {
    if (!solve || solve.submitting) return;
    const { state } = solve;
    if (!auto) {
      const unanswered = state.items.filter((i) => !answeredState(i)).length;
      const flagged = state.items.filter((i) => i.answer && i.answer.flagged).length;
      const text = state.mode === "exam"
        ? `미응답 ${unanswered}문항${flagged ? `, 다시 확인 표시 ${flagged}문항` : ""}이 있어요. 제출하면 답을 바꿀 수 없어요.`
        : `아직 제출하지 않은 ${unanswered}문항은 미응답(작성한 답은 그대로 채점)으로 처리돼요.`;
      const ok = await dialog({ title: state.mode === "exam" ? "시험을 제출할까요?" : "풀이를 끝낼까요?", text, ok: "제출" });
      if (!ok || !solve) return;
    }
    solve.submitting = true;
    clearInterval(solve.timer);
    clearTimeout(solve.saveTimer);
    const item = state.items[solve.index];
    try {
      // 마지막으로 입력 중이던 서술형·단답형 답을 먼저 저장합니다(시간이 끝났으면 서버가 거절).
      if (item && !auto && (item.question.question_type === "essay" || item.question.question_type === "short_answer") && byId("qbText") && !byId("qbText").disabled) {
        await call(`/api/question-bank/attempts/${state.id}/answers/${item.question.id}`, "PUT", { response: { text: byId("qbText").value }, time_spent: takeTime() }).catch(() => {});
      }
      await call(`/api/question-bank/attempts/${state.id}/submit`, "POST", { auto });
      state.status = "submitted"; // 화면을 떠날 때 풀이 시간 저장 요청을 더 보내지 않도록
      if (auto) showInfo("제한 시간이 끝나 자동으로 제출했어요.");
      go(`#result/${state.id}`);
    } catch (error) {
      showError(error.message);
      if (solve) solve.submitting = false;
    }
  }

  // ------------------------------------------------------------------ 결과
  async function showResult(attemptId) {
    const view = byId("view-result");
    let timer = null;
    let stopped = false;
    leaveView = () => { stopped = true; clearTimeout(timer); };
    view.innerHTML = `<section class="card"><p class="muted">채점 결과를 불러오는 중…</p></section>`;
    const load = async () => {
      try {
        const result = await call(`/api/question-bank/attempts/${attemptId}/result`);
        if (stopped) return;
        renderResult(view, result);
        if (result.status === "grading" && result.summary.pending && !result.items.some((i) => i.answer && i.answer.grading_status === "failed")) timer = setTimeout(load, 3000);
      } catch (error) {
        if (error.status === 409) go(`#solve/${attemptId}`);
        else view.innerHTML = `<section class="card"><p class="alert">${esc(error.message)}</p></section>`;
      }
    };
    load();
  }

  function groupTable(title, group, labels) {
    const rows = Object.entries(group);
    if (!rows.length) return "";
    return `<div class="qb-table-wrap"><table class="qb-table"><thead><tr><th>${esc(title)}</th><th class="num">문항</th><th class="num">정답</th><th>정답률</th></tr></thead><tbody>
      ${rows.map(([k, b]) => `<tr><td>${esc(labels ? labels[k] || k : k)}</td><td class="num">${b.total}</td><td class="num">${b.correct}</td>
        <td><div class="qb-bar"><div class="qb-bar-track"><span style="width:${b.accuracy || 0}%"></span></div>${fmtPct(b.accuracy)}</div></td></tr>`).join("")}
      </tbody></table></div>`;
  }

  function renderResult(view, r) {
    const s = r.summary;
    const failed = r.items.filter((i) => i.answer && i.answer.grading_status === "failed").length;
    const wrongIds = r.items.filter((i) => i.answer && i.answer.verdict && i.answer.verdict !== "correct").map((i) => i.question.id);
    view.innerHTML = `
      <section class="card">
        <div class="card-head"><h2>결과 · ${esc(r.set_title)}</h2>${badge(LABEL.mode[r.mode], "blue")}</div>
        ${s.auto_submitted ? `<p class="alert alert-info">제한 시간이 끝나 자동으로 제출된 시험이에요.</p>` : ""}
        ${r.status === "grading" ? `<p class="qb-stage">${failed ? "" : '<span class="spinner" aria-hidden="true"></span>'}<span>${failed ? `채점하지 못한 문항이 ${failed}개 있어요(오답으로 처리하지 않았어요).` : `AI 채점 중인 문항이 ${s.pending}개 있어요. 잠시만 기다려 주세요.`}</span></p>` : ""}
        <div class="qb-stats">
          <div class="qb-stat"><span>점수</span><strong>${fmtPct(s.score)}</strong><span>${s.earned} / ${s.max}점</span></div>
          <div class="qb-stat"><span>정답률</span><strong>${fmtPct(s.accuracy)}</strong><span>정답 ${s.correct} / ${s.total}문항</span></div>
          <div class="qb-stat"><span>오답 · 부분 정답 · 미응답</span><strong>${s.incorrect} · ${s.partial} · ${s.unanswered}</strong></div>
          <div class="qb-stat"><span>총 풀이 시간</span><strong>${esc(fmtDuration(s.duration_sec))}</strong></div>
        </div>
        <p class="qb-meta">${esc(s.rules)}</p>
        ${s.ai_notice ? `<p class="qb-ai-notice">${esc(s.ai_notice)}</p>` : ""}
        <div class="qb-set-actions">
          ${wrongIds.length ? `<button class="btn btn-primary" data-res="retry">틀린 문제 다시 풀기 (${wrongIds.length})</button>` : ""}
          <button class="btn btn-secondary" data-res="similar">유사 문제 생성하기</button>
          <button class="btn btn-secondary" data-res="wrong">오답노트 확인</button>
          ${failed ? `<button class="btn btn-secondary" data-res="regrade">채점 실패 문항 다시 채점</button>` : ""}
          ${r.set_id ? `<button class="btn btn-text" data-res="history">응시 기록</button>` : ""}
        </div>
      </section>
      <section class="card"><div class="card-head"><h2>유형·난이도·개념별 정답률</h2></div>
        ${groupTable("문제 유형", s.groups.type, LABEL.type)}${groupTable("난이도", s.groups.difficulty, LABEL.difficulty)}${groupTable("개념", s.groups.concept)}
      </section>
      <section class="card"><div class="card-head"><h2>문항별 정답과 해설</h2></div>
        <ul class="qb-result-list">${r.items.map((it, i) => {
          const q = it.question, a = it.answer || {};
          const pending = a.grading_status !== "graded";
          return `<li class="qb-result-item"><div class="qb-question-meta">${badge(`${i + 1}번`, "blue")}${badge(LABEL.type[q.question_type])}${badge(`난이도 ${LABEL.difficulty[q.difficulty]}`)}
            ${q.concept ? badge(q.concept) : ""}${pending ? badge(a.grading_status === "failed" ? "채점 실패" : "채점 대기", "amber") : badge(LABEL.verdict[a.verdict], VERDICT_COLOR[a.verdict])}</div>
            <div class="qb-body">${rich(q.body)}</div>
            ${q.choices ? `<ol class="qb-choices">${q.choices.map((c, ci) => `<li><div class="qb-choice ${q.revealed && ci === q.answer.index ? "is-answer" : a.response && a.response.index === ci && !pending ? "is-wrong" : ""}"><span class="qb-choice-no">${ci + 1}</span><span class="qb-choice-text">${rich(c)}${q.revealed && q.choice_explanations ? `<span class="qb-choice-why">${rich(q.choice_explanations[ci])}</span>` : ""}</span></div></li>`).join("")}</ol>` : ""}
            ${q.revealed && !pending ? revealHTML(q, a) : q.revealed ? `<p class="qb-meta">내 답: ${esc(responseText(q, a.response))}</p>` : `<p class="qb-meta">진행 중인 시험에 포함된 문항이라 정답을 숨겼어요.</p>`}
            ${q.revealed ? chatHTML(q) : ""}</li>`;
        }).join("")}</ul></section>`;
    const on = (act, handler) => {
      const b = view.querySelector(`[data-res="${act}"]`);
      if (b) b.addEventListener("click", () => handler(b));
    };
    on("retry", (b) => (r.set_id ? startSet(r.set_id, b, "retry_wrong", { from_attempt_id: r.id, mode: "study" })
      : busy(b, async () => { const res = await call("/api/question-bank/attempts", "POST", { question_ids: wrongIds }); go(`#solve/${res.id}`); }).catch(() => {})));
    on("similar", (b) => createSimilar(b, wrongIds.length ? wrongIds : r.items.map((i) => i.question.id), null, Math.min(10, Math.max(3, wrongIds.length || 5))));
    on("wrong", () => go("#wrong"));
    on("history", () => go(`#history/${r.set_id}`));
    on("regrade", (b) => busy(b, async () => {
      await call(`/api/question-bank/attempts/${r.id}/regrade`, "POST", {});
      route();
    }).catch(() => {}));
    bindChat(view);
  }

  async function createSimilar(button, questionIds, concept, count, difficulty) {
    const ok = await dialog({ title: "유사 문제 생성", text: `같은 개념을 다른 상황과 조건에서 묻는 문제 ${count}개를 새 문제집으로 만들어요. AI 호출 비용이 들어요. 계속할까요?`, ok: "생성하기" });
    if (!ok) return;
    try {
      const body = { request_key: uuid(), question_ids: questionIds.slice(0, 20), count };
      if (concept) body.concept = concept;
      if (difficulty) body.difficulty = difficulty;
      const result = await busy(button, () => call("/api/question-bank/similar", "POST", body));
      go(`#progress/${result.set.id}`);
    } catch { /* 표시됨 */ }
  }

  // ------------------------------------------------------------------ 3. 오답노트
  let wrongItems = [];
  const wrongFilter = { set: "", concept: "", difficulty: "", status: "", bookmark: false, sort: "recent" };
  const wrongChecked = new Set();

  async function showWrong() {
    const view = byId("view-wrong");
    view.innerHTML = `<section class="card"><p class="muted">불러오는 중…</p></section>`;
    try {
      wrongItems = await call("/api/question-bank/wrong-notes");
      renderWrong();
    } catch (error) {
      view.innerHTML = `<section class="card"><p class="alert">${esc(error.message)}</p></section>`;
    }
  }

  function renderWrong() {
    const view = byId("view-wrong");
    const sets = [...new Map(wrongItems.map((w) => [w.question.set_id, w.question.set_title])).entries()];
    const concepts = [...new Set(wrongItems.map((w) => w.question.concept).filter(Boolean))].sort();
    const f = wrongFilter;
    let items = wrongItems.filter((w) => (!f.set || String(w.question.set_id) === f.set) && (!f.concept || w.question.concept === f.concept)
      && (!f.difficulty || w.question.difficulty === f.difficulty) && (!f.status || w.status === f.status) && (!f.bookmark || w.question.bookmarked));
    items = items.sort((a, b) => (f.sort === "count" ? b.wrong_count - a.wrong_count || String(b.last_wrong_at).localeCompare(String(a.last_wrong_at))
      : String(b.last_wrong_at).localeCompare(String(a.last_wrong_at))));
    const opt = (value, label, current) => `<option value="${esc(value)}" ${String(current) === String(value) ? "selected" : ""}>${esc(label)}</option>`;
    view.innerHTML = `<section class="card">
      <div class="card-head"><h2>오답노트</h2><span class="muted">${wrongItems.length}문항</span></div>
      <p class="muted qb-help">틀린 문제는 자동으로 등록돼요. 다시 틀리면 누적 횟수만 늘고, 복습에서 맞혀도 기록은 지우지 않고 상태만 바뀌어요.</p>
      ${wrongItems.length ? `<div class="qb-filters-grid">
        <select class="input" data-wf="set" aria-label="문제집 필터">${opt("", "모든 문제집", f.set)}${sets.map(([id, t]) => opt(id, t, f.set)).join("")}</select>
        <select class="input" data-wf="concept" aria-label="개념 필터">${opt("", "모든 개념", f.concept)}${concepts.map((c) => opt(c, c, f.concept)).join("")}</select>
        <select class="input" data-wf="difficulty" aria-label="난이도 필터">${opt("", "모든 난이도", f.difficulty)}${["easy", "medium", "hard"].map((d) => opt(d, `난이도 ${LABEL.difficulty[d]}`, f.difficulty)).join("")}</select>
        <select class="input" data-wf="status" aria-label="복습 상태 필터">${opt("", "모든 상태", f.status)}${Object.entries(LABEL.review).map(([k, v]) => opt(k, v, f.status)).join("")}</select>
        <select class="input" data-wf="sort" aria-label="정렬">${opt("recent", "최근 오답순", f.sort)}${opt("count", "오답 횟수순", f.sort)}</select>
      </div>
      <div class="qb-row-actions" style="margin-top:10px">
        <label class="qb-inline-check" style="margin:0"><input type="checkbox" data-wf="bookmark" ${f.bookmark ? "checked" : ""}> 북마크만</label>
        <button class="btn btn-secondary btn-sm" data-wa="check-all">보이는 문항 선택</button>
        <button class="btn btn-primary btn-sm" data-wa="solve" ${wrongChecked.size ? "" : "disabled"}>선택한 오답 풀기 (${wrongChecked.size})</button>
      </div>` : ""}
      ${!wrongItems.length ? `<div class="qb-empty"><strong>오답노트가 비어 있어요</strong>문제를 풀고 틀린 문제가 생기면 여기에 모여요.</div>`
        : !items.length ? `<div class="qb-empty">조건에 맞는 오답이 없어요.</div>`
        : `<ul class="qb-set-list">${items.map(wrongRow).join("")}</ul>`}
    </section>`;
    view.querySelectorAll("[data-wf]").forEach((el) => el.addEventListener("change", () => {
      wrongFilter[el.dataset.wf] = el.type === "checkbox" ? el.checked : el.value;
      renderWrong();
    }));
    const checkAll = view.querySelector('[data-wa="check-all"]');
    if (checkAll) checkAll.onclick = () => { items.forEach((w) => wrongChecked.add(w.question.id)); renderWrong(); };
    const solveBtn = view.querySelector('[data-wa="solve"]');
    if (solveBtn) solveBtn.onclick = () => startReview(solveBtn, [...wrongChecked]);
    view.querySelectorAll("[data-wcheck]").forEach((c) => c.addEventListener("change", () => {
      const id = Number(c.dataset.wcheck);
      if (c.checked) wrongChecked.add(id); else wrongChecked.delete(id);
      const b = view.querySelector('[data-wa="solve"]');
      b.disabled = !wrongChecked.size;
      b.textContent = `선택한 오답 풀기 (${wrongChecked.size})`;
    }));
    view.querySelectorAll("[data-wact]").forEach((b) => b.addEventListener("click", () => wrongAction(b)));
    view.querySelectorAll("[data-wstatus]").forEach((s) => s.addEventListener("change", () => updateWrong(s, { status: s.value })));
    bindChat(view);
  }

  function wrongRow(w) {
    const q = w.question;
    return `<li class="qb-wrong-item" data-review="${w.review_id}" data-qid="${q.id}">
      <div class="qb-wrong-head"><input type="checkbox" data-wcheck="${q.id}" ${wrongChecked.has(q.id) ? "checked" : ""} aria-label="문항 선택">
        <div class="qb-wrong-main">
          <div class="qb-question-meta">${badge(LABEL.review[w.status], w.status === "done" ? "green" : w.status === "reviewing" ? "blue" : "amber")}
            ${badge(`오답 ${w.wrong_count}회`, "red")}${badge(LABEL.type[q.question_type])}${badge(`난이도 ${LABEL.difficulty[q.difficulty]}`)}${q.concept ? badge(q.concept) : ""}
            ${q.bookmarked ? badge("★ 북마크", "amber") : ""}</div>
          <div class="qb-wrong-body">${esc(q.body)}</div>
          <div class="qb-meta">${esc(q.set_title || "")} · 최근 오답 ${esc(fmtDate(w.last_wrong_at))} · 최근 풀이 ${esc(fmtDate(w.last_solved_at))}${w.review_correct ? ` · 복습 정답 ${w.review_correct}회` : ""}</div>
          <details class="qb-wrong-detail"><summary>문제·정답·해설 보기</summary>
            <div class="qb-body" style="margin-top:8px">${rich(q.body)}</div>
            ${w.locked ? `<p class="alert alert-info">진행 중인 시험에 포함된 문항이라 시험이 끝날 때까지 정답과 해설을 숨겼어요.</p>` : `
            ${q.choices ? `<ol class="qb-choices">${q.choices.map((c, i) => `<li><div class="qb-choice ${i === q.answer.index ? "is-answer" : w.my_answer && w.my_answer.index === i ? "is-wrong" : ""}"><span class="qb-choice-no">${i + 1}</span><span class="qb-choice-text">${rich(c)}<span class="qb-choice-why">${rich((q.choice_explanations || [])[i] || "")}</span></span></div></li>`).join("")}</ol>` : ""}
            <div class="qb-reveal"><p><strong>내 답:</strong> ${q.question_type === "essay" ? "" : esc(responseText(q, w.my_answer))}</p>
              ${q.question_type === "essay" && w.my_answer ? `<div class="qb-rich">${rich(w.my_answer.text || "")}</div>` : ""}
              <p><strong>${q.question_type === "essay" ? "모범 답안" : "정답"}:</strong></p><div class="qb-rich">${rich(answerText(q))}</div>
              <h4>해설</h4><div class="qb-rich">${rich(q.explanation)}</div>
              ${q.evidence && q.evidence.length ? `<h4>출제 근거</h4>${evidenceHTML(q.evidence)}` : ""}</div>
            ${chatHTML(q)}`}
          </details>
          <div class="qb-memo"><textarea class="input" rows="2" maxlength="2000" data-memo placeholder="개인 메모" aria-label="개인 메모">${esc(w.memo || "")}</textarea>
            <button class="btn btn-secondary btn-sm" data-wact="memo">메모 저장</button></div>
          <div class="qb-set-actions">
            <select class="input" data-wstatus aria-label="복습 상태" style="width:auto;margin:0;min-height:36px">${Object.entries(LABEL.review).map(([k, v]) => `<option value="${k}" ${w.status === k ? "selected" : ""}>${v}</option>`).join("")}</select>
            <button class="btn btn-secondary btn-sm" data-wact="retry">다시 풀기</button>
            <button class="btn btn-secondary btn-sm" data-wact="similar">유사 문제 생성</button>
            <button class="btn btn-text btn-sm" data-wact="bookmark">${q.bookmarked ? "북마크 해제" : "북마크"}</button>
          </div>
        </div></div></li>`;
  }

  async function updateWrong(el, body) {
    const li = el.closest("[data-review]");
    try {
      await busy(el, () => call(`/api/question-bank/wrong-notes/${li.dataset.review}`, "PATCH", body));
      const w = wrongItems.find((x) => String(x.review_id) === li.dataset.review);
      Object.assign(w, body);
      showInfo(body.memo !== undefined ? "메모를 저장했어요." : "복습 상태를 바꿨어요.");
      if (body.status !== undefined) renderWrong();
    } catch { /* 표시됨 */ }
  }

  async function wrongAction(button) {
    const li = button.closest("[data-review]");
    const qid = Number(li.dataset.qid);
    const w = wrongItems.find((x) => x.question.id === qid);
    const act = button.dataset.wact;
    if (act === "memo") updateWrong(button, { memo: li.querySelector("[data-memo]").value });
    else if (act === "retry") startReview(button, [qid]);
    else if (act === "similar") createSimilar(button, [qid], w.question.concept, 5);
    else if (act === "bookmark") {
      try {
        await busy(button, () => call(`/api/question-bank/questions/${qid}/bookmark`, "PATCH", { bookmarked: !w.question.bookmarked }));
        w.question.bookmarked = !w.question.bookmarked;
        renderWrong();
      } catch { /* 표시됨 */ }
    }
  }

  async function startReview(button, ids) {
    if (!ids.length) return;
    try {
      const result = await busy(button, () => call("/api/question-bank/attempts", "POST", { question_ids: ids, mode: "study" }));
      wrongChecked.clear();
      go(`#solve/${result.id}`);
    } catch { /* 표시됨 */ }
  }

  // ------------------------------------------------------------------ 4. 학습 분석
  async function showAnalysis() {
    const view = byId("view-analysis");
    view.innerHTML = `<section class="card"><p class="muted">불러오는 중…</p></section>`;
    let data;
    try {
      data = await call("/api/question-bank/analysis");
    } catch (error) {
      view.innerHTML = `<section class="card"><p class="alert">${esc(error.message)}</p></section>`;
      return;
    }
    if (data.empty) {
      view.innerHTML = `<section class="card"><div class="card-head"><h2>학습 분석</h2></div>
        <div class="qb-empty"><strong>분석할 풀이 기록이 아직 없어요</strong>${esc(data.message)}</div>
        <p class="qb-meta">생성한 문제집 ${data.summary.set_count}개</p></section>`;
      return;
    }
    const s = data.stats;
    const t = data.thresholds;
    view.innerHTML = `
      <section class="card"><div class="card-head"><h2>학습 통계</h2></div>
        <div class="qb-stats">
          <div class="qb-stat"><span>생성한 문제집</span><strong>${s.set_count}개</strong></div>
          <div class="qb-stat"><span>총 풀이 문항</span><strong>${s.solved}개</strong></div>
          <div class="qb-stat"><span>전체 정답률</span><strong>${fmtPct(s.accuracy)}</strong></div>
          <div class="qb-stat"><span>평균 점수</span><strong>${fmtPct(s.avg_score)}</strong></div>
          <div class="qb-stat"><span>문항당 평균 풀이 시간</span><strong>${esc(fmtDuration(s.avg_time_sec))}</strong></div>
          <div class="qb-stat"><span>누적 학습 시간</span><strong>${esc(fmtDuration(s.total_time_sec))}</strong></div>
          <div class="qb-stat"><span>오답노트 문항</span><strong>${s.review_count}개</strong></div>
          <div class="qb-stat"><span>복습 완료율</span><strong>${fmtPct(s.review_done_rate)}</strong></div>
        </div>
        <p class="qb-meta">최초 풀이 정답률 ${fmtPct(s.first_accuracy)} · 반복 풀이 정답률 ${fmtPct(s.repeat_accuracy)} (같은 문제를 다시 풀면 정답률이 높아지기 쉬워서 나눠서 보여요)</p>
      </section>
      <section class="card"><div class="card-head"><h2>날짜별 학습량과 정답률</h2><span class="muted">최근 30일 중 학습한 날</span></div>${dailyChart(data.daily)}</section>
      <section class="card"><div class="card-head"><h2>추천 학습</h2></div>
        ${data.recommendations.length ? `<ul class="qb-rec-list">${data.recommendations.map((r, i) => `<li class="qb-rec"><strong>${esc(r.title)}</strong><p>${esc(r.reason)}</p>
          <div class="qb-set-actions">${r.actions.map((a, j) => `<button class="btn ${j ? "btn-secondary" : "btn-primary"} btn-sm" data-rec="${i}:${j}">${esc(a.label)}</button>`).join("")}</div></li>`).join("")}</ul>`
        : `<div class="qb-empty">지금은 추천할 학습이 없어요. 개념별 풀이가 ${t.min_solves}회 이상 쌓이면 취약 개념을 찾아 추천해요.</div>`}
        <p class="qb-meta">추천은 실제 풀이 기록에 대한 통계 규칙으로 만들어요. 실행해도 대시보드 일정이나 할 일은 바뀌지 않아요.</p>
      </section>
      <section class="card"><div class="card-head"><h2>취약 개념 분석</h2></div>
        <p class="qb-meta">기준: 최초 풀이 정답률 ${t.good}% 이상 양호 · ${t.review}~${t.good}% 복습 필요 · ${t.review}% 미만 집중 학습 필요 · 풀이 ${t.min_solves}회 미만은 데이터 부족</p>
        ${data.concepts.length ? `<div class="qb-table-wrap"><table class="qb-table"><thead><tr><th>개념</th><th>상태</th><th class="num">출제</th><th class="num">풀이</th><th class="num">정답</th><th class="num">오답</th>
          <th>정답률</th><th class="num">최초</th><th class="num">복습</th><th class="num">평균 시간</th><th>최근 학습</th></tr></thead><tbody>
          ${data.concepts.map((c) => `<tr><td>${esc(c.name)}</td><td>${badge(LABEL.concept[c.status], CONCEPT_COLOR[c.status])}</td><td class="num">${c.question_count}</td><td class="num">${c.solves}</td>
            <td class="num">${c.correct}</td><td class="num">${c.wrong}</td><td><div class="qb-bar"><div class="qb-bar-track"><span style="width:${c.accuracy || 0}%"></span></div>${fmtPct(c.accuracy)}</div></td>
            <td class="num">${fmtPct(c.first_accuracy)}</td><td class="num">${fmtPct(c.review_accuracy)}</td><td class="num">${esc(fmtDuration(c.avg_time_sec))}</td><td>${esc(fmtDate(c.last_studied_at))}</td></tr>`).join("")}
          </tbody></table></div>` : `<div class="qb-empty">개념 정보가 있는 풀이 기록이 없어요.</div>`}
      </section>
      <section class="card"><div class="card-head"><h2>유형·난이도별 정답률</h2></div>
        ${groupTable("문제 유형", data.by_type, LABEL.type)}${groupTable("난이도", data.by_difficulty, LABEL.difficulty)}</section>`;
    view.querySelectorAll("[data-rec]").forEach((b) => b.addEventListener("click", () => {
      const [i, j] = b.dataset.rec.split(":").map(Number);
      const action = data.recommendations[i].actions[j];
      if (action.action === "review") startReview(b, action.question_ids);
      else if (action.action === "similar") createSimilar(b, action.question_ids || [], action.concept, action.count || 5, action.difficulty);
    }));
  }

  function dailyChart(days) {
    if (!days.length) return `<div class="qb-empty">기록이 없어요.</div>`;
    const W = 640, H = 220, pad = { l: 34, r: 34, t: 14, b: 40 };
    const max = Math.max(...days.map((d) => d.solved), 1);
    const step = (W - pad.l - pad.r) / days.length;
    const barW = Math.max(6, Math.min(28, step * 0.6));
    const y = (v) => pad.t + (H - pad.t - pad.b) * (1 - v / max);
    const yp = (v) => pad.t + (H - pad.t - pad.b) * (1 - v / 100);
    const bars = days.map((d, i) => {
      const x = pad.l + step * i + (step - barW) / 2;
      return `<rect x="${x.toFixed(1)}" y="${y(d.solved).toFixed(1)}" width="${barW.toFixed(1)}" height="${(H - pad.b - y(d.solved)).toFixed(1)}" rx="3" fill="#bfd3fb"><title>${esc(d.date)}: ${d.solved}문항, 정답률 ${fmtPct(d.accuracy)}</title></rect>`;
    }).join("");
    const points = days.map((d, i) => `${(pad.l + step * i + step / 2).toFixed(1)},${yp(d.accuracy || 0).toFixed(1)}`).join(" ");
    const labelEvery = Math.ceil(days.length / 8);
    const labels = days.map((d, i) => (i % labelEvery === 0 ? `<text x="${(pad.l + step * i + step / 2).toFixed(1)}" y="${H - pad.b + 16}" text-anchor="middle">${esc(d.date.slice(5))}</text>` : "")).join("");
    return `<svg class="qb-chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="날짜별 풀이 문항 수(막대)와 정답률(선)">
      <line x1="${pad.l}" y1="${H - pad.b}" x2="${W - pad.r}" y2="${H - pad.b}" stroke="#dfe4ec"/>
      <text x="${pad.l - 6}" y="${pad.t + 4}" text-anchor="end">${max}</text><text x="${pad.l - 6}" y="${H - pad.b}" text-anchor="end">0</text>
      <text x="${W - pad.r + 6}" y="${pad.t + 4}">100%</text><text x="${W - pad.r + 6}" y="${H - pad.b}">0%</text>
      ${bars}<polyline points="${points}" fill="none" stroke="#2563eb" stroke-width="2"/>
      ${days.map((d, i) => `<circle cx="${(pad.l + step * i + step / 2).toFixed(1)}" cy="${yp(d.accuracy || 0).toFixed(1)}" r="3" fill="#2563eb"/>`).join("")}
      ${labels}</svg>
      <div class="qb-legend"><span>막대: 풀이 문항 수</span><span>선: 정답률</span></div>
      <div class="qb-table-wrap"><table class="qb-table"><thead><tr><th>날짜</th><th class="num">풀이 문항</th><th class="num">정답</th><th class="num">정답률</th><th class="num">학습 시간</th></tr></thead><tbody>
      ${days.slice().reverse().map((d) => `<tr><td>${esc(d.date)}</td><td class="num">${d.solved}</td><td class="num">${d.correct}</td><td class="num">${fmtPct(d.accuracy)}</td><td class="num">${esc(fmtDuration(d.time_sec))}</td></tr>`).join("")}
      </tbody></table></div>`;
  }

  // ------------------------------------------------------------------ 시작
  syncRatios();
  route();
})();
