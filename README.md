# AI 과제 플래너

대학생이 과제 안내문과 강의 자료를 올리면, AI가 **올린 자료만 근거로** 과제를 정리하고 학습 방향을 안내하며, 할 일과 수업 복습까지 한곳에서 관리할 수 있게 돕는 Flask 웹 앱입니다.

> 현재 상태 요약 (코드 기준)
> - Python Flask 웹 앱 + HTML·CSS·JavaScript 화면
> - 데이터베이스: PostgreSQL. 현재 AWS RDS for PostgreSQL(리전 `ap-southeast-2`, DB 이름 `ai_planner`)에 TLS로 연결. `python db.py`로 연결 성공과 `public` 스키마 테이블 12개 생성을 확인함
> - 업로드한 PDF·Word·음성 파일: **PC 로컬 폴더**(`instance/uploads/`)에 저장. **S3 연동은 아직 구현되지 않음**
> - RDS 엔드포인트, 비밀번호, API 키는 이 문서에 적지 않고 `.env` 환경 변수로만 관리
> - Flask 앱은 PC에서 `127.0.0.1:5000`으로만 실행. **온라인 배포는 아직 하지 않음**
> - `docs/`: GitHub Pages용 정적 소개 페이지 (앱·DB에 접속하지 않음, 7번 참고)
> - 검증 현황 (2026-12-12): 수업 녹음 복습 기능을 **실제 OpenAI API와 실제 M4A 녹음(약 4분)**으로 실행해 음성 인식·구간 타임스탬프·요약·강의 자료 보충 설명 생성을 확인했고, 수업 녹취록 자료실 등록과 PDF·녹취록 통합 검색을 실제 녹취록으로 확인했습니다. 자동 점검 46/46 통과, 성능 측정 결과는 8번에 있습니다. 브라우저에서 시간 클릭 재생, 음성 인식 정확도, 긴 강의 처리 성능은 아직 검증하지 않았습니다.

## 목차

1. 프로젝트 개요와 주요 기능
2. 현재 시스템 아키텍처와 데이터 흐름
3. 데이터베이스 및 파일 저장 방식
4. 실행 및 환경 변수 설정 방법
5. 향후 계획
6. 현재 한계와 참고사항
7. GitHub Pages 소개 페이지
8. 테스트 및 성능평가

---

## 1. 프로젝트 개요와 주요 기능

### 1.1 해결하려는 문제와 접근 방식

**해결하려는 문제**

- 과제 안내문(PDF, Word)을 읽고 무엇을 해야 하는지(목적, 요구사항, 제출물, 제약 조건)를 정리하는 데 시간이 걸립니다.
- 일반 챗봇은 강의 내용과 상관없는 설명을 지어내기 쉬워, 실제 수업 자료와 맞는지 확인하기 어렵습니다.
- 과제를 할 일 단위로 나누고 기한을 챙기는 일, 수업 녹음을 다시 듣고 정리하는 일이 따로따로 흩어져 있습니다.

**접근 방식**

- 사용자가 올린 **과제 파일**과 **강의 자료**를 페이지(Word는 제목 기준 구역) 단위로 저장하고, 로컬 임베딩으로 검색(RAG)합니다.
- AI 답변에는 근거가 된 자료와 **페이지(또는 Word 구역) 위치**를 출처로 붙이고, 근거를 찾지 못한 내용은 지어내지 않고 "근거 없음"으로 표시합니다.
- 과제를 대신 풀어 주는 대신, 출제 의도·배경지식·학습 순서·이해도 확인 문제를 제공하는 **튜터** 방식입니다.

### 1.2 현재 구현된 기능

아래 기능은 현재 코드(`app.py`와 각 모듈)에 실제로 들어 있는 기능입니다.

| 기능 | 화면 경로 | 설명 |
| --- | --- | --- |
| 회원가입 / 로그인 / 로그아웃 | `/signup`, `/login`, `POST /logout` | 비밀번호는 해시(werkzeug)로만 저장. 로그인하지 않으면 로그인 화면으로 이동하고, `/api/*` 요청은 401을 돌려줍니다. 모든 데이터는 로그인한 사용자 본인 것만 조회됩니다. |
| 대시보드 (통합 일정) | `/` | 직접 추가한 할 일과 업로드한 과제를 한 목록에서 관리합니다. 기한이 지난 일 / 오늘(‘오늘’ 배지) / 다가오는 할 일 / 날짜 미정으로 묶고 날짜별로 접고 펼 수 있습니다. 필터: 진행 중·완료, 전체·오늘·기한 지남·날짜 미정(‘오늘’에는 기한이 지난 일도 함께 표시). 위쪽 ‘+ 할 일 추가’로 할 일을 추가합니다. |
| 할 일·과제 일정 관리 | `/` | 할 일: 추가, 예정일 지정, 완료, 삭제. 과제: 완료 처리와 과제 튜터로 이동(일정에서 파일을 지우지 않음). 예전 주소 `/todos`는 `/`로, `/completed`는 `/?status=done`으로 이동합니다. |
| 과제 파일 업로드 | `/tutor` | PDF 또는 Word(.docx) 과제 파일과 마감기한(선택)을 올리면 텍스트를 추출해 저장하고, 같은 제목의 과제가 대시보드 일정에 자동으로 나타납니다. 마감기한은 과제 튜터 화면에서 바꿀 수 있습니다. 같은 파일을 같은 제목으로 다시 올리면 기존 과제를 엽니다. |
| 강의 자료 업로드(자료실) | `/library` | 강의 자료나 참고 문서(PDF, .docx)를 올려 AI 튜터의 근거 자료로 사용합니다. |
| 문서 원문 보기 / 다시 처리 / 삭제 | `/documents/<id>` | 페이지(구역)별 추출 텍스트 확인, 원본에서 텍스트를 다시 추출해 검색용으로 다시 처리, 문서 삭제 |
| 자료 검색 | `/search` | 강의 자료 또는 과제 파일 범위를 골라 RAG 검색. 결과마다 의미 점수, 단어 일치 비율, 근거 약함 여부와 페이지 위치를 표시합니다. |
| AI 과제 분석 | `/tutor/<id>` → "분석" | 과제 파일을 과제 목적 / 요구사항 / 제출물 / 제약 조건으로 정리하고, 항목마다 근거 페이지와 원문 인용을 붙입니다. |
| AI 학습 가이드 | `/tutor/<id>` → "학습 가이드" | 출제 의도, 필요한 배경지식(강의 자료 근거), 권장 학습 순서, 이해도 확인 문제와 모범 답을 만듭니다. 강의 자료에 없는 개념은 설명을 비워 "근거 없음"으로 표시합니다. |
| 이해도 확인 문제 풀이 | `/tutor/<id>` → 문제 | 서술형 답을 제출하면 AI가 맞음 / 부분적으로 맞음 / 다시 생각해 봐요로 채점하고, 빠진 포인트·힌트·다시 볼 자료를 알려 줍니다. 풀이 기록이 저장됩니다. |
| 과제 질문 챗봇 | `/tutor/<id>` → 추가 질문 | 과제 파일과 강의 자료에서 검색한 내용만 근거로 답하고, 문장마다 `[P1]`, `[S1]` 형식의 출처를 붙입니다. 대화 기록 저장 및 지우기 지원 |
| 수업 녹음 복습 | `/lectures`, `/lectures/<id>` | 녹음 파일 업로드 → 음성 텍스트 변환(구간별 시간 포함) → 요약·핵심 개념·예시·복습 질문 생성 → 내 강의 자료(RAG)로 설명 보강. 시간 표시를 누르면 그 시점부터 재생되도록 구현되어 있습니다. 2026-12-12 실제 OpenAI API와 실제 M4A 녹음으로 인식·타임스탬프·요약·보충 설명 생성을 확인했습니다(브라우저 클릭 재생은 미검증, 아래 참고). |
| 수업 녹취록 자료실 등록 | `/lectures/<id>` → "자료실에 등록" | 이미 저장된 녹취록(음성 인식 재호출 없음)을 자료실의 강의 자료로 등록해 자료 검색·AI 챗봇·AI 학습 가이드의 근거로 씁니다. 출처는 `수업 녹취록 · 녹음 제목 03:12~05:40`으로 표시되고, 누르면 수업 녹음 상세 페이지의 해당 구간으로 이동합니다. 실제 녹취록 등록과 PDF·녹취록 통합 검색을 확인했습니다(8번). 아래 "수업 녹취록 자료실 등록" 참고 |
| 설정 | `/settings` | 저장된 과제·할 일 개수와 로그인 계정 표시 |

#### 수업 녹음 복습 기능 참고사항

- 관련 파일: `lecture_audio.py`, `templates/lectures.html`, `templates/lecture_detail.html`, `static/lectures.js`, `app.py`의 `/lectures`·`/api/lectures` 라우트, `db.py`의 `lecture_notes` 표
- 업로드 전에 "녹음 파일이 외부 AI API(OpenAI)로 전송된다"는 안내에 동의해야 합니다.
- 지원 형식: `flac, m4a, mp3, mp4, mpeg, mpga, ogg, wav, webm`, 최대 25MB
- 음성 변환 모델은 기본 `whisper-1`이며, 이 모델일 때만 구간(segment) 타임스탬프를 요청합니다. 다른 모델을 쓰면 시간을 임의로 만들지 않고 "시간 정보 없음"으로 표시합니다.
- 원본 오디오는 PC 로컬 폴더 `instance/uploads/<사용자 id>/audio/`에 저장되고(S3 아님), 소유자 확인 후에만 재생됩니다. 원본만 삭제하거나 노트 전체(녹취록·요약 포함)를 삭제할 수 있습니다.
- 녹취록은 기본적으로 RAG 검색 조각(`chunks`)에 넣지 않습니다. 상세 페이지에서 "자료실에 등록"을 누른 경우에만 검색 대상이 됩니다(아래).
- 일부 휴대폰 녹음 앱은 `.m4a` 파일을 3GP 형식(ftyp brand `3gp`/`3g2`)으로 저장해 OpenAI가 거절합니다. `lecture_audio.py`의 `_relabel_3gp`가 전송할 때만 파일 맨 앞 형식 표시(ftyp brand)를 M4A로 바꿔 보냅니다. 저장되는 원본 파일은 바꾸지 않습니다.
- **검증 결과 (2026-12-12, 실제 OpenAI API + 실제 M4A 녹음 `녹음강의1.m4a`, 약 239초, 3.9MB, 기능별 1회 실행):**
  - `whisper-1` 음성 인식 성공: 1,864자, 36개 구간(segment) 타임스탬프 생성. 인식 시간 약 16.6초(RTF 약 0.069)
  - 수업 요약 생성 성공: 전체 요약, 핵심 개념 6개, 예시·복습 질문 항목이 포함된 JSON 응답 생성(약 19.7초)
  - 강의 자료(RAG) 보충 설명 생성 성공: 보강 상태 `ok`, 보충 설명 6개(약 18.1초)
  - 자세한 수치는 8번 "테스트 및 성능평가" 참고
