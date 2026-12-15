# 문제은행 기능 (feature/question-bank)

기존 AI 과제 플래너에 '문제은행' 메뉴 하나를 추가했습니다. 문제 생성 → 풀이 → 채점 → 오답노트 → 취약 개념 분석 → 추천 학습 → 재학습이 모두 `/question-bank` 페이지 안에서 끝납니다. 대시보드·과제 튜터·자료실·수업 녹음 복습·설정 화면은 바꾸지 않았습니다.

## 1. 바뀐 파일

기존 파일 수정은 두 곳, 4줄뿐입니다.

| 파일 | 변경 |
| --- | --- |
| `app.py` | 문제은행 Blueprint를 import하고 등록 (3줄) |
| `templates/base.html` | 사이드바에 '문제은행' 메뉴 1줄 |

새 파일:

| 파일 | 역할 |
| --- | --- |
| `question_bank.py` | Flask Blueprint: 화면 1개 + JSON API, 로그인·소유권 확인 |
| `qb_service.py` | 응시, 채점, 결과, 오답노트, 학습 분석, 추천, AI 질문·힌트 |
| `qb_generate.py` | 설정 검증, 개념 추출, 문항 배분, RAG 근거 검색, 생성, 검증, 중복 제거, 저장 |
| `qb_grading.py` | 객관식/OX/단답형 서버 채점, 단답형·서술형 AI 채점 |
| `qb_db.py` | 문제은행 테이블 SQL 함수(모든 조회에 `user_id` 조건) |
| `qb_migrate.py` | 마이그레이션 명시 실행 도구 (`--check`, `--apply`, `--rollback`) |
| `migrations/001_question_bank.sql` | 신규 테이블 11개 생성 SQL |
| `migrations/001_question_bank_rollback.sql` | 롤백 SQL |
| `templates/question_bank.html`, `static/question_bank.css`, `static/question_bank.js` | 문제은행 화면 (전용 CSS·JS, 기존 화면에 영향 없음) |
| `check_question_bank.py` | 임시 로컬 DB + 가짜 AI로 하는 자동 점검 (140개 항목) |

## 2. 데이터베이스

기존 테이블은 하나도 바꾸지 않고 신규 테이블 11개만 추가합니다. 앱 시작 시 실행되는 `db.init_db()`에는 넣지 않았기 때문에, 앱을 켜는 것만으로는 RDS에 아무것도 적용되지 않습니다. 테이블이 없으면 문제은행 화면은 안내 문구만 보여 주고 API는 503을 돌려줍니다.

```
users ─┬─< question_sets ─┬─< question_set_sources >─ documents / lecture_notes (SET NULL)
       │                  ├─< questions ─┬─< question_sources >─ documents / lecture_notes (SET NULL)
       │                  │              ├─< question_concept_map >─ question_concepts ─< question_concept_aliases
       │                  │              ├─< question_reviews (오답노트, user당 문항 1행)
       │                  │              └─< question_chat_messages (문항별 AI 질문)
       └─< question_attempts ─< question_answers >─ questions
```

| 테이블 | 내용 |
| --- | --- |
| `question_sets` | 문제집, 출제 설정 JSON, 생성 상태·단계·진행률, 요청 키(중복 생성 방지 UNIQUE) |
| `question_set_sources` | 문제집에 쓴 자료(제목 스냅샷, 자료별 범위, 개념 추출 결과 캐시) |
| `questions` | 문항: 유형, 본문, 선택지, 정답, 해설, 선택지별 해설, 서술형 채점 기준, 힌트, 난이도, 출제 방식, 배점 |
| `question_sources` | 문항별 출제 근거: 문서 ID, 페이지 또는 녹음 구간(초), 근거 원문 스냅샷 |
| `question_attempts` | 응시 기록(재응시마다 새 행), 모드, 시작·종료 시각(서버 기준), 점수 |
| `question_answers` | 문항별 답, 채점 상태(graded/pending/failed), 판정, 점수, 피드백, 최초 풀이 여부, 풀이 시간 |
| `question_reviews` | 오답노트: 누적 오답 횟수, 최근 오답, 복습 상태, 메모 |
| `question_concepts`, `question_concept_aliases`, `question_concept_map` | 사용자별 개념과 별칭(LoRA/LORA/Low-Rank Adaptation을 하나로) |
| `question_chat_messages` | 문항에 대한 AI 추가 질문 기록 |

