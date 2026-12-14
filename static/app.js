"use strict";

// 화면은 DB에 직접 접근하지 않고 아래 api()로 Flask API만 호출합니다.
async function api(path, method = "GET", body) {
  const options = { method };
  if (body !== undefined) {
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new Error("서버에 연결할 수 없어요. Flask 서버가 실행 중인지 확인해 주세요.");
  }
  if (response.status === 401) {
    // 로그인이 풀렸으면 로그인 화면으로 보냅니다.
    location.href = "/login";
    throw new Error("로그인이 필요해요.");
  }
  const data = await response.json().catch(() => null);
  if (!response.ok) throw new Error((data && data.error) || `요청에 실패했어요. (${response.status})`);
  return data;
}

const $ = (id) => document.getElementById(id);
const page = document.body.dataset.page;
let schedule = []; // 할 일과 업로드한 과제 (/api/schedule)
let filter = "all";
// "open"(진행 중) 또는 "done"(완료). 예전 /completed 주소는 /?status=done 으로 옵니다.
let view = new URLSearchParams(location.search).get("status") === "done" ? "done" : "open";
const collapsed = new Set(); // 접어 둔 날짜

function localToday() {
  const d = new Date();
  const pad = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

function showAlert(message) {
  $("alert").textContent = message || "";
  $("alert").hidden = !message;
}

// 사용자 입력은 textContent로만 넣어 HTML로 해석되지 않게 합니다.
function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// 할 일(todo)과 업로드한 과제(assignment)를 같은 모양으로 그립니다.
function scheduleItem(item) {
  const isAssignment = item.kind === "assignment";
  const late = isLate(item);
  const li = el("li", `todo${item.is_completed ? " done" : ""}${late ? " late" : ""}`);
  const label = el("label", "todo-check");
  const check = el("input");
  check.type = "checkbox";
  check.checked = Boolean(item.is_completed);
  check.addEventListener("change", () => {
    const done = check.checked;
    const path = isAssignment ? `/api/assignments/${item.id}` : `/api/todos/${item.id}`;
    run(check, () => api(path, "PATCH", { is_completed: done }));
  });

  const text = el("span", "todo-text");
  const meta = el("span", "todo-meta");
  if (isAssignment) {
    text.append(el("span", "type-badge", "과제"));
    meta.append(item.date ? `마감기한 ${item.date}` : "마감기한 없음");
  } else {
    meta.append(item.assignment_title);
    if (item.date) meta.append(` · ${item.date}`);
  }
  if (late) meta.append(" ", el("span", "danger", "(기한 지남)"));
  text.append(el("span", "todo-title", item.title), meta);
  label.append(check, text);

  if (isAssignment) {
    // 과제 파일 삭제는 원문 화면에서만 합니다. 일정에서는 완료 처리와 튜터 이동만 할 수 있습니다.
    const link = el("a", "todo-link", "과제 튜터");
    link.href = item.url;
    link.setAttribute("aria-label", `${item.title} 과제 튜터로 이동`);
    li.append(label, link);
    return li;
  }
  const del = el("button", "btn btn-danger", "삭제");
  del.type = "button";
  del.setAttribute("aria-label", `${item.title} 삭제`);
  del.addEventListener("click", () => {
    if (confirm(`"${item.title}" 할 일을 삭제할까요? 되돌릴 수 없어요.`)) {
      run(del, () => api(`/api/todos/${item.id}`, "DELETE"));
    }
  });
  li.append(label, del);
  return li;
}

// 요청을 보내고 목록을 다시 불러옵니다. 실패하면 목록을 원래 상태로 되돌리고 이유를 보여 줍니다.
async function run(control, action) {
  control.disabled = true;
  let message = "";
  try {
    await action();
  } catch (error) {
    message = error.message;
  }
  await load();
  if (message) {
    render();
    showAlert(message);
  }
}

function itemList(items) {
  const ul = el("ul", "todo-list");
  ul.append(...items.map(scheduleItem));
  return ul;
}

function dateLabel(value) {
  const [year, month, day] = value.split("-").map(Number);
  const weekday = "일월화수목금토"[new Date(year, month - 1, day).getDay()];
  const prefix = year === new Date().getFullYear() ? "" : `${year}년 `;
  return `${prefix}${month}월 ${day}일 (${weekday})`;
}

// 날짜 하나를 접고 펼 수 있는 묶음으로 만듭니다. 목록을 다시 그려도 접은 상태를 유지합니다.
function dateGroup(value, items) {
  const details = el("details", "date-group");
  const key = `${view}:${value}`;
  details.open = !collapsed.has(key);
  details.addEventListener("toggle", () => (details.open ? collapsed.delete(key) : collapsed.add(key)));
  const summary = el("summary", "", value ? dateLabel(value) : "날짜 미정");
  if (value === localToday()) summary.append(" ", el("span", "today-badge", "오늘"));
  summary.append(" ", el("span", "muted", `${items.length}개`));
  details.append(summary, itemList(items));
  return details;
}

function dateGroups(items) {
  const byDate = new Map();
  for (const item of items) {
    const key = item.date || "";
    if (!byDate.has(key)) byDate.set(key, []);
    byDate.get(key).push(item);
  }
  return [...byDate].map(([value, group]) => dateGroup(value, group));
}

function emptyBox(title, text) {
  const empty = el("div", "empty");
  empty.append(el("strong", "", title), el("span", "", text));
  return empty;
}

function setText(id, value) {
  if ($(id)) $(id).textContent = value;
}

const isToday = (t) => t.date === localToday();
const isLate = (t) => !t.is_completed && Boolean(t.date) && t.date < localToday();
const isUpcoming = (t) => Boolean(t.date) && t.date > localToday();

const SECTIONS = [
  { key: "overdue", title: "기한이 지난 일", match: isLate },
  { key: "today", title: "오늘 할 일", match: isToday },
  { key: "upcoming", title: "다가오는 할 일", match: isUpcoming },
  { key: "undated", title: "날짜 미정", match: (t) => !t.date },
];
// '오늘' 필터에도 기한이 지난 일을 함께 보여 줘서 밀린 일이 빠지지 않게 합니다.
const FILTERS = {
  all: ["overdue", "today", "upcoming", "undated"],
  today: ["overdue", "today"],
  overdue: ["overdue"],
  undated: ["undated"],
};

function renderSchedule(open, done) {
  const box = $("schedule");
  if (!box) return;
  $("dateFilters").hidden = view === "done";

  if (view === "done") {
    // 완료한 일은 최근 날짜부터, 날짜가 없는 것은 맨 뒤에 보여 줍니다.
    const dated = done.filter((t) => t.date).sort((x, y) => y.date.localeCompare(x.date));
    const items = [...dated, ...done.filter((t) => !t.date)];
    box.replaceChildren(...(items.length
      ? dateGroups(items)
      : [emptyBox("완료한 일이 없어요", "할 일이나 과제를 완료하면 여기에 모여요.")]));
    setText("scheduleCount", `완료한 일 ${items.length}개`);
    return;
  }

  let count = 0;
  const sections = [];
  for (const { key, title, match } of SECTIONS) {
    const items = FILTERS[filter].includes(key) ? open.filter(match) : [];
    if (!items.length) continue;
    count += items.length;
    const section = el("section", `schedule-section ${key}`);
    const heading = el("h3", "", `${title} `);
    heading.append(el("span", "section-count", `${items.length}개`));
    section.append(heading, ...(key === "undated" ? [itemList(items)] : dateGroups(items)));
    sections.push(section);
  }
  const emptyText = filter === "all" ? "할 일을 추가하거나 과제를 올리면 여기에 보여요." : "이 조건에 맞는 일정이 없어요.";
  box.replaceChildren(...(sections.length ? sections : [emptyBox("일정이 없어요", emptyText)]));
  setText("scheduleCount", `일정 ${count}개`);
}

function render() {
  const open = schedule.filter((t) => !t.is_completed);
  const done = schedule.filter((t) => t.is_completed);
  setText("statToday", open.filter(isToday).length);
  setText("statOverdue", open.filter(isLate).length);
  setText("statOpen", open.length);
  setText("statDone", done.length);
  setText("countTodos", `${schedule.filter((t) => t.kind === "todo").length}개`);
  renderSchedule(open, done);
}

async function load() {
  try {
    schedule = await api("/api/schedule");
    showAlert("");
    render();
    if (page === "settings") setText("countAssignments", `${(await api("/api/assignments")).length}개`);
  } catch (error) {
    showAlert(error.message);
  }
}

// 새 할 일 추가 대화상자
const dialog = $("addDialog");
const form = $("addForm");

function toggleNewAssignment() {
  $("newAssignmentRow").hidden = form.elements.assignment.value !== "new";
}

async function openAdd() {
  form.reset();
  $("formError").hidden = true;
  try {
    const assignments = await api("/api/assignments");
    const select = form.elements.assignment;
    select.replaceChildren(
      ...assignments.map((a) => new Option(a.title, a.id)),
      new Option("+ 새 과제 만들기", "new"),
    );
    toggleNewAssignment();
    if (!dialog.open) dialog.showModal();
    form.elements.title.focus();
  } catch (error) {
    showAlert(error.message);
  }
}

document.querySelectorAll("[data-add]").forEach((button) => button.addEventListener("click", openAdd));
form.elements.assignment.addEventListener("change", toggleNewAssignment);
$("cancelAdd").addEventListener("click", () => dialog.close());

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const f = form.elements;
  const body = { title: f.title.value, planned_date: f.planned_date.value || null };
  if (f.assignment.value === "new") body.new_assignment_title = f.new_assignment_title.value;
  else body.assignment_id = Number(f.assignment.value);

  const submit = form.querySelector("[type=submit]");
  submit.disabled = true;
  try {
    await api("/api/todos", "POST", body);
    dialog.close();
    await load();
  } catch (error) {
    $("formError").textContent = error.message;
    $("formError").hidden = false;
  } finally {
    submit.disabled = false;
  }
});

// 대시보드 필터: 진행 중/완료(data-status), 날짜(data-filter)
function press(attribute, value) {
  document.querySelectorAll(`[data-${attribute}]`).forEach((chip) => {
    const on = chip.dataset[attribute] === value;
    chip.classList.toggle("active", on);
    chip.setAttribute("aria-pressed", String(on));
  });
}
document.querySelectorAll("[data-filter]").forEach((chip) => {
  chip.addEventListener("click", () => {
    filter = chip.dataset.filter;
    press("filter", filter);
    render();
  });
});
document.querySelectorAll("[data-status]").forEach((chip) => {
  chip.addEventListener("click", () => {
    view = chip.dataset.status;
    press("status", view);
    render();
  });
});
press("status", view);

// 모바일 메뉴
function setMenu(open) {
  $("sidebar").classList.toggle("open", open);
  $("overlay").hidden = !open;
  $("menuBtn").setAttribute("aria-expanded", String(open));
}
$("menuBtn").addEventListener("click", () => setMenu(true));
$("overlay").addEventListener("click", () => setMenu(false));
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") setMenu(false);
});

load();