- **아직 검증하지 않은 것:** 실제 브라우저에서 시간 표시를 눌렀을 때 정확한 위치부터 재생되는지, 음성 인식 정확도(오류율 등 정량 평가 없음), 요약·보충 설명 내용의 품질 평가, 긴 강의(수십 분 이상, 25MB에 가까운 파일)의 처리 시간과 안정성. 측정한 녹음은 약 4분짜리 1개입니다.

#### 수업 녹취록 자료실 등록

- 관련 파일: `app.py`(`POST /lectures/<id>/library`, `source_label`·`source_href`·`source_kind`), `lecture_audio.py`(`transcript_pages`), `db.py`(`add_transcript_document`, `get_transcript_document`, `get_source_info`, 마이그레이션), `rag.py`, `tutor.py`, `templates/lecture_detail.html`·`documents.html`·`document.html`·`search.html`·`tutor_detail.html`·`lectures.html`, `static/lectures.js`, `check_transcript_library.py`
- **데이터 처리 흐름**
  1. 수업 녹음 상세 페이지에서 "자료실에 등록"을 누르면, `lecture_notes`에 이미 저장된 구간(`segments_json`)을 읽습니다. **음성 인식 API는 다시 부르지 않습니다.**
  2. 이어진 구간을 700자(= RAG 조각 크기)까지 묶어 한 "페이지"로 만들고, 위치 표시(`label`)는 `03:12~05:40`, 재생 시각은 `document_pages.start_sec`/`end_sec`에 저장합니다. 그래서 각 검색 조각은 자기 녹음 구간의 시각을 가집니다. 타임스탬프가 없는 녹취록은 텍스트만 나누고 시각을 지어내지 않습니다.
  3. AI 요약·핵심 개념은 마지막 한 페이지(`AI 요약·핵심 개념 (보조 정보)`)로 붙습니다. 검색 순위에서는 근거 후보 중 녹취록 원문과 강의 자료 조각보다 항상 뒤에 놓이는 보조 정보입니다.
  4. 문서는 `documents`에 `source_type='lecture'`, `lecture_note_id=<노트 id>`, `stored_path=NULL`로 들어갑니다. 원본 음성 파일은 복제하지 않습니다.
  5. 기존 `rag.index_document`(청킹 → 로컬 fastembed 임베딩 → `chunks`)를 그대로 써서 검색용으로 처리합니다.
- **활용되는 곳:** 자료실 목록(`수업 녹취록` / `Word` / `PDF` 유형 표시), 자료 검색(강의 자료 범위), AI 챗봇, AI 학습 가이드, 이해도 문제 채점. 수업 요약의 "강의 자료로 보강한 설명"은 PDF·Word 강의 자료만 검색합니다(녹취록이 자기 자신을 근거로 삼지 않게).
- **출처 표시:** 녹취록 근거는 페이지 번호 대신 `수업 녹취록 · 녹음 제목 03:12~05:40`으로 표시하고, 링크는 `/lectures/<노트 id>?t=<시작 초>#transcript`입니다. 상세 페이지가 그 구간을 강조하고 재생 위치를 맞춥니다(원본 녹음이 삭제됐으면 녹취록 구간만 강조).
- **중복 방지:** 이미 등록된 노트는 버튼 대신 "자료실에 등록된 녹취록이에요"를 보여 주고, 서버와 DB(부분 UNIQUE 인덱스)에서도 두 번째 등록을 막습니다.
- **삭제**
  - 자료실에서 녹취록 삭제: 녹취록 문서·페이지·검색 조각만 지워지고, 수업 녹음과 복습 노트는 남습니다. 다시 등록할 수 있습니다.
  - 원본 녹음만 삭제: 녹취록 자료와 검색 조각은 그대로이고, 출처 링크는 상세 페이지의 녹취록 구간으로 이동합니다.
  - 복습 노트 전체 삭제: 자료실의 녹취록 문서와 검색 조각도 `ON DELETE CASCADE`로 함께 지워집니다.
  - 지워진 자료를 인용했던 예전 챗봇 답변·학습 가이드의 출처는 `(삭제된 자료)`로 표시됩니다.
- **비용:** 이미 저장된 녹취록을 다시 쓰므로 Whisper(음성 인식) API를 다시 부르지 않아 추가 음성 인식 비용이 없습니다. 청킹과 임베딩은 PC의 로컬 모델로 처리하고, AI 요약 페이지도 이미 만든 요약을 그대로 붙이므로 등록 과정에서 OpenAI 호출이 없습니다.
- **검증 결과 (2026-12-12):** `check_transcript_library.py` 46/46 통과(예시 녹취록, 임시 테스트 계정). 성능평가에서 실제 녹취록(`녹음강의1.m4a`, 36개 구간)을 임시 테스트 계정에 등록해 4개 페이지·5개 청크가 만들어졌고 등록 전체 평균 약 9.7초(1차) / 9.5초(2차)가 걸렸습니다. 같은 계정에서 PDF 강의 자료 2개와 녹취록을 함께 검색해, 질의에 따라 녹취록 구간(`01:30~02:53`)과 PDF 페이지가 한 결과 목록에 섞여 나오는 것을 확인했습니다(8번). 측정 후 임시 계정의 데이터는 모두 지웠고 기존 데이터가 바뀌지 않았음을 확인했습니다.
- **수정 내용 다시 반영:** 등록 후 요약을 다시 만들었다면 자료실의 녹취록 문서 화면에서 "저장된 녹취록으로 다시 처리"를 누르면 됩니다(음성 인식 재호출 없음).

### 1.3 기술 스택

| 구분 | 사용 기술 |
| --- | --- |
| 웹 서버 | Python, Flask (Jinja2 템플릿) |
| 데이터베이스 | PostgreSQL (`psycopg` 3 드라이버, ORM 없음). 현재 AWS RDS for PostgreSQL(리전 `ap-southeast-2`)에 TLS(`verify-full`)로 연결. 같은 코드로 로컬 PostgreSQL에도 연결 가능 |
| 파일 저장 | PC 로컬 폴더 `instance/uploads/` (S3 연동은 아직 없음, 향후 계획) |
| 문서 텍스트 추출 | `pdfplumber`, `pypdf` (PDF), `python-docx` (Word .docx) |
| 임베딩(로컬) | `fastembed` + `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` (PC에서 계산, 외부 API 없음), `numpy` |
| LLM | OpenAI Chat Completions API (`openai` 패키지, JSON Schema 구조화 출력). 기본 모델 이름은 `llm.py`의 `gpt-6.2-astra` |
| 음성 텍스트 변환 | OpenAI Audio Transcriptions API (기본 `whisper-1`) |
| 환경 변수 | `python-dotenv` (`.env` 파일) |
| 프런트엔드 | HTML(Jinja2 템플릿) + CSS + 순수 JavaScript(`fetch`, `XMLHttpRequest`) |

### 1.4 폴더 및 주요 파일

```
ai-planner/
├─ app.py              # Flask 시작 파일. 로그인 확인, 화면 라우트, 문서 업로드, AI 튜터, 수업 녹음, 할 일 API
├─ db.py               # PostgreSQL 스키마와 모든 DB 함수. 직접 실행하면 연결·TLS 확인 후 빈 DB에 테이블 생성
├─ llm.py              # OpenAI 호출(JSON 형식 답변), 오류 메시지 처리
├─ tutor.py            # 과제 분석, 학습 가이드, 질문 답변(챗봇), 문제 채점과 출처 검증
├─ rag.py              # 조각 나누기, 임베딩 저장, 의미 점수 + 단어 일치로 검색
├─ embeddings.py       # fastembed 로컬 임베딩 모델 로드와 벡터 변환
├─ document_text.py    # 파일 형식 확인(PDF / .docx) 후 알맞은 추출 모듈 호출
├─ pdf_text.py         # PDF 페이지별 텍스트 추출 (pdfplumber, 실패한 페이지는 pypdf)
├─ docx_text.py        # Word 제목·문단·목록·표를 제목 기준 구역으로 추출
├─ lecture_audio.py    # 수업 녹음: 음성 변환, 구간 연결 요약, 강의 자료로 보강
├─ check_rag.py        # RAG 답변·출처 점검 스크립트 (실제 AI 호출)
├─ check_transcript_library.py  # 수업 녹취록 자료실 등록 기능 점검 (임시 테스트 계정 사용 후 정리)
├─ perf_benchmark.py   # 성능평가 스크립트 (임시 계정 perftest_… 사용 후 정리, 8번)
├─ perf_results/       # 성능평가 결과 CSV (final_report_20261212/ = 최종 통합 결과)
├─ requirements.txt    # 파이썬 의존성
├─ .env.example        # 환경 변수 예시 (비밀 값 없음)
├─ .env                # 실제 API 키 (직접 만듦, Git에 올리지 않음)
├─ .gitignore          # .env·비밀정보, instance/(DB·업로드·백업), 녹음 파일, 가상환경, 캐시 제외
├─ docs/               # GitHub Pages용 정적 소개 페이지 (Flask 앱과 별개)
│  ├─ index.html
│  ├─ style.css
│  └─ script.js
├─ templates/
│  ├─ base.html                 # 공통 레이아웃과 왼쪽 메뉴
│  ├─ login.html, signup.html   # 로그인, 회원가입
│  ├─ dashboard.html            # 대시보드 (할 일 + 과제 통합 일정)
│  ├─ settings.html             # 설정
│  ├─ documents.html            # 과제 튜터 / 자료실 업로드와 목록 (공용)
│  ├─ document.html             # 문서 원문(페이지·구역별)
│  ├─ search.html               # 자료 검색
│  ├─ tutor_detail.html         # 과제 분석, 학습 가이드, 문제, 질문 대화
│  ├─ lectures.html             # 수업 녹음 업로드와 목록
│  └─ lecture_detail.html       # 녹음 재생, 요약, 녹취록
├─ static/
│  ├─ style.css         # 전체 스타일
│  ├─ app.js            # 대시보드 통합 일정 동작 (/api/schedule, /api/todos, /api/assignments 호출)
│  └─ lectures.js       # 녹음 업로드, 요약·보강 요청, 시간 표시 클릭 시 재생 위치 이동
└─ instance/            # 로컬 데이터 (Git 제외)
   ├─ planner.db        # 예전 SQLite DB. 현재 앱은 쓰지 않으며 백업용으로 보존 (데이터는 PostgreSQL로 옮기지 않음)
   ├─ certs/            # AWS RDS 인증서 번들(global-bundle.pem)을 둘 곳 (직접 내려받음)
   ├─ uploads/<사용자 id>/        # 올린 PDF·Word 원본
   ├─ uploads/<사용자 id>/audio/  # 올린 녹음 원본
   └─ models/           # 처음 실행 시 내려받는 임베딩 모델 캐시
```

