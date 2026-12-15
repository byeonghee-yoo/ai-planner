"""문제은행 DB 함수 (PostgreSQL, ORM 없음).

- 모든 조회·수정은 로그인한 사용자 id 조건을 넣어, 다른 사용자의 문제집·응시 기록·오답노트에 접근할 수 없게 합니다.
- 신규 테이블(question_*)만 씁니다. 기존 테이블(documents, document_pages, chunks, lecture_notes)은 읽기만 합니다.
- 테이블은 migrations/001_question_bank.sql을 qb_migrate.py로 명시적으로 적용해야 생깁니다.
"""

import json
import re
import threading
import unicodedata

import db

_ready_lock = threading.Lock()
_ready = {}


def tables_ready(db_path=db.DB_PATH):
    """문제은행 테이블이 있는지. 한 번 확인되면 기억합니다(없을 때는 매번 다시 확인)."""
    with _ready_lock:
        if _ready.get(db_path):
            return True
    conn = db.get_connection(db_path)
    try:
        row = conn.execute("SELECT to_regclass('public.question_chat_messages') IS NOT NULL AS ok, "
                           "to_regclass('public.question_sets') IS NOT NULL AS sets").fetchone()
        ok = bool(row["ok"] and row["sets"])
    finally:
        conn.close()
    with _ready_lock:
        _ready[db_path] = ok
    return ok


def _dump(value):
    return json.dumps(value, ensure_ascii=False)


def _load(value, default=None):
    if value is None:
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------------------
# 학습 자료(기존 테이블 읽기 전용)
# ---------------------------------------------------------------------------

def list_material_rows(user_id, db_path=db.DB_PATH):
    """문제 생성에 쓸 수 있는 본인 자료 목록(자료실 문서, 과제 문서, 수업 녹음 전사본)."""
    conn = db.get_connection(db_path)
    try:
        documents = conn.execute(
            """
            SELECT d.id, d.source_type, d.title, d.filename, d.page_count, d.created_at,
                   (SELECT COUNT(*) FROM chunks c WHERE c.document_id = d.id) AS chunk_count,
                   (SELECT COALESCE(SUM(length(p.text)), 0) FROM document_pages p WHERE p.document_id = d.id) AS text_chars
            FROM documents d
            WHERE d.user_id = %s AND d.source_type IN ('lecture', 'assignment') AND d.lecture_note_id IS NULL
            ORDER BY d.created_at DESC, d.id DESC
            """,
            (user_id,),
        ).fetchall()
        notes = conn.execute(
            """
            SELECT n.id, n.title, n.filename, n.created_at, n.duration, length(n.transcript) AS text_chars,
                   n.segments_json IS NOT NULL AND n.segments_json NOT IN ('', '[]') AS has_segments,
                   d.id AS library_document_id,
                   (SELECT COUNT(*) FROM chunks c WHERE c.document_id = d.id) AS chunk_count
            FROM lecture_notes n
            LEFT JOIN documents d ON d.lecture_note_id = n.id AND d.user_id = n.user_id
            WHERE n.user_id = %s
            ORDER BY n.id DESC
            """,
            (user_id,),
        ).fetchall()
        return [dict(r) for r in documents], [dict(r) for r in notes]
    finally:
        conn.close()


def get_document_pages(document_id, user_id, db_path=db.DB_PATH):
    """본인 문서의 (문서 정보, 페이지 목록). 없으면 (None, [])."""
    conn = db.get_connection(db_path)
    try:
        doc = conn.execute("SELECT id, source_type, title, filename, lecture_note_id FROM documents "
                           "WHERE id = %s AND user_id = %s", (document_id, user_id)).fetchone()
        if doc is None:
            return None, []
        pages = conn.execute("SELECT page_number, text, label, start_sec, end_sec FROM document_pages "
                             "WHERE document_id = %s ORDER BY page_number", (document_id,)).fetchall()
        return dict(doc), [dict(p) for p in pages]
    finally:
        conn.close()


def get_chunk_rows(document_id, user_id, model, db_path=db.DB_PATH):
    """본인 문서의 저장된 RAG 조각과 임베딩(같은 모델만). 재사용해서 임베딩을 다시 계산하지 않습니다."""
    conn = db.get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT c.page_number, c.chunk_index, c.text, c.embedding
            FROM chunks c JOIN documents d ON d.id = c.document_id
            WHERE c.document_id = %s AND d.user_id = %s AND c.model = %s
            ORDER BY c.chunk_index
            """,
            (document_id, user_id, model),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 문제집
# ---------------------------------------------------------------------------

def create_set(user_id, config, sources, request_key, parent_set_id=None, db_path=db.DB_PATH):
    """문제집과 자료 연결을 저장합니다. 같은 request_key로 다시 요청하면 새로 만들지 않고 (기존 id, False)."""
    conn = db.get_connection(db_path)
    try:
        with conn:
            row = conn.execute(
                """
                INSERT INTO question_sets (user_id, title, config_json, question_type, difficulty, question_count,
                                           mode, time_limit_minutes, request_key, parent_set_id, progress_total)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (user_id, request_key) DO NOTHING
                RETURNING id
                """,
                (user_id, config["title"], _dump(config), config["question_type"], config["difficulty"],
                 config["question_count"], config["mode"], config.get("time_limit_minutes"), request_key,
                 parent_set_id, config["question_count"]),
            ).fetchone()
            if row is None:
                existing = conn.execute("SELECT id FROM question_sets WHERE user_id = %s AND request_key = %s",
                                        (user_id, request_key)).fetchone()
                return existing["id"], False
            set_id = row["id"]
            conn.cursor().executemany(
                """
                INSERT INTO question_set_sources (question_set_id, source_kind, source_ref_id, document_id,
                                                  lecture_note_id, title, scope_json, position)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                [(set_id, s["kind"], s["id"], s["id"] if s["kind"] != "lecture" else None,
                  s["id"] if s["kind"] == "lecture" else None, s["title"][:200], _dump(s.get("scope") or {"type": "all"}),
                  i) for i, s in enumerate(sources)],
            )
        return set_id, True
    finally:
        conn.close()