통계는 따로 저장하지 않고 `question_answers`에서 그때그때 계산합니다.

**학습 자료를 지웠을 때**: 문제집과 문항, 응시 기록은 남습니다. 자료를 가리키는 외래 키만 `ON DELETE SET NULL`로 비워지고, 자료 제목과 근거 원문은 스냅샷으로 남아 있어 해설과 근거를 계속 볼 수 있습니다. 화면에는 '삭제된 자료'로 표시되고, '같은 설정으로 새 문제집'과 '유사 문제 생성'은 삭제된 자료를 빼고 그 사실을 안내합니다.

## 3. 마이그레이션 실행 방법 (실제 RDS 적용은 승인 후에만)

```powershell
python qb_migrate.py --check
```

```powershell
python qb_migrate.py --apply
```

- `--check`는 테이블 존재 여부만 확인하고 아무것도 바꾸지 않습니다.
- 주소가 `*.rds.amazonaws.com`이면 `--allow-remote` 없이는 적용을 거부하고, 붙여도 DB 이름을 직접 입력해야 진행됩니다.
- 이미 테이블이 하나라도 있으면 중복 적용하지 않습니다.
- 되돌리기: `python qb_migrate.py --rollback` (문제은행 테이블 11개와 그 데이터만 삭제, 기존 테이블은 그대로)

## 4. 점검 방법 (유료 AI 호출 없음)

임시 로컬 PostgreSQL(이름이 `qb_test`로 시작하는 로컬 DB만 허용)에서 실행합니다. 시작할 때 그 임시 DB를 비우고 기존 스키마와 문제은행 마이그레이션을 새로 적용합니다. AI 호출은 가짜 함수로 바꾸고 실제 OpenAI 클라이언트 생성은 막습니다.

```powershell
$env:PYTHONIOENCODING="utf-8"; python check_question_bank.py --database-url postgresql://qbtest@127.0.0.1:55432/qb_test
```

## 5. API

| 메서드 · 경로 | 설명 |
| --- | --- |
| `GET /api/question-bank/sources` | 내 자료 목록(선택 가능 여부와 이유, 페이지/시간 범위 지원 여부) |
| `POST /api/question-bank/sets` | 문제집 생성 시작 (`request_key`로 중복 방지, 백그라운드 생성) |
| `GET /api/question-bank/sets` | 내 문제집 목록(진행률, 최근·최고 점수, 응시 횟수) |
| `GET/PATCH/DELETE /api/question-bank/sets/<id>` | 상태 조회, 이름 변경, 삭제 |
| `POST /api/question-bank/sets/<id>/resume` | 실패·부분 생성 이어서 하기(저장된 문항은 다시 만들지 않음) |
| `POST /api/question-bank/sets/<id>/duplicate` | 같은 설정으로 새 문제집 |
| `POST/GET /api/question-bank/sets/<id>/attempts` | 풀이 시작(전체·틀린 문제만) / 응시 이력 |
| `POST /api/question-bank/attempts` | 선택한 오답만 모아 풀기 |
| `GET /api/question-bank/attempts/<id>` | 풀이 상태(시험 중에는 정답·해설·힌트·근거 미포함, 남은 시간은 서버 계산) |
| `PUT /api/question-bank/attempts/<id>/answers/<qid>` | 답 저장, 다시 확인 표시, 풀이 시간 |
| `POST .../answers/<qid>/submit`, `.../regrade` | 학습 모드 문항 제출, 채점 실패 문항 다시 채점 |
| `POST /api/question-bank/attempts/<id>/submit`, `/regrade`, `/position` | 전체 제출, 실패 채점 재시도, 현재 위치 저장 |
| `GET /api/question-bank/attempts/<id>/result` | 결과(제출 후에만) |
| `GET /api/question-bank/attempts/<id>/hint/<qid>` | 힌트(학습 모드만, 저장된 힌트) |
| `PATCH /api/question-bank/questions/<id>/bookmark` | 북마크 |
| `GET/POST /api/question-bank/questions/<id>/chat`, `/ask` | 문항에 대한 AI 추가 질문(기존 튜터의 출처 검증 재사용, 시험 중 차단) |
| `POST /api/question-bank/similar` | 같은 개념의 유사 문제 생성 |
| `GET /api/question-bank/wrong-notes`, `PATCH .../<id>` | 오답노트, 메모·복습 상태 |
| `GET /api/question-bank/analysis` | 학습 통계, 개념별 분석, 추천 학습 |