`instance/` 안에는 그 밖에 작업 중 만든 코드 백업(`code-backup-*`), DB 백업(`planner.backup-*.db`, `backup-20261211-before-postgres/`), 이전 단계 적용 스크립트가 있습니다. 앱 실행에는 쓰이지 않습니다.

---

## 2. 현재 시스템 아키텍처와 데이터 흐름

### 2.1 구성요소

| 번호 | 구성요소 | 위치 | 역할 |
| --- | --- | --- | --- |
| C1 | 웹 브라우저 | 사용자 PC | HTML 화면 표시, `static/app.js`·`static/lectures.js`로 API 호출 |
| C2 | Flask 앱 (`app.py`) | 사용자 PC, `127.0.0.1:5000` | 로그인 확인, 화면·API 라우트, 업로드 처리, 소유자 확인 |
| C3 | 앱 모듈 | 사용자 PC (C2 안) | `db.py`(DB 접근), `document_text.py`·`pdf_text.py`·`docx_text.py`(텍스트 추출), `rag.py`·`embeddings.py`(검색), `tutor.py`(분석·가이드·챗봇·채점), `lecture_audio.py`(녹음 변환·요약), `llm.py`(OpenAI 호출) |
| C4 | 로컬 임베딩 모델 (fastembed) | 사용자 PC, `instance/models/` | 문서 조각과 질문을 벡터로 변환 (외부 전송 없음) |
| C5 | 로컬 파일 폴더 | 사용자 PC, `instance/uploads/` | PDF·Word 원본, 녹음 원본 저장 |
| C6 | PostgreSQL (AWS RDS) | AWS `ap-southeast-2` | 계정, 과제, 할 일, 문서 정보와 페이지 텍스트, 검색 조각·벡터, 학습 가이드, 대화, 문제, 녹취록·요약 |
| C7 | OpenAI API | 인터넷 | 과제 분석·학습 가이드·챗봇·채점·녹음 요약(Chat Completions), 음성 텍스트 변환(Audio Transcriptions) |
| (계획) | Amazon S3 | AWS | **아직 없음.** 향후 C5를 대신할 파일 저장소 (5번) |

### 2.2 구성요소 사이 연결

| 연결 | 방향 | 방식 | 오가는 데이터 |
| --- | --- | --- | --- |
| C1 ↔ C2 | 양방향 | HTTP (로컬, `127.0.0.1:5000`), 세션 쿠키 | 화면, 폼 업로드(multipart), JSON API |
| C2 → C5 | 쓰기·읽기·삭제 | 로컬 파일 입출력 | 업로드 원본 파일 |
| C2 → C4 | 호출 | 같은 프로세스 안 함수 호출 | 텍스트 → 벡터 |
| C2 ↔ C6 | 양방향 | PostgreSQL 프로토콜(TCP 5432), TLS `verify-full` + AWS 인증서 번들 | SQL 조회·저장 (파일 자체는 보내지 않음) |
| C2 → C7 | 요청·응답 | HTTPS (`openai` 패키지) | 검색으로 고른 자료 일부와 질문, 녹음 파일 |

```
[C1 브라우저] --HTTP--> [C2 Flask 앱 + C3 모듈] --TLS(5432)--> [C6 PostgreSQL on AWS RDS (ap-southeast-2)]
                              |   |   \
                              |   |    \--HTTPS--> [C7 OpenAI API]
                              |   \--함수 호출--> [C4 로컬 임베딩 모델]
                              \--파일 입출력--> [C5 instance/uploads/ (로컬 폴더)]

(계획) [C2] --HTTPS--> [Amazon S3]  ※ 아직 구현되지 않음
```

### 2.3 데이터 흐름

**F1. 회원가입·로그인·할 일**
1. C1 → C2: `POST /signup`, `POST /login` (폼)
2. C2 → C6: `users`에 아이디와 비밀번호 해시 저장·조회. 로그인 후 세션 쿠키에 사용자 id 저장
3. C1 → C2: `/api/schedule`(통합 일정 조회), `/api/todos`(할 일 추가·완료·삭제), `PATCH /api/assignments/<id>`(과제 완료) (JSON)
4. C2 → C6: `todos`, `assignments`를 로그인한 사용자 id 조건으로 조회·저장

**F2. 문서(PDF·Word) 업로드와 검색 준비**
1. C1 → C2: `POST /documents/assignment`(과제) 또는 `POST /documents/lecture`(강의 자료), multipart 폼
2. C2: 업로드 스트림에서 바로 텍스트 추출 (`document_text.extract`)
3. C2 → C5: 원본 파일 저장 `instance/uploads/<사용자 id>/<임의 이름>.pdf|.docx`
4. C2 → C6: `documents`(상대 경로 포함), `document_pages`(페이지별 텍스트), 과제 파일이면 `assignments` 행 저장. DB 저장이 실패하면 방금 저장한 파일을 지움
5. C2 → C4 → C6: 페이지를 조각으로 나눠 벡터 계산 후 `chunks`에 저장

**F3. 질문·분석·학습 가이드 (RAG)**
1. C1 → C2: `/tutor/<문서 id>/chat`, `/analyze`, `/report`, `/quiz/.../answer`
2. C2 → C6: 로그인한 사용자 본인 문서의 `chunks` 벡터를 불러옴
3. C2 → C4: 질문을 벡터로 바꿔 의미 점수 + 단어 일치로 순위 계산
4. C2 → C7: 근거 후보로 고른 조각 텍스트와 질문만 전송 (근거가 없으면 AI를 부르지 않음)
5. C2 → C6: 결과 저장 (`requirements`, `tutor_reports`, `chat_messages`, `quiz_items`, `quiz_attempts`)
6. C2 → C1: 답변과 출처(문서 제목, 페이지·구역) 표시

**F4. 수업 녹음 업로드**
1. C1 → C2: `POST /api/lectures` (`static/lectures.js`의 XHR, 외부 API 전송 동의 필요)
2. C2: 파일 전체를 메모리로 읽음
3. C2 → C7: 음성 텍스트 변환 요청 (이 단계에서는 디스크에 저장하지 않음)
4. 변환 성공 시 C2 → C5: 원본 저장 `instance/uploads/<사용자 id>/audio/<임의 이름>.<확장자>`
5. C2 → C6: `lecture_notes`에 녹취록, 구간 타임스탬프(JSON), 상대 경로 저장. DB 저장이 실패하면 방금 저장한 파일을 지움
6. 요약·보강: `POST /api/lectures/<id>/summary`, `/enrich` → C7 호출, 결과를 `lecture_notes.summary_json`에 저장

**F6. 수업 녹취록 자료실 등록과 통합 검색**
1. C1 → C2: `POST /lectures/<id>/library` (수업 녹음 상세 페이지의 "자료실에 등록")
2. C2 → C6: `lecture_notes`에서 저장된 녹취록 구간(`segments_json`)과 요약을 읽음 (**C7 음성 인식 재호출 없음**)
3. C2: 이어진 구간을 700자 이하로 묶어 페이지 구성 (`lecture_audio.transcript_pages`, 위치 표시 `03:12~05:40`)
4. C2 → C6: `documents`(`source_type='lecture'`, `lecture_note_id`, `stored_path=NULL`)와 `document_pages`(`start_sec`, `end_sec`) 저장. 원본 음성 파일은 복제하지 않음(C5 변화 없음)
5. C2 → C4 → C6: 청킹 → 로컬 임베딩 → `chunks` 저장 (외부 전송 없음)
6. 이후 자료 검색·챗봇·학습 가이드(F3)의 강의 자료 범위에서 PDF·Word 조각과 녹취록 조각을 **같은 하이브리드 점수(의미 + 단어 일치)**로 함께 순위를 매김. 녹취록 출처는 C1에서 수업 녹음 상세 페이지의 해당 구간 링크로 표시

**F5. 파일 열람·삭제**
- 녹음 재생: `GET /lectures/<id>/audio` → C6에서 소유자 확인 → C5의 파일을 `send_file`로 전송
- 문서 다시 처리: `POST /documents/<id>/index` → C5의 원본을 다시 읽어 텍스트·조각 갱신
- 삭제: C6에서 행 삭제(본인 것만) 후 C5의 파일 삭제. 파일이 이미 없으면 그대로 진행
- 원본 문서를 내려받는 화면·라우트는 현재 없습니다.

### 2.4 RAG 처리 세부 흐름

1. **업로드** (`POST /documents/<assignment|lecture>`): 파일 앞부분 바이트와 확장자로 PDF / .docx를 확인합니다. 문서는 20MB까지 받습니다. 원본은 `instance/uploads/<사용자 id>/`에 임의 이름으로 저장합니다.
2. **텍스트 추출** (`document_text.py`)
   - PDF: `pdfplumber`로 페이지별 추출, 글자가 없는 페이지는 `pypdf`로 재시도. 최대 300페이지, 암호 PDF·스캔 이미지 PDF는 거절합니다.
   - Word: 제목(Heading) 스타일 기준으로 구역을 나누고, 위치를 `1. 개요 > 1.2 제출물` 또는 `문단 3–10` 형식으로 저장합니다.
   - 페이지별 텍스트를 `document_pages`에 저장합니다. 과제 파일이면 같은 제목의 `assignments` 행도 만듭니다.
3. **조각 나누기와 임베딩** (`rag.index_document`): 페이지를 넘지 않게 최대 700자, 150자 겹침으로 나눕니다. 그래서 모든 조각이 정확한 페이지 번호를 가집니다. `fastembed`로 PC에서 벡터를 계산해 `chunks`에 저장합니다(문서 내용은 임베딩을 위해 외부로 보내지 않음).
4. **검색** (`rag.search`, `rag.search_many`): 로그인한 사용자 본인의 문서 중 지정한 유형(과제 / 강의 자료)만 검색합니다. 강의 자료 범위에는 PDF·Word 강의 자료와 자료실에 등록한 수업 녹취록이 함께 들어갑니다(통합 검색). 의미 점수(코사인 유사도)와 질문 핵심 단어 일치 비율을 반씩 더해 순위를 매기고, 다음 조건을 만족하는 조각만 "근거 후보(grounded)"로 봅니다.
   - 조각이 20자 이상이고,
   - 단어 일치 ≥ `RAG_MIN_LEXICAL`(0.3), 또는 의미 점수 ≥ `RAG_MIN_SCORE`(0.6)이면서 단어 일치 ≥ 0.15
