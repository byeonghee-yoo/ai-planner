"""AI 과제 플래너 - PostgreSQL 데이터베이스 모듈.

ORM 없이 psycopg(PostgreSQL 드라이버)로 SQL을 직접 실행합니다.
연결 정보는 코드에 적지 않고 환경 변수(.env)에서 읽습니다.
- DATABASE_URL    : postgresql://사용자:비밀번호@호스트:5432/DB이름  (로컬 PostgreSQL, AWS RDS 모두 같은 형식)
- DB_SSLMODE      : TLS 방식. 로컬은 비워 두거나 disable/prefer, AWS RDS는 verify-full
- DB_SSLROOTCERT  : verify-full일 때 쓸 AWS 인증서 번들 경로 (예: instance/certs/global-bundle.pem)
- DB_TIMEZONE     : 작성 시각(created_at)을 기록할 시간대 (기본 Asia/Seoul)

직접 실행하면 연결과 TLS 상태를 확인하고, 빈 데이터베이스에 테이블을 만듭니다.
CREATE TABLE IF NOT EXISTS만 쓰므로 여러 번 실행해도 기존 데이터는 지워지지 않습니다.
    python db.py
로그인 기능 이전의 데이터를 내 계정에 연결하려면: python db.py claim 아이디
"""

import os
import sys

import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import dict_row
from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
INSTANCE_DIR = os.path.join(BASE_DIR, "instance")
# python db.py 처럼 단독 실행할 때도 .env를 읽습니다. (app.py에서는 이미 읽은 값을 그대로 씁니다.)
load_dotenv(os.path.join(BASE_DIR, ".env"))

# 다른 모듈과 함수들은 기존처럼 db_path 인자로 연결 정보를 넘깁니다. 이제 그 값은 파일 경로가 아니라 DATABASE_URL입니다.
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
# 연결 정보를 URL 대신 값별로 적을 수도 있습니다. DB_HOST가 있으면 이쪽을 씁니다(비밀번호는 PGPASSWORD).
#   DB_HOST=<RDS 엔드포인트만>  DB_PORT=5432  DB_NAME=ai_planner  DB_USER=postgres
DB_HOST = os.environ.get("DB_HOST", "").strip()
if DB_HOST:
    DATABASE_URL = make_conninfo(
        host=DB_HOST,
        port=os.environ.get("DB_PORT", "").strip() or "5432",
        dbname=os.environ.get("DB_NAME", "").strip() or "ai_planner",
        user=os.environ.get("DB_USER", "").strip() or None,
    )
DB_PATH = DATABASE_URL
SSLMODE = os.environ.get("DB_SSLMODE", "").strip()
SSLROOTCERT = os.environ.get("DB_SSLROOTCERT", "").strip()
TIMEZONE = os.environ.get("DB_TIMEZONE", "").strip() or "Asia/Seoul"

# 중복 아이디 등 제약 조건 위반. app.py는 이 이름으로 잡습니다.
IntegrityError = psycopg.IntegrityError

# 기존 SQLite의 datetime('now', 'localtime')과 같은 'YYYY-MM-DD HH:MM:SS' 문자열을 만듭니다.
# 화면과 정렬 코드가 이 형식을 그대로 쓰므로 날짜·시각 열은 TEXT로 유지합니다.
NOW = "to_char(LOCALTIMESTAMP, 'YYYY-MM-DD HH24:MI:SS')"

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS users (
    id            BIGSERIAL PRIMARY KEY,
    username      TEXT    NOT NULL UNIQUE,              -- 아이디 또는 이메일 (app.py가 소문자로 맞춰 저장)
    password_hash TEXT    NOT NULL,                     -- 비밀번호 원문이 아닌 해시만 저장
    created_at    TEXT    NOT NULL DEFAULT {NOW}
);
-- 대소문자만 다른 아이디도 같은 계정으로 봅니다(기존 COLLATE NOCASE와 같은 효과).
CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username_lower ON users (lower(username));

-- 업로드한 문서(과제 PDF, 강의 자료). 나중에 커뮤니티 게시글(community)도 같은 표에서 유형으로 구분합니다.
CREATE TABLE IF NOT EXISTS documents (
    id          BIGSERIAL PRIMARY KEY,
    user_id     BIGINT  NOT NULL REFERENCES users(id),
    source_type TEXT    NOT NULL CHECK (source_type IN ('assignment', 'lecture', 'community')),
    title       TEXT    NOT NULL,
    filename    TEXT    NOT NULL,         -- 사용자가 올린 원래 파일 이름 (표시용)
    stored_path TEXT,                     -- instance/uploads 기준 상대 경로 (파일 자체는 DB에 넣지 않음). 수업 녹취록은 파일이 없어 NULL
    page_count  INTEGER NOT NULL,
    visibility  TEXT    NOT NULL DEFAULT 'private' CHECK (visibility IN ('private', 'public')),
    created_at  TEXT    NOT NULL DEFAULT {NOW}
);

CREATE TABLE IF NOT EXISTS assignments (
    id                BIGSERIAL PRIMARY KEY,
    title             TEXT    NOT NULL,
    original_text     TEXT,
    due_date          TEXT,               -- 'YYYY-MM-DD', 없으면 NULL
    submission_format TEXT,               -- 없으면 NULL
    created_at        TEXT    NOT NULL DEFAULT {NOW},
    updated_at        TEXT    NOT NULL DEFAULT {NOW},
    user_id           BIGINT  REFERENCES users(id),
    -- 과제 PDF로 만든 과제는 원본 문서를 가리킵니다. 문서를 지워도 과제와 할 일은 남습니다.
    document_id       BIGINT  REFERENCES documents(id)
);

-- AI 과제 분석 결과도 이 표에 범주(category)와 근거 페이지(page_number)를 붙여 저장합니다.
CREATE TABLE IF NOT EXISTS requirements (
    id               BIGSERIAL PRIMARY KEY,
    assignment_id    BIGINT  NOT NULL REFERENCES assignments(id) ON DELETE CASCADE,
    requirement_text TEXT    NOT NULL,
    evidence_quote   TEXT,                -- 원문 근거 문장, 없으면 NULL
    is_confirmed     INTEGER NOT NULL DEFAULT 0 CHECK (is_confirmed IN (0, 1)),
    category         TEXT,
    page_number      INTEGER
);

CREATE TABLE IF NOT EXISTS todos (
    id            BIGSERIAL PRIMARY KEY,
    assignment_id BIGINT  NOT NULL REFERENCES assignments(id) ON DELETE CASCADE,
    title         TEXT    NOT NULL,
    planned_date  TEXT,                   -- 'YYYY-MM-DD', 없으면 NULL
    is_completed  INTEGER NOT NULL DEFAULT 0 CHECK (is_completed IN (0, 1)),
    created_at    TEXT    NOT NULL DEFAULT {NOW},
    user_id       BIGINT  REFERENCES users(id)
);

-- 문서의 페이지별 텍스트. 답변 출처에 페이지 번호를 표시하려고 페이지 단위로 저장합니다.
CREATE TABLE IF NOT EXISTS document_pages (
    id          BIGSERIAL PRIMARY KEY,
    document_id BIGINT  NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page_number INTEGER NOT NULL,         -- 1부터 시작 (Word 문서는 구역 번호)
    text        TEXT    NOT NULL,
    label       TEXT,                     -- Word 문서의 위치 표시(제목 경로, 문단 위치). PDF는 NULL
    start_sec   DOUBLE PRECISION,         -- 수업 녹취록 구간의 시작·끝(초). PDF와 Word는 NULL
    end_sec     DOUBLE PRECISION,
    UNIQUE (document_id, page_number)
);

