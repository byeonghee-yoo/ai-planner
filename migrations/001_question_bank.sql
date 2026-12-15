-- 문제은행 기능 마이그레이션 (001)
-- - 신규 테이블만 추가합니다. 기존 테이블의 열·제약·데이터는 바꾸지 않습니다.
-- - 기존 테이블(users, documents, lecture_notes)은 외래 키로 "참조"만 합니다.
-- - 앱(python app.py, python db.py)은 이 파일을 자동 실행하지 않습니다.
--   명시적으로 실행할 때만 적용됩니다:  python qb_migrate.py --apply
-- - 전체가 한 트랜잭션입니다. 중간에 실패하면 아무것도 남지 않습니다.
-- - 시각은 TIMESTAMPTZ로 저장합니다(시험 제한 시간을 서버 시각으로 검증하기 위해).

BEGIN;

-- 1) 문제집: 출제 설정(정규화한 설정 객체)과 생성 진행 상태
CREATE TABLE question_sets (
    id                 BIGSERIAL PRIMARY KEY,
    user_id            BIGINT      NOT NULL REFERENCES users(id),
    title              TEXT        NOT NULL CHECK (length(title) BETWEEN 1 AND 200),
    config_json        TEXT        NOT NULL,
    question_type      TEXT        NOT NULL CHECK (question_type IN ('multiple_choice', 'ox', 'short_answer', 'essay', 'mixed')),
    difficulty         TEXT        NOT NULL CHECK (difficulty IN ('easy', 'medium', 'hard', 'mixed')),
    question_count     INTEGER     NOT NULL CHECK (question_count BETWEEN 1 AND 50),
    mode               TEXT        NOT NULL CHECK (mode IN ('study', 'exam')),
    time_limit_minutes INTEGER     CHECK (time_limit_minutes IS NULL OR time_limit_minutes BETWEEN 1 AND 300),
    status             TEXT        NOT NULL DEFAULT 'queued'
                       CHECK (status IN ('queued', 'generating', 'ready', 'partial', 'failed')),
    stage              TEXT,
    progress_done      INTEGER     NOT NULL DEFAULT 0 CHECK (progress_done >= 0),
    progress_total     INTEGER     NOT NULL DEFAULT 0 CHECK (progress_total >= 0),
    plan_json          TEXT,
    notices_json       TEXT        NOT NULL DEFAULT '[]',
    error              TEXT,
    llm_calls          INTEGER     NOT NULL DEFAULT 0 CHECK (llm_calls >= 0),
    request_key        TEXT        NOT NULL CHECK (length(request_key) BETWEEN 8 AND 80),
    parent_set_id      BIGINT      REFERENCES question_sets(id) ON DELETE SET NULL,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (mode = 'exam' OR time_limit_minutes IS NULL),
    UNIQUE (user_id, request_key)
);
CREATE INDEX idx_question_sets_user_created ON question_sets(user_id, created_at DESC);

-- 2) 문제집 ↔ 학습 자료. 자료가 삭제돼도 문제집은 남고(ON DELETE SET NULL), 제목은 스냅샷으로 남깁니다.
--    source_ref_id는 원래 자료 id(삭제 후에도 유지)로, 같은 자료를 한 문제집에 두 번 넣지 못하게 합니다.
CREATE TABLE question_set_sources (
    id              BIGSERIAL PRIMARY KEY,
    question_set_id BIGINT  NOT NULL REFERENCES question_sets(id) ON DELETE CASCADE,
    source_kind     TEXT    NOT NULL CHECK (source_kind IN ('document', 'assignment', 'lecture')),
    source_ref_id   BIGINT  NOT NULL,
    document_id     BIGINT  REFERENCES documents(id) ON DELETE SET NULL,
    lecture_note_id BIGINT  REFERENCES lecture_notes(id) ON DELETE SET NULL,
    title           TEXT    NOT NULL,
    scope_json      TEXT    NOT NULL DEFAULT '{"type": "all"}',
    content_hash    TEXT,
    outline_json    TEXT,
    position        INTEGER NOT NULL CHECK (position >= 0),
    CHECK (document_id IS NULL OR lecture_note_id IS NULL),
    UNIQUE (question_set_id, source_kind, source_ref_id)
);
CREATE INDEX idx_question_set_sources_document ON question_set_sources(document_id) WHERE document_id IS NOT NULL;
CREATE INDEX idx_question_set_sources_lecture ON question_set_sources(lecture_note_id) WHERE lecture_note_id IS NOT NULL;