5. **답변 생성** (`tutor.compose_answer`): 과제 파일에서 상위 3개, 강의 자료에서 상위 5개를 찾아 근거 후보만 AI에게 보냅니다. 과제 조각은 `P1, P2…`, 강의 자료 조각은 `S1, S2…` id를 붙입니다. **근거 후보가 하나도 없으면 AI를 부르지 않고** "참고 자료에서 이 질문의 근거를 찾지 못했어요" 메시지를 돌려줍니다.
6. **출처 검증** (`tutor._check_citations`): 보내지 않은 id를 AI가 붙이면 "(근거 확인 안 됨)"으로 바꿉니다. 각 출처를 인용한 문장의 핵심 단어가 실제 자료에 들어 있는 비율이 0.2 미만이면 "출처 일치도 낮음"으로 표시합니다. AI가 근거 없이 답했다고 하면 출처를 모두 떼고 "참고 자료 근거 없음"으로 표시합니다.
7. 학습 가이드(`tutor.build_report`)도 과제 페이지(`A1, A2…`)와 강의 자료 조각(`S1…`)을 근거 id로 쓰고, 서버에서 실제로 보낸 id인지 다시 확인합니다.

### 2.5 인용 출처와 페이지 정보 표시

- 위치 표시는 `app.py`의 `source_label()`이 만듭니다. **PDF는 `p.3`**, **Word는 저장된 제목 경로나 `문단 3–10`**으로 보여줍니다.
- 과제 튜터 화면(`tutor_detail.html`)의 출처 칩은 `강의 자료 · 문서 제목 p.3` 또는 `과제 · 문서 제목 p.2` 형식이며, 챗봇 답변에는 `[S1]`, `[P1]` id가 앞에 붙습니다. 칩을 누르면 문서 원문 화면의 해당 페이지(`/documents/<id>#p<번호>`)로 이동합니다.
- 과제 분석 항목은 근거 페이지 링크와 원문 인용을 함께 보여 줍니다. 인용이 해당 페이지에 실제로 있는지 서버에서 공백을 무시하고 대조합니다.
- 챗봇 답변 아래 "검색된 자료 보기"를 펼치면 AI에게 보내지 않은 후보까지 포함해 검색 결과와 점수를 확인할 수 있습니다.
- 자료 검색 화면은 결과마다 `문서 제목 · p.3`, 의미 점수, 단어 일치 %, "근거 약함" 여부를 표시합니다.
- **수업 녹취록**은 `03:12~05:40`처럼 녹음 구간 시각으로 표시하고, 출처 종류는 `수업 녹취록`입니다. 링크는 문서 화면 대신 수업 녹음 상세 페이지의 해당 재생 구간(`/lectures/<id>?t=<초>`)으로 갑니다(`app.py`의 `source_href()`, `source_kind()`).
- 수업 녹음의 "강의 자료로 보강한 설명"은 `참고: 문서 제목 (p.3)` 형식으로 표시하고, 문서 원문 화면으로 연결합니다(페이지 위치로 바로 이동하지는 않음).

---

## 3. 데이터베이스 및 파일 저장 방식

### 3.1 데이터베이스 (PostgreSQL, 현재 AWS RDS)

- 스키마는 `db.py`의 `SCHEMA`에 있고, `python db.py` 또는 `python app.py` 실행 시 **없는 테이블만** 만듭니다(`CREATE TABLE IF NOT EXISTS`, 삭제·초기화 없음). 테이블은 12개입니다.
- 접속 정보는 `.env` 환경 변수에서만 읽습니다(4.3). 엔드포인트·비밀번호는 코드와 문서에 넣지 않습니다.
- 날짜·시각은 기존 화면과 같은 `YYYY-MM-DD HH:MM:SS` 문자열(TEXT)로, 기본 시간대 `Asia/Seoul`(`DB_TIMEZONE`)로 기록합니다. 임베딩 벡터는 `BYTEA`(float32)로 저장합니다.
- **파일 자체는 DB에 넣지 않습니다.** DB에는 원래 파일 이름, 저장 상대 경로, 추출한 텍스트만 들어갑니다.

| 표 | 내용 |
| --- | --- |
| `users` | 아이디, 비밀번호 해시 |
| `assignments` | 과제 (제목, 원문, 마감일 `due_date`, 완료 여부 `is_completed`, 제출 형식, 소유자, 연결된 문서 `document_id`). 문서가 연결된 과제 행 자체가 대시보드의 과제 일정입니다. |
| `requirements` | AI 과제 분석 결과 (범주, 내용, 근거 인용, 근거 페이지) |
| `todos` | 할 일 (과제, 제목, 예정일, 완료 여부) |
| `documents` | 올린 문서 (유형 `assignment`/`lecture`, 제목, 파일 이름, 저장 경로, 페이지 수, 과제 파일의 내용 해시 `content_hash`). 자료실에 등록한 수업 녹취록은 `lecture_note_id`가 있고 `stored_path`가 NULL |
| `document_pages` | 문서의 페이지(Word는 구역, 녹취록은 녹음 구간 묶음)별 텍스트와 위치 표시(`label`), 녹취록 재생 시각(`start_sec`, `end_sec`) |
| `chunks` | RAG 검색 조각 (페이지 번호, 텍스트, float32 임베딩, 모델 이름) |
| `tutor_reports` | 과제별 최신 학습 가이드(JSON) |
| `chat_messages` | 과제별 질문·답변 기록과 출처(JSON) |
| `quiz_items`, `quiz_attempts` | 이해도 확인 문제와 풀이·채점 기록 |
| `lecture_notes` | 수업 녹음 노트 (녹취록, 구간 타임스탬프 JSON, 요약 JSON, 원본 오디오 경로, 변환 모델, 길이) |

문서를 지우면 `document_pages`와 `chunks`도 함께 지워져(ON DELETE CASCADE) 바로 검색에서 빠집니다.

**마이그레이션 (수업 녹취록 자료실 등록, 2026-12-12):** 이미 만들어진 RDS DB에는 `db.py`의 `MIGRATIONS`가 `python app.py` 또는 `python db.py` 실행 시 자동으로 적용됩니다. 모두 추가형이며 여러 번 실행해도 안전합니다.

```sql
ALTER TABLE documents ALTER COLUMN stored_path DROP NOT NULL;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS lecture_note_id BIGINT REFERENCES lecture_notes(id) ON DELETE CASCADE;
CREATE UNIQUE INDEX IF NOT EXISTS idx_documents_lecture_note ON documents(lecture_note_id) WHERE lecture_note_id IS NOT NULL;
ALTER TABLE document_pages ADD COLUMN IF NOT EXISTS start_sec DOUBLE PRECISION;
ALTER TABLE document_pages ADD COLUMN IF NOT EXISTS end_sec DOUBLE PRECISION;
```

- **데이터 안전성:** 기존 행을 지우거나 값을 바꾸는 문장은 없습니다. 새 열은 NULL로 추가되고, 기존 PDF·Word 행의 `stored_path` 값은 그대로입니다. 전체가 한 트랜잭션(`with conn:`)으로 실행되어 중간에 실패하면 모두 되돌려집니다.
- **반복 실행:** `ADD COLUMN IF NOT EXISTS`, `CREATE ... IF NOT EXISTS`, `DROP NOT NULL`(이미 NULL 허용이면 아무 일도 안 함)만 쓰므로 여러 번 실행해도 오류가 나지 않습니다.
- **적용 기록:** 2026-12-12 `python db.py`로 AWS RDS(PostgreSQL 17.12)에 적용했습니다. 테이블 수는 12개 그대로입니다. 이 작업에서는 적용 전 RDS 스냅샷을 따로 찍지 않았습니다(추가형 변경이라 기존 행은 바뀌지 않음).

**마이그레이션 (대시보드 통합 일정, 2026-12-13):** 일정용 표를 따로 만들지 않습니다. 일정 목록은 `todos`(직접 추가한 할 일)와 `document_id`가 있는 `assignments`(업로드한 과제)를 합쳐 보여 주므로, 과제 하나가 두 번 나타나지 않습니다.

```sql
ALTER TABLE assignments ADD COLUMN IF NOT EXISTS is_completed INTEGER NOT NULL DEFAULT 0 CHECK (is_completed IN (0, 1));
ALTER TABLE documents ADD COLUMN IF NOT EXISTS content_hash TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS idx_documents_assignment_hash ON documents(user_id, content_hash, title)
    WHERE source_type = 'assignment' AND content_hash IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_assignments_document_unique ON assignments(document_id) WHERE document_id IS NOT NULL;
```

- **중복 방지:** 같은 사용자가 같은 파일(SHA-256)을 같은 제목으로 올리면 한 번만 저장합니다. 제목이 다르면 별도 과제입니다. `content_hash`가 없는 예전 과제는 보관 중인 원본 파일로 비교합니다.
- **정의 검증:** `IF NOT EXISTS`는 이름만 같아도 건너뛰므로, `db.py`의 `check_schedule_schema`가 적용 전후에 열의 타입·기본값·NOT NULL·CHECK와 인덱스 정의를 비교합니다. 다르면 전체를 롤백하고 서버를 시작하지 않습니다.
- **적용 기록:** 2026-12-13 수동 스냅샷(`ai-planner-before-schedule-20261213`)을 만든 뒤 AWS RDS(PostgreSQL 17.12)에 적용했습니다. 사전·사후 검증 통과, 기존 행(과제 3, 문서 5, 할 일 0) 내용이 그대로인 것을 확인하고 커밋했습니다. 테이블 수는 12개 그대로입니다.
- **롤백:** 아래 SQL을 실행하고 이전 코드(`instance/code-backup-20261213-schedule/`)로 되돌립니다(새 코드는 서버 시작 시 열을 다시 추가함). 과제 완료 표시와 파일 해시만 사라지고 과제·할 일·마감기한은 남습니다.

```sql
BEGIN;
DROP INDEX IF EXISTS idx_assignments_document_unique;
DROP INDEX IF EXISTS idx_documents_assignment_hash;
ALTER TABLE documents DROP COLUMN IF EXISTS content_hash;
ALTER TABLE assignments DROP COLUMN IF EXISTS is_completed;
COMMIT;
```