-- RAG 검색용 조각. 조각은 한 페이지 안에서만 만들어 정확한 페이지 번호를 가집니다.
-- 문서를 지우면 조각도 함께 지워져 검색에서 바로 빠집니다.
CREATE TABLE IF NOT EXISTS chunks (
    id          BIGSERIAL PRIMARY KEY,
    document_id BIGINT  NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page_number INTEGER NOT NULL,
    chunk_index INTEGER NOT NULL,
    text        TEXT    NOT NULL,
    embedding   BYTEA   NOT NULL,         -- float32 벡터
    model       TEXT    NOT NULL          -- 임베딩 모델 이름 (모델이 바뀌면 다시 처리)
);

-- AI 학습 가이드. 과제마다 가장 최근 것 하나만 저장합니다.
CREATE TABLE IF NOT EXISTS tutor_reports (
    id            BIGSERIAL PRIMARY KEY,
    assignment_id BIGINT  NOT NULL UNIQUE REFERENCES assignments(id) ON DELETE CASCADE,
    user_id       BIGINT  NOT NULL REFERENCES users(id),
    content_json  TEXT    NOT NULL,
    created_at    TEXT    NOT NULL DEFAULT {NOW}
);

-- 과제별 추가 질문 대화. 작성한 사용자 본인만 조회합니다.
CREATE TABLE IF NOT EXISTS chat_messages (
    id            BIGSERIAL PRIMARY KEY,
    assignment_id BIGINT  NOT NULL REFERENCES assignments(id) ON DELETE CASCADE,
    user_id       BIGINT  NOT NULL REFERENCES users(id),
    role          TEXT    NOT NULL CHECK (role IN ('user', 'assistant')),
    content       TEXT    NOT NULL,
    sources_json  TEXT,                   -- 답변에 쓴 출처 목록 (JSON)
    created_at    TEXT    NOT NULL DEFAULT {NOW}
);

-- 이해도 확인 문제. 학습 가이드를 다시 만들면 이전 문제는 지우지 않고 active=0으로 보관해 풀이 기록을 남깁니다.
CREATE TABLE IF NOT EXISTS quiz_items (
    id            BIGSERIAL PRIMARY KEY,
    assignment_id BIGINT  NOT NULL REFERENCES assignments(id) ON DELETE CASCADE,
    user_id       BIGINT  NOT NULL REFERENCES users(id),
    concept       TEXT,                   -- 연결된 배경지식(개념) 이름
    question      TEXT    NOT NULL,
    answer_key    TEXT    NOT NULL,       -- 모범 답
    key_points    TEXT    NOT NULL DEFAULT '[]',  -- 채점 핵심 포인트 (JSON 목록)
    sources_json  TEXT    NOT NULL DEFAULT '[]',  -- 근거 자료 위치 (문서, 페이지)
    active        INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    created_at    TEXT    NOT NULL DEFAULT {NOW}
);

-- 문제 풀이 기록. 푼 사용자 본인만 조회합니다.
CREATE TABLE IF NOT EXISTS quiz_attempts (
    id            BIGSERIAL PRIMARY KEY,
    quiz_item_id  BIGINT  NOT NULL REFERENCES quiz_items(id) ON DELETE CASCADE,
    user_id       BIGINT  NOT NULL REFERENCES users(id),
    answer_text   TEXT    NOT NULL,
    verdict       TEXT    NOT NULL CHECK (verdict IN ('correct', 'partial', 'incorrect')),
    feedback      TEXT    NOT NULL,
    details_json  TEXT    NOT NULL DEFAULT '{{}}',  -- 빠진 포인트, 힌트, 다시 볼 페이지
    created_at    TEXT    NOT NULL DEFAULT {NOW}
);

-- 수업 녹음 노트. 녹취록·구간 타임스탬프(segments_json: 문장, 시작·종료 초)·요약(JSON)과 원본 오디오 위치를 사용자별로 저장합니다.
-- 원본 오디오 파일은 instance/uploads/<사용자 id>/audio/ 에 있고, 노트를 지우면 함께 지웁니다.
-- RAG 검색 조각(chunks)에는 넣지 않으므로 다른 사용자나 커뮤니티 검색에 포함되지 않습니다.
CREATE TABLE IF NOT EXISTS lecture_notes (
    id               BIGSERIAL PRIMARY KEY,
    user_id          BIGINT  NOT NULL REFERENCES users(id),
    title            TEXT    NOT NULL,
    filename         TEXT    NOT NULL,     -- 올린 음성 파일 이름 (표시용)
    transcript       TEXT    NOT NULL,
    summary_json     TEXT,                 -- 전체 요약, 핵심 내용, 주요 용어, 복습 질문. 없으면 NULL
    created_at       TEXT    NOT NULL DEFAULT {NOW},
    stored_path      TEXT,                 -- 원본 오디오 위치. 원본만 지우면 NULL
    segments_json    TEXT,
    transcribe_model TEXT,
    duration         DOUBLE PRECISION      -- 길이(초)
);

CREATE INDEX IF NOT EXISTS idx_lecture_notes_user ON lecture_notes(user_id);
CREATE INDEX IF NOT EXISTS idx_assignments_user_id ON assignments(user_id);
CREATE INDEX IF NOT EXISTS idx_assignments_document_id ON assignments(document_id);
CREATE INDEX IF NOT EXISTS idx_todos_user_id ON todos(user_id);
CREATE INDEX IF NOT EXISTS idx_quiz_items_assignment_user ON quiz_items(assignment_id, user_id);
CREATE INDEX IF NOT EXISTS idx_quiz_attempts_item_user ON quiz_attempts(quiz_item_id, user_id);
CREATE INDEX IF NOT EXISTS idx_chat_messages_assignment_user ON chat_messages(assignment_id, user_id);
CREATE INDEX IF NOT EXISTS idx_documents_user_type ON documents(user_id, source_type);
CREATE INDEX IF NOT EXISTS idx_chunks_document_id ON chunks(document_id);
CREATE INDEX IF NOT EXISTS idx_requirements_assignment_id ON requirements(assignment_id);
CREATE INDEX IF NOT EXISTS idx_todos_assignment_id ON todos(assignment_id);
"""

# 이미 만들어진 DB(AWS RDS 등)에 나중에 추가된 열을 붙이는 마이그레이션입니다. 모두 추가형이고 여러 번 실행해도 안전합니다.
# 수업 녹취록을 자료실(documents, source_type='lecture')에 등록하기 위한 변경:
# - documents.stored_path NULL 허용: 녹취록 자료는 원본 파일을 복제하지 않으므로 파일 경로가 없습니다.
# - documents.lecture_note_id: 어느 수업 노트의 녹취록인지. 노트를 지우면 녹취록 자료와 검색 조각도 함께 지워집니다(CASCADE).
#   부분 UNIQUE 인덱스로 같은 녹취록이 두 번 등록되지 않게 막습니다. PDF·Word 문서는 NULL입니다.
# - document_pages.start_sec, end_sec: 녹취록 구간의 재생 시각. 출처를 누르면 이 시점으로 이동합니다.
MIGRATIONS = """
ALTER TABLE documents ALTER COLUMN stored_path DROP NOT NULL;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS lecture_note_id BIGINT REFERENCES lecture_notes(id) ON DELETE CASCADE;
CREATE UNIQUE INDEX IF NOT EXISTS idx_documents_lecture_note ON documents(lecture_note_id) WHERE lecture_note_id IS NOT NULL;
ALTER TABLE document_pages ADD COLUMN IF NOT EXISTS start_sec DOUBLE PRECISION;
ALTER TABLE document_pages ADD COLUMN IF NOT EXISTS end_sec DOUBLE PRECISION;
"""

# 업로드한 과제를 대시보드 일정에 보여주기 위한 변경 (추가형, 여러 번 실행해도 안전):
# - assignments.is_completed: 과제 일정의 완료 여부. 일정용 행을 따로 만들지 않고 과제 행 자체가 일정 항목입니다(마감일은 due_date).
# - documents.content_hash: 과제 파일 내용의 SHA-256. 이 열이 생기기 전에 올린 문서는 NULL입니다.
# - idx_documents_assignment_hash: 같은 사용자가 같은 파일을 같은 제목으로 다시 올리면(재시도) 한 번만 저장합니다.
#   제목이 다르면 다른 과제로 보고 따로 저장합니다.
# - idx_assignments_document_unique: 문서 하나에 과제(일정)가 하나만 연결되게 막습니다.
SCHEDULE_MIGRATION = """
ALTER TABLE assignments ADD COLUMN IF NOT EXISTS is_completed INTEGER NOT NULL DEFAULT 0 CHECK (is_completed IN (0, 1));
ALTER TABLE documents ADD COLUMN IF NOT EXISTS content_hash TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS idx_documents_assignment_hash ON documents(user_id, content_hash, title)
    WHERE source_type = 'assignment' AND content_hash IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_assignments_document_unique ON assignments(document_id) WHERE document_id IS NOT NULL;
