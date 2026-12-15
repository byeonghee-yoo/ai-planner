"""AI 과제 플래너 - Flask 화면과 할 일 API.

화면(HTML)은 templates/, 스타일과 스크립트는 static/ 폴더에 있습니다.
데이터는 모두 db.py의 함수를 통해 PostgreSQL(.env의 DATABASE_URL)에 저장합니다.
실행:
    python app.py
"""

import hashlib
import os
import re
import secrets
import uuid
from datetime import date

from flask import Flask, abort, flash, g, jsonify, redirect, render_template, request, send_file, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from dotenv import load_dotenv

# 프로젝트 폴더의 .env 파일에서 API 키 등 환경 변수를 불러옵니다. (llm 모듈보다 먼저 실행돼야 합니다.)
load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

import db  # noqa: E402
import document_text  # noqa: E402
import embeddings  # noqa: E402
import json  # noqa: E402
import lecture_audio  # noqa: E402
import llm  # noqa: E402
import rag  # noqa: E402
import tutor  # noqa: E402
from question_bank import bp as question_bank_bp  # noqa: E402  (문제은행: 별도 모듈)

app = Flask(__name__)
app.json.ensure_ascii = False
# 세션 쿠키 서명용 비밀값입니다. 코드에 적지 않고 환경 변수에서 읽습니다.
# 환경 변수가 없으면 실행할 때마다 임의 값을 쓰므로, 서버를 다시 켜면 다시 로그인해야 합니다.
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")
app.config["DB_PATH"] = db.DB_PATH
DOCUMENT_MAX_BYTES = 20 * 1024 * 1024  # 문서(PDF, Word) 업로드는 20MB까지
# 강의 음성은 25MB까지 받으므로 요청 한도는 여유를 둡니다. 문서는 upload_document에서 20MB로 따로 막습니다.
app.config["MAX_CONTENT_LENGTH"] = lecture_audio.MAX_BYTES + 1024 * 1024
# 문제은행 화면과 API. 로그인 확인(check_login)은 아래 before_request가 그대로 적용합니다.
app.register_blueprint(question_bank_bp)


def _path():
    return app.config["DB_PATH"]


# ---------------------------------------------------------------------------
# 로그인 상태 확인
# ---------------------------------------------------------------------------

PUBLIC_ENDPOINTS = {"static", "login_page", "login", "signup_page", "signup"}


@app.before_request
def check_login():
    # 다른 사이트가 보낸 변경 요청은 거절합니다.
    origin = request.headers.get("Origin")
    if request.method not in ("GET", "HEAD", "OPTIONS") and origin and origin != request.host_url.rstrip("/"):
        abort(403)

    g.user = db.get_user(session["user_id"], _path()) if "user_id" in session else None
    if g.user is None and request.endpoint not in PUBLIC_ENDPOINTS:
        if request.path.startswith("/api/"):
            return _error("로그인이 필요해요.", 401)
        return redirect(url_for("login_page"))


@app.after_request
def no_store(response):
    # 로그아웃한 뒤 뒤로 가기로 이전 화면이 보이지 않게 합니다.
    if request.endpoint != "static":
        response.headers["Cache-Control"] = "no-store"
    return response


# ---------------------------------------------------------------------------
# 회원가입, 로그인, 로그아웃
# ---------------------------------------------------------------------------

# 없는 아이디일 때도 비밀번호 검사 시간을 비슷하게 맞추기 위한 값입니다.
_DUMMY_HASH = generate_password_hash(secrets.token_hex(16))


def _start_session(user_id):
    session.clear()
    session["user_id"] = user_id
    return redirect(url_for("dashboard"))


def _form_values():
    """(아이디, 비밀번호)를 돌려줍니다. 아이디는 앞뒤 공백을 빼고 소문자로 맞춥니다."""
    return request.form.get("username", "").strip().lower(), request.form.get("password", "")


@app.get("/signup")
def signup_page():
    if g.user:
        return redirect(url_for("dashboard"))
    return render_template("signup.html", errors={}, username="")


@app.post("/signup")
def signup():
    username, password = _form_values()
    errors = {}
    if not username:
        errors["username"] = "아이디 또는 이메일을 입력해 주세요."
    elif not re.fullmatch(r"[\w.@+-]{3,100}", username):
        errors["username"] = "3~100자의 글자, 숫자, . _ @ + - 만 사용할 수 있어요."
    if not password:
        errors["password"] = "비밀번호를 입력해 주세요."
    elif not 8 <= len(password) <= 128:
        errors["password"] = "비밀번호는 8~128자로 입력해 주세요."
    if password and password != request.form.get("password_confirm", ""):
        errors["password_confirm"] = "비밀번호가 서로 달라요."

    if not errors:
        try:
            return _start_session(db.add_user(username, generate_password_hash(password), _path()))
        except db.IntegrityError:
            errors["username"] = "이미 사용 중인 아이디예요."
    return render_template("signup.html", errors=errors, username=username), 400