**백업 (다음에 스키마를 바꿀 때도 적용 전에):**
- AWS 콘솔 → RDS → 데이터베이스 선택 → 작업 → "스냅샷 생성"(수동 스냅샷). 복구는 스냅샷에서 새 인스턴스로 복원합니다.
- 또는 PC에서 `pg_dump`로 파일 백업 (비밀번호는 `PGPASSWORD` 환경 변수나 입력 프롬프트로, 명령줄에 적지 않기):

```powershell
pg_dump "host=<RDS 엔드포인트> port=5432 dbname=ai_planner user=postgres sslmode=verify-full sslrootcert=instance/certs/global-bundle.pem" -Fc -f instance/backup-ai_planner.dump
```

**롤백 (녹취록 자료실 기능을 되돌릴 때):** 녹취록 자료가 `stored_path`가 NULL인 유일한 행이므로, 먼저 그 행을 지워야 NOT NULL을 다시 걸 수 있습니다. 수업 노트(`lecture_notes`)와 PDF·Word 자료는 영향을 받지 않습니다. 롤백 후에는 이전 코드(`instance/code-backup-20261212-transcript/`)로 되돌려야 합니다(새 코드는 서버 시작 시 열을 다시 추가함).

```sql
BEGIN;
-- 1) 녹취록 자료 삭제 (document_pages, chunks는 CASCADE로 함께 삭제)
DELETE FROM documents WHERE lecture_note_id IS NOT NULL;
-- 2) 확인: 0이어야 다음 단계 진행 (0이 아니면 ROLLBACK 후 해당 행 확인)
SELECT COUNT(*) FROM documents WHERE stored_path IS NULL;
-- 3) 인덱스와 추가한 열 제거
DROP INDEX IF EXISTS idx_documents_lecture_note;
ALTER TABLE documents DROP COLUMN IF EXISTS lecture_note_id;
ALTER TABLE document_pages DROP COLUMN IF EXISTS start_sec;
ALTER TABLE document_pages DROP COLUMN IF EXISTS end_sec;
-- 4) stored_path NOT NULL 제약 복원
ALTER TABLE documents ALTER COLUMN stored_path SET NOT NULL;
COMMIT;
```

**`stored_path`가 NULL인 문서(녹취록) 처리:** 문서 다운로드 기능은 없고(원본 재생은 녹음 노트의 `/lectures/<id>/audio`만), 삭제는 `stored_path`가 있을 때만 파일을 지우며, 재처리는 녹취록이면 저장된 녹취록에서, 그 밖에 경로가 없는 문서는 저장된 텍스트로 처리해 오류가 나지 않습니다.

**사용자별 접근 제한:** `db.py`의 조회·수정·삭제 함수는 로그인한 사용자 id(`user_id`)를 조건으로 넣어, 다른 사용자의 문서·노트·할 일은 조회되지 않습니다(없는 것으로 처리되어 404).

### 3.2 파일 저장 (현재: 로컬 폴더, S3 아님)

| 파일 종류 | 브라우저 → 서버 경로 | 저장 위치 (상대 경로, `instance/uploads/` 기준) | DB에 저장하는 값 |
| --- | --- | --- | --- |
| 과제·강의 자료 PDF / Word | `POST /documents/assignment`, `POST /documents/lecture` | `<사용자 id>/<임의 32자 hex>.pdf` 또는 `.docx` | `documents.stored_path`(상대 경로), `filename`(원래 이름), 페이지별 텍스트 |
| 수업 녹음 | `POST /api/lectures` | `<사용자 id>/audio/<임의 32자 hex>.<확장자>` | `lecture_notes.stored_path`(상대 경로), `filename`, 녹취록·구간·요약 |

경로를 계산하는 코드:
- `db.py`: `BASE_DIR`(프로젝트 폴더) → `INSTANCE_DIR = os.path.join(BASE_DIR, "instance")`
- `app.py`의 `_upload_dir()`: `os.path.join(db.INSTANCE_DIR, "uploads")` → 실제 절대 경로는 `<프로젝트 폴더>\instance\uploads`
- 문서: `upload_document`에서 `stored_path = f"{사용자 id}/{uuid}.{형식}"`, `full_path = os.path.join(_upload_dir(), stored_path)`, `file.save(full_path)`
- 녹음: `api_transcribe_lecture`에서 `stored_path = f"{사용자 id}/audio/{uuid}.{확장자}"`, 같은 방식으로 절대 경로를 만들고 `open(..., "wb")`로 저장

원본 파일 보관 이유와 삭제:
- 문서 원본은 "다시 처리"(텍스트 재추출)에, 녹음 원본은 시간 표시를 눌러 재생하는 데 씁니다.
- 문서 삭제 시 DB 행(페이지·조각 포함)을 지운 뒤 로컬 파일을 지웁니다. 문서로 만든 과제와 할 일은 DB에 남지만, 과제 파일을 지우면 그 과제 일정은 대시보드에서 빠집니다.
- 녹음은 "원본만 삭제"(녹취록·요약 유지)와 "노트 전체 삭제"를 지원합니다.

### 3.3 예전 SQLite 데이터

- PostgreSQL로 바꾸면서 예전 SQLite 데이터는 옮기지 않았습니다. PostgreSQL에서는 새로 회원가입해서 사용합니다.
- 원본 `instance/planner.db`와 백업 `instance/backup-20261211-before-postgres/`(DB 파일과 `uploads` 복사본)는 지우지 않고 보존합니다. 현재 앱은 이 파일들을 쓰지 않습니다.

---

## 4. 실행 및 환경 변수 설정 방법 (Windows, PowerShell)

### 4.1 준비와 설치

#### 준비물

- Python 3 (Python 3.12.7(Anaconda)에서 실행·성능평가를 확인했습니다. 필요한 최소 버전은 **확인 필요**)
- 인터넷 연결 (패키지 설치, 처음 한 번 임베딩 모델 다운로드 약 220MB, OpenAI API 호출)
- OpenAI API 키 (AI 분석·학습 가이드·챗봇·채점·수업 녹음 기능에 필요)
- PostgreSQL: AWS RDS for PostgreSQL(현재 사용) 또는 로컬에 설치한 PostgreSQL. 아래 "4.3 데이터베이스 연결" 참고

#### 1) 프로젝트 폴더로 이동

```powershell
cd C:\Users\casey\ai-planner
```

#### 2) 가상환경 만들기 (권장)

다른 프로젝트와 패키지 버전이 섞이지 않도록 가상환경을 권장합니다. (`requirements.txt` 주석에 Anaconda 기본 `brotli` 버전이 너무 오래되어 문제가 된다는 메모가 있습니다.)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

스크립트 실행이 막혀 있다는 오류가 나면, 현재 PowerShell 창에서만 허용한 뒤 다시 활성화합니다.

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

> 참고: 현재 `.gitignore`에는 `.venv/`가 들어 있지 않습니다. Git을 사용할 경우 가상환경 폴더가 올라가지 않도록 주의하세요.

#### 3) 의존성 설치

```powershell
python -m pip install -U pip
pip install -r requirements.txt
```

#### 4) 환경 변수 파일 만들기

```powershell
Copy-Item .env.example .env
notepad .env
```

`.env`에 DB 연결 정보, `OPENAI_API_KEY`, `SECRET_KEY` 값을 채웁니다. 자세한 내용은 아래 "4.3 데이터베이스 연결"과 "4.5 환경 변수"를 보세요.

### 4.2 앱 실행

```powershell
python app.py
```

브라우저에서 <http://127.0.0.1:5000> 에 접속해 회원가입 후 사용합니다. (서버는 `127.0.0.1:5000`에서만 열립니다.) 종료는 터미널에서 `Ctrl + C`.

### 4.3 데이터베이스 연결

`db.py`는 두 가지 방식으로 연결 정보를 받습니다. `DB_HOST`가 있으면 값별 방식을 쓰고, 없으면 `DATABASE_URL`을 씁니다.

| 방식 | 사용하는 환경 변수 | 용도 |
| --- | --- | --- |
| 값별 (권장, 현재 RDS) | `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `PGPASSWORD` | 호스트·포트·DB 이름을 따로 적음. 비밀번호 URL 인코딩 불필요 |
| 한 줄 URL | `DATABASE_URL` | `postgresql://사용자:비밀번호@호스트:5432/DB이름` |

TLS는 환경에 따라 고릅니다.
- AWS RDS: `DB_SSLMODE=verify-full`, `DB_SSLROOTCERT=instance/certs/global-bundle.pem`. 호스트가 `*.rds.amazonaws.com`이면 이 두 값이 없을 때 `db.py`가 연결하지 않고 이유를 알려 줍니다.
- 로컬 PostgreSQL: 두 값을 비워 둡니다.

연결 확인 (성공하면 `DB 연결 성공`, `TLS: 사용 중 (TLSv1.x)`, `테이블 준비 완료: public 스키마에 테이블 12개`가 나옵니다. 비밀번호는 출력하지 않습니다):

```powershell
python db.py
```

#### AWS RDS에 연결하기 (현재 사용 중)

**RDS를 만들 때 확인할 설정**

- 엔진: PostgreSQL 15 이상. 15 이상은 `rds.force_ssl` 기본값이 1이라 TLS가 없는 접속은 거부됩니다.
- 퍼블릭 액세스: PC에서 접속하려면 "예"로 설정합니다.
- 보안 그룹 인바운드 규칙: 유형 PostgreSQL(TCP 5432), 소스는 **내 IP(/32)만** 허용합니다. `0.0.0.0/0`(인터넷 전체)은 쓰지 않습니다. 집이나 학교의 공인 IP가 바뀌면 이 규칙을 새 IP로 고쳐야 접속됩니다.
- 마스터 비밀번호는 `.env`에만 보관합니다.
- 초기 데이터베이스 이름: `ai_planner` (비워 두면 DB가 만들어지지 않으므로, 그럴 때는 접속해서 `CREATE DATABASE ai_planner;`를 실행합니다).

**① AWS 인증서 번들 내려받기** (`instance/`는 Git에 올라가지 않습니다)

```powershell
New-Item -ItemType Directory -Force instance\certs | Out-Null
Invoke-WebRequest https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem -OutFile instance\certs\global-bundle.pem
```

**② `.env` 값 바꾸기**

```
DB_HOST=<AWS 콘솔의 RDS 엔드포인트를 그대로>
DB_PORT=5432
DB_NAME=ai_planner
DB_USER=<마스터 사용자 이름>
PGPASSWORD=<RDS 마스터 비밀번호>
DB_SSLMODE=verify-full
DB_SSLROOTCERT=instance/certs/global-bundle.pem
```