"""

# IF NOT EXISTS는 이름만 같으면 정의가 달라도 건너뜁니다. 그래서 실제 정의를 기대값과 비교합니다.
# status: ok(일치), missing(없음), mismatch(이름은 있지만 정의가 다름)
SCHEDULE_CHECK = """
WITH expected(object, kind, tbl, name, definition) AS (VALUES
    ('assignments.is_completed', 'column', 'assignments', 'is_completed',
     'type=integer; default=0; not_null=true; check=CHECK ((is_completed = ANY (ARRAY[0, 1])))'),
    ('documents.content_hash', 'column', 'documents', 'content_hash',
     'type=text; default=none; not_null=false; check=none'),
    ('idx_documents_assignment_hash', 'index', 'documents', 'idx_documents_assignment_hash',
     'CREATE UNIQUE INDEX idx_documents_assignment_hash ON public.documents USING btree (user_id, content_hash, title) '
     || 'WHERE ((source_type = ''assignment''::text) AND (content_hash IS NOT NULL)); valid=true'),
    ('idx_assignments_document_unique', 'index', 'assignments', 'idx_assignments_document_unique',
     'CREATE UNIQUE INDEX idx_assignments_document_unique ON public.assignments USING btree (document_id) '
     || 'WHERE (document_id IS NOT NULL); valid=true')
), actual AS (
    SELECT e.object, e.definition AS expected,
        CASE e.kind WHEN 'column' THEN (
            SELECT 'type=' || format_type(a.atttypid, a.atttypmod)
                || '; default=' || coalesce(pg_get_expr(d.adbin, d.adrelid), 'none')
                || '; not_null=' || a.attnotnull::text
                || '; check=' || coalesce((
                    SELECT string_agg(pg_get_constraintdef(k.oid), ' + ' ORDER BY k.conname) FROM pg_constraint AS k
                    WHERE k.conrelid = a.attrelid AND k.contype = 'c' AND a.attnum = ANY (k.conkey)), 'none')
            FROM pg_attribute AS a
            LEFT JOIN pg_attrdef AS d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
            WHERE a.attrelid = to_regclass('public.' || e.tbl) AND a.attname = e.name AND NOT a.attisdropped
        ) ELSE (
            SELECT coalesce(pg_get_indexdef(i.indexrelid) || '; valid=' || (i.indisvalid AND i.indisready)::text,
                            'not an index (relkind=' || c.relkind::text || ')')
            FROM pg_class AS c
            JOIN pg_namespace AS n ON n.oid = c.relnamespace AND n.nspname = 'public'
            LEFT JOIN pg_index AS i ON i.indexrelid = c.oid
            WHERE c.relname = e.name
        ) END AS actual
    FROM expected AS e
)
SELECT object, CASE WHEN actual IS NULL THEN 'missing' WHEN actual = expected THEN 'ok' ELSE 'mismatch' END AS status,
       expected, actual