@app.get("/login")
def login_page():
    if g.user:
        return redirect(url_for("dashboard"))
    return render_template("login.html", errors={}, username="")


@app.post("/login")
def login():
    username, password = _form_values()
    errors = {}
    if not username:
        errors["username"] = "아이디 또는 이메일을 입력해 주세요."
    if not password:
        errors["password"] = "비밀번호를 입력해 주세요."
    if errors:
        return render_template("login.html", errors=errors, username=username), 400

    user = db.get_user_by_username(username, _path())
    correct = check_password_hash(user["password_hash"] if user else _DUMMY_HASH, password)
    if not user or not correct:
        errors["form"] = "아이디 또는 비밀번호가 맞지 않아요."
        return render_template("login.html", errors=errors, username=username), 401
    return _start_session(user["id"])


@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("login_page"))


# ---------------------------------------------------------------------------
# 화면
# ---------------------------------------------------------------------------

@app.get("/")
def dashboard():
    return render_template("dashboard.html", page="dashboard", title="대시보드")


# 할 일과 완료한 일은 대시보드로 합쳤습니다. 예전 주소(즐겨찾기 등)는 대시보드로 보냅니다.
@app.get("/todos")
def todos_page():
    return redirect(url_for("dashboard"))


@app.get("/completed")
def completed_page():
    return redirect(url_for("dashboard", status="done"))


@app.get("/settings")
def settings_page():
    return render_template("settings.html", page="settings", title="설정")


# ---------------------------------------------------------------------------
# 문서 업로드 (과제 파일, 강의 자료: PDF 또는 Word .docx)
# 파일은 instance/uploads/<사용자 id>/ 에, 페이지별(Word는 제목 기준 구역별) 텍스트는 DB에 저장합니다.
# 모든 조회와 삭제는 로그인한 사용자 자신의 문서로만 제한합니다.
# ---------------------------------------------------------------------------

DOCUMENT_PAGES = {
    "assignment": {
        "page": "tutor", "endpoint": "tutor_page", "title": "과제 튜터",
        "upload_heading": "과제 파일 올리기", "list_heading": "내 과제 파일",
        "help_text": "과제 요구사항이 담긴 PDF나 Word(.docx) 파일을 올리면 페이지(Word는 제목·문단)별 텍스트를 저장하고, "
                     "대시보드 일정에 과제를 자동으로 추가해요. 올린 파일은 본인만 볼 수 있어요.",
        "empty": "아직 올린 과제 파일이 없어요",
    },
    "lecture": {
        "page": "library", "endpoint": "library_page", "title": "자료실",
        "upload_heading": "강의 자료 올리기", "list_heading": "내 강의 자료",
        "help_text": "강의 자료나 참고 문서(PDF, Word .docx)를 올려 두면, 다음 단계에서 AI 튜터가 개념을 찾을 때 근거로 사용해요. "
                     "올린 자료는 본인만 볼 수 있어요.",
        "empty": "아직 올린 강의 자료가 없어요",
    },
}


def _upload_dir():
    # 업로드 파일은 계속 instance/uploads 에 둡니다. (예전에는 DB 파일 위치에서 계산했지만, 이제 DB는 PostgreSQL 서버에 있습니다.)
    return os.path.join(db.INSTANCE_DIR, "uploads")


def _parse_date(value):
    """'YYYY-MM-DD' 날짜를 확인해 돌려줍니다. 비어 있으면 None, 형식이 틀리면 ValueError입니다."""
    if not value:
        return None
    try:
        return date.fromisoformat(value).isoformat()
    except TypeError:
        raise ValueError("날짜 형식이 아닙니다.") from None


def _documents_page(source_type, error=None, form_title="", status=200, form_due_date=""):
    info = DOCUMENT_PAGES[source_type]
    documents = db.list_documents(g.user["id"], source_type, _path())
    html = render_template("documents.html", page=info["page"], title=info["title"], info=info,
                           source_type=source_type, documents=documents, error=error, form_title=form_title,
                           form_due_date=form_due_date)
    return html, status


@app.get("/tutor")
def tutor_page():
    return _documents_page("assignment")


@app.get("/library")
def library_page():
    return _documents_page("lecture")