실제 엔드포인트와 비밀번호는 `.env`에만 적습니다. 엔드포인트를 `...`처럼 줄여 쓰면 `db.py`가 "DB 호스트 이름이 올바르지 않아요"라고 알려 줍니다.

로컬 PostgreSQL로 돌아가려면 `DB_HOST` 줄들을 `#`으로 막고 로컬용 `DATABASE_URL`을 쓰며, `DB_SSLMODE`, `DB_SSLROOTCERT`를 비웁니다.

**③ 연결 확인**

```powershell
python db.py
python app.py
```

`TLS: 사용 중 (TLSv1.x)`가 나오면 인증서와 호스트 이름을 검증한 TLS 연결입니다. 주소가 `*.rds.amazonaws.com`인데 `DB_SSLMODE=verify-full`이나 인증서 파일이 없으면 `db.py`가 연결하지 않고 이유를 알려 줍니다.

자주 나는 오류:
- 연결 시간 초과(timeout): 보안 그룹의 내 IP 규칙, 퍼블릭 액세스 설정, 인스턴스 상태(사용 가능)를 확인하세요.
- `password authentication failed`: `DB_USER`와 `PGPASSWORD`(또는 `DATABASE_URL` 안의 비밀번호와 URL 인코딩)를 확인하세요.
- `certificate verify failed`: 인증서 파일 경로와 `DB_HOST`가 RDS 엔드포인트와 정확히 같은지 확인하세요.
- `UnicodeError: label empty or too long` 또는 "DB 호스트 이름이 올바르지 않아요": 호스트에 줄여 쓴 주소나 URL 전체가 들어갔습니다. 엔드포인트만 그대로 넣으세요.

#### 로컬 PostgreSQL에 연결하기 (선택)

**① 앱 전용 DB 사용자와 데이터베이스 만들기 (로컬)**

설치할 때 정한 `postgres` 관리자 비밀번호로 접속합니다. 경로의 버전 번호(예: `17`)는 설치한 버전에 맞게 바꿉니다.

```powershell
& "C:\Program Files\PostgreSQL\17\bin\psql.exe" -U postgres -h localhost
```

`psql` 안에서 한 줄씩 실행합니다. `\password`를 쓰면 비밀번호가 화면과 명령 기록에 남지 않습니다.

```sql
CREATE ROLE ai_planner LOGIN;
\password ai_planner
CREATE DATABASE ai_planner OWNER ai_planner;
\q
```

**② `.env`에 연결 주소 적기**

```
DATABASE_URL=postgresql://ai_planner:<비밀번호>@localhost:5432/ai_planner
DB_SSLMODE=
DB_SSLROOTCERT=
```

로컬은 `DB_SSLMODE`, `DB_SSLROOTCERT`를 비워 둡니다. 비밀번호에 `@ : / ? # %` 같은 문자가 있으면 URL 인코딩해서 적어야 합니다.

```powershell
python -c "import urllib.parse, getpass; print(urllib.parse.quote(getpass.getpass('비밀번호: '), safe=''))"
```

**③ 연결 확인과 테이블 만들기**

```powershell
python db.py
```

`DB 연결 성공`, `TLS: ...`, `테이블 준비 완료: public 스키마에 테이블 12개`가 나오면 정상입니다. `CREATE TABLE IF NOT EXISTS`만 쓰므로 여러 번 실행해도 기존 데이터는 지워지지 않습니다. `python app.py`도 시작할 때 같은 작업을 합니다.

예전 SQLite(`instance/planner.db`) 데이터는 PostgreSQL로 옮기지 않습니다. PostgreSQL로 바꾼 뒤에는 새로 회원가입해서 사용합니다.

### 4.4 RAG 점검 스크립트 (선택)

```powershell
python check_rag.py
python check_rag.py --document 1 --q1 "질문1" --q2 "질문2" --q3 "질문3"
```

실제 AI를 호출하므로 질문마다 API 요금이 조금 듭니다.

수업 녹취록 자료실 등록 기능은 아래 스크립트로 점검합니다. 임시 테스트 계정 2개(`zz_test_a_…`, `zz_test_b_…`)를 만들어 등록·중복 방지·자료실 표시·검색·챗봇 출처·삭제·권한·기존 PDF/Word 검색을 확인하고, 끝나면 그 계정의 데이터만 지웁니다. 음성 인식 API는 부르지 않습니다.

```powershell
python check_transcript_library.py             # 챗봇 응답은 흉내 내서 검사 (API 요금 없음)
python check_transcript_library.py --with-llm  # 챗봇 답변을 실제 AI로 1번 생성
```

2026-12-12 실제 환경(AWS RDS + PC 로컬 임베딩 모델, `--with-llm`) 점검 결과는 아래 "테스트 결과"에 있습니다. PDF·Word 재처리·삭제 회귀 항목(8-1)이 추가되어 항목 수는 46개입니다.

#### 테스트 결과 (수업 녹취록 자료실 등록, 2026-12-12, 실제로 실행한 것만)

| 실행 | 환경 | 결과 |
| --- | --- | --- |
| `python db.py` | AWS RDS (PostgreSQL 17.12, TLS 1.3) | 마이그레이션 적용, 테이블 12개 |
| `python check_transcript_library.py --with-llm` (1차, 42개 항목) | AWS RDS + PC 로컬 임베딩 + OpenAI 1회 | 42/42 통과 |
| `python check_transcript_library.py` (2차, 회귀 항목 포함 46개, 챗봇 응답은 흉내) | AWS RDS + PC 로컬 임베딩 (OpenAI 호출 없음) | 46/46 통과 |

위 점검은 미리 만든 예시 녹취록을 썼습니다. 실제 수업 녹취록(`녹음강의1.m4a`) 등록과 PDF·녹취록 통합 검색은 성능평가 스크립트(8번)에서 임시 테스트 계정으로 확인했습니다.

아직 확인하지 않은 것: 실제 브라우저에서 출처나 시간 표시를 눌렀을 때 녹음이 정확히 그 시점부터 재생되는지(링크 주소와 페이지 열림까지만 확인), 녹취록이 등록된 상태에서 AI 학습 가이드의 실제 생성 결과(검색 범위에 녹취록이 포함되는 것까지만 확인).

### 4.5 환경 변수

앱은 실행할 때 프로젝트 폴더의 `.env` 파일을 읽습니다(`app.py`, `check_rag.py`, `db.py`의 `load_dotenv`). 값의 예시는 `.env.example`(비밀 값 없음)을 보세요. 실제 값은 이 문서에 적지 않습니다.

| 이름 | 필수 | 기본값(코드 기준) | 사용 위치 | 설명 |
| --- | --- | --- | --- | --- |
| `DB_HOST` | 예(또는 `DATABASE_URL`) | 없음 | `db.py` | DB 서버 주소만 적습니다(RDS는 콘솔의 엔드포인트를 줄이지 않고 그대로). 값이 있으면 `DATABASE_URL` 대신 아래 `DB_*` 값으로 연결합니다. |
| `DB_PORT` | 아니요 | `5432` | `db.py` | DB 포트 |
| `DB_NAME` | 아니요 | `ai_planner` | `db.py` | 데이터베이스 이름 |
| `DB_USER` | 예(RDS) | 없음 | `db.py` | DB 사용자 이름 |
| `DATABASE_URL` | `DB_HOST`가 없을 때 | 없음 | `db.py` | 연결 주소를 한 줄로 적는 방식. `postgresql://사용자:비밀번호@호스트:5432/DB이름` (비밀번호 특수문자는 URL 인코딩) |
| `DB_SSLMODE` | RDS는 예 | 비움(드라이버 기본값) | `db.py` | TLS 방식. 로컬은 비워 둠, RDS는 `verify-full` |
| `DB_SSLROOTCERT` | RDS는 예 | 비움 | `db.py` | `verify-full`에 쓸 AWS 인증서 번들 경로. 상대 경로는 프로젝트 폴더 기준 (예: `instance/certs/global-bundle.pem`) |
| `PGPASSWORD` | 예(`DB_HOST` 방식) | 비움 | PostgreSQL 드라이버(libpq)가 자동으로 읽음 | DB 비밀번호. `DB_HOST` 방식에서는 여기에 적습니다. URL 인코딩이 필요 없음 |
| `DB_TIMEZONE` | 아니요 | `Asia/Seoul` | `db.py` | 작성 시각(`created_at`)을 기록할 시간대 |
| `OPENAI_API_KEY` | 예 | 없음 | `llm.py`, `lecture_audio.py` (openai 패키지가 자동으로 읽음) | OpenAI API 키 |
| `SECRET_KEY` | 권장 | 실행마다 임의 값 | `app.py` | 로그인 세션 서명용. 비워 두면 서버를 다시 켤 때마다 로그아웃됩니다. |
| `OPENAI_MODEL` | 아니요 | `gpt-6.2-astra` | `llm.py` | 분석·가이드·챗봇·채점·요약에 쓰는 모델 |
| `OPENAI_REASONING_EFFORT` | 아니요 | 비움(모델 기본값) | `llm.py` | `low` / `medium` / `high` |
| `OPENAI_TRANSCRIBE_MODEL` | 아니요 | `whisper-1` | `lecture_audio.py` | 음성 변환 모델. `whisper-1`일 때만 구간 타임스탬프 제공 |
| `OPENAI_TRANSCRIBE_LANGUAGE` | 아니요 | 비움(자동 감지) | `lecture_audio.py` | 강의 언어 코드 (예: `ko`) |
| `EMBEDDING_MODEL` | 아니요 | `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` | `embeddings.py` | 로컬 임베딩 모델. 바꾸면 기존 문서를 "다시 처리"해야 검색됩니다. |
| `RAG_MIN_SCORE` | 아니요 | `0.6` | `rag.py` | 근거로 인정할 의미 점수 기준 |
| `RAG_MIN_LEXICAL` | 아니요 | `0.3` | `rag.py` | 근거로 인정할 핵심 단어 일치 비율 |

`SECRET_KEY`는 아래 명령으로 임의 문자열을 만들어 넣을 수 있습니다.

```powershell
python -c "import secrets; print(secrets.token_hex(32))"
```

### 4.6 비밀 값을 Git에 올리지 않기

