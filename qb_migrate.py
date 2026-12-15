"""문제은행 마이그레이션을 '명시적으로' 실행하는 스크립트.

앱(python app.py)이나 python db.py는 이 마이그레이션을 실행하지 않습니다. 이 스크립트를 직접 실행할 때만 적용됩니다.

    python qb_migrate.py --check                 # 접속 대상과 문제은행 테이블 존재 여부만 확인 (변경 없음)
    python qb_migrate.py --apply                 # migrations/001_question_bank.sql 적용
    python qb_migrate.py --rollback              # migrations/001_question_bank_rollback.sql 실행 (문제은행 데이터 삭제)

안전장치
- 기본 접속 대상은 .env의 DATABASE_URL(또는 DB_HOST)입니다. --database-url로 다른 DB(예: 임시 로컬 DB)를 지정할 수 있습니다.
- AWS RDS(*.rds.amazonaws.com)에는 --allow-remote를 함께 줘야 하고, 실행 전에 DB 이름을 직접 입력해 확인해야 합니다.
- 적용·롤백은 한 트랜잭션입니다. 실패하면 아무것도 바뀌지 않습니다.
- 비밀번호는 화면에 출력하지 않습니다.
"""

import argparse
import os
import sys

import db

HERE = os.path.dirname(os.path.abspath(__file__))
APPLY_SQL = os.path.join(HERE, "migrations", "001_question_bank.sql")
ROLLBACK_SQL = os.path.join(HERE, "migrations", "001_question_bank_rollback.sql")
TABLES = ("question_sets", "question_set_sources", "questions", "question_sources", "question_attempts",
          "question_answers", "question_reviews", "question_concepts", "question_concept_aliases",
          "question_concept_map", "question_chat_messages")


def existing_tables(conn):
    rows = conn.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' "
                        "AND table_name = ANY(%s)", (list(TABLES),)).fetchall()
    return sorted(r["table_name"] for r in rows)


def _is_remote(url):
    try:
        params = db.conninfo_to_dict(url)
    except Exception:
        return True
    return str(params.get("host", "")).lower().endswith(".rds.amazonaws.com")


def main(argv=None):
    parser = argparse.ArgumentParser(description="문제은행 마이그레이션 (명시적 실행 전용)")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true")
    action.add_argument("--apply", action="store_true")
    action.add_argument("--rollback", action="store_true")
    parser.add_argument("--database-url", help="접속할 DB (기본: .env의 DATABASE_URL)")
    parser.add_argument("--allow-remote", action="store_true", help="AWS RDS에 적용할 때 필요 (승인 후에만 사용)")
    parser.add_argument("--yes", action="store_true", help="로컬 DB에서 확인 질문 생략 (원격 DB에는 적용되지 않음)")
    args = parser.parse_args(argv)

    url = args.database_url or db.DB_PATH
    target = db._safe_target(url)
    remote = _is_remote(url)
    print(f"접속 대상: {target}{' (AWS RDS)' if remote else ''}")

    try:
        conn = db.get_connection(url)
    except db.ConfigError as error:
        sys.exit(f"설정 오류: {error}")
    except db.psycopg.OperationalError as error:
        sys.exit(f"DB에 연결하지 못했어요: {error}")
    # SQL 파일이 BEGIN ... COMMIT으로 전체를 한 트랜잭션으로 묶으므로, 드라이버 쪽 트랜잭션은 처음부터 끕니다.
    # 중간 문장이 실패하면 서버가 그 트랜잭션을 되돌립니다.
    conn.autocommit = True
    try:
        before = existing_tables(conn)
        print(f"문제은행 테이블: {len(before)}/{len(TABLES)}개 존재" + (f" ({', '.join(before)})" if before else ""))
        if args.check:
            return 0

        if remote and not args.allow_remote:
            sys.exit("AWS RDS에는 --allow-remote 없이 적용하지 않습니다. (실제 운영 DB 적용은 별도 승인 후에만)")
        if args.apply and before:
            sys.exit("이미 일부 또는 전체 문제은행 테이블이 있어요. 중복 적용하지 않습니다.")
        if args.rollback and not before:
            print("지울 문제은행 테이블이 없어요.")
            return 0

        path = APPLY_SQL if args.apply else ROLLBACK_SQL
        verb = "적용" if args.apply else "롤백(문제은행 데이터 삭제)"
        if remote or not args.yes:
            dbname = str(db.conninfo_to_dict(url).get("dbname", ""))
            typed = input(f"{os.path.basename(path)} 을(를) {target}에 {verb}합니다. 계속하려면 DB 이름({dbname})을 입력하세요: ")
            if typed.strip() != dbname:
                sys.exit("입력이 달라서 취소했어요.")

        with open(path, encoding="utf-8") as file:
            sql = file.read()
        conn.execute(sql)
        after = existing_tables(conn)
        print(f"{verb} 완료. 문제은행 테이블: {len(after)}/{len(TABLES)}개")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