@app.post("/documents/<source_type>")
def upload_document(source_type):
    if source_type not in DOCUMENT_PAGES:
        abort(404)
    if (request.content_length or 0) > DOCUMENT_MAX_BYTES:
        return _documents_page(source_type, "파일이 너무 커요. 20MB 이하 PDF나 Word(.docx) 파일만 올릴 수 있어요.", status=413)
    title = request.form.get("title", "").strip()
    due_input = request.form.get("due_date", "").strip() if source_type == "assignment" else ""
    file = request.files.get("file")
    try:
        due_date = _parse_date(due_input)
    except ValueError:
        return _documents_page(source_type, "마감기한은 YYYY-MM-DD 형식의 날짜여야 해요.", title, 400)
    if file is None or not file.filename:
        return _documents_page(source_type, "PDF 또는 Word(.docx) 파일을 선택해 주세요.", title, 400, due_input)
    if len(title) > 200:
        return _documents_page(source_type, "제목은 200자까지 입력할 수 있어요.", title, 400, due_input)
    # 확장자와 파일 앞부분으로 형식을 확인한 뒤, 형식에 맞게 텍스트를 뽑습니다.
    try:
        kind = document_text.file_kind(file.filename, file.stream.read(8))
        file.stream.seek(0)
        pages, labels = document_text.extract(file.stream, kind)
    except ValueError as error:
        return _documents_page(source_type, str(error), title, 400, due_input)

    # 원래 파일 이름은 표시용으로만 쓰고, 저장 파일 이름은 임의로 만듭니다.
    filename = file.filename.replace("\\", "/").rsplit("/", 1)[-1][:200] or f"document.{kind}"
    title = title or os.path.splitext(filename)[0] or "제목 없음"

    # 같은 파일을 같은 제목으로 다시 올리면(업로드 재시도 포함) 새로 저장하지 않고 이미 있는 과제로 보냅니다.
    # 제목이 다르면 같은 파일이라도 다른 과제로 저장합니다.
    content_hash = None
    if source_type == "assignment":
        file.stream.seek(0)
        content_hash = hashlib.sha256(file.stream.read()).hexdigest()
        existing_id = _same_assignment_file(content_hash, title)
        if existing_id is not None:
            return _already_uploaded(existing_id, due_date)

    stored_path = f"{g.user['id']}/{uuid.uuid4().hex}.{kind}"
    full_path = os.path.join(_upload_dir(), stored_path)
    os.makedirs(os.path.dirname(full_path), exist_ok=True)
    file.stream.seek(0)
    file.save(full_path)
    try:
        document_id = db.add_document(g.user["id"], source_type, title, filename, stored_path, pages, _path(),
                                      labels=labels, due_date=due_date, content_hash=content_hash)
    except Exception:
        os.remove(full_path)
        raise
    if document_id is None:  # 같은 요청이 거의 동시에 두 번 온 경우: 먼저 저장된 과제를 씁니다.
        os.remove(full_path)
        existing_id = _same_assignment_file(content_hash, title)
        if existing_id is None:
            abort(409)
        return _already_uploaded(existing_id, due_date)
    _index_or_flash(document_id)
    return redirect(url_for("document_page", document_id=document_id))


def _same_assignment_file(content_hash, title):
    """파일 내용과 제목이 같은 과제를 이미 올렸으면 그 문서 id를, 아니면 None을 돌려줍니다."""
    for document in db.list_assignment_files(g.user["id"], _path()):
        if document["title"] != title:
            continue
        saved_hash = document["content_hash"]
        if saved_hash is None and document["stored_path"]:
            # 해시를 저장하기 전에 올린 과제는 보관 중인 원본 파일로 비교합니다.
            try:
                with open(os.path.join(_upload_dir(), document["stored_path"]), "rb") as file:
                    saved_hash = hashlib.sha256(file.read()).hexdigest()
            except OSError:
                continue
        if saved_hash == content_hash:
            return document["id"]
    return None


def _already_uploaded(document_id, due_date):
    """이미 올린 과제 화면으로 보냅니다. 그 과제에 마감기한이 없을 때만 이번에 입력한 날짜를 저장합니다."""
    assignment = db.get_assignment_by_document(document_id, g.user["id"], _path())
    message = "같은 파일과 제목의 과제가 이미 있어서 기존 과제를 열었어요. 다른 과제라면 제목을 다르게 입력해 다시 올려 주세요."
    if assignment and due_date and not assignment["due_date"]:
        db.set_assignment_due_date(assignment["id"], due_date, g.user["id"], _path())
        message += " 입력한 마감기한은 저장했어요."
    elif assignment and due_date and due_date != assignment["due_date"]:
        message += " 마감기한은 바꾸지 않았어요. 아래에서 바꿀 수 있어요."
    flash(message)
    return redirect(url_for("tutor_detail", document_id=document_id))


def _index_or_flash(document_id):
    """문서를 검색용으로 처리합니다. 실패해도 문서는 남기고 이유를 문서 화면에 보여줍니다."""
    try:
        count = rag.index_document(document_id, g.user["id"], _path())
    except embeddings.EmbeddingUnavailable as error:
        flash(f"문서는 저장했지만 검색용 처리는 못 했어요. {error}")
        return False
    if count == 0:
        flash("문서에서 검색할 글자를 찾지 못했어요.")
    return count > 0