_SET_COLUMNS = """
    s.id, s.title, s.config_json, s.question_type, s.difficulty, s.question_count, s.mode, s.time_limit_minutes,
    s.status, s.stage, s.progress_done, s.progress_total, s.notices_json, s.error, s.llm_calls, s.parent_set_id,
    s.created_at, s.updated_at,
    (SELECT COUNT(*) FROM questions q WHERE q.question_set_id = s.id) AS saved_count
"""


def get_set(set_id, user_id, db_path=db.DB_PATH):
    conn = db.get_connection(db_path)
    try:
        row = conn.execute(f"SELECT {_SET_COLUMNS} FROM question_sets s WHERE s.id = %s AND s.user_id = %s",
                           (set_id, user_id)).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["sources"] = [dict(r) for r in conn.execute(
            """
            SELECT id, source_kind, source_ref_id, document_id, lecture_note_id, title, scope_json, content_hash,
                   outline_json, position,
                   (source_kind <> 'lecture' AND document_id IS NULL) OR (source_kind = 'lecture' AND lecture_note_id IS NULL) AS deleted
            FROM question_set_sources WHERE question_set_id = %s ORDER BY position
            """, (set_id,)).fetchall()]
        return result
    finally:
        conn.close()


def get_set_owner_unchecked(set_id, db_path=db.DB_PATH):
    """백그라운드 생성 작업용: 문제집의 user_id. (작업 시작 시 이미 소유자를 확인한 뒤에만 씁니다.)"""
    conn = db.get_connection(db_path)
    try:
        row = conn.execute("SELECT user_id FROM question_sets WHERE id = %s", (set_id,)).fetchone()
        return row["user_id"] if row else None
    finally:
        conn.close()