-- 3) 문항. 정답·해설·채점 기준은 이 표에만 있고, 시험 중에는 API 응답에 넣지 않습니다.
CREATE TABLE questions (
    id                       BIGSERIAL PRIMARY KEY,
    question_set_id          BIGINT       NOT NULL REFERENCES question_sets(id) ON DELETE CASCADE,
    position                 INTEGER      NOT NULL CHECK (position >= 0),
    question_type            TEXT         NOT NULL CHECK (question_type IN ('multiple_choice', 'ox', 'short_answer', 'essay')),
    difficulty               TEXT         NOT NULL CHECK (difficulty IN ('easy', 'medium', 'hard')),
    style                    TEXT         NOT NULL CHECK (style IN ('concept', 'calculation', 'application')),
    body                     TEXT         NOT NULL CHECK (length(body) > 0),
    choices_json             TEXT,
    answer_json              TEXT         NOT NULL,
    explanation              TEXT         NOT NULL,
    choice_explanations_json TEXT,
    rubric_json              TEXT,
    hint                     TEXT,
    points                   NUMERIC(6,2) NOT NULL DEFAULT 1 CHECK (points > 0),
    bookmarked               BOOLEAN      NOT NULL DEFAULT FALSE,
    created_at               TIMESTAMPTZ  NOT NULL DEFAULT now(),
    CHECK (question_type <> 'multiple_choice' OR (choices_json IS NOT NULL AND choice_explanations_json IS NOT NULL)),
    CHECK (question_type <> 'essay' OR rubric_json IS NOT NULL),
    UNIQUE (question_set_id, position)
);

-- 4) 문항별 출제 근거. 페이지·타임스탬프는 서버가 실제 자료에서 옮겨 적은 값만 저장합니다(AI가 만든 값 아님).
--    자료가 삭제돼도 근거 원문(excerpt)과 위치는 스냅샷으로 남습니다.
CREATE TABLE question_sources (
    id              BIGSERIAL PRIMARY KEY,
    question_id     BIGINT  NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    source_kind     TEXT    NOT NULL CHECK (source_kind IN ('document', 'assignment', 'lecture')),
    source_ref_id   BIGINT  NOT NULL,
    document_id     BIGINT  REFERENCES documents(id) ON DELETE SET NULL,
    lecture_note_id BIGINT  REFERENCES lecture_notes(id) ON DELETE SET NULL,
    source_title    TEXT    NOT NULL,
    page_number     INTEGER,
    location_label  TEXT,
    start_sec       DOUBLE PRECISION,
    end_sec         DOUBLE PRECISION,
    excerpt         TEXT    NOT NULL,
    position        INTEGER NOT NULL DEFAULT 0,
    CHECK (document_id IS NULL OR lecture_note_id IS NULL)
);
CREATE INDEX idx_question_sources_question ON question_sources(question_id);
CREATE INDEX idx_question_sources_document ON question_sources(document_id) WHERE document_id IS NOT NULL;
CREATE INDEX idx_question_sources_lecture ON question_sources(lecture_note_id) WHERE lecture_note_id IS NOT NULL;

-- 5) 응시 기록. 같은 문제집을 다시 풀면 새 행이 생깁니다(덮어쓰지 않음).
--    review(오답 모아 풀기)는 여러 문제집의 문항을 모으므로 question_set_id가 NULL일 수 있습니다.
CREATE TABLE question_attempts (
    id                BIGSERIAL PRIMARY KEY,
    user_id           BIGINT       NOT NULL REFERENCES users(id),
    question_set_id   BIGINT       REFERENCES question_sets(id) ON DELETE CASCADE,
    kind              TEXT         NOT NULL CHECK (kind IN ('full', 'retry_wrong', 'review')),
    mode              TEXT         NOT NULL CHECK (mode IN ('study', 'exam')),
    question_ids_json TEXT         NOT NULL,
    status            TEXT         NOT NULL DEFAULT 'in_progress'
                      CHECK (status IN ('in_progress', 'grading', 'graded')),
    current_index     INTEGER      NOT NULL DEFAULT 0 CHECK (current_index >= 0),
    started_at        TIMESTAMPTZ  NOT NULL DEFAULT now(),
    expires_at        TIMESTAMPTZ,
    submitted_at      TIMESTAMPTZ,
    auto_submitted    BOOLEAN      NOT NULL DEFAULT FALSE,
    score_earned      NUMERIC(8,2),
    score_max         NUMERIC(8,2),
    CHECK (mode = 'exam' OR expires_at IS NULL),
    CHECK (kind = 'review' OR question_set_id IS NOT NULL)
);
CREATE INDEX idx_question_attempts_user ON question_attempts(user_id, started_at DESC);
CREATE INDEX idx_question_attempts_set ON question_attempts(question_set_id, started_at DESC);