@app.post("/documents/<int:document_id>/index")
def index_document(document_id):
    document = db.get_document(document_id, g.user["id"], _path())
    if document is None:
        abort(404)
    if document.get("lecture_note_id"):
        # 수업 녹취록: 음성 인식을 다시 하지 않고, 저장된 녹취록 구간과 요약으로 페이지를 다시 만들어 처리합니다.
        note = _lecture_or_404(document["lecture_note_id"])
        pages, labels, times = lecture_audio.transcript_pages(note)
        db.replace_pages(document_id, pages, _path(), labels=labels, times=times)
        _index_or_flash(document_id)
        return redirect(url_for("document_page", document_id=document_id))
    if not document.get("stored_path"):
        # 원본 파일 경로가 없는 문서(예외 상황 대비): 저장된 텍스트로만 다시 처리합니다.
        flash("원본 파일이 없어서, 저장된 텍스트로 검색용 처리를 했어요.")
        _index_or_flash(document_id)
        return redirect(url_for("document_page", document_id=document_id))
    # 추출 방식이 좋아졌을 수 있으므로, 저장해 둔 원본 파일(PDF, Word)에서 텍스트를 다시 뽑은 뒤 처리합니다.
    try:
        with open(os.path.join(_upload_dir(), document["stored_path"]), "rb") as file:
            pages, labels = document_text.extract(file, document_text.kind_of_stored(document["stored_path"]))
        db.replace_pages(document_id, pages, _path(), labels=labels)
    except (OSError, ValueError):
        flash("원본 파일을 다시 읽지 못해서, 저장된 텍스트로 검색용 처리를 했어요.")
    _index_or_flash(document_id)
    return redirect(url_for("document_page", document_id=document_id))


SEARCH_SCOPES = {"lecture": ("lecture",), "assignment": ("assignment",)}


@app.get("/search")
def search_page():
    query = request.args.get("q", "").strip()[:500]
    scope = request.args.get("scope", "lecture")
    if scope not in SEARCH_SCOPES:
        scope = "lecture"
    results, error = [], None
    if query:
        try:
            results = rag.search(g.user["id"], query, SEARCH_SCOPES[scope], _path())
        except embeddings.EmbeddingUnavailable as exc:
            error = str(exc)
    return render_template("search.html", page="search", title="자료 검색", query=query, scope=scope,
                           results=results, error=error, min_score=rag.MIN_SCORE, min_lexical=rag.MIN_LEXICAL)


@app.errorhandler(413)
def upload_too_large(_error):
    source_type = (request.view_args or {}).get("source_type")
    if g.get("user") and source_type in DOCUMENT_PAGES:
        return _documents_page(source_type, "파일이 너무 커요. 20MB 이하 PDF나 Word(.docx) 파일만 올릴 수 있어요.", status=413)
    if request.path.startswith("/api/lectures"):
        return jsonify(error=f"파일이 너무 커요. {lecture_audio.MAX_MB}MB 이하 녹음 파일만 올릴 수 있어요."), 413
    return "파일이 너무 커요. 20MB 이하만 올릴 수 있어요.", 413


def _source_info(document_id):
    """출처 표시용 문서 정보. 한 화면에서 같은 문서를 여러 번 표시하므로 요청마다 문서별로 한 번만 DB에서 읽습니다.

    로그인한 사용자 본인의 문서만 읽고, 없거나 삭제된 문서는 None입니다.
    """
    cache = g.setdefault("source_info", {})
    if document_id not in cache:
        cache[document_id] = db.get_source_info(document_id, g.user["id"], _path()) if g.get("user") else None
    return cache[document_id]


@app.template_global()
def source_label(document_id, page_number):
    """출처 위치 표시. PDF는 "p.3", Word는 "1. 개요 > 1.2 제출물"이나 "문단 3–10",
    수업 녹취록은 "03:12~05:40"처럼 보여줍니다. 삭제된 자료는 그렇다고 표시합니다."""
    info = _source_info(document_id)
    if info is None:
        return f"p.{page_number} (삭제된 자료)"
    page = info["pages"].get(page_number) or {}
    return page.get("label") or f"p.{page_number}"


@app.template_global()
def source_href(document_id, page_number):
    """출처 링크. 수업 녹취록은 수업 녹음 상세 페이지의 해당 재생 구간(?t=초)으로, 나머지는 문서의 해당 페이지로 갑니다."""
    info = _source_info(document_id)
    if info and info["lecture_note_id"]:
        page = info["pages"].get(page_number) or {}
        start = page.get("start_sec")
        if start is not None:
            return url_for("lecture_detail", note_id=info["lecture_note_id"], t=f"{start:g}") + "#transcript"
        anchor = "#summary" if page.get("label") == lecture_audio.SUMMARY_LABEL else "#transcript"
        return url_for("lecture_detail", note_id=info["lecture_note_id"]) + anchor
    return url_for("document_page", document_id=document_id) + f"#p{page_number}"