FROM actual ORDER BY object
"""


class ConfigError(RuntimeError):
    """DB 연결 설정(.env)이 잘못됐을 때 사용자에게 보여줄 메시지와 함께 냅니다."""


def check_schedule_schema(conn, allow_missing=False):
    """일정 기능의 열과 인덱스가 기대한 정의와 같은지 확인하고, 다르면 차이를 적은 ConfigError를 냅니다."""
    rows = conn.execute(SCHEDULE_CHECK).fetchall()
    bad = [r for r in rows if r["status"] == "mismatch" or (r["status"] == "missing" and not allow_missing)]
    if bad:
        raise ConfigError("DB 구조가 기대한 정의와 달라서 변경을 모두 취소했어요.\n" + "\n".join(
            f"- {r['object']} ({r['status']})\n    기대: {r['expected']}\n    실제: {r['actual']}" for r in bad))
    return rows


def _connect_kwargs(db_path):
    """DATABASE_URL과 TLS 환경 변수로 psycopg 연결 인자를 만듭니다.

    - 로컬 PostgreSQL: DB_SSLMODE를 비워 두면 DATABASE_URL에 적은 설정(없으면 드라이버 기본값)을 씁니다.
    - AWS RDS(*.rds.amazonaws.com): 인증서와 호스트 이름을 검증하는 verify-full만 허용합니다.
      인증서 번들(DB_SSLROOTCERT)이 없으면 연결하지 않고 이유를 알려 줍니다.
    """
    if not db_path:
        raise ConfigError("DB_HOST(또는 DATABASE_URL)가 비어 있어요. .env에 postgresql://사용자:비밀번호@호스트:5432/DB이름 형식으로 적어 주세요.")
    try:
        params = conninfo_to_dict(db_path)
    except psycopg.ProgrammingError as error:
        raise ConfigError(f"DATABASE_URL 형식을 읽지 못했어요: {error}") from None
    if SSLMODE:
        params["sslmode"] = SSLMODE
    if SSLROOTCERT:
        cert = SSLROOTCERT if os.path.isabs(SSLROOTCERT) else os.path.join(BASE_DIR, SSLROOTCERT)
        params["sslrootcert"] = cert
    host = str(params.get("host", "")).lower()
    # 호스트 이름의 각 마디(점 사이)는 1~63자여야 합니다. "..."처럼 줄여 쓴 주소나 URL 전체가 들어가면 여기서 알려 줍니다.
    if host and not host.startswith("/") and any(not 0 < len(label) <= 63 for label in host.rstrip(".").split(".")):
        raise ConfigError(f"DB 호스트 이름이 올바르지 않아요: {host!r}. AWS 콘솔의 엔드포인트를 줄이지 않고 그대로 넣어 주세요.")
    if host.endswith(".rds.amazonaws.com"):
        if params.get("sslmode") != "verify-full":
            raise ConfigError("AWS RDS에 연결할 때는 .env에 DB_SSLMODE=verify-full을 설정해 주세요.")
        if not params.get("sslrootcert") or not os.path.isfile(params["sslrootcert"]):
            raise ConfigError("AWS 인증서 번들 파일을 찾지 못했어요. DB_SSLROOTCERT 경로를 확인해 주세요. "
                              "(예: instance/certs/global-bundle.pem)")
    # 작성 시각을 한국 시간 등 지정한 시간대로 기록합니다. (RDS 서버 기본 시간대는 UTC)
    params["options"] = (str(params.get("options", "")) + f" -c TimeZone={TIMEZONE}").strip()
    params.setdefault("connect_timeout", 10)
    return params


def get_connection(db_path=DB_PATH):
    """PostgreSQL 연결을 돌려줍니다. 행은 {"열 이름": 값} 딕셔너리로 받습니다.

    PostgreSQL은 외래 키 검사가 항상 켜져 있으므로 ON DELETE CASCADE가 그대로 동작합니다.
    `with conn:` 블록은 끝날 때 커밋(오류면 되돌림)하고 연결을 닫습니다.
    """
    return psycopg.connect(**_connect_kwargs(db_path), row_factory=dict_row)


def init_db(db_path=DB_PATH):
    """테이블이 없으면 만듭니다. 기존 테이블과 데이터는 지우거나 바꾸지 않습니다.

    연결 정보(서버 버전, TLS 사용 여부)를 딕셔너리로 돌려줍니다.
    """
    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute(SCHEMA)
            conn.execute(MIGRATIONS)
            # 같은 이름이 다른 정의로 이미 있으면 중단하고, 적용한 뒤에도 실제 정의를 확인합니다.
            # 여기서 오류가 나면 이 트랜잭션의 변경은 모두 되돌려집니다.
            check_schedule_schema(conn, allow_missing=True)
            conn.execute(SCHEDULE_MIGRATION)
            check_schedule_schema(conn)
            info = conn.execute("SELECT current_database() AS database, current_user AS db_user, "
                                "version() AS version").fetchone()
            ssl = conn.execute("SELECT ssl, version AS tls_version FROM pg_stat_ssl WHERE pid = pg_backend_pid()"
                               ).fetchone() or {"ssl": None, "tls_version": None}
            info.update(ssl)
            info["tables"] = conn.execute(
                "SELECT count(*) AS n FROM information_schema.tables WHERE table_schema = 'public'").fetchone()["n"]
        return info
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# users(사용자 계정) 함수
# ---------------------------------------------------------------------------

def add_user(username, password_hash, db_path=DB_PATH):
    """계정을 만들고 id를 돌려줍니다. 이미 있는 아이디면 db.IntegrityError가 납니다."""
    conn = get_connection(db_path)
    try:
        cursor = conn.execute(
            "INSERT INTO users (username, password_hash) VALUES (%s, %s) RETURNING id",
            (username, password_hash),
        )
        conn.commit()
        return cursor.fetchone()["id"]
    finally:
        conn.close()


def get_user_by_username(username, db_path=DB_PATH):
    """아이디로 계정을 찾습니다. 없으면 None입니다."""
    conn = get_connection(db_path)
    try:
        row = conn.execute("SELECT * FROM users WHERE username = %s", (username,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def get_user(user_id, db_path=DB_PATH):
    """id로 계정을 찾습니다. 없으면 None입니다."""
    conn = get_connection(db_path)
    try:
        row = conn.execute("SELECT * FROM users WHERE id = %s", (user_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def claim_unowned_data(username, db_path=DB_PATH):
    """소유자가 없는 기존 과제와 할 일을 한 계정에 연결하고, 바뀐 개수를 돌려줍니다.

    계정이 없으면 ValueError를 냅니다.
    """
    conn = get_connection(db_path)
    try:
        user = conn.execute("SELECT id FROM users WHERE username = %s", (username,)).fetchone()
        if user is None:
            raise ValueError(f"계정을 찾을 수 없습니다: {username}")
        counts = [
            conn.execute(f"UPDATE {table} SET user_id = %s WHERE user_id IS NULL", (user["id"],)).rowcount
            for table in ("assignments", "todos")
        ]
        conn.commit()
        return tuple(counts)
    finally:
        conn.close()


def add_assignment(title, original_text=None, due_date=None, submission_format=None, db_path=DB_PATH, user_id=None):
    """assignments 테이블에 과제를 새로 저장하고, 새 과제의 id를 돌려줍니다.

    - title(과제명)은 필수입니다. 비어 있으면 ValueError를 냅니다.
    - 나머지 값은 비어 있으면 NULL로 저장합니다.
    - 사용자 입력은 SQL 문자열에 직접 붙이지 않고 %s 자리표시자로 넘깁니다(SQL 인젝션 방지).
    """
    if title is None or not str(title).strip():
        raise ValueError("과제명(title)은 비어 있을 수 없습니다.")

    def empty_to_none(value):
        if value is None:
            return None
        value = str(value).strip()
        return value or None

    conn = get_connection(db_path)
    try:
        cursor = conn.execute(
            """
            INSERT INTO assignments (title, original_text, due_date, submission_format, user_id)
            VALUES (%s, %s, %s, %s, %s)
            RETURNING id
            """,
            (
                str(title).strip(),
                empty_to_none(original_text),
                empty_to_none(due_date),
                empty_to_none(submission_format),
                user_id,
            ),
        )
        conn.commit()
        return cursor.fetchone()["id"]
    finally:
        conn.close()


def list_assignments(user_id, db_path=DB_PATH):
    """한 사용자의 과제 목록을 최근에 만든 순서로 돌려줍니다.

    각 과제는 {"id": 1, "title": "...", ...} 형태의 딕셔너리입니다.
    """
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT id, title, original_text, due_date, submission_format, created_at, updated_at
            FROM assignments
            WHERE user_id = %s
            ORDER BY created_at DESC, id DESC
            """,
            (user_id,),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def _optional_text(value):
    """비어 있는 선택 입력값(None, 빈 문자열, 공백)을 None(NULL)으로 바꿉니다."""
    if value is None:
        return None
    value = str(value).strip()
    return value or None


# ---------------------------------------------------------------------------
# requirements(과제의 필수 요구사항) 함수
# ---------------------------------------------------------------------------

def add_requirement(assignment_id, requirement_text, evidence_quote=None, is_confirmed=False, db_path=DB_PATH):
    """과제에 요구사항을 하나 추가하고, 새 요구사항의 id를 돌려줍니다.

    - requirement_text가 비어 있으면 ValueError를 냅니다.
    - assignment_id에 해당하는 과제가 없으면 외래 키 검사 때문에 db.IntegrityError가 납니다.
    - is_confirmed는 True/False를 받아 DB에는 1/0으로 저장합니다.
    """
    if requirement_text is None or not str(requirement_text).strip():
        raise ValueError("요구사항 내용(requirement_text)은 비어 있을 수 없습니다.")

    conn = get_connection(db_path)
    try:
        cursor = conn.execute(
            """
            INSERT INTO requirements (assignment_id, requirement_text, evidence_quote, is_confirmed)
            VALUES (%s, %s, %s, %s)
            RETURNING id
            """,
            (
                assignment_id,
                str(requirement_text).strip(),
                _optional_text(evidence_quote),
                1 if is_confirmed else 0,
            ),
        )
        conn.commit()
        return cursor.fetchone()["id"]
    finally:
        conn.close()