- `.env`는 `.gitignore`에 들어 있어 Git에 올라가지 않습니다. 키는 **`.env`에만** 적고, `.env.example`이나 코드, README, 스크린샷에는 적지 마세요.
- `.gitignore`가 제외하는 것: `.env`와 `.env.*`(단 `.env.example`은 포함), 인증서·키 파일(`*.pem`, `*.key` 등), `instance/` 전체(예전 SQLite DB, 업로드 파일, 녹음, 임베딩 모델 캐시, 백업), `*.db`·`*.sqlite3`, 음성 파일(`*.mp3`, `*.m4a`, `*.wav` 등), 임시 파일, 가상환경(`.venv/`, `venv/`), Python 캐시, 로그, 편집기·운영체제 파일.
- `instance/` 안에는 `.env` 백업 파일(`env-backup-*.env`)처럼 비밀 값이 든 파일도 있으므로, `instance/`를 Git에 올리거나 다른 곳으로 공유하지 마세요.
- 커밋 전에 `git status`로 `.env`가 목록에 없는지 확인하세요.
- 실수로 키를 올렸다면 OpenAI 대시보드에서 해당 키를 바로 삭제하고 새 키를 발급하세요.
- DB 비밀번호와 RDS 엔드포인트도 같은 규칙입니다. `.env`에만 적고 README·코드·스크린샷에는 넣지 않습니다. 비밀번호가 노출되면 DB 사용자 비밀번호를 바로 바꾸세요.

---

## 5. 향후 계획

### 5.1 PDF·음성 파일을 Amazon S3에 저장하도록 확장 (아직 구현되지 않음)

현재 파일은 PC의 `instance/uploads/`에만 저장됩니다. 아래는 **계획**이며, 코드는 아직 없습니다.

- **목표:** PDF·Word·녹음 원본을 비공개 S3 버킷에 저장하고, DB(RDS)에는 S3 객체 키와 파일 정보만 저장합니다. 그러면 DB와 파일이 모두 AWS에 있어 다른 PC에서도 같은 데이터를 쓸 수 있습니다.
- **저장 방식 선택:** `FILE_STORAGE=local|s3` 설정으로 고르게 하고, 기본값은 지금처럼 `local`로 둘 계획입니다.
- **버킷 설정:** 퍼블릭 액세스 차단, 기본 암호화. 버킷 이름·리전·자격 증명은 환경 변수로만 관리합니다(코드·README에 넣지 않음).
- **IAM 권한:** 앱 전용 사용자에게 해당 버킷의 정해진 접두사에 대한 업로드·읽기·삭제만 허용합니다.
- **접근 제어:** 로그인한 소유 사용자인지 DB에서 확인한 뒤에만, 짧은 시간만 유효한 임시 서명 URL로 다운로드·재생을 허용합니다.
- **업로드 순서:** 텍스트 추출(녹음은 변환) → S3 업로드 → DB 저장. S3 업로드가 실패하면 DB에 아무것도 남기지 않고, DB 저장이 실패하면 방금 올린 객체를 지웁니다.
- **재시도 가능한 삭제:** DB와 S3를 하나의 트랜잭션으로 보지 않습니다. DB에서 행을 지우면서 같은 트랜잭션 안에서 "지워야 할 S3 키"를 별도 표에 기록하고, 커밋 후 S3 삭제를 시도합니다. 실패하면 기록을 남겨 두고 사용자에게 알리며, 나중에 다시 시도합니다.
- **기존 로컬 파일:** 로컬 파일을 S3로 복사하는 별도 스크립트를 두되, 로컬 원본은 자동으로 지우지 않습니다.
- **비용:** S3는 저장 용량, 요청 수, 인터넷 전송량에 따라 요금이 나옵니다. 구현 전에 AWS Pricing Calculator로 확인합니다.

### 5.2 Flask 앱 온라인 배포 (아직 하지 않음)

현재 Flask 앱은 개발용 서버로 PC의 `127.0.0.1:5000`에서만 실행되며, 인터넷에서 접속할 수 있는 배포 주소는 없습니다. 배포 방식(서버 종류, 운영용 WSGI 서버, HTTPS, 비밀 값 관리, RDS 보안 그룹 변경)은 아직 정하지 않았습니다. GitHub Pages(7번)는 정적 소개 페이지만 올리는 것이고 Flask 앱 배포가 아닙니다.

### 5.3 그 밖의 계획

| 항목 | 상태 |
| --- | --- |
| PDF·Word·녹음 파일을 Amazon S3에 저장 | 계획 중 (위 5.1) |
| Flask 앱 온라인 배포 | 계획 중 (위 5.2) |
| 강의 녹음 파일 업로드 | 구현됨. 실제 M4A 녹음(3GP 형식 포함)으로 확인 |
| 음성 텍스트 변환 | 구현됨. 실제 OpenAI API(`whisper-1`)로 약 4분 녹음 인식 확인. 정확도 평가와 긴 강의 처리는 미검증 |
| 문장별 시간 정보 | 부분 구현: `whisper-1`이 주는 **구간(segment) 단위** 시간만 표시합니다. 문장(또는 단어) 단위 시간은 계획 중 |
| 강의 요약 및 복습 질문 생성 | 구현됨. 실제 녹취록으로 요약·핵심 개념·예시·복습 질문 생성 확인 (내용 품질 평가는 하지 않음) |
| 강의 자료 RAG 연계 | 구현됨: 요약의 핵심 개념으로 내 강의 자료를 검색해 설명 보강(실제 실행 확인, 보충 설명 6개 생성) |
| 수업 녹취록 자료실 등록·통합 검색 | 구현됨: 녹취록을 자료실에 등록해 PDF·Word 강의 자료와 함께 검색. 실제 녹취록으로 등록·검색 확인 |
| 브라우저에서 시간 표시 클릭 재생 정확도 확인 | 확인 필요 (코드는 구현됨, 실제 브라우저 검증 전) |
| 커뮤니티(자료 공유) | 계획 중. DB에 `community` 유형과 `visibility` 열만 준비되어 있고 화면·기능은 없습니다. |
| 캘린더 | 계획 중. 현재 캘린더 화면이나 연동 기능은 없습니다. |
| 과제 마감일 자동 추출 | 계획 중 (직접 입력은 구현됨) |
| 스캔 PDF(OCR) 지원 | 계획 중 |

---

## 6. 현재 한계와 참고사항

코드와 설정으로 확인되는 내용입니다.

- 수업 녹음 복습 기능은 실제 API 키·실제 M4A 녹음(약 4분, 1개)으로 동작을 확인했습니다. **음성 인식 정확도, 브라우저에서 시간 표시 클릭 시 재생 위치 정확도, 긴 강의(수십 분 이상) 처리 시간은 아직 검증하지 않았습니다.**
- 기본 LLM 모델 `gpt-6.2-astra`는 현재 API 키로 호출되는 것을 성능평가에서 확인했습니다(6개 AI 기능 모두 성공). 다른 모델을 쓰려면 `.env`의 `OPENAI_MODEL`로 바꿀 수 있습니다.
- 스캔한 이미지 PDF(글자가 없는 PDF)는 지원하지 않습니다. OCR 기능은 없습니다.
- 예전 Word 형식(.doc)과 암호가 걸린 문서는 읽지 못합니다.
- 문서는 20MB·PDF 300페이지·Word 500구역까지, 녹음은 25MB까지 올릴 수 있습니다. 녹취록이 12만 자를 넘으면 앞부분만 요약합니다.
- 처음 검색·문서 처리 때 임베딩 모델(약 220MB)을 내려받으므로 인터넷이 필요합니다. 내려받지 못하면 문서는 저장되지만 검색용 처리는 되지 않습니다.
- 임베딩 모델을 바꾸면 기존 문서는 문서 화면에서 "다시 처리"해야 검색됩니다.
- 예전 방식으로 추출해 띄어쓰기가 거의 없는 과제 파일은 화면에 "텍스트 다시 추출 후 처리" 안내가 나옵니다.
- 검색은 DB의 모든 조각 벡터를 불러와 계산하는 방식입니다. 조각 125개 기준 검색 1회 약 3.2~3.5초였고, 대부분이 RDS에서 조각을 불러오는 시간이었습니다(점수 계산은 수십 ms, 8번). 자료가 아주 많아질 때의 속도는 아직 측정하지 않았습니다.
- 서버는 Flask 개발 서버로 `127.0.0.1:5000`에서만 실행됩니다. 외부 배포 설정은 없습니다.
- `SECRET_KEY`를 비워 두면 서버를 다시 켤 때마다 다시 로그인해야 합니다.
- 과제 마감기한은 직접 입력합니다. 과제 파일에서 마감일을 자동으로 뽑는 기능은 없습니다.
- 서로 다른 과제인데 파일과 제목이 모두 같으면 기존 과제로 연결됩니다. 따로 저장하려면 제목을 다르게 입력합니다.
- `requirements.txt`에 버전 상한이 없어, 나중에 설치하는 패키지 버전에 따라 동작이 달라질 수 있습니다. 패키지 버전 충돌 시 `llm.py`가 `pip install -U -r requirements.txt` 실행을 안내합니다.
- 별도 테스트 폴더(pytest 등)는 없고, 점검 스크립트 `check_rag.py`, `check_transcript_library.py`(자동 회귀 점검 46개 항목), 성능평가 스크립트 `perf_benchmark.py`가 있습니다.
- DB 함수는 부를 때마다 새로 연결(TLS 포함)합니다. RDS가 `ap-southeast-2`(시드니)에 있어, 측정 결과 새 연결 1개에 약 1.8~2.0초, DB 함수 1번 호출에 약 2.0~2.6초가 걸렸습니다(8번). 문서 등록·검색 시간의 대부분이 이 RDS 왕복 시간입니다.
- 예전 SQLite 데이터는 PostgreSQL로 옮기지 않았습니다. 원본은 `instance/planner.db`와 `instance/backup-20261211-before-postgres/`에 그대로 있습니다.
- 업로드 파일(PDF, Word, 녹음)은 PC의 `instance/uploads/`에만 저장됩니다. 다른 PC에서 같은 RDS에 연결하면 DB에는 문서 정보가 보이지만 원본 파일은 없어서 "다시 처리"·녹음 재생이 되지 않습니다. S3 저장은 아직 구현되지 않았습니다(5번 향후 계획).
- RDS 연결 상태에서 문서 등록, 녹취록 등록, 검색, AI 기능은 서비스 함수와 점검 스크립트로 확인했습니다. 실제 브라우저로 모든 화면을 하나씩 눌러 보는 전체 화면 점검은 **확인 필요**입니다.

---

## 7. GitHub Pages 소개 페이지

`docs/` 폴더에는 프로젝트를 소개하는 정적 웹 페이지(`index.html`, `style.css`, `script.js`)가 있습니다.