-- 6) 문항별 답안과 채점 결과. 채점 API가 실패하면 오답이 아니라 pending/failed로 남겨 다시 채점합니다.
CREATE TABLE question_answers (
    id             BIGSERIAL PRIMARY KEY,
    attempt_id     BIGINT       NOT NULL REFERENCES question_attempts(id) ON DELETE CASCADE,
    question_id    BIGINT       NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    response_json  TEXT,
    flagged        BOOLEAN      NOT NULL DEFAULT FALSE,
    grading_status TEXT         NOT NULL DEFAULT 'ungraded'
                   CHECK (grading_status IN ('ungraded', 'graded', 'pending', 'failed')),
    verdict        TEXT         CHECK (verdict IN ('correct', 'partial', 'incorrect', 'unanswered')),
    is_correct     BOOLEAN,
    earned         NUMERIC(6,2),
    max_points     NUMERIC(6,2),
    feedback_json  TEXT,
    is_first       BOOLEAN,
    time_spent_sec INTEGER      NOT NULL DEFAULT 0 CHECK (time_spent_sec >= 0),
    answered_at    TIMESTAMPTZ,
    graded_at      TIMESTAMPTZ,
    UNIQUE (attempt_id, question_id),
    CHECK (grading_status <> 'graded' OR verdict IS NOT NULL)
);
CREATE INDEX idx_question_answers_question ON question_answers(question_id);

-- 7) 오답노트. 사용자·문항마다 한 행이며, 다시 틀리면 누적 횟수와 최근 오답 일시만 갱신합니다.
CREATE TABLE question_reviews (
    id               BIGSERIAL PRIMARY KEY,
    user_id          BIGINT      NOT NULL REFERENCES users(id),
    question_id      BIGINT      NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    wrong_count      INTEGER     NOT NULL DEFAULT 1 CHECK (wrong_count >= 1),
    first_wrong_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_wrong_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_answer_json TEXT,
    status           TEXT        NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'reviewing', 'done')),
    memo             TEXT        CHECK (memo IS NULL OR length(memo) <= 2000),
    review_correct   INTEGER     NOT NULL DEFAULT 0 CHECK (review_correct >= 0),
    last_reviewed_at TIMESTAMPTZ,
    UNIQUE (user_id, question_id)
);
CREATE INDEX idx_question_reviews_user ON question_reviews(user_id, last_wrong_at DESC);

-- 8) 핵심 개념(사용자별). 표기가 달라도 같은 개념으로 모으려고 정규화 키와 별칭 표를 둡니다.
CREATE TABLE question_concepts (
    id             BIGSERIAL PRIMARY KEY,
    user_id        BIGINT      NOT NULL REFERENCES users(id),
    name           TEXT        NOT NULL CHECK (length(name) BETWEEN 1 AND 200),
    normalized_key TEXT        NOT NULL CHECK (length(normalized_key) > 0),
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (user_id, normalized_key)
);

CREATE TABLE question_concept_aliases (
    user_id    BIGINT NOT NULL REFERENCES users(id),
    alias_key  TEXT   NOT NULL CHECK (length(alias_key) > 0),
    concept_id BIGINT NOT NULL REFERENCES question_concepts(id) ON DELETE CASCADE,
    alias      TEXT   NOT NULL,
    PRIMARY KEY (user_id, alias_key)
);
CREATE INDEX idx_question_concept_aliases_concept ON question_concept_aliases(concept_id);

-- 9) 문항 ↔ 개념
CREATE TABLE question_concept_map (
    question_id BIGINT NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    concept_id  BIGINT NOT NULL REFERENCES question_concepts(id) ON DELETE CASCADE,
    PRIMARY KEY (question_id, concept_id)
);
CREATE INDEX idx_question_concept_map_concept ON question_concept_map(concept_id);

-- 10) 문항별 AI 추가 질문 대화
CREATE TABLE question_chat_messages (
    id           BIGSERIAL PRIMARY KEY,
    user_id      BIGINT      NOT NULL REFERENCES users(id),
    question_id  BIGINT      NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    role         TEXT        NOT NULL CHECK (role IN ('user', 'assistant')),
    content      TEXT        NOT NULL,
    sources_json TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_question_chat_messages_question ON question_chat_messages(question_id, user_id);

COMMIT;