def list_requirements(assignment_id, db_path=DB_PATH):
    """한 과제의 요구사항 목록을 추가한 순서대로 돌려줍니다.

    각 요구사항은 {"id": 1, "assignment_id": 1, "requirement_text": "...", ...} 형태의 딕셔너리입니다.
    과제가 없거나 요구사항이 없으면 빈 리스트 []를 돌려줍니다.
    """
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT id, assignment_id, requirement_text, evidence_quote, is_confirmed
            FROM requirements
            WHERE assignment_id = %s
            ORDER BY id
            """,
            (assignment_id,),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def set_requirement_confirmed(requirement_id, is_confirmed, db_path=DB_PATH):
    """요구사항의 확인 여부를 바꿉니다.

    바꾼 요구사항이 있으면 True, 해당 id가 없으면 False를 돌려줍니다.
    """
    conn = get_connection(db_path)
    try:
        cursor = conn.execute(
            "UPDATE requirements SET is_confirmed = %s WHERE id = %s",
            (1 if is_confirmed else 0, requirement_id),
        )
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# todos(과제별 할 일) 함수
# ---------------------------------------------------------------------------

def add_todo(assignment_id, title, user_id, planned_date=None, db_path=DB_PATH):
    """사용자 자신의 과제에 할 일을 하나 추가하고, 새 할 일의 id를 돌려줍니다.

    - title이 비어 있으면 ValueError를 냅니다.
    - planned_date는 'YYYY-MM-DD' 형식 문자열을 권장하며, 비어 있으면 NULL로 저장합니다.
    - 과제가 없거나 다른 사용자의 과제면 LookupError가 납니다.
    """
    if title is None or not str(title).strip():
        raise ValueError("할 일 이름(title)은 비어 있을 수 없습니다.")

    conn = get_connection(db_path)
    try:
        cursor = conn.execute(
            """
            INSERT INTO todos (assignment_id, title, planned_date, user_id)
            SELECT id, %s, %s, user_id FROM assignments WHERE id = %s AND user_id = %s
            RETURNING id
            """,
            (str(title).strip(), _optional_text(planned_date), assignment_id, user_id),
        )
        row = cursor.fetchone()
        if row is None:
            raise LookupError("과제를 찾을 수 없습니다.")
        conn.commit()
        return row["id"]
    finally:
        conn.close()


def list_todos(assignment_id, user_id, db_path=DB_PATH):
    """한 과제에 있는 사용자 자신의 할 일 목록을 돌려줍니다.

    예정일이 빠른 순서로 정렬하고, 예정일이 없는 할 일은 맨 뒤에 둡니다.
    할 일이 없으면 빈 리스트 []를 돌려줍니다.
    """
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT id, assignment_id, title, planned_date, is_completed, created_at
            FROM todos
            WHERE assignment_id = %s AND user_id = %s
            ORDER BY planned_date IS NULL, planned_date, id
            """,
            (assignment_id, user_id),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def set_todo_completed(todo_id, is_completed, user_id, db_path=DB_PATH):
    """사용자 자신의 할 일의 완료 여부를 바꿉니다.

    바꾼 할 일이 있으면 True, 없거나 다른 사용자의 것이면 False를 돌려줍니다.
    """
    conn = get_connection(db_path)
    try:
        cursor = conn.execute(
            "UPDATE todos SET is_completed = %s WHERE id = %s AND user_id = %s",
            (1 if is_completed else 0, todo_id, user_id),
        )
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


def list_all_todos(user_id, db_path=DB_PATH):
    """한 사용자의 모든 과제의 할 일을 과제명(assignment_title)과 함께 돌려줍니다.

    정렬은 list_todos와 같습니다(예정일이 빠른 순, 예정일이 없으면 맨 뒤).
    """
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT t.id, t.assignment_id, a.title AS assignment_title,
                   t.title, t.planned_date, t.is_completed, t.created_at
            FROM todos AS t
            JOIN assignments AS a ON a.id = t.assignment_id
            WHERE t.user_id = %s
            ORDER BY t.planned_date IS NULL, t.planned_date, t.id
            """,
            (user_id,),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def delete_todo(todo_id, user_id, db_path=DB_PATH):
    """사용자 자신의 할 일을 하나 삭제합니다.

    삭제했으면 True, 없거나 다른 사용자의 것이면 False를 돌려줍니다.
    """
    conn = get_connection(db_path)
    try:
        cursor = conn.execute("DELETE FROM todos WHERE id = %s AND user_id = %s", (todo_id, user_id))
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 대시보드 일정: 직접 추가한 할 일(todos) + 업로드한 과제(assignments)
# ---------------------------------------------------------------------------

def list_schedule(user_id, db_path=DB_PATH):
    """할 일과 업로드한 과제를 한 목록으로 돌려줍니다(날짜가 빠른 순, 날짜가 없으면 맨 뒤).

    kind가 'todo'면 id는 todos.id, 'assignment'면 assignments.id입니다.
    과제는 업로드한 파일(document_id)이 있는 것만 넣습니다. 할 일을 추가하며 이름만 만든 과제는
    그 할 일이 이미 목록에 있으므로 따로 보여주지 않습니다.
    """
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT 'todo' AS kind, t.id, t.title, a.title AS assignment_title, t.planned_date AS date,
                   t.is_completed, NULL::BIGINT AS document_id
            FROM todos AS t
            JOIN assignments AS a ON a.id = t.assignment_id
            WHERE t.user_id = %s
            UNION ALL
            SELECT 'assignment', a.id, a.title, NULL, a.due_date, a.is_completed, a.document_id
            FROM assignments AS a
            WHERE a.user_id = %s AND a.document_id IS NOT NULL
            ORDER BY date NULLS LAST, kind, id
            """,
            (user_id, user_id),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def set_assignment_completed(assignment_id, is_completed, user_id, db_path=DB_PATH):
    """사용자 자신의 과제 일정의 완료 여부만 바꿉니다. 파일과 튜터 자료는 그대로입니다.

    바꿨으면 True, 없거나 다른 사용자의 것이면 False를 돌려줍니다.
    """
    conn = get_connection(db_path)
    try:
        cursor = conn.execute(
            "UPDATE assignments SET is_completed = %s, updated_at = " + NOW + " WHERE id = %s AND user_id = %s",
            (1 if is_completed else 0, assignment_id, user_id),
        )
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


def set_assignment_due_date(assignment_id, due_date, user_id, db_path=DB_PATH):
    """사용자 자신의 과제 마감기한('YYYY-MM-DD' 또는 None)을 바꿉니다. 바꿨으면 True입니다."""
    conn = get_connection(db_path)
    try:
        cursor = conn.execute(
            "UPDATE assignments SET due_date = %s, updated_at = " + NOW + " WHERE id = %s AND user_id = %s",
            (_optional_text(due_date), assignment_id, user_id),
        )
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# documents(업로드 문서)와 document_pages(페이지별 텍스트) 함수
# ---------------------------------------------------------------------------

def _page_rows(document_id, pages, labels, times=None):
    labels = labels or [None] * len(pages)
    times = times or [(None, None)] * len(pages)
    return [(document_id, number, text, label, start, end)
            for number, (text, label, (start, end)) in enumerate(zip(pages, labels, times), start=1)]