@app.template_global()
def source_kind(document_id, kind):
    """출처 종류 이름: 과제 / 강의 자료 / 수업 녹취록."""
    if kind != "lecture":
        return "과제"
    info = _source_info(document_id)
    return "수업 녹취록" if info and info["lecture_note_id"] else "강의 자료"


@app.template_global()
def is_word(document):
    """문서(dict)가 Word 파일인지. 페이지 수 대신 구역 수를 보여줄 때 씁니다."""
    return (document.get("filename") or "").lower().endswith(".docx")


@app.get("/documents/<int:document_id>")
def document_page(document_id):
    document = db.get_document(document_id, g.user["id"], _path())
    if document is None:
        abort(404)
    info = DOCUMENT_PAGES[document["source_type"]]
    return render_template("document.html", page=info["page"], title=info["title"],
                           document=document, back_endpoint=info["endpoint"])


@app.post("/documents/<int:document_id>/delete")
def delete_document(document_id):
    document = db.delete_document(document_id, g.user["id"], _path())
    if document is None:
        abort(404)
    if document.get("lecture_note_id"):
        # 녹취록 자료는 원본 파일이 없습니다. 수업 녹음과 복습 노트(lecture_notes)는 그대로 둡니다.
        flash("녹취록을 자료실에서 삭제했어요. 수업 녹음과 복습 노트는 그대로 남아 있어요.")
    elif document.get("stored_path"):
        try:
            os.remove(os.path.join(_upload_dir(), document["stored_path"]))
        except FileNotFoundError:
            pass
    return redirect(url_for(DOCUMENT_PAGES[document["source_type"]]["endpoint"]))


# ---------------------------------------------------------------------------
# 수업 녹음 복습: 녹음 파일 → 타임스탬프 녹취록 → 구간이 연결된 요약 → 내 강의 자료(RAG)로 보강
# - 원본 오디오는 instance/uploads/<사용자 id>/audio/ 에 저장합니다(static이 아니라 주소로 바로 열리지 않음).
#   재생은 /lectures/<id>/audio 경로가 로그인한 소유자인지 확인한 뒤에만 보내 줍니다.
# - 녹취록과 요약은 lecture_notes 표에 사용자별로 저장합니다. 사용자가 '자료실에 등록'을 누른 경우에만
#   녹취록을 본인의 강의 자료 문서(documents.lecture_note_id)로 만들어 RAG 검색 조각(chunks)에 넣습니다.
#   검색은 항상 본인 문서 안에서만 하므로 커뮤니티나 다른 사용자의 검색에 들어가지 않습니다.
# - 노트를 삭제하면 DB의 녹취록·요약, 자료실에 등록한 녹취록 자료(CASCADE)와 디스크의 원본 오디오를 함께 지웁니다.
# ---------------------------------------------------------------------------

def _lecture_or_404(note_id):
    note = db.get_lecture_note(note_id, g.user["id"], _path())
    if note is None:
        abort(404)
    note["segments"] = lecture_audio.load_json(note.get("segments_json"), [])
    return note


def _remove_audio(stored_path):
    if not stored_path:
        return
    try:
        os.remove(os.path.join(_upload_dir(), stored_path))
    except FileNotFoundError:
        pass


@app.get("/lectures")
def lectures_page():
    return render_template("lectures.html", page="lectures", title="수업 녹음 복습",
                           notes=db.list_lecture_notes(g.user["id"], _path()),
                           extensions=lecture_audio.SUPPORTED_EXTENSIONS,
                           max_bytes=lecture_audio.MAX_BYTES, max_mb=lecture_audio.MAX_MB,
                           model=lecture_audio.TRANSCRIBE_MODEL,
                           with_times=lecture_audio.TRANSCRIBE_MODEL in lecture_audio.TIMESTAMP_MODELS)


@app.get("/lectures/<int:note_id>")
def lecture_detail(note_id):
    note = _lecture_or_404(note_id)
    return render_template("lecture_detail.html", page="lectures", title="수업 녹음 복습", note=note,
                           summary=lecture_audio.load_json(note.get("summary_json")), fmt_time=lecture_audio.fmt_time,
                           library_doc=db.get_transcript_document(note_id, g.user["id"], _path()))