다른 사용자의 ID를 넣으면 모든 API가 404를 돌려줍니다.

## 6. 문제 생성 흐름과 AI 호출 지점

1. 설정 검증 (문제 수 1~50, 비율 합 100%, 범위 형식, 시험 시간)
2. 자료 소유권·사용 가능 여부 확인 (텍스트 없는 자료는 선택 불가)
3. 자료별 핵심 개념 추출 — **AI 호출 1회/자료**. 같은 자료·같은 범위면 저장된 결과를 다시 씀
4. 자료 분량과 개념 중요도로 문항 배분(최대 나머지 방식, 합계 = 문제 수). 계산 근거가 없으면 계산 문항을 응용으로 바꾸고 안내
5. 기존 임베딩으로 문항별 근거 검색 (로컬 임베딩, 비용 없음)
6. 문항 생성 — **AI 호출 1회/5문항**
7. 서버 검증: JSON 스키마, 선택지 4개·정답 인덱스, 근거 인용문이 실제 원문에 있는지, 페이지·타임스탬프는 서버가 붙임
8. 정답-근거 일치 검토 — **AI 호출 1회/5문항**
9. 중복·유사 문항 제거
10. 통과한 문항을 즉시 저장 (실패해도 저장된 문항은 다시 만들지 않음, 문제집당 AI 호출 상한 60회, 최대 3라운드)

예상 호출 수: 10문항·자료 3개 = 개념 추출 3 + 생성 2 + 검토 2 = **약 7회**(점검에서 실제 7회). 20문항이면 약 9~11회입니다(생성 4 + 검토 4 + 자료 수). 다시 풀기, 해설 보기, 통계, 객관식/OX 채점, 힌트에는 AI를 쓰지 않습니다. 단답형은 표기가 다를 때만, 서술형은 문항마다 채점 1회를 씁니다.

## 7. 채점 기준

- 점수 = 얻은 점수 합 ÷ 전체 배점 × 100 (객관식·OX·단답형 1점, 서술형 3점·부분 점수 있음)
- 정답률 = 정답 문항 수 ÷ 전체 문항 수 × 100 (부분 정답·미응답은 정답에 넣지 않음)
- AI 채점이 실패하면 오답으로 처리하지 않고 '채점 실패'로 두며 다시 채점할 수 있습니다.

## 8. 남은 제한 사항

- 실제 OpenAI API로 문제를 만든 품질 점검은 아직 하지 않았습니다(비용 승인 필요). 자동 점검은 가짜 AI로 흐름과 검증 로직을 확인한 것입니다.
- 생성과 AI 채점은 앱 프로세스 안의 백그라운드 스레드에서 돕니다. 서버를 재시작하면 진행 중이던 생성은 '실패'로 바뀌고 '이어서 생성'으로 계속할 수 있습니다.
- 수식은 KaTeX(CDN)로 그립니다. 인터넷이 없으면 수식은 원문 그대로 보입니다.
- 개념 이름 정규화는 대소문자·공백·괄호 안 별칭과 AI가 준 별칭까지 맞춥니다. 전혀 다른 표기(예: 한글/영문 번역)는 AI가 별칭을 주지 않으면 따로 집계될 수 있습니다.