_INSERT_PAGES = ("INSERT INTO document_pages (document_id, page_number, text, label, start_sec, end_sec) "
                 "VALUES (%s, %s, %s, %s, %s, %s)")


def add_document(user_id, source_type, title, filename, stored_path, pages, db_path=DB_PATH, labels=None,
                 due_date=None, content_hash=None):
    """문서와 페이지별 텍스트를 한 번에 저장하고 문서 id를 돌려줍니다.

    labels는 Word 문서의 구역별 위치 표시 리스트입니다. PDF는 None입니다.

    source_type이 'assignment'이면 같은 제목의 과제(assignments)도 만들어
    기존 할 일 기능에서 이 과제를 고를 수 있게 합니다. 중간에 실패하면 아무것도 저장하지 않습니다.
    due_date(마감기한)는 과제에만 저장합니다. content_hash와 제목이 같은 과제를 이 사용자가 이미 올렸으면
    아무것도 저장하지 않고 None을 돌려줍니다(고유 인덱스로 막으므로 동시에 올려도 한 번만 저장).
    """
    conn = get_connection(db_path)
    try:
        with conn:
            row = conn.execute(
                """
                INSERT INTO documents (user_id, source_type, title, filename, stored_path, page_count, content_hash)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (user_id, content_hash, title) WHERE source_type = 'assignment' AND content_hash IS NOT NULL
                DO NOTHING
                RETURNING id
                """,
                (user_id, source_type, title, filename, stored_path, len(pages), content_hash),
            ).fetchone()
            if row is None:
                return None
            document_id = row["id"]
            conn.cursor().executemany(_INSERT_PAGES, _page_rows(document_id, pages, labels))
            if source_type == "assignment":
                conn.execute(
                    "INSERT INTO assignments (title, original_text, user_id, document_id, due_date) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    (title, "\n\n".join(pages), user_id, document_id, _optional_text(due_date)),
                )
        return document_id
    finally:
        conn.close()


def list_assignment_files(user_id, db_path=DB_PATH):
    """사용자 자신의 과제 파일의 id, 제목, 저장 위치, 내용 해시(예전 문서는 NULL)를 돌려줍니다. 중복 업로드 확인용입니다."""
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT id, title, stored_path, content_hash FROM documents "
            "WHERE user_id = %s AND source_type = 'assignment' ORDER BY id",
            (user_id,),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def list_documents(user_id, source_type, db_path=DB_PATH):
    """한 사용자가 올린 특정 유형의 문서 목록을 최근 순서로 돌려줍니다.

    과제 파일에는 마감기한(due_date)과 완료 여부(is_completed)가 함께 옵니다. 강의 자료는 둘 다 None입니다.
    """
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT d.id, d.source_type, d.title, d.filename, d.page_count, d.visibility, d.created_at,
                   d.lecture_note_id, a.due_date, a.is_completed,
                   (SELECT COUNT(*) FROM chunks WHERE chunks.document_id = d.id) AS chunk_count
            FROM documents AS d
            LEFT JOIN assignments AS a ON a.document_id = d.id
            WHERE d.user_id = %s AND d.source_type = %s
            ORDER BY d.created_at DESC, d.id DESC
            """,
            (user_id, source_type),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def get_document(document_id, user_id, db_path=DB_PATH):
    """사용자 자신의 문서와 페이지 목록을 돌려줍니다. 없거나 다른 사용자의 것이면 None입니다."""
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT d.*, a.due_date FROM documents AS d LEFT JOIN assignments AS a ON a.document_id = d.id "
            "WHERE d.id = %s AND d.user_id = %s", (document_id, user_id)
        ).fetchone()
        if row is None:
            return None
        document = dict(row)
        document["chunk_count"] = conn.execute(
            "SELECT COUNT(*) AS n FROM chunks WHERE document_id = %s", (document_id,)
        ).fetchone()["n"]
        document["pages"] = [
            dict(page)
            for page in conn.execute(
                "SELECT page_number, text, label, start_sec, end_sec FROM document_pages "
                "WHERE document_id = %s ORDER BY page_number",
                (document_id,),
            )
        ]
        return document
    finally:
        conn.close()


def delete_document(document_id, user_id, db_path=DB_PATH):
    """사용자 자신의 문서와 페이지 텍스트를 지우고, 문서 정보(dict)를 돌려줍니다.

    없거나 다른 사용자의 것이면 None입니다. 이 문서로 만든 과제와 할 일은 지우지 않습니다.
    """
    conn = get_connection(db_path)
    try:
        with conn:
            row = conn.execute(
                "SELECT id, source_type, stored_path, lecture_note_id FROM documents WHERE id = %s AND user_id = %s",
                (document_id, user_id),
            ).fetchone()
            if row is None:
                return None
            conn.execute("UPDATE assignments SET document_id = NULL WHERE document_id = %s", (document_id,))
            conn.execute("DELETE FROM documents WHERE id = %s", (document_id,))
        return dict(row)
    finally:
        conn.close()


def replace_pages(document_id, pages, db_path=DB_PATH, labels=None, times=None):
    """원본 파일(PDF, Word)에서 다시 뽑은 페이지 텍스트로 바꿉니다. 과제 PDF면 과제 원문(original_text)도 바꿉니다.

    수업 녹취록은 저장된 녹취록 구간에서 다시 만든 텍스트와 구간 시각(times: [(시작, 끝), ...])을 넘깁니다.
    """
    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute("DELETE FROM document_pages WHERE document_id = %s", (document_id,))
            conn.cursor().executemany(_INSERT_PAGES, _page_rows(document_id, pages, labels, times))
            conn.execute("UPDATE documents SET page_count = %s WHERE id = %s", (len(pages), document_id))
            conn.execute(
                "UPDATE assignments SET original_text = %s, updated_at = " + NOW + " WHERE document_id = %s",
                ("\n\n".join(pages), document_id),
            )
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# chunks(RAG 검색용 조각) 함수
# ---------------------------------------------------------------------------

def replace_chunks(document_id, rows, model, db_path=DB_PATH):
    """문서의 조각을 새 조각으로 모두 바꿉니다. rows는 (페이지 번호, 조각 번호, 텍스트, 벡터 bytes) 리스트입니다."""
    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute("DELETE FROM chunks WHERE document_id = %s", (document_id,))
            conn.cursor().executemany(
                """
                INSERT INTO chunks (document_id, page_number, chunk_index, text, embedding, model)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                [(document_id, page, index, text, blob, model) for page, index, text, blob in rows],
            )
    finally:
        conn.close()


def list_chunk_vectors(user_id, source_types, model, db_path=DB_PATH, document_id=None, include_transcripts=True):
    """검색 대상 조각과 벡터를 돌려줍니다.

    범위는 항상 '이 사용자가 올린 문서' 중 source_types 유형이며, 같은 모델로 만든 조각만 씁니다.
    include_transcripts=False면 자료실에 등록한 수업 녹취록은 빼고 PDF·Word 자료만 씁니다.
    각 조각에는 위치 표시(label)와 녹취록 구간 시각(start_sec, end_sec, PDF·Word는 NULL)이 함께 옵니다.
    """
    source_types = list(source_types)
    if not source_types:
        return []
    marks = ", ".join("%s" for _ in source_types)
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            f"""
            SELECT c.document_id, d.title, d.source_type, d.lecture_note_id, c.page_number, c.text, c.embedding,
                   p.label, p.start_sec, p.end_sec
            FROM chunks AS c
            JOIN documents AS d ON d.id = c.document_id
            LEFT JOIN document_pages AS p ON p.document_id = c.document_id AND p.page_number = c.page_number
            WHERE d.user_id = %s AND d.source_type IN ({marks}) AND c.model = %s
              AND (%s::bigint IS NULL OR d.id = %s)
              AND (%s OR d.lecture_note_id IS NULL)
            ORDER BY c.document_id, c.chunk_index
            """,
            (user_id, *source_types, model, document_id, document_id, include_transcripts),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# AI 튜터: 과제 분석(requirements), 학습 가이드(tutor_reports), 대화(chat_messages)