@app.post("/lectures/<int:note_id>/library")
def register_lecture_transcript(note_id):
    """저장된 녹취록을 자료실(강의 자료)에 등록하고 검색용으로 처리합니다. 음성 인식은 다시 하지 않습니다."""
    note = _lecture_or_404(note_id)
    if db.get_transcript_document(note_id, g.user["id"], _path()):
        flash("이미 자료실에 등록된 녹취록이에요.")
        return redirect(url_for("lecture_detail", note_id=note_id))
    pages, labels, times = lecture_audio.transcript_pages(note)
    if not any(p.strip() for p in pages):
        flash("녹취록에 등록할 글자가 없어요.")
        return redirect(url_for("lecture_detail", note_id=note_id))
    document_id = db.add_transcript_document(g.user["id"], note_id, note["title"], note["filename"],
                                             pages, labels, times, _path())
    if document_id is None:  # 동시에 두 번 누른 경우 DB의 UNIQUE 인덱스가 막습니다.
        flash("이미 자료실에 등록된 녹취록이에요.")
        return redirect(url_for("lecture_detail", note_id=note_id))
    if _index_or_flash(document_id):
        flash("녹취록을 자료실에 등록했어요. 이제 자료 검색과 AI 튜터 답변의 근거로 쓸 수 있어요.")
    return redirect(url_for("lecture_detail", note_id=note_id))


@app.get("/lectures/<int:note_id>/audio")
def lecture_audio_file(note_id):
    note = _lecture_or_404(note_id)  # 소유자가 아니면 404
    if not note.get("stored_path"):
        abort(404)
    full_path = os.path.join(_upload_dir(), note["stored_path"])
    if not os.path.isfile(full_path):
        abort(404)
    ext = lecture_audio.extension_of(note["stored_path"])
    # conditional=True: 브라우저의 부분 요청(Range)을 받아 원하는 시점으로 바로 이동할 수 있게 합니다.
    return send_file(full_path, mimetype=lecture_audio.MIME_TYPES.get(ext, "application/octet-stream"),
                     conditional=True, max_age=0)


@app.post("/lectures/<int:note_id>/delete")
def delete_lecture(note_id):
    registered = db.get_transcript_document(note_id, g.user["id"], _path())
    note = db.delete_lecture_note(note_id, g.user["id"], _path())  # 자료실 녹취록 자료와 검색 조각은 CASCADE로 함께 삭제
    if note is None:
        abort(404)
    _remove_audio(note.get("stored_path"))
    flash("녹음 파일과 녹취록·요약을 모두 삭제했어요." + (" 자료실에 등록한 녹취록도 함께 삭제됐어요." if registered else ""))
    return redirect(url_for("lectures_page"))


@app.post("/lectures/<int:note_id>/audio/delete")
def delete_lecture_audio(note_id):
    """원본 오디오만 지우고 녹취록·요약은 남깁니다."""
    _lecture_or_404(note_id)
    _remove_audio(db.clear_lecture_audio(note_id, g.user["id"], _path()))
    flash("원본 녹음 파일을 삭제했어요. 녹취록과 요약은 남아 있어요.")
    return redirect(url_for("lecture_detail", note_id=note_id))


@app.post("/api/lectures")
def api_transcribe_lecture():
    """녹음 파일을 받아 녹취록을 만들고 저장합니다. 요약과 자료 보강은 단계별 API로 따로 부릅니다."""
    if request.form.get("consent") != "yes":
        return _error("녹음 파일이 외부 AI API(OpenAI)로 전송된다는 안내에 동의해야 올릴 수 있어요.")
    file = request.files.get("file")
    title = request.form.get("title", "").strip()
    if file is None or not file.filename:
        return _error("녹음 파일을 선택해 주세요.")
    if len(title) > 200:
        return _error("제목은 200자까지 입력할 수 있어요.")
    data = file.read()
    try:
        result = lecture_audio.transcribe(data, file.filename)
    except lecture_audio.AudioError as error:
        return _error(str(error), 400)
    except llm.LLMError as error:
        return _error(str(error), 502)

    # 변환에 성공한 경우에만 원본을 저장합니다. 저장 파일 이름은 임의로 만듭니다.
    ext = lecture_audio.extension_of(file.filename)
    stored_path = f"{g.user['id']}/audio/{uuid.uuid4().hex}.{ext}"
    full_path = os.path.join(_upload_dir(), stored_path)
    os.makedirs(os.path.dirname(full_path), exist_ok=True)
    with open(full_path, "wb") as out:
        out.write(data)
    print(f"[lecture_audio] 저장 파일명={stored_path}, 저장 크기={os.path.getsize(full_path):,}바이트", flush=True)
    filename = file.filename.replace("\\", "/").rsplit("/", 1)[-1][:200]
    title = title or os.path.splitext(filename)[0] or "제목 없는 수업"
    try:
        note_id = db.add_lecture_note(
            g.user["id"], title, filename, result["text"], _path(), stored_path=stored_path,
            segments_json=json.dumps(result["segments"], ensure_ascii=False),
            transcribe_model=result["model"], duration=result["duration"])
    except Exception:
        _remove_audio(stored_path)
        raise
    return jsonify(id=note_id, title=title, has_timestamps=bool(result["segments"])), 201


