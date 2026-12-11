# AI 과제 플래너

대학생이 과제 안내문과 강의 자료를 올리면, AI가 **올린 자료만 근거로** 과제를 정리하고 학습 방향을 안내하며, 할 일과 수업 복습까지 한곳에서 관리할 수 있게 돕는 Flask 웹 앱입니다.

> 현재 상태 요약 (코드 기준)
> - Python Flask 웹 앱 + HTML·CSS·JavaScript 화면
> - 데이터베이스: PostgreSQL. 현재 AWS RDS for PostgreSQL(리전 `ap-southeast-2`, DB 이름 `ai_planner`)에 TLS로 연결. `python db.py`로 연결 성공과 `public` 스키마 테이블 12개 생성을 확인함
> - 업로드한 PDF·Word·음성 파일: **PC 로컬 폴더**(`instance/uploads/`)에 저장. **S3 연동은 아직 구현되지 않음**
> - RDS 엔드포인트, 비밀번호, API 키는 이 문서에 적지 않고 `.env` 환경 변수로만 관리
> - Flask 앱은 PC에서 `127.0.0.1:5000`으로만 실행. **온라인 배포는 아직 하지 않음**
> - `docs/`: GitHub Pages용 정적 소개 페이지 (앱·DB에 접속하지 않음, 7번 참고)

## 목차

1. 프로젝트 개요와 주요 기능
2. 현재 시스템 아키텍처와 데이터 흐름
3. 데이터베이스 및 파일 저장 방식
4. 실행 및 환경 변수 설정 방법
5. 향후 계획
6. 현재 한계와 참고사항
7. GitHub Pages 소개 페이지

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
| 대시보드 | `/` | 오늘 할 일, 기한 지남, 남은 할 일, 완료 개수와 오늘·다가오는 할 일 목록 |
| 할 일 관리 | `/todos`, `/completed` | 과제를 골라(또는 새 과제를 만들어) 할 일 추가, 예정일 지정, 완료 처리, 삭제. 화면은 `static/app.js`가 `/api/todos` API를 호출합니다. |
| 과제 파일 업로드 | `/tutor` | PDF 또는 Word(.docx) 과제 파일을 올리면 텍스트를 추출해 저장하고, 같은 제목의 과제를 만들어 할 일 화면에서 고를 수 있게 합니다. |
| 강의 자료 업로드(자료실) | `/library` | 강의 자료나 참고 문서(PDF, .docx)를 올려 AI 튜터의 근거 자료로 사용합니다. |
| 문서 원문 보기 / 다시 처리 / 삭제 | `/documents/<id>` | 페이지(구역)별 추출 텍스트 확인, 원본에서 텍스트를 다시 추출해 검색용으로 다시 처리, 문서 삭제 |
| 자료 검색 | `/search` | 강의 자료 또는 과제 파일 범위를 골라 RAG 검색. 결과마다 의미 점수, 단어 일치 비율, 근거 약함 여부와 페이지 위치를 표시합니다. |
| AI 과제 분석 | `/tutor/<id>` → "분석" | 과제 파일을 과제 목적 / 요구사항 / 제출물 / 제약 조건으로 정리하고, 항목마다 근거 페이지와 원문 인용을 붙입니다. |
| AI 학습 가이드 | `/tutor/<id>` → "학습 가이드" | 출제 의도, 필요한 배경지식(강의 자료 근거), 권장 학습 순서, 이해도 확인 문제와 모범 답을 만듭니다. 강의 자료에 없는 개념은 설명을 비워 "근거 없음"으로 표시합니다. |
| 이해도 확인 문제 풀이 | `/tutor/<id>` → 문제 | 서술형 답을 제출하면 AI가 맞음 / 부분적으로 맞음 / 다시 생각해 봐요로 채점하고, 빠진 포인트·힌트·다시 볼 자료를 알려 줍니다. 풀이 기록이 저장됩니다. |
| 과제 질문 챗봇 | `/tutor/<id>` → 추가 질문 | 과제 파일과 강의 자료에서 검색한 내용만 근거로 답하고, 문장마다 `[P1]`, `[S1]` 형식의 출처를 붙입니다. 대화 기록 저장 및 지우기 지원 |
| 수업 녹음 복습 | `/lectures`, `/lectures/<id>` | 녹음 파일 업로드 → 음성 텍스트 변환(구간별 시간 포함) → 요약·핵심 개념·예시·복습 질문 생성 → 내 강의 자료(RAG)로 설명 보강. 시간 표시를 누르면 그 시점부터 재생됩니다. **아래 참고: 실제 API 키와 실제 녹음으로는 아직 테스트하지 않았습니다(확인 필요).** |
| 설정 | `/settings` | 저장된 과제·할 일 개수와 로그인 계정 표시 |

#### 수업 녹음 복습 기능 참고사항

