"""문제은행 로컬 시험 환경 공통 도구 (개발·검증 전용).

실제 AWS RDS와 실제 업로드 폴더를 건드리지 않도록 다음을 지킵니다.
- 모듈을 불러오기 전에 DB 관련 환경 변수를 비우고, DATABASE_URL을 임시 로컬 PostgreSQL로 고정합니다.
  (.env의 DB 설정은 load_dotenv가 이미 있는 환경 변수를 덮어쓰지 않으므로 무시됩니다.)
- 임시 PostgreSQL 클러스터는 instance/qb-local/pgdata 에 만들고 127.0.0.1:55432 에서만 엽니다(trust 인증, 외부 접속 없음).
- 업로드 폴더도 instance/qb-local/ 아래를 쓰도록 바꿔 실제 instance/uploads 와 섞이지 않게 합니다.
- instance/ 는 .gitignore 대상이라 Git에 올라가지 않습니다.

사용하는 곳: qb_local_server.py(화면 확인용 서버), qb_api_trial.py(실제 API 품질 검증).
"""

import os
import shutil
import subprocess
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOCAL_DIR = os.path.join(BASE_DIR, "instance", "qb-local")
PGDATA = os.path.join(LOCAL_DIR, "pgdata")
PORT = 55432
DB_NAME = "qb_test_local"
DB_USER = "qbtest"
URL = f"postgresql://{DB_USER}@127.0.0.1:{PORT}/{DB_NAME}"
PG_BIN_CANDIDATES = [r"C:\Program Files\PostgreSQL\19\bin", r"C:\Program Files\PostgreSQL\18\bin",
                     r"C:\Program Files\PostgreSQL\17\bin", r"C:\Program Files\PostgreSQL\16\bin"]

# 시험 자료: 이 PC의 instance/uploads 에 이미 있는 강의 PDF 3개(생성형 AI 11·12·13강).
# 파일을 바꾸고 싶으면 --pdf 옵션으로 경로를 넘기면 됩니다.
DEFAULT_PDFS = [
    ("생성형 AI 11. 음악 생성", os.path.join("instance", "uploads", "1", "bc1520ab26d84e2e8e7dd3834d5270af.pdf")),
    ("생성형 AI 12. 월드 모델", os.path.join("instance", "uploads", "1", "7a239dda765e409eae7446b9ed262b5b.pdf")),
    ("생성형 AI 13. 멀티모달 모델", os.path.join("instance", "uploads", "1", "3a38a83ad5f14bc4894bea967ec7df68.pdf")),
]


def isolate_environment(allow_real_ai):
    """db·llm 모듈을 불러오기 전에 호출합니다. 실제 DB 설정을 비우고 임시 로컬 DB로 고정합니다."""
    for key in ("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_SSLMODE", "DB_SSLROOTCERT", "PGPASSWORD",
                "PGHOST", "PGPORT", "PGDATABASE", "PGUSER", "PGSSLMODE"):
        os.environ[key] = ""
    os.environ["DATABASE_URL"] = URL
    if not allow_real_ai:
        os.environ["OPENAI_API_KEY"] = "disabled-for-local-test"


def _pg_bin(name):
    for folder in PG_BIN_CANDIDATES:
        path = os.path.join(folder, name + ".exe")
        if os.path.exists(path):
            return path
    found = shutil.which(name)
    if found:
        return found
    sys.exit(f"PostgreSQL 프로그램({name})을 찾지 못했어요. PostgreSQL을 설치했는지 확인해 주세요.")


def _ready():
    return subprocess.run([_pg_bin("pg_isready"), "-h", "127.0.0.1", "-p", str(PORT)],
                          capture_output=True).returncode == 0


def ensure_cluster():
    """임시 클러스터를 만들고(처음 한 번) 켭니다. 이미 켜져 있으면 그대로 씁니다."""
    if not os.path.exists(os.path.join(PGDATA, "PG_VERSION")):
        os.makedirs(LOCAL_DIR, exist_ok=True)
        print(f"임시 PostgreSQL 클러스터를 만듭니다: {PGDATA}")
        subprocess.run([_pg_bin("initdb"), "-D", PGDATA, "-U", DB_USER, "-A", "trust", "-E", "UTF8",
                        "--locale=C"], check=True, capture_output=True)
    if not _ready():
        print(f"임시 PostgreSQL을 켭니다 (127.0.0.1:{PORT})")
        subprocess.run([_pg_bin("pg_ctl"), "-D", PGDATA, "-l", os.path.join(LOCAL_DIR, "pg.log"), "-w",
                        "-o", f"-p {PORT} -c listen_addresses=127.0.0.1", "start"], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # Windows: 파이프를 잡으면 끝나지 않음
    exists = subprocess.run([_pg_bin("psql"), "-h", "127.0.0.1", "-p", str(PORT), "-U", DB_USER, "-d", "postgres",
                             "-tAc", f"SELECT 1 FROM pg_database WHERE datname = '{DB_NAME}'"],
                            capture_output=True, text=True).stdout.strip()
    if exists != "1":
        subprocess.run([_pg_bin("createdb"), "-h", "127.0.0.1", "-p", str(PORT), "-U", DB_USER, DB_NAME], check=True)


def stop_cluster():
    if os.path.exists(os.path.join(PGDATA, "PG_VERSION")) and _ready():
        subprocess.run([_pg_bin("pg_ctl"), "-D", PGDATA, "-w", "stop"], capture_output=True)
        print("임시 PostgreSQL을 껐어요.")


def ensure_schema(db, qb_migrate):
    """기존 스키마 + 문제은행 테이블(임시 로컬 DB에만)."""
    assert db.DB_PATH == URL, "임시 로컬 DB가 아닙니다."
    db.init_db(URL)
    conn = db.get_connection(URL)
    try:
        existing = qb_migrate.existing_tables(conn)
    finally:
        conn.close()
    if not existing:
        qb_migrate.main(["--apply", "--database-url", URL, "--yes"])


def use_local_uploads(db):
    """업로드 폴더를 instance/qb-local/uploads 로 바꿉니다(실제 업로드 폴더 보호)."""
    db.INSTANCE_DIR = LOCAL_DIR


def import_pdf(db, rag, user_id, title, path):
    """PDF 하나를 자료실 문서로 등록하고 검색용 임베딩을 만듭니다(로컬 모델, 비용 없음). 이미 있으면 그대로 씁니다."""
    import pdf_text

    conn = db.get_connection(URL)
    try:
        row = conn.execute("SELECT id FROM documents WHERE user_id = %s AND title = %s", (user_id, title)).fetchone()
    finally:
        conn.close()
    if row:
        return row["id"], False
    full = path if os.path.isabs(path) else os.path.join(BASE_DIR, path)
    with open(full, "rb") as f:
        pages = pdf_text.extract_pages(f)
    target_dir = os.path.join(LOCAL_DIR, "uploads", str(user_id))
    os.makedirs(target_dir, exist_ok=True)
    name = os.path.basename(full)
    shutil.copyfile(full, os.path.join(target_dir, name))
    doc_id = db.add_document(user_id, "lecture", title, name, f"{user_id}/{name}", pages, URL)
    rag.index_document(doc_id, user_id, URL)
    return doc_id, True