# ---------------------------------------------------------------------------

def get_assignment_by_document(document_id, user_id, db_path=DB_PATH):
    """과제 PDF로 만든 사용자 자신의 과제를 돌려줍니다. 없으면 None입니다."""
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM assignments WHERE document_id = %s AND user_id = %s ORDER BY id LIMIT 1",
            (document_id, user_id),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def replace_analysis(assignment_id, rows, db_path=DB_PATH):
    """AI 분석 항목을 새 결과로 바꿉니다. rows는 (범주, 내용, 원문 인용, 페이지 번호) 리스트입니다.

    category가 있는 행(AI 분석 결과)만 지우고, 직접 넣은 요구사항(category 없음)은 남깁니다.
    """
    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute("DELETE FROM requirements WHERE assignment_id = %s AND category IS NOT NULL", (assignment_id,))
            conn.cursor().executemany(
                """
                INSERT INTO requirements (assignment_id, requirement_text, evidence_quote, category, page_number)
                VALUES (%s, %s, %s, %s, %s)
                """,
                [(assignment_id, text, quote, category, page) for category, text, quote, page in rows],
            )
    finally:
        conn.close()


def list_analysis(assignment_id, db_path=DB_PATH):
    """AI 분석 항목(category가 있는 requirements)을 저장 순서대로 돌려줍니다."""
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT id, category, requirement_text, evidence_quote, page_number, is_confirmed
            FROM requirements
            WHERE assignment_id = %s AND category IS NOT NULL
            ORDER BY id
            """,
            (assignment_id,),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def save_report(assignment_id, user_id, content_json, db_path=DB_PATH):
    """학습 가이드를 저장합니다. 이미 있으면 새 것으로 바꿉니다."""
    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute(
                f"""
                INSERT INTO tutor_reports (assignment_id, user_id, content_json) VALUES (%s, %s, %s)
                ON CONFLICT(assignment_id) DO UPDATE SET
                    content_json = excluded.content_json, created_at = {NOW}
                """,
                (assignment_id, user_id, content_json),
            )
    finally:
        conn.close()


def get_report(assignment_id, user_id, db_path=DB_PATH):
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT content_json, created_at FROM tutor_reports WHERE assignment_id = %s AND user_id = %s",
            (assignment_id, user_id),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def add_chat_message(assignment_id, user_id, role, content, sources_json=None, db_path=DB_PATH):
    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute(
                "INSERT INTO chat_messages (assignment_id, user_id, role, content, sources_json) VALUES (%s, %s, %s, %s, %s)",
                (assignment_id, user_id, role, content, sources_json),
            )
    finally:
        conn.close()


def list_chat_messages(assignment_id, user_id, db_path=DB_PATH):
    """한 과제에 대한 사용자 본인의 대화 기록을 시간 순서로 돌려줍니다."""
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT id, role, content, sources_json, created_at FROM chat_messages
            WHERE assignment_id = %s AND user_id = %s ORDER BY id
            """,
            (assignment_id, user_id),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def clear_chat(assignment_id, user_id, db_path=DB_PATH):
    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute("DELETE FROM chat_messages WHERE assignment_id = %s AND user_id = %s", (assignment_id, user_id))
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 이해도 확인 문제(quiz_items)와 풀이 기록(quiz_attempts)
# ---------------------------------------------------------------------------

def replace_quiz_items(assignment_id, user_id, items, db_path=DB_PATH):
    """새 문제 목록으로 바꿉니다. 이전 문제는 지우지 않고 보관(active=0)해서 풀이 기록을 남깁니다.

    items: [{"concept", "question", "answer_key", "key_points"(JSON 문자열), "sources_json"}, ...]
    """
    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute("UPDATE quiz_items SET active = 0 WHERE assignment_id = %s AND user_id = %s",
                         (assignment_id, user_id))
            conn.cursor().executemany(
                """
                INSERT INTO quiz_items (assignment_id, user_id, concept, question, answer_key, key_points, sources_json)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                [(assignment_id, user_id, i.get("concept"), i["question"], i["answer_key"],
                  i.get("key_points", "[]"), i.get("sources_json", "[]")) for i in items],
            )
    finally:
        conn.close()


def list_quiz_items(assignment_id, user_id, db_path=DB_PATH):
    """사용 중인(active) 문제 목록을 만든 순서대로 돌려줍니다."""
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM quiz_items WHERE assignment_id = %s AND user_id = %s AND active = 1 ORDER BY id",
            (assignment_id, user_id),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def get_quiz_item(quiz_item_id, user_id, db_path=DB_PATH):
    """사용자 자신의 문제를 돌려줍니다. 없거나 다른 사용자의 것이면 None입니다."""
    conn = get_connection(db_path)
    try:
        row = conn.execute("SELECT * FROM quiz_items WHERE id = %s AND user_id = %s",
                           (quiz_item_id, user_id)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def add_quiz_attempt(quiz_item_id, user_id, answer_text, verdict, feedback, details_json, db_path=DB_PATH):
    conn = get_connection(db_path)
    try:
        with conn:
            return conn.execute(
                """
                INSERT INTO quiz_attempts (quiz_item_id, user_id, answer_text, verdict, feedback, details_json)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (quiz_item_id, user_id, answer_text, verdict, feedback, details_json),
            ).fetchone()["id"]
    finally:
        conn.close()


