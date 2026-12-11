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
let todos = [];
let filter = "all";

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

function todoItem(todo) {
  const li = el("li", todo.is_completed ? "todo done" : "todo");
  const label = el("label", "todo-check");
  const check = el("input");
  check.type = "checkbox";
  check.checked = Boolean(todo.is_completed);
  check.addEventListener("change", () => {
    const done = check.checked;
    run(check, () => api(`/api/todos/${todo.id}`, "PATCH", { is_completed: done }));
  });

  const text = el("span", "todo-text");
  const meta = el("span", "todo-meta", todo.assignment_title);
  if (todo.planned_date) {
    const late = !todo.is_completed && todo.planned_date < localToday();
    meta.append(" · ", el("span", late ? "danger" : "", todo.planned_date + (late ? " (기한 지남)" : "")));
  }
  text.append(el("span", "todo-title", todo.title), meta);
  label.append(check, text);

  const del = el("button", "btn btn-danger", "삭제");
  del.setAttribute("aria-label", `${todo.title} 삭제`);
  del.addEventListener("click", () => {
    if (confirm(`"${todo.title}" 할 일을 삭제할까요? 되돌릴 수 없어요.`)) {
      run(del, () => api(`/api/todos/${todo.id}`, "DELETE"));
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

function renderList(id, items, emptyTitle, emptyText, withAdd) {
  const box = $(id);
  if (!box) return;
  if (items.length) {
    const ul = el("ul", "todo-list");
    ul.append(...items.map(todoItem));
    box.replaceChildren(ul);
    return;
  }
  const empty = el("div", "empty");
  empty.append(el("strong", "", emptyTitle), el("span", "", emptyText));
  if (withAdd) {
    const wrap = el("div");
    const add = el("button", "btn btn-secondary", "할 일 추가하기");
    add.addEventListener("click", openAdd);
    wrap.append(add);
    empty.append(wrap);
  }
  box.replaceChildren(empty);
}

function setText(id, value) {
  if ($(id)) $(id).textContent = value;
}

function render() {
  const today = localToday();
  const open = todos.filter((t) => !t.is_completed);
  const done = todos.filter((t) => t.is_completed);
  const isToday = (t) => t.planned_date === today;
  const isLate = (t) => Boolean(t.planned_date) && t.planned_date < today;

  setText("statToday", open.filter(isToday).length);
  setText("statOverdue", open.filter(isLate).length);
  setText("statOpen", open.length);
  setText("statDone", done.length);
  setText("countTodos", `${todos.length}개`);

  renderList("listToday", open.filter((t) => isToday(t) || isLate(t)), "오늘 할 일이 없어요", "여유로운 하루네요. 새 할 일을 추가해 보세요.", true);
  renderList("listNext", open.filter((t) => !isToday(t) && !isLate(t)).slice(0, 5), "다가오는 할 일이 없어요", "예정된 할 일이 생기면 여기에 보여요.", false);
  const filters = { all: () => true, today: isToday, overdue: isLate, undated: (t) => !t.planned_date };
  renderList("listOpen", open.filter(filters[filter]), "할 일이 없어요", filter === "all" ? "첫 할 일을 추가해 보세요." : "이 조건에 맞는 할 일이 없어요.", filter === "all");
  renderList("listDone", done, "완료한 할 일이 없어요", "할 일을 완료하면 여기에 모여요.", false);
}

async function load() {
  try {
    todos = await api("/api/todos");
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

// 내 할 일 필터
document.querySelectorAll("[data-filter]").forEach((chip) => {
  chip.addEventListener("click", () => {
    filter = chip.dataset.filter;
    document.querySelectorAll("[data-filter]").forEach((c) => {
      c.classList.toggle("active", c === chip);
      c.setAttribute("aria-pressed", String(c === chip));
    });
    render();
  });
});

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