- 관련 파일: `lecture_audio.py`, `templates/lectures.html`, `templates/lecture_detail.html`, `static/lectures.js`, `app.py`의 `/lectures`·`/api/lectures` 라우트, `db.py`의 `lecture_notes` 표
- 업로드 전에 "녹음 파일이 외부 AI API(OpenAI)로 전송된다"는 안내에 동의해야 합니다.
- 지원 형식: `flac, m4a, mp3, mp4, mpeg, mpga, ogg, wav, webm`, 최대 25MB
- 음성 변환 모델은 기본 `whisper-1`이며, 이 모델일 때만 구간(segment) 타임스탬프를 요청합니다. 다른 모델을 쓰면 시간을 임의로 만들지 않고 "시간 정보 없음"으로 표시합니다.
- 원본 오디오는 PC 로컬 폴더 `instance/uploads/<사용자 id>/audio/`에 저장되고(S3 아님), 소유자 확인 후에만 재생됩니다. 원본만 삭제하거나 노트 전체(녹취록·요약 포함)를 삭제할 수 있습니다.
- 녹취록은 RAG 검색 조각(`chunks`)에 넣지 않습니다.
- **확인 필요:** 이 기능은 실제 OpenAI API 키와 실제 수업 녹음 파일로 아직 테스트하지 않았습니다. 음성 변환, 타임스탬프, 요약, 강의 자료 보강이 실제로 잘 동작하는지 확인이 필요합니다.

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
│  ├─ dashboard.html            # 대시보드
│  ├─ todos.html, completed.html# 할 일, 완료한 할 일
│  ├─ settings.html             # 설정
│  ├─ documents.html            # 과제 튜터 / 자료실 업로드와 목록 (공용)
│  ├─ document.html             # 문서 원문(페이지·구역별)
│  ├─ search.html               # 자료 검색
│  ├─ tutor_detail.html         # 과제 분석, 학습 가이드, 문제, 질문 대화
│  ├─ lectures.html             # 수업 녹음 업로드와 목록
│  └─ lecture_detail.html       # 녹음 재생, 요약, 녹취록
├─ static/
│  ├─ style.css         # 전체 스타일
│  ├─ app.js            # 대시보드·할 일 화면 동작 (/api/todos 호출)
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
3. C1 → C2: `/api/todos`, `/api/assignments` (JSON)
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
4. **검색** (`rag.search`, `rag.search_many`): 로그인한 사용자 본인의 문서 중 지정한 유형(과제 / 강의 자료)만 검색합니다. 의미 점수(코사인 유사도)와 질문 핵심 단어 일치 비율을 반씩 더해 순위를 매기고, 다음 조건을 만족하는 조각만 "근거 후보(grounded)"로 봅니다.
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
| `assignments` | 과제 (제목, 원문, 마감일, 제출 형식, 소유자, 연결된 문서) |
| `requirements` | AI 과제 분석 결과 (범주, 내용, 근거 인용, 근거 페이지) |
| `todos` | 할 일 (과제, 제목, 예정일, 완료 여부) |
| `documents` | 올린 문서 (유형 `assignment`/`lecture`, 제목, 파일 이름, 저장 경로, 페이지 수) |
| `document_pages` | 문서의 페이지(Word는 구역)별 텍스트와 Word 위치 표시(`label`) |
| `chunks` | RAG 검색 조각 (페이지 번호, 텍스트, float32 임베딩, 모델 이름) |
| `tutor_reports` | 과제별 최신 학습 가이드(JSON) |
| `chat_messages` | 과제별 질문·답변 기록과 출처(JSON) |
| `quiz_items`, `quiz_attempts` | 이해도 확인 문제와 풀이·채점 기록 |
| `lecture_notes` | 수업 녹음 노트 (녹취록, 구간 타임스탬프 JSON, 요약 JSON, 원본 오디오 경로, 변환 모델, 길이) |

문서를 지우면 `document_pages`와 `chunks`도 함께 지워져(ON DELETE CASCADE) 바로 검색에서 빠집니다.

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
- 문서 삭제 시 DB 행(페이지·조각 포함)을 지운 뒤 로컬 파일을 지웁니다. 문서로 만든 과제와 할 일은 남습니다.
- 녹음은 "원본만 삭제"(녹취록·요약 유지)와 "노트 전체 삭제"를 지원합니다.

### 3.3 예전 SQLite 데이터

- PostgreSQL로 바꾸면서 예전 SQLite 데이터는 옮기지 않았습니다. PostgreSQL에서는 새로 회원가입해서 사용합니다.
- 원본 `instance/planner.db`와 백업 `instance/backup-20261211-before-postgres/`(DB 파일과 `uploads` 복사본)는 지우지 않고 보존합니다. 현재 앱은 이 파일들을 쓰지 않습니다.

---

## 4. 실행 및 환경 변수 설정 방법 (Windows, PowerShell)

### 4.1 준비와 설치

#### 준비물

