-- 문제은행 기능 롤백 (001)
-- 문제은행 신규 테이블만 지웁니다. 기존 테이블(users, documents, lecture_notes 등)과 그 데이터는 건드리지 않습니다.
-- 주의: 문제집·응시 기록·오답노트·개념 통계 등 문제은행 데이터는 모두 사라집니다. 필요하면 먼저 백업하세요.
--   (예: pg_dump ... -t 'question_*' -Fc -f instance/backup-question-bank.dump)
-- 실행: python qb_migrate.py --rollback

BEGIN;
DROP TABLE IF EXISTS question_chat_messages;
DROP TABLE IF EXISTS question_concept_map;
DROP TABLE IF EXISTS question_concept_aliases;
DROP TABLE IF EXISTS question_concepts;
DROP TABLE IF EXISTS question_reviews;
DROP TABLE IF EXISTS question_answers;
DROP TABLE IF EXISTS question_attempts;
DROP TABLE IF EXISTS question_sources;
DROP TABLE IF EXISTS questions;
DROP TABLE IF EXISTS question_set_sources;
DROP TABLE IF EXISTS question_sets;
COMMIT;