@app.post("/api/lectures/<int:note_id>/summary")
def api_summarize_lecture(note_id):
    note = _lecture_or_404(note_id)
    try:
        summary = lecture_audio.summarize(note)
    except llm.LLMError as error:
        return _error(str(error), 502)
    summary["material_status"] = "pending"
    db.save_lecture_summary(note_id, g.user["id"], json.dumps(summary, ensure_ascii=False), _path())
    return jsonify(id=note_id, summary=summary)


@app.post("/api/lectures/<int:note_id>/enrich")
def api_enrich_lecture(note_id):
    note = _lecture_or_404(note_id)
    summary = lecture_audio.load_json(note.get("summary_json"))
    if not summary or "key_concepts" not in summary:
        return _error("먼저 요약을 만들어 주세요.")
    try:
        summary = lecture_audio.enrich(g.user["id"], summary, _path())
    except llm.LLMError as error:
        return _error(str(error), 502)
    db.save_lecture_summary(note_id, g.user["id"], json.dumps(summary, ensure_ascii=False), _path())
    return jsonify(id=note_id, material_status=summary["material_status"])


# ---------------------------------------------------------------------------
# AI 튜터 (과제 분석, 학습 가이드, 추가 질문)
# ---------------------------------------------------------------------------

def _tutor_context(document_id):
    """사용자 자신의 과제 PDF와 그 과제를 돌려줍니다. 없으면 404입니다."""
    document = db.get_document(document_id, g.user["id"], _path())
    if document is None or document["source_type"] != "assignment":
        abort(404)
    assignment = db.get_assignment_by_document(document_id, g.user["id"], _path())
    if assignment is None:
        abort(404)
    return document, assignment


@app.get("/tutor/<int:document_id>")
def tutor_detail(document_id):
    document, assignment = _tutor_context(document_id)
    report = tutor.get_report(assignment["id"], g.user["id"], _path())
    return render_template(
        "tutor_detail.html", page="tutor", title="과제 튜터", document=document, assignment=assignment,
        analysis=tutor.get_analysis(assignment["id"], _path()), labels=tutor.CATEGORY_LABELS,
        report=report, source_map={s["id"]: s for s in (report or {}).get("sources", [])},
        chat=tutor.get_chat(assignment["id"], g.user["id"], _path()),
        needs_reextract=_looks_unspaced(document),
        quiz=tutor.get_quiz(assignment["id"], g.user["id"], report, _path()),
    )


@app.post("/tutor/<int:document_id>/due-date")
def tutor_due_date(document_id):
    _, assignment = _tutor_context(document_id)
    try:
        due_date = _parse_date(request.form.get("due_date", "").strip())
    except ValueError:
        flash("마감기한은 YYYY-MM-DD 형식의 날짜여야 해요.")
    else:
        db.set_assignment_due_date(assignment["id"], due_date, g.user["id"], _path())
        flash("마감기한을 저장했어요." if due_date else "마감기한을 지웠어요. 대시보드의 날짜 미정에 표시돼요.")
    return redirect(url_for("tutor_detail", document_id=document_id))


def _looks_unspaced(document):
    """예전 방식으로 추출해 띄어쓰기가 거의 없는 문서인지 확인합니다."""
    text = "".join(p["text"] for p in document["pages"])
    return len(text) > 200 and text.count(" ") / len(text) < 0.04


def _run_ai(document_id, anchor, action):
    """AI 작업을 실행하고, 실패하면 이유를 화면에 보여줍니다."""
    _tutor_context(document_id)
    try:
        action()
    except (llm.LLMError, embeddings.EmbeddingUnavailable, ValueError) as error:
        flash(str(error))
    return redirect(url_for("tutor_detail", document_id=document_id) + anchor)


@app.post("/tutor/<int:document_id>/analyze")
def tutor_analyze(document_id):
    return _run_ai(document_id, "#analysis",
                   lambda: tutor.analyze_assignment(g.user["id"], document_id, _path()))


@app.post("/tutor/<int:document_id>/report")
def tutor_report(document_id):
    return _run_ai(document_id, "#report",
                   lambda: tutor.build_report(g.user["id"], document_id, _path()))


@app.post("/tutor/<int:document_id>/chat")
def tutor_chat(document_id):
    question = request.form.get("question", "").strip()
    if not question:
        flash("질문을 입력해 주세요.")
        return redirect(url_for("tutor_detail", document_id=document_id) + "#chat")
    return _run_ai(document_id, "#chat",
                   lambda: tutor.answer_question(g.user["id"], document_id, question[:1000], _path()))


@app.post("/tutor/<int:document_id>/quiz/<int:quiz_item_id>/answer")
def tutor_quiz_answer(document_id, quiz_item_id):
    _document, assignment = _tutor_context(document_id)
    item = db.get_quiz_item(quiz_item_id, g.user["id"], _path())
    if item is None or item["assignment_id"] != assignment["id"]:
        abort(404)
    anchor = f"#quiz-{quiz_item_id}"
    answer = request.form.get("answer", "").strip()
    if not answer:
        flash("답을 입력해 주세요.")
        return redirect(url_for("tutor_detail", document_id=document_id) + anchor)
    return _run_ai(document_id, anchor,
                   lambda: tutor.grade_answer(g.user["id"], document_id, quiz_item_id, answer[:2000], _path()))