- 목적, 주요 기능, 기술 스택, 현재 아키텍처와 데이터 흐름, 향후 계획을 보여 줍니다.
- 순수 HTML·CSS·JavaScript이며, Flask API나 데이터베이스에 접속하지 않고 외부 요청도 보내지 않습니다. 비밀번호·API 키·RDS 엔드포인트는 들어 있지 않습니다.
- Flask 앱 자체는 GitHub Pages에서 실행되지 않습니다(Pages는 정적 파일만 제공).
- 로컬에서 미리 보기: `docs\index.html`을 브라우저로 열면 됩니다.

### GitHub Pages로 배포하는 방법

1. 이 프로젝트를 GitHub 저장소에 올립니다(`docs/` 폴더 포함). 올리기 전에 `git status`로 `.env`, `instance/`가 목록에 없는지 확인하세요.
2. GitHub 저장소 화면에서 **Settings → Pages**로 이동합니다.
3. **Build and deployment → Source**를 **Deploy from a branch**로 고릅니다.
4. **Branch**를 기본 브랜치(예: `main`), 폴더를 **`/docs`**로 고른 뒤 **Save**를 누릅니다.
5. 몇 분 뒤 같은 Pages 화면에 사이트 주소(보통 `https://<GitHub 사용자 이름>.github.io/<저장소 이름>/`)가 표시됩니다.

참고: 무료 GitHub 계정은 공개 저장소에서 Pages를 사용할 수 있습니다. 공개 저장소의 코드와 커밋 기록은 누구나 볼 수 있으므로, 비밀 값이 기록에 남지 않았는지 먼저 확인하세요.

---

## 8. 테스트 및 성능평가

2026-12-12에 `perf_benchmark.py`로 측정한 결과입니다. 최종 통합 결과는 `perf_results/final_report_20261212/`(`01_integrated_results.csv`, `02_api_tokens_cost.csv`)에 있고, 원자료(회차별 값, 입력 특성, 측정 환경, 데이터 보존 확인)는 `perf_results/20261212_192203/`에 있습니다. 아래 숫자는 이 CSV 값을 그대로 옮긴 것입니다.

### 8.1 측정 환경과 방법

| 항목 | 내용 |
| --- | --- |
| PC | Windows 11, Intel Core i7-13650HX(14코어 20스레드), RAM 약 24GB, Python 3.12.7 (Anaconda) |
| DB | AWS RDS for PostgreSQL 17.12 (`ap-southeast-2`, TLS 1.3). PC는 한국에서 접속 |
| 임베딩 | `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` (fastembed/ONNX, 로컬 CPU, 384차원) |
| AI 모델 | `gpt-6.2-astra`(분석·가이드·챗봇·요약·보충 설명), `whisper-1`(음성 인식) |
| 비API 기능 | 같은 조건에서 **3회 반복**해 평균·최소·최대·표준편차 계산. 1차·2차 두 번 실행 |
| AI API 기능 | 비용 때문에 **기능별 1회** 실행. 6개 기능 모두 성공 |
| 입력 데이터 | 과제 PDF 1개(4쪽), 강의 PDF 2개(49쪽, 37쪽), 실제 수업 녹음 `녹음강의1.m4a`(약 239.3초, 3.9MB)와 그 녹취록(1,864자, 36개 구간). Word 파일은 테스트 파일이 없어 **미측정** |
| 데이터 보호 | 임시 계정(`perftest_…`)에만 테스트 데이터를 저장하고 측정 후 삭제. 실행 전후 표별 행 수와 기존 데이터 지문(md5), 원본 파일 해시가 모두 같음을 확인 |

### 8.2 음성 처리 파이프라인 (실제 OpenAI API, 1회)

| 단계 | 시간 | 결과 |
| --- | --- | --- |
| 원본 음성 길이 | 약 239.3초 | `녹음강의1.m4a` |
| Whisper 음성 인식 (전송·인식·수신) | 약 16.6초 | 1,864자, 36개 구간 타임스탬프 |
| RTF (인식 시간 ÷ 음성 길이) | 약 0.069 | 1보다 작을수록 실시간보다 빠름 |
| 수업 요약 생성 | 약 19.7초 | 핵심 개념 6개 포함 |
| RAG 보충 설명 생성 | 약 18.1초 (AI 응답 대기 12.3초) | 보강 상태 `ok`, 보충 설명 6개 |
| **전체 음성 처리 (인식+요약+보충)** | **약 54.4초** | |

### 8.3 AI API 기능 (기능별 1회)

| 기능 | 전체 시간 | AI 응답 대기 | 입력 / 출력 토큰 | 추정 비용(USD) |
| --- | --- | --- | --- | --- |
| AI 과제 분석 | 26.0초 | 17.7초 | 2,102 / 1,311 | 0.069 |
| AI 학습 가이드 생성 | 61.2초 | 44.7초 | 4,916 / 2,671 | 0.146 |
| RAG 챗봇 답변 생성 | 22.3초 | 8.4초 | 2,480 / 322 | 0.033 |
| Whisper 음성 인식 | 16.6초 | 16.6초 | 음성 239.3초 | 0.024 |
| 수업 요약 생성 | 19.7초 | 19.7초 | 1,796 / 1,219 | 0.063 |
| RAG 기반 수업 보충 설명 | 18.1초 | 12.3초 | 2,302 / 667 | 0.045 |
| **합계** | | | 13,596 / 6,190 | **약 0.38** |

- 추정 비용은 스크립트에 넣은 가정 단가(입력 $8 / 출력 $40 per 1M 토큰, Whisper $0.006/분)로 계산한 값입니다. 실제 청구 금액과 대조하지 않았고, 실제 단가가 더 낮으면 비용이 과대 추정되었을 수 있습니다.
- "AI 응답 대기"를 뺀 나머지는 RAG 검색·DB 저장·후처리 시간이며, 대부분 RDS 왕복 시간입니다.

### 8.4 비API 기능 (3회 반복 평균, 1차 / 2차)

| 기능 | 입력 | 1차 평균 | 2차 평균 |
| --- | --- | --- | --- |
| RDS 새 연결 (TLS 포함) | 연결 1개 | 2.00초 | 1.79초 |
| RDS `SELECT 1` 왕복 | 10회 평균 | 0.32초 | 0.28초 |
| DB 함수 방식 (연결+SELECT+종료) | 1회 | 2.59초 | 2.02초 |
| 문서 등록 전체 (추출~검색 준비) | 과제 PDF 4쪽, 5개 청크 | 13.4초 | 12.2초 |
| 문서 등록 전체 | 강의 PDF 49쪽, 83개 청크 | 30.0초 | 27.7초 |
| 문서 등록 전체 | 강의 PDF 37쪽, 37개 청크 | 22.9초 | 16.3초 |
| **녹취록 자료실 등록 전체** | 실제 녹취록, 4개 페이지·5개 청크 | **9.7초** | **9.5초** |
| 하이브리드 RAG 검색 (`rag.search`) | 조각 125개, 질의 "스테이블 디퓨전 모델" | 3.5초 | 3.4초 |
| 하이브리드 RAG 검색 (`rag.search`) | 조각 125개, 질의 "우주 공간에 떠 있는 고양이" | 3.2초 | 3.4초 |
| 임베딩 모델 최초 로딩 (측정 프로세스, 1회) | | 3.6초 | 3.8초 |
| Word 텍스트 추출 | Word(.docx) | 미측정 | 미측정 (테스트 파일 없음) |

- 녹취록 등록 9.7초 중 문서·페이지 저장 약 3.4초, 조회 약 2.9초, 청크·벡터 저장 약 3.1초가 RDS 작업이고, 페이지 구성·청킹은 1ms 미만, 임베딩은 0.05~0.35초였습니다. **Whisper API를 부르지 않으므로 추가 음성 인식 비용이 없습니다.**
- 검색 3초대 중 RDS에서 조각·벡터를 불러오는 시간이 약 3.2~3.5초이고, 질의 임베딩과 점수 계산·정렬은 합쳐 수십 ms 이내였습니다.
- 통합 검색 확인: 같은 계정에 PDF 강의 자료 2개와 녹취록을 등록한 상태에서, "우주 공간에 떠 있는 고양이" 질의의 1위는 녹취록 구간(`01:30~02:53`), 2·3위는 PDF 페이지였습니다. "스테이블 디퓨전 모델" 질의는 PDF 페이지가 1~3위였습니다. 두 질의 모두 단계별 측정과 서비스 함수 결과의 순위가 같았습니다.

### 8.5 자동화 회귀 테스트

| 실행 | 환경 | 결과 |
| --- | --- | --- |
| `python check_transcript_library.py --with-llm` (42개 항목) | AWS RDS + 로컬 임베딩 + OpenAI 1회 | 42/42 통과 |
| `python check_transcript_library.py` (PDF·Word 재처리·삭제 회귀 포함 46개 항목) | AWS RDS + 로컬 임베딩 | **46/46 통과** |

점검 항목: 녹취록 등록, 중복 등록 방지, 자료실 표시, 녹취록 검색, 챗봇 출처, 자료실 삭제, 사용자별 접근 권한, 기존 PDF·Word 검색 유지와 재처리·삭제, 원본 녹음·노트 삭제 시 정리. 예시 녹취록과 임시 테스트 계정 2개를 쓰고 끝나면 삭제합니다(4.4 참고).

### 8.6 결과 해석과 한계

- 문서 등록·녹취록 등록·검색 시간의 대부분은 시드니 리전 RDS와의 왕복 시간입니다. DB 함수가 호출마다 새 TLS 연결을 열기 때문에(약 2초), 연결 재사용(커넥션 풀)이나 가까운 리전을 쓰면 줄어들 여지가 있습니다(아직 적용하지 않음).
- AI API 결과는 기능별 **1회 실행** 값이라 응답 시간의 편차는 알 수 없습니다.
- 음성 관련 결과는 약 4분 녹음 **1개**로만 측정했습니다. 긴 강의(수십 분 이상)의 처리 시간, 25MB 제한에 가까운 파일, 음성 인식 정확도(오류율 등)는 측정하지 않았습니다.
- AI 결과물(분석·학습 가이드·요약·보충 설명)의 내용 품질은 평가하지 않았고, 생성 성공 여부와 시간·토큰만 측정했습니다.
- 브라우저에서 시간 표시·출처를 눌렀을 때의 재생 위치 정확도와 화면 응답 시간은 측정하지 않았습니다(서비스 함수 수준 측정).
- PC 1대, 특정 날짜의 네트워크 상태에서 측정한 값이라 환경에 따라 달라질 수 있습니다.