- Python 3 (이 폴더의 `__pycache__`에 Python 3.12로 실행한 흔적이 있습니다. 필요한 최소 버전은 **확인 필요**)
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
| 강의 녹음 파일 업로드 | 구현됨 (실사용 테스트 확인 필요) |
| 음성 텍스트 변환 | 구현됨 (실사용 테스트 확인 필요) |
| 문장별 시간 정보 | 부분 구현: `whisper-1`이 주는 **구간(segment) 단위** 시간만 표시합니다. 문장(또는 단어) 단위 시간은 계획 중 |
| 강의 요약 및 복습 질문 생성 | 구현됨 (실사용 테스트 확인 필요) |
| 강의 자료 RAG 연계 | 구현됨: 요약의 핵심 개념으로 내 강의 자료를 검색해 설명 보강 (실사용 테스트 확인 필요). 녹취록 자체를 RAG 검색 대상에 넣는 것은 계획 중 |
| 커뮤니티(자료 공유) | 계획 중. DB에 `community` 유형과 `visibility` 열만 준비되어 있고 화면·기능은 없습니다. |
| 캘린더 | 계획 중. 현재 캘린더 화면이나 연동 기능은 없습니다. |
| 과제 마감일 자동 추출·입력 | 계획 중 (DB 열만 있음) |
| 스캔 PDF(OCR) 지원 | 계획 중 |

---

## 6. 현재 한계와 참고사항

코드와 설정으로 확인되는 내용입니다.

- **수업 녹음 복습 기능은 실제 API 키·실제 녹음 파일로 아직 테스트하지 않았습니다. (확인 필요)**
- 기본 LLM 모델 이름 `gpt-6.2-astra`를 현재 API 키로 사용할 수 있는지는 **확인 필요**입니다. 안 되면 `.env`의 `OPENAI_MODEL`로 바꿀 수 있습니다.
- 스캔한 이미지 PDF(글자가 없는 PDF)는 지원하지 않습니다. OCR 기능은 없습니다.
- 예전 Word 형식(.doc)과 암호가 걸린 문서는 읽지 못합니다.
- 문서는 20MB·PDF 300페이지·Word 500구역까지, 녹음은 25MB까지 올릴 수 있습니다. 녹취록이 12만 자를 넘으면 앞부분만 요약합니다.
- 처음 검색·문서 처리 때 임베딩 모델(약 220MB)을 내려받으므로 인터넷이 필요합니다. 내려받지 못하면 문서는 저장되지만 검색용 처리는 되지 않습니다.
- 임베딩 모델을 바꾸면 기존 문서는 문서 화면에서 "다시 처리"해야 검색됩니다.
- 예전 방식으로 추출해 띄어쓰기가 거의 없는 과제 파일은 화면에 "텍스트 다시 추출 후 처리" 안내가 나옵니다.
- 검색은 DB의 모든 조각 벡터를 불러와 계산하는 방식이라, 자료가 아주 많아질 때의 속도는 **확인 필요**입니다.
- 서버는 Flask 개발 서버로 `127.0.0.1:5000`에서만 실행됩니다. 외부 배포 설정은 없습니다.
- `SECRET_KEY`를 비워 두면 서버를 다시 켤 때마다 다시 로그인해야 합니다.
- `assignments` 표에 마감일(`due_date`) 열이 있지만, 현재 화면에서 과제 마감일을 입력하거나 과제 파일에서 자동으로 뽑는 기능은 없습니다. 기한 표시는 할 일의 예정일(`planned_date`) 기준입니다.
- `requirements.txt`에 버전 상한이 없어, 나중에 설치하는 패키지 버전에 따라 동작이 달라질 수 있습니다. 패키지 버전 충돌 시 `llm.py`가 `pip install -U -r requirements.txt` 실행을 안내합니다.
- 자동화된 테스트 코드(테스트 폴더)는 없고, `check_rag.py` 점검 스크립트만 있습니다.
- DB 함수는 부를 때마다 새로 연결(TLS 포함)합니다. RDS가 `ap-southeast-2`(시드니)에 있어 한국에서 접속하면 화면 응답이 느릴 수 있습니다. **(속도 측정 필요)**
- 예전 SQLite 데이터는 PostgreSQL로 옮기지 않았습니다. 원본은 `instance/planner.db`와 `instance/backup-20261211-before-postgres/`에 그대로 있습니다.
- 업로드 파일(PDF, Word, 녹음)은 PC의 `instance/uploads/`에만 저장됩니다. 다른 PC에서 같은 RDS에 연결하면 DB에는 문서 정보가 보이지만 원본 파일은 없어서 "다시 처리"·녹음 재생이 되지 않습니다. S3 저장은 아직 구현되지 않았습니다(5번 향후 계획).
- RDS 연결은 `python db.py`로 연결 성공과 테이블 12개 생성까지 확인했습니다. RDS 연결 상태에서 전체 화면 기능 점검은 **확인 필요**입니다.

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