@app.post("/tutor/<int:document_id>/chat/clear")
def tutor_chat_clear(document_id):
    _document, assignment = _tutor_context(document_id)
    db.clear_chat(assignment["id"], g.user["id"], _path())
    return redirect(url_for("tutor_detail", document_id=document_id) + "#chat")


# ---------------------------------------------------------------------------
# API (화면의 fetch가 호출)
# ---------------------------------------------------------------------------

def _error(message, status=400):
    return jsonify(error=message), status


def _json_body():
    """JSON 객체 본문을 돌려줍니다. JSON 객체가 아니면 None입니다."""
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else None


@app.get("/api/assignments")
def api_assignments():
    items = db.list_assignments(g.user["id"], _path())
    return jsonify([{"id": a["id"], "title": a["title"], "due_date": a["due_date"]} for a in items])


@app.patch("/api/assignments/<int:assignment_id>")
def api_complete_assignment(assignment_id):
    body = _json_body()
    done = body.get("is_completed") if body else None
    if not isinstance(done, bool):
        return _error("is_completed는 true 또는 false여야 해요.")
    if not db.set_assignment_completed(assignment_id, done, g.user["id"], _path()):
        return _error("과제를 찾을 수 없어요.", 404)
    return jsonify(id=assignment_id, is_completed=done)


@app.get("/api/schedule")
def api_schedule():
    """대시보드 일정: 할 일과 업로드한 과제를 날짜순으로 돌려줍니다."""
    items = db.list_schedule(g.user["id"], _path())
    for item in items:
        item["url"] = url_for("tutor_detail", document_id=item["document_id"]) if item["document_id"] else None
    return jsonify(items)


@app.get("/api/todos")
def api_list_todos():
    return jsonify(db.list_all_todos(g.user["id"], _path()))


@app.post("/api/todos")
def api_add_todo():
    body = _json_body()
    if body is None:
        return _error("JSON 형식으로 보내 주세요.")

    title = body.get("title")
    if not isinstance(title, str) or not title.strip():
        return _error("할 일 이름을 입력해 주세요.")
    if len(title.strip()) > 200:
        return _error("할 일 이름은 200자까지 입력할 수 있어요.")

    try:
        planned_date = _parse_date(body.get("planned_date"))
    except ValueError:
        return _error("예정일은 YYYY-MM-DD 형식이어야 해요.")

    assignment_id = body.get("assignment_id")
    new_title = body.get("new_assignment_title")
    if new_title is not None:
        if not isinstance(new_title, str) or not new_title.strip():
            return _error("새 과제 이름을 입력해 주세요.")
        if len(new_title.strip()) > 200:
            return _error("과제 이름은 200자까지 입력할 수 있어요.")
        assignment_id = db.add_assignment(new_title, db_path=_path(), user_id=g.user["id"])
    elif not isinstance(assignment_id, int) or isinstance(assignment_id, bool):
        return _error("과제를 선택해 주세요.")

    try:
        todo_id = db.add_todo(assignment_id, title, g.user["id"], planned_date, db_path=_path())
    except (LookupError, OverflowError):
        return _error("선택한 과제를 찾을 수 없어요.", 404)
    return jsonify(id=todo_id, assignment_id=assignment_id), 201


@app.patch("/api/todos/<int:todo_id>")
def api_complete_todo(todo_id):
    body = _json_body()
    done = body.get("is_completed") if body else None
    if not isinstance(done, bool):
        return _error("is_completed는 true 또는 false여야 해요.")
    if not db.set_todo_completed(todo_id, done, g.user["id"], _path()):
        return _error("할 일을 찾을 수 없어요.", 404)
    return jsonify(id=todo_id, is_completed=done)


@app.delete("/api/todos/<int:todo_id>")
def api_delete_todo(todo_id):
    if not db.delete_todo(todo_id, g.user["id"], _path()):
        return _error("할 일을 찾을 수 없어요.", 404)
    return jsonify(id=todo_id)


if __name__ == "__main__":
    try:
        db.init_db(_path())  # 테이블이 없을 때만 만들며 기존 데이터는 유지됩니다.
    except db.ConfigError as error:
        raise SystemExit(f"DB 설정 오류: {error}")
    except db.psycopg.OperationalError as error:
        raise SystemExit(f"DB에 연결하지 못했어요. PostgreSQL이 켜져 있는지, .env의 DATABASE_URL이 맞는지 확인해 주세요.\n원인: {error}")
    app.run(host="127.0.0.1", port=5000)