def list_quiz_attempts(quiz_item_id, user_id, db_path=DB_PATH):
    """한 문제에 대한 사용자 본인의 풀이 기록을 시간 순서로 돌려줍니다."""
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM quiz_attempts WHERE quiz_item_id = %s AND user_id = %s ORDER BY id",
            (quiz_item_id, user_id),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def get_page_labels(document_id, user_id, db_path=DB_PATH):
    """사용자 자신의 문서에서 {페이지(구역) 번호: 위치 표시}를 돌려줍니다. PDF 페이지는 값이 None입니다."""
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT p.page_number, p.label FROM document_pages AS p JOIN documents AS d ON d.id = p.document_id
            WHERE p.document_id = %s AND d.user_id = %s
            """,
            (document_id, user_id),
        ).fetchall()
        return {row["page_number"]: row["label"] for row in rows}
    finally:
        conn.close()


def get_source_info(document_id, user_id, db_path=DB_PATH):
    """출처 표시용 문서 정보. 사용자 자신의 문서가 아니거나 삭제됐으면 None입니다.

    돌려주는 값: {"lecture_note_id", "pages": {페이지 번호: {"label", "start_sec"}}}
    """
    conn = get_connection(db_path)
    try:
        row = conn.execute("SELECT lecture_note_id FROM documents WHERE id = %s AND user_id = %s",
                           (document_id, user_id)).fetchone()
        if row is None:
            return None
        pages = conn.execute("SELECT page_number, label, start_sec FROM document_pages WHERE document_id = %s",
                             (document_id,)).fetchall()
        return {"lecture_note_id": row["lecture_note_id"],
                "pages": {p["page_number"]: {"label": p["label"], "start_sec": p["start_sec"]} for p in pages}}
    finally:
        conn.close()


def get_page_text(document_id, page_number, user_id, db_path=DB_PATH):
    """사용자 자신의 문서 한 페이지 텍스트를 돌려줍니다. 없으면 None입니다."""
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            """
            SELECT p.text FROM document_pages AS p JOIN documents AS d ON d.id = p.document_id
            WHERE p.document_id = %s AND p.page_number = %s AND d.user_id = %s
            """,
            (document_id, page_number, user_id),
        ).fetchone()
        return row["text"] if row else None
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# lecture_notes(강의 녹음 노트) 함수. 모두 로그인한 사용자 본인의 노트로만 제한합니다.
# ---------------------------------------------------------------------------

def add_lecture_note(user_id, title, filename, transcript, db_path=DB_PATH, stored_path=None, segments_json=None,
                     transcribe_model=None, duration=None):
    conn = get_connection(db_path)
    try:
        with conn:
            cur = conn.execute(
                """
                INSERT INTO lecture_notes (user_id, title, filename, transcript, stored_path, segments_json,
                                           transcribe_model, duration)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (user_id, title, filename, transcript, stored_path, segments_json, transcribe_model, duration),
            )
            return cur.fetchone()["id"]
    finally:
        conn.close()


def list_lecture_notes(user_id, db_path=DB_PATH):
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT id, title, filename, created_at, duration, length(transcript) AS transcript_length,
                   summary_json IS NOT NULL AS has_summary, stored_path IS NOT NULL AS has_audio,
                   (SELECT d.id FROM documents AS d WHERE d.lecture_note_id = lecture_notes.id) AS library_document_id
            FROM lecture_notes WHERE user_id = %s ORDER BY id DESC
            """,
            (user_id,),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def get_lecture_note(note_id, user_id, db_path=DB_PATH):
    conn = get_connection(db_path)
    try:
        row = conn.execute("SELECT * FROM lecture_notes WHERE id = %s AND user_id = %s", (note_id, user_id)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def save_lecture_summary(note_id, user_id, summary_json, db_path=DB_PATH):
    conn = get_connection(db_path)
    try:
        with conn:
            cur = conn.execute("UPDATE lecture_notes SET summary_json = %s WHERE id = %s AND user_id = %s",
                               (summary_json, note_id, user_id))
        return cur.rowcount > 0
    finally:
        conn.close()


def clear_lecture_audio(note_id, user_id, db_path=DB_PATH):
    """노트에서 원본 오디오 위치를 지우고, 지운 위치(디스크에서 지울 파일)를 돌려줍니다."""
    conn = get_connection(db_path)
    try:
        with conn:
            row = conn.execute("SELECT stored_path FROM lecture_notes WHERE id = %s AND user_id = %s",
                               (note_id, user_id)).fetchone()
            if row is None:
                return None
            conn.execute("UPDATE lecture_notes SET stored_path = NULL WHERE id = %s AND user_id = %s", (note_id, user_id))
        return row["stored_path"]
    finally:
        conn.close()


def delete_lecture_note(note_id, user_id, db_path=DB_PATH):
    """노트(녹취록·요약)를 지우고, 지운 행(dict, 원본 오디오 위치 포함)을 돌려줍니다. 없으면 None."""
    conn = get_connection(db_path)
    try:
        with conn:
            row = conn.execute("SELECT * FROM lecture_notes WHERE id = %s AND user_id = %s", (note_id, user_id)).fetchone()
            if row is None:
                return None
            conn.execute("DELETE FROM lecture_notes WHERE id = %s AND user_id = %s", (note_id, user_id))
        return dict(row)
    finally:
        conn.close()


def get_transcript_document(note_id, user_id, db_path=DB_PATH):
    """수업 노트를 자료실에 등록한 녹취록 문서({"id", "chunk_count", "created_at"})를 돌려줍니다. 없으면 None."""
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            """
            SELECT d.id, d.created_at, (SELECT COUNT(*) FROM chunks WHERE chunks.document_id = d.id) AS chunk_count
            FROM documents AS d WHERE d.lecture_note_id = %s AND d.user_id = %s
            """,
            (note_id, user_id),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def add_transcript_document(user_id, note_id, title, filename, pages, labels, times, db_path=DB_PATH):
    """수업 녹취록을 자료실 문서(source_type='lecture')로 등록하고 문서 id를 돌려줍니다.

    원본 음성은 복제하지 않으므로 stored_path는 NULL입니다. 노트가 본인 것이 아니면 LookupError,
    이미 등록된 녹취록이면 None을 돌려줍니다(부분 UNIQUE 인덱스로 동시에 눌러도 한 번만 등록).
    """
    conn = get_connection(db_path)
    try:
        with conn:
            if conn.execute("SELECT 1 FROM lecture_notes WHERE id = %s AND user_id = %s",
                            (note_id, user_id)).fetchone() is None:
                raise LookupError("수업 노트를 찾을 수 없습니다.")
            row = conn.execute(
                """
                INSERT INTO documents (user_id, source_type, title, filename, stored_path, page_count, lecture_note_id)
                VALUES (%s, 'lecture', %s, %s, NULL, %s, %s)
                ON CONFLICT (lecture_note_id) WHERE lecture_note_id IS NOT NULL DO NOTHING
                RETURNING id
                """,
                (user_id, title, filename, len(pages), note_id),
            ).fetchone()
            if row is None:
                return None
            conn.cursor().executemany(_INSERT_PAGES, _page_rows(row["id"], pages, labels, times))
        return row["id"]
    finally:
        conn.close()


def _safe_target(db_path=DB_PATH):
    """비밀번호를 빼고 접속 대상(호스트:포트/DB)만 보여줍니다."""
    try:
        params = conninfo_to_dict(db_path)
    except psycopg.ProgrammingError:
        return "(형식 오류)"
    return f"{params.get('host', 'localhost')}:{params.get('port', 5432)}/{params.get('dbname', '')}"


if __name__ == "__main__":
    try:
        info = init_db()
    except ConfigError as error:
        sys.exit(f"설정 오류: {error}")
    except psycopg.OperationalError as error:
        sys.exit(f"DB에 연결하지 못했어요 ({_safe_target()}).\n원인: {error}")
    print(f"DB 연결 성공: {_safe_target()} (사용자 {info['db_user']})")
    print(f"서버: {info['version'].split(',')[0]}")
    print(f"TLS: {'사용 중 (' + str(info['tls_version']) + ')' if info['ssl'] else '사용 안 함'}"
          f"{'' if info['ssl'] or SSLMODE in ('', 'disable', 'allow', 'prefer') else ' (확인 필요)'}")
    print(f"테이블 준비 완료: public 스키마에 테이블 {info['tables']}개")
    if len(sys.argv) == 3 and sys.argv[1] == "claim":
        try:
            assignments, todos = claim_unowned_data(sys.argv[2])
            print(f"{sys.argv[2]} 계정에 과제 {assignments}개, 할 일 {todos}개를 연결했습니다.")
        except ValueError as error:
            print(error)