def list_sets(user_id, db_path=db.DB_PATH):
    """문제집 목록과 응시 통계(실제 응시 기록에서 계산)."""
    conn = db.get_connection(db_path)
    try:
        rows = conn.execute(
            f"""
            SELECT {_SET_COLUMNS},
                (SELECT string_agg(ss.title, ', ' ORDER BY ss.position) FROM question_set_sources ss
                 WHERE ss.question_set_id = s.id) AS source_titles,
                (SELECT COUNT(*) FROM question_attempts a WHERE a.question_set_id = s.id AND a.user_id = s.user_id
                   AND a.kind = 'full' AND a.status <> 'in_progress') AS attempt_count,
                (SELECT MAX(CASE WHEN a.score_max > 0 THEN a.score_earned * 100 / a.score_max END)
                 FROM question_attempts a WHERE a.question_set_id = s.id AND a.user_id = s.user_id
                   AND a.kind = 'full' AND a.status = 'graded') AS best_score,
                (SELECT CASE WHEN a.score_max > 0 THEN a.score_earned * 100 / a.score_max END
                 FROM question_attempts a WHERE a.question_set_id = s.id AND a.user_id = s.user_id
                   AND a.kind = 'full' AND a.status = 'graded' ORDER BY a.submitted_at DESC LIMIT 1) AS last_score,
                (SELECT MAX(GREATEST(a.started_at, COALESCE(a.submitted_at, a.started_at)))
                 FROM question_attempts a WHERE a.question_set_id = s.id AND a.user_id = s.user_id) AS last_studied_at,
                (SELECT json_build_object('id', a.id, 'mode', a.mode, 'current_index', a.current_index,
                        'answered', (SELECT COUNT(*) FROM question_answers qa WHERE qa.attempt_id = a.id
                                     AND qa.response_json IS NOT NULL),
                        'total', json_array_length(a.question_ids_json::json))::text
                 FROM question_attempts a WHERE a.question_set_id = s.id AND a.user_id = s.user_id
                   AND a.status = 'in_progress' ORDER BY a.started_at DESC LIMIT 1) AS open_attempt
            FROM question_sets s
            WHERE s.user_id = %s
            ORDER BY s.created_at DESC
            """,
            (user_id,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def update_set(set_id, db_path=db.DB_PATH, **fields):
    """생성 작업의 상태 갱신(백그라운드 작업 전용, 내부 호출만)."""
    allowed = {"status", "stage", "progress_done", "progress_total", "plan_json", "notices_json", "error"}
    sets, values = [], []
    for key, value in fields.items():
        if key not in allowed:
            raise ValueError(key)
        sets.append(f"{key} = %s")
        values.append(value)
    if not sets:
        return
    conn = db.get_connection(db_path)
    try:
        with conn:
            conn.execute(f"UPDATE question_sets SET {', '.join(sets)}, updated_at = now() WHERE id = %s",
                         (*values, set_id))
    finally:
        conn.close()


def add_llm_calls(set_id, count, db_path=db.DB_PATH):
    conn = db.get_connection(db_path)
    try:
        with conn:
            row = conn.execute("UPDATE question_sets SET llm_calls = llm_calls + %s, updated_at = now() WHERE id = %s "
                               "RETURNING llm_calls", (count, set_id)).fetchone()
        return row["llm_calls"] if row else 0
    finally:
        conn.close()


def claim_generation(set_id, user_id, db_path=db.DB_PATH, allow_from=("queued",)):
    """생성 작업을 시작해도 되는 상태면 generating으로 바꾸고 True. 이미 생성 중이면 False (중복 실행 방지)."""
    conn = db.get_connection(db_path)
    try:
        with conn:
            row = conn.execute(
                "UPDATE question_sets SET status = 'generating', error = NULL, updated_at = now() "
                "WHERE id = %s AND user_id = %s AND status = ANY(%s) RETURNING id",
                (set_id, user_id, list(allow_from))).fetchone()
        return row is not None
    finally:
        conn.close()


def mark_stale_generations(db_path=db.DB_PATH, minutes=15, running=()):
    """서버가 꺼져 멈춘 생성 작업을 failed로 바꿉니다(이어서 생성 가능)."""
    conn = db.get_connection(db_path)
    try:
        with conn:
            conn.execute(
                "UPDATE question_sets SET status = 'failed', error = '생성 작업이 중단됐어요. 이어서 생성할 수 있어요.', "
                "updated_at = now() WHERE status IN ('generating', 'queued') "
                "AND updated_at < now() - make_interval(mins => %s) AND NOT (id = ANY(%s))",
                (minutes, list(running)))
    finally:
        conn.close()


def save_source_outline(source_row_id, outline, content_hash, db_path=db.DB_PATH):
    conn = db.get_connection(db_path)
    try:
        with conn:
            conn.execute("UPDATE question_set_sources SET outline_json = %s, content_hash = %s WHERE id = %s",
                         (_dump(outline), content_hash, source_row_id))
    finally:
        conn.close()


def find_cached_outline(user_id, kind, ref_id, scope_json, content_hash, db_path=db.DB_PATH):
    """같은 자료·같은 범위·같은 내용으로 이미 뽑아 둔 핵심 개념이 있으면 재사용합니다(LLM 재호출 방지)."""
    conn = db.get_connection(db_path)
    try:
        row = conn.execute(
            """
            SELECT ss.outline_json FROM question_set_sources ss JOIN question_sets s ON s.id = ss.question_set_id
            WHERE s.user_id = %s AND ss.source_kind = %s AND ss.source_ref_id = %s AND ss.scope_json = %s
              AND ss.content_hash = %s AND ss.outline_json IS NOT NULL
            ORDER BY ss.id DESC LIMIT 1
            """, (user_id, kind, ref_id, scope_json, content_hash)).fetchone()
        return _load(row["outline_json"]) if row else None
    finally:
        conn.close()


def rename_set(set_id, user_id, title, db_path=db.DB_PATH):
    conn = db.get_connection(db_path)
    try:
        with conn:
            cur = conn.execute("UPDATE question_sets SET title = %s, updated_at = now() WHERE id = %s AND user_id = %s",
                               (title, set_id, user_id))
        return cur.rowcount > 0
    finally:
        conn.close()


def delete_set(set_id, user_id, db_path=db.DB_PATH):
    """문제집과 그 문항·응시 기록·오답노트를 지웁니다(CASCADE). 학습 자료는 지우지 않습니다."""
    conn = db.get_connection(db_path)
    try:
        with conn:
            cur = conn.execute("DELETE FROM question_sets WHERE id = %s AND user_id = %s AND status <> 'generating'",
                               (set_id, user_id))
            if cur.rowcount:
                return True
            exists = conn.execute("SELECT status FROM question_sets WHERE id = %s AND user_id = %s",
                                  (set_id, user_id)).fetchone()
            return "generating" if exists else False
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 개념 정규화
# ---------------------------------------------------------------------------

def concept_key(name):
    """표기 차이를 줄인 비교 키: 유니코드 정규화, 소문자, 공백·기호 제거. (LoRA, LORA, lo-ra → lora)"""
    text = unicodedata.normalize("NFKC", name or "").lower()
    return re.sub(r"[\s\-_·•.,/()\[\]{}'\"`:;!?]+", "", text)[:120]


def _split_parenthetical(name):
    """'Low-Rank Adaptation (LoRA)' → ['Low-Rank Adaptation (LoRA)', 'Low-Rank Adaptation', 'LoRA']"""
    names = [name]
    match = re.match(r"^(.*?)\s*[\(（]([^()（）]+)[\)）]\s*$", name)
    if match:
        names += [match.group(1).strip(), match.group(2).strip()]
    return [n for n in names if n]


def resolve_concept(conn, user_id, name, aliases=()):
    """개념 이름과 별칭을 기존 개념과 맞춰 concept_id를 돌려줍니다. 별칭 하나라도 같으면 같은 개념입니다."""
    name = (name or "").strip()[:200]
    if not name:
        return None
    candidates = []
    for value in [name, *aliases]:
        for n in _split_parenthetical(str(value).strip()[:200]):
            key = concept_key(n)
            if key and key not in [k for k, _ in candidates]:
                candidates.append((key, n))
    if not candidates:
        return None
    row = conn.execute("SELECT concept_id FROM question_concept_aliases WHERE user_id = %s AND alias_key = ANY(%s) "
                       "ORDER BY concept_id LIMIT 1", (user_id, [k for k, _ in candidates])).fetchone()
    if row:
        concept_id = row["concept_id"]
    else:
        primary_key = candidates[0][0]
        row = conn.execute(
            "INSERT INTO question_concepts (user_id, name, normalized_key) VALUES (%s, %s, %s) "
            "ON CONFLICT (user_id, normalized_key) DO UPDATE SET name = question_concepts.name RETURNING id",
            (user_id, name, primary_key)).fetchone()
        concept_id = row["id"]
    for key, alias in candidates:
        conn.execute("INSERT INTO question_concept_aliases (user_id, alias_key, concept_id, alias) "
                     "VALUES (%s, %s, %s, %s) ON CONFLICT (user_id, alias_key) DO NOTHING",
                     (user_id, key, concept_id, alias))
    return concept_id


def concept_names(user_id, db_path=db.DB_PATH, limit=200):
    conn = db.get_connection(db_path)
    try:
        return [r["name"] for r in conn.execute(
            "SELECT name FROM question_concepts WHERE user_id = %s ORDER BY id DESC LIMIT %s", (user_id, limit))]
    finally:
        conn.close()


def concept_alias_keys(concept_id, user_id, db_path=db.DB_PATH):
    conn = db.get_connection(db_path)
    try:
        return [r["alias"] for r in conn.execute(
            "SELECT alias FROM question_concept_aliases WHERE concept_id = %s AND user_id = %s", (concept_id, user_id))]
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 문항
# ---------------------------------------------------------------------------

def insert_question(set_id, user_id, q, db_path=db.DB_PATH):
    """검증을 통과한 문항 하나를 근거·개념과 함께 저장합니다. 같은 위치가 이미 저장돼 있으면 건너뜁니다(None)."""
    conn = db.get_connection(db_path)
    try:
        with conn:
            row = conn.execute(
                """
                INSERT INTO questions (question_set_id, position, question_type, difficulty, style, body, choices_json,
                                       answer_json, explanation, choice_explanations_json, rubric_json, hint, points)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (question_set_id, position) DO NOTHING
                RETURNING id
                """,
                (set_id, q["position"], q["question_type"], q["difficulty"], q["style"], q["body"],
                 _dump(q["choices"]) if q.get("choices") is not None else None, _dump(q["answer"]), q["explanation"],
                 _dump(q["choice_explanations"]) if q.get("choice_explanations") is not None else None,
                 _dump(q["rubric"]) if q.get("rubric") is not None else None, q.get("hint") or None, q.get("points", 1)),
            ).fetchone()
            if row is None:
                return None
            question_id = row["id"]
            conn.cursor().executemany(
                """
                INSERT INTO question_sources (question_id, source_kind, source_ref_id, document_id, lecture_note_id,
                                              source_title, page_number, location_label, start_sec, end_sec, excerpt, position)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                [(question_id, e["kind"], e["ref_id"], e.get("document_id"), e.get("lecture_note_id"), e["title"][:200],
                  e.get("page_number"), e.get("label"), e.get("start_sec"), e.get("end_sec"), e["excerpt"], i)
                 for i, e in enumerate(q["evidence"])],
            )
            concept_id = resolve_concept(conn, user_id, q.get("concept"), q.get("concept_aliases") or [])
            if concept_id:
                conn.execute("INSERT INTO question_concept_map (question_id, concept_id) VALUES (%s, %s) "
                             "ON CONFLICT DO NOTHING", (question_id, concept_id))
        return question_id
    finally:
        conn.close()


_QUESTION_COLUMNS = """
    q.id, q.question_set_id, q.position, q.question_type, q.difficulty, q.style, q.body, q.choices_json,
    q.answer_json, q.explanation, q.choice_explanations_json, q.rubric_json, q.hint, q.points, q.bookmarked,
    q.created_at, s.title AS set_title,
    (SELECT c.name FROM question_concept_map m JOIN question_concepts c ON c.id = m.concept_id
     WHERE m.question_id = q.id ORDER BY c.id LIMIT 1) AS concept,
    (SELECT m.concept_id FROM question_concept_map m WHERE m.question_id = q.id ORDER BY m.concept_id LIMIT 1) AS concept_id
"""


def _decode_question(row):
    q = dict(row)
    q["choices"] = _load(q.pop("choices_json"))
    q["answer"] = _load(q.pop("answer_json"), {})
    q["choice_explanations"] = _load(q.pop("choice_explanations_json"))
    q["rubric"] = _load(q.pop("rubric_json"))
    q["points"] = float(q["points"])
    return q


def list_questions(set_id, user_id, db_path=db.DB_PATH):
    conn = db.get_connection(db_path)
    try:
        rows = conn.execute(f"SELECT {_QUESTION_COLUMNS} FROM questions q JOIN question_sets s ON s.id = q.question_set_id "
                            "WHERE q.question_set_id = %s AND s.user_id = %s ORDER BY q.position", (set_id, user_id))
        return [_decode_question(r) for r in rows]
    finally:
        conn.close()


def get_questions(question_ids, user_id, db_path=db.DB_PATH):
    """본인 문제집의 문항만 {id: 문항}으로 돌려줍니다. 남의 문항 id는 빠집니다."""
    ids = [int(i) for i in question_ids]
    if not ids:
        return {}
    conn = db.get_connection(db_path)
    try:
        rows = conn.execute(f"SELECT {_QUESTION_COLUMNS} FROM questions q JOIN question_sets s ON s.id = q.question_set_id "
                            "WHERE q.id = ANY(%s) AND s.user_id = %s", (ids, user_id))
        return {r["id"]: _decode_question(r) for r in rows}
    finally:
        conn.close()


def question_evidence(question_ids, db_path=db.DB_PATH):
    """{문항 id: [근거, ...]}. 호출 전에 문항 소유권을 확인해야 합니다(get_questions로 거른 id만 넘김)."""
    ids = [int(i) for i in question_ids]
    if not ids:
        return {}
    conn = db.get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT qs.question_id, qs.source_kind, qs.source_ref_id, qs.document_id, qs.lecture_note_id, qs.source_title,
                   qs.page_number, qs.location_label, qs.start_sec, qs.end_sec, qs.excerpt,
                   (qs.source_kind <> 'lecture' AND qs.document_id IS NULL)
                     OR (qs.source_kind = 'lecture' AND qs.lecture_note_id IS NULL) AS deleted
            FROM question_sources qs WHERE qs.question_id = ANY(%s) ORDER BY qs.question_id, qs.position
            """, (ids,)).fetchall()
        result = {}
        for r in rows:
            result.setdefault(r["question_id"], []).append(dict(r))
        return result
    finally:
        conn.close()


def set_bookmark(question_id, user_id, value, db_path=db.DB_PATH):
    conn = db.get_connection(db_path)
    try:
        with conn:
            cur = conn.execute("UPDATE questions q SET bookmarked = %s FROM question_sets s "
                               "WHERE q.id = %s AND s.id = q.question_set_id AND s.user_id = %s", (value, question_id, user_id))
        return cur.rowcount > 0
    finally:
        conn.close()


def existing_bodies(set_id, db_path=db.DB_PATH):
    conn = db.get_connection(db_path)
    try:
        return {r["position"]: r["body"] for r in conn.execute(
            "SELECT position, body FROM questions WHERE question_set_id = %s", (set_id,))}
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 응시와 답안
# ---------------------------------------------------------------------------

def create_attempt(user_id, set_id, kind, mode, question_ids, time_limit_minutes=None, db_path=db.DB_PATH):
    conn = db.get_connection(db_path)
    try:
        with conn:
            row = conn.execute(
                """
                INSERT INTO question_attempts (user_id, question_set_id, kind, mode, question_ids_json, expires_at)
                VALUES (%s, %s, %s, %s, %s,
                        CASE WHEN %s::int IS NULL THEN NULL ELSE now() + make_interval(mins => %s::int) END)
                RETURNING id
                """,
                (user_id, set_id, kind, mode, _dump([int(i) for i in question_ids]), time_limit_minutes,
                 time_limit_minutes)).fetchone()
        return row["id"]
    finally:
        conn.close()


_ATTEMPT_COLUMNS = """
    a.id, a.user_id, a.question_set_id, a.kind, a.mode, a.question_ids_json, a.status, a.current_index,
    a.started_at, a.expires_at, a.submitted_at, a.auto_submitted, a.score_earned, a.score_max,
    now() AS server_now, s.title AS set_title
"""


def get_attempt(attempt_id, user_id, db_path=db.DB_PATH):
    conn = db.get_connection(db_path)
    try:
        row = conn.execute(f"SELECT {_ATTEMPT_COLUMNS} FROM question_attempts a "
                           "LEFT JOIN question_sets s ON s.id = a.question_set_id "
                           "WHERE a.id = %s AND a.user_id = %s", (attempt_id, user_id)).fetchone()
        if row is None:
            return None
        attempt = dict(row)
        attempt["question_ids"] = _load(attempt.pop("question_ids_json"), [])
        return attempt
    finally:
        conn.close()


def list_attempts(set_id, user_id, db_path=db.DB_PATH):
    conn = db.get_connection(db_path)
    try:
        rows = conn.execute(f"SELECT {_ATTEMPT_COLUMNS} FROM question_attempts a "
                            "LEFT JOIN question_sets s ON s.id = a.question_set_id "
                            "WHERE a.question_set_id = %s AND a.user_id = %s ORDER BY a.started_at DESC",
                            (set_id, user_id)).fetchall()
        result = []
        for r in rows:
            a = dict(r)
            a["question_ids"] = _load(a.pop("question_ids_json"), [])
            result.append(a)
        return result
    finally:
        conn.close()


def active_exam_question_ids(user_id, db_path=db.DB_PATH):
    """진행 중이고 시간이 남은 시험의 문항 id. 이 문항들의 정답·해설·힌트·근거는 어디서도 보여주지 않습니다."""
    conn = db.get_connection(db_path)
    try:
        rows = conn.execute("SELECT question_ids_json FROM question_attempts WHERE user_id = %s AND mode = 'exam' "
                            "AND status = 'in_progress' AND (expires_at IS NULL OR expires_at > now())", (user_id,))
        ids = set()
        for r in rows:
            ids.update(int(i) for i in _load(r["question_ids_json"], []))
        return ids
    finally:
        conn.close()


def expired_exam_attempts(user_id, db_path=db.DB_PATH):
    conn = db.get_connection(db_path)
    try:
        return [r["id"] for r in conn.execute(
            "SELECT id FROM question_attempts WHERE user_id = %s AND mode = 'exam' AND status = 'in_progress' "
            "AND expires_at <= now()", (user_id,))]
    finally:
        conn.close()


def get_answers(attempt_id, db_path=db.DB_PATH):
    """{문항 id: 답안}. 호출 전에 attempt 소유권을 확인해야 합니다."""
    conn = db.get_connection(db_path)
    try:
        rows = conn.execute("SELECT * FROM question_answers WHERE attempt_id = %s", (attempt_id,)).fetchall()
        result = {}
        for r in rows:
            a = dict(r)
            a["response"] = _load(a.pop("response_json"))
            a["feedback"] = _load(a.pop("feedback_json"))
            for key in ("earned", "max_points"):
                a[key] = float(a[key]) if a[key] is not None else None
            result[a["question_id"]] = a
        return result
    finally:
        conn.close()


def save_answer(attempt_id, user_id, question_id, response=None, flagged=None, time_add=0, db_path=db.DB_PATH,
                set_response=True, require_open=True):
    """진행 중인 응시의 답안을 저장합니다(채점 전). 시험은 서버 시각으로 종료 전인지 확인합니다.

    돌려주는 값: 'ok' | 'closed' (제출됐거나 시간이 끝남) | 'missing' (응시 또는 문항이 없음) | 'graded'(학습 모드에서 이미 채점됨)
    """
    conn = db.get_connection(db_path)
    try:
        with conn:
            attempt = conn.execute(
                "SELECT status, mode, question_ids_json, (expires_at IS NOT NULL AND expires_at <= now()) AS expired "
                "FROM question_attempts WHERE id = %s AND user_id = %s FOR UPDATE", (attempt_id, user_id)).fetchone()
            if attempt is None or int(question_id) not in [int(i) for i in _load(attempt["question_ids_json"], [])]:
                return "missing"
            if require_open and (attempt["status"] != "in_progress" or attempt["expired"]):
                return "closed"
            existing = conn.execute("SELECT grading_status FROM question_answers WHERE attempt_id = %s AND question_id = %s",
                                    (attempt_id, question_id)).fetchone()
            if set_response and existing and existing["grading_status"] in ("graded", "pending") and attempt["mode"] == "study":
                return "graded"
            time_add = max(0, min(int(time_add or 0), 1800))
            conn.execute(
                """
                INSERT INTO question_answers (attempt_id, question_id, response_json, flagged, time_spent_sec, answered_at)
                VALUES (%s, %s, %s, COALESCE(%s, FALSE), %s, CASE WHEN %s THEN now() END)
                ON CONFLICT (attempt_id, question_id) DO UPDATE SET
                    response_json = CASE WHEN %s THEN EXCLUDED.response_json ELSE question_answers.response_json END,
                    answered_at = CASE WHEN %s THEN now() ELSE question_answers.answered_at END,
                    flagged = COALESCE(%s, question_answers.flagged),
                    time_spent_sec = LEAST(question_answers.time_spent_sec + EXCLUDED.time_spent_sec, 86400)
                """,
                (attempt_id, question_id, _dump(response) if set_response and response is not None else None, flagged,
                 time_add, set_response and response is not None, set_response, set_response and response is not None,
                 flagged))
        return "ok"
    finally:
        conn.close()


def set_current_index(attempt_id, user_id, index, db_path=db.DB_PATH):
    conn = db.get_connection(db_path)
    try:
        with conn:
            conn.execute("UPDATE question_attempts SET current_index = %s WHERE id = %s AND user_id = %s "
                         "AND status = 'in_progress'", (max(0, int(index)), attempt_id, user_id))
    finally:
        conn.close()


def is_first_answer(conn, user_id, question_id, attempt_id):
    row = conn.execute(
        """
        SELECT 1 FROM question_answers qa JOIN question_attempts a ON a.id = qa.attempt_id
        WHERE a.user_id = %s AND qa.question_id = %s AND qa.attempt_id <> %s AND qa.verdict IS NOT NULL
        LIMIT 1
        """, (user_id, question_id, attempt_id)).fetchone()
    return row is None


def record_grade(attempt_id, user_id, question_id, result, attempt_kind, db_path=db.DB_PATH):
    """채점 결과를 저장하고, 틀렸으면 오답노트를 등록·갱신합니다.

    result: {"grading_status", "verdict", "is_correct", "earned", "max_points", "feedback", "response"}
    grading_status가 pending/failed면 오답으로 처리하지 않고 오답노트도 건드리지 않습니다.
    """
    conn = db.get_connection(db_path)
    try:
        with conn:
            owner = conn.execute("SELECT 1 FROM question_attempts WHERE id = %s AND user_id = %s",
                                 (attempt_id, user_id)).fetchone()
            if owner is None:
                return False
            graded = result["grading_status"] == "graded"
            prev = conn.execute("SELECT is_first FROM question_answers WHERE attempt_id = %s AND question_id = %s",
                                (attempt_id, question_id)).fetchone()
            first = prev["is_first"] if prev and prev["is_first"] is not None else (
                is_first_answer(conn, user_id, question_id, attempt_id) if graded else None)
            response = result.get("response")
            conn.execute(
                """
                INSERT INTO question_answers (attempt_id, question_id, response_json, grading_status, verdict, is_correct,
                                              earned, max_points, feedback_json, is_first, answered_at, graded_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now(), CASE WHEN %s THEN now() END)
                ON CONFLICT (attempt_id, question_id) DO UPDATE SET
                    response_json = COALESCE(EXCLUDED.response_json, question_answers.response_json),
                    grading_status = EXCLUDED.grading_status, verdict = EXCLUDED.verdict,
                    is_correct = EXCLUDED.is_correct, earned = EXCLUDED.earned, max_points = EXCLUDED.max_points,
                    feedback_json = EXCLUDED.feedback_json,
                    is_first = COALESCE(question_answers.is_first, EXCLUDED.is_first),
                    graded_at = EXCLUDED.graded_at
                """,
                (attempt_id, question_id, _dump(response) if response is not None else None, result["grading_status"],
                 result.get("verdict") if graded else None, result.get("is_correct") if graded else None,
                 result.get("earned") if graded else None, result.get("max_points"),
                 _dump(result.get("feedback")) if result.get("feedback") is not None else None,
                 first, graded))
            if graded:
                _update_review(conn, user_id, question_id, result, attempt_kind)
        return True
    finally:
        conn.close()


def _update_review(conn, user_id, question_id, result, attempt_kind):
    if not result.get("is_correct"):
        conn.execute(
            """
            INSERT INTO question_reviews (user_id, question_id, last_answer_json)
            VALUES (%s, %s, %s)
            ON CONFLICT (user_id, question_id) DO UPDATE SET
                wrong_count = question_reviews.wrong_count + 1, last_wrong_at = now(),
                last_answer_json = EXCLUDED.last_answer_json, status = 'pending'
            """,
            (user_id, question_id, _dump(result.get("response"))))
    elif attempt_kind in ("review", "retry_wrong"):
        # 복습에서 맞혀도 오답 이력은 지우지 않고 상태만 바꿉니다(미복습 → 복습 중).
        conn.execute(
            """
            UPDATE question_reviews SET review_correct = review_correct + 1, last_reviewed_at = now(),
                   status = CASE WHEN status = 'pending' THEN 'reviewing' ELSE status END
            WHERE user_id = %s AND question_id = %s
            """, (user_id, question_id))


def finalize_attempt(attempt_id, user_id, auto=False, db_path=db.DB_PATH):
    """응시를 제출 상태로 바꿉니다. 이미 제출된 응시면 False (두 번 제출 방지)."""
    conn = db.get_connection(db_path)
    try:
        with conn:
            row = conn.execute(
                """
                UPDATE question_attempts SET status = 'grading', auto_submitted = %s,
                       submitted_at = CASE WHEN expires_at IS NOT NULL THEN LEAST(now(), expires_at) ELSE now() END
                WHERE id = %s AND user_id = %s AND status = 'in_progress' RETURNING id
                """, (auto, attempt_id, user_id)).fetchone()
        return row is not None
    finally:
        conn.close()


def complete_attempt(attempt_id, user_id, earned, maximum, still_pending, db_path=db.DB_PATH):
    conn = db.get_connection(db_path)
    try:
        with conn:
            conn.execute("UPDATE question_attempts SET status = %s, score_earned = %s, score_max = %s "
                         "WHERE id = %s AND user_id = %s AND status <> 'in_progress'",
                         ("grading" if still_pending else "graded", earned, maximum, attempt_id, user_id))
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 오답노트
# ---------------------------------------------------------------------------

def list_reviews(user_id, db_path=db.DB_PATH):
    conn = db.get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT r.id AS review_id, r.question_id, r.wrong_count, r.first_wrong_at, r.last_wrong_at, r.last_answer_json,
                   r.status, r.memo, r.review_correct, r.last_reviewed_at,
                   (SELECT MAX(qa.answered_at) FROM question_answers qa JOIN question_attempts a ON a.id = qa.attempt_id
                    WHERE a.user_id = r.user_id AND qa.question_id = r.question_id) AS last_solved_at
            FROM question_reviews r
            JOIN questions q ON q.id = r.question_id
            JOIN question_sets s ON s.id = q.question_set_id AND s.user_id = r.user_id
            WHERE r.user_id = %s
            ORDER BY r.last_wrong_at DESC
            """, (user_id,)).fetchall()
        result = []
        for r in rows:
            item = dict(r)
            item["last_answer"] = _load(item.pop("last_answer_json"))
            result.append(item)
        return result
    finally:
        conn.close()


def update_review(review_id, user_id, status=None, memo=None, db_path=db.DB_PATH):
    sets, values = [], []
    if status is not None:
        sets.append("status = %s")
        values.append(status)
    if memo is not None:
        sets.append("memo = %s")
        values.append(memo or None)
    if not sets:
        return False
    conn = db.get_connection(db_path)
    try:
        with conn:
            cur = conn.execute(f"UPDATE question_reviews SET {', '.join(sets)} WHERE id = %s AND user_id = %s",
                               (*values, review_id, user_id))
        return cur.rowcount > 0
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# AI 추가 질문 대화
# ---------------------------------------------------------------------------

def add_chat(user_id, question_id, role, content, sources=None, db_path=db.DB_PATH):
    conn = db.get_connection(db_path)
    try:
        with conn:
            conn.execute("INSERT INTO question_chat_messages (user_id, question_id, role, content, sources_json) "
                         "VALUES (%s, %s, %s, %s, %s)",
                         (user_id, question_id, role, content, _dump(sources) if sources is not None else None))
    finally:
        conn.close()


def list_chat(user_id, question_id, db_path=db.DB_PATH):
    conn = db.get_connection(db_path)
    try:
        rows = conn.execute("SELECT role, content, sources_json, created_at FROM question_chat_messages "
                            "WHERE user_id = %s AND question_id = %s ORDER BY id", (user_id, question_id)).fetchall()
        return [dict(r, sources=_load(r["sources_json"], [])) for r in rows]
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 통계 (모두 실제 응시 기록에서 계산, LLM 사용 안 함)
# ---------------------------------------------------------------------------

def stats_rows(user_id, db_path=db.DB_PATH):
    """채점된 답안 행: 통계 계산의 원천 데이터."""
    conn = db.get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT qa.question_id, qa.attempt_id, qa.verdict, qa.is_correct, qa.earned, qa.max_points, qa.is_first,
                   qa.time_spent_sec, COALESCE(qa.graded_at, qa.answered_at) AS answered_at,
                   q.question_type, q.difficulty, a.kind, a.mode,
                   (SELECT m.concept_id FROM question_concept_map m WHERE m.question_id = q.id ORDER BY m.concept_id LIMIT 1) AS concept_id
            FROM question_answers qa
            JOIN question_attempts a ON a.id = qa.attempt_id AND a.user_id = %s
            JOIN questions q ON q.id = qa.question_id
            WHERE qa.grading_status = 'graded'
            """, (user_id,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def stats_summary(user_id, db_path=db.DB_PATH):
    conn = db.get_connection(db_path)
    try:
        row = conn.execute(
            """
            SELECT
              (SELECT COUNT(*) FROM question_sets WHERE user_id = %(u)s) AS set_count,
              (SELECT COUNT(*) FROM question_attempts WHERE user_id = %(u)s AND status = 'graded') AS finished_attempts,
              (SELECT AVG(score_earned * 100 / score_max) FROM question_attempts
                 WHERE user_id = %(u)s AND status = 'graded' AND score_max > 0) AS avg_score,
              (SELECT COUNT(*) FROM question_reviews r JOIN questions q ON q.id = r.question_id
                 JOIN question_sets s ON s.id = q.question_set_id AND s.user_id = r.user_id WHERE r.user_id = %(u)s) AS review_count,
              (SELECT COUNT(*) FROM question_reviews r JOIN questions q ON q.id = r.question_id
                 JOIN question_sets s ON s.id = q.question_set_id AND s.user_id = r.user_id
                 WHERE r.user_id = %(u)s AND r.status = 'done') AS review_done
            """, {"u": user_id}).fetchone()
        result = dict(row)
        result["avg_score"] = float(result["avg_score"]) if result["avg_score"] is not None else None
        return result
    finally:
        conn.close()


def concept_rows(user_id, db_path=db.DB_PATH):
    """개념별 출제 횟수와 최근 학습 일시."""
    conn = db.get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT c.id, c.name, COUNT(DISTINCT m.question_id) AS question_count,
                   MAX(q.difficulty) FILTER (WHERE q.difficulty = 'hard') AS has_hard,
                   array_agg(DISTINCT q.difficulty) AS difficulties
            FROM question_concepts c
            JOIN question_concept_map m ON m.concept_id = c.id
            JOIN questions q ON q.id = m.question_id
            JOIN question_sets s ON s.id = q.question_set_id AND s.user_id = c.user_id
            WHERE c.user_id = %s
            GROUP BY c.id, c.name
            """, (user_id,)).fetchall()
        return {r["id"]: dict(r) for r in rows}
    finally:
        conn.close()
