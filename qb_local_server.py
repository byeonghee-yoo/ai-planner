"""문제은행 화면을 직접 확인하기 위한 로컬 테스트 서버 (개발·검증 전용).

    python qb_local_server.py                 # 가짜 AI (비용 없음)
    python qb_local_server.py --real-ai       # 실제 OpenAI API (문제 생성·AI 채점·AI 질문에 비용 발생)
    python qb_local_server.py --stop-db       # 임시 PostgreSQL 끄기

- DB: instance/qb-local 의 임시 PostgreSQL(127.0.0.1:55432)만 씁니다. .env의 RDS 설정은 쓰지 않습니다.
- 업로드 폴더: instance/qb-local/uploads (실제 instance/uploads 와 분리)
- 주소: http://127.0.0.1:5055 (이 PC에서만 접속 가능)
- 테스트 계정: 아이디 qbdemo. 비밀번호는 시작할 때마다 새로 만들어 터미널에 보여 줍니다.
  (고정 비밀번호를 쓰고 싶으면 환경 변수 QB_DEMO_PASSWORD 를 정하고 실행하세요.)
  회원가입 화면에서 다른 계정을 직접 만들어도 됩니다(임시 DB에만 저장).
- 테스트 계정에는 강의 PDF 3개(생성형 AI 11·12·13강)를 자료실 자료로 미리 넣어 둡니다.
"""

import argparse
import os
import secrets
import sys

import qb_local

parser = argparse.ArgumentParser()
parser.add_argument("--real-ai", action="store_true", help="실제 OpenAI API 사용 (비용 발생)")
parser.add_argument("--port", type=int, default=5055)
parser.add_argument("--stop-db", action="store_true", help="임시 PostgreSQL을 끄고 끝냅니다")
ARGS = parser.parse_args()

if ARGS.stop_db:
    qb_local.stop_cluster()
    sys.exit(0)

qb_local.isolate_environment(allow_real_ai=ARGS.real_ai)

import db  # noqa: E402
import llm  # noqa: E402
import qb_migrate  # noqa: E402
import rag  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

assert db.DB_PATH == qb_local.URL, "임시 로컬 DB가 아닙니다."

if not ARGS.real_ai:
    from qb_fake_ai import fake_llm

    llm.generate_json = fake_llm


def main():
    qb_local.ensure_cluster()
    qb_local.use_local_uploads(db)
    qb_local.ensure_schema(db, qb_migrate)

    password = os.environ.get("QB_DEMO_PASSWORD") or secrets.token_urlsafe(9)
    conn = db.get_connection(qb_local.URL)
    try:
        row = conn.execute("SELECT id FROM users WHERE username = 'qbdemo'").fetchone()
        if row:
            conn.execute("UPDATE users SET password_hash = %s WHERE id = %s", (generate_password_hash(password), row["id"]))
            conn.commit()
            user_id = row["id"]
    finally:
        conn.close()
    if not row:
        user_id = db.add_user("qbdemo", generate_password_hash(password), qb_local.URL)
    for title, path in qb_local.DEFAULT_PDFS:
        if os.path.exists(os.path.join(qb_local.BASE_DIR, path)):
            _, added = qb_local.import_pdf(db, rag, user_id, title, path)
            if added:
                print(f"자료 등록: {title}")

    from app import app

    print("\n" + "=" * 60)
    print(f" 문제은행 로컬 테스트 서버: http://127.0.0.1:{ARGS.port}/question-bank")
    print(f" 테스트 계정  아이디: qbdemo   비밀번호: {password}")
    print(f" AI: {'실제 OpenAI API (' + llm.MODEL + ', 비용 발생)' if ARGS.real_ai else '가짜 AI (비용 없음, 문제 내용은 의미 없음)'}")
    print(" 끝내려면 Ctrl+C, 임시 DB까지 끄려면 이어서: python qb_local_server.py --stop-db")
    print("=" * 60 + "\n")
    app.run(host="127.0.0.1", port=ARGS.port, debug=False, use_reloader=False)


if __name__ == "__main__":
    main()
