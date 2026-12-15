"""문제은행 기능 점검 스크립트 (임시 로컬 PostgreSQL 전용, 유료 AI API를 호출하지 않음).

- 실행 전 임시 로컬 DB를 만들고 그 주소를 --database-url로 넘깁니다. 이름이 qb_test로 시작하는 로컬 DB만 허용합니다.
  (.env의 실제 DB(AWS RDS)에는 절대 연결하지 않도록, 모듈을 불러오기 전에 DB 관련 환경 변수를 비웁니다.)
- AI 호출은 모두 가짜 함수(fake_llm)로 바꿔서 비용이 들지 않습니다. OpenAI 클라이언트 생성도 막아 둡니다.
- 시작할 때 그 임시 DB의 public 스키마를 지우고 기존 스키마 + 문제은행 마이그레이션을 새로 적용합니다.

    python check_question_bank.py --database-url postgresql://qbtest@127.0.0.1:55432/qb_test
"""

import argparse
import os
import re
import sys
import time

parser = argparse.ArgumentParser()
parser.add_argument("--database-url", required=True)
parser.add_argument("--plain-url", help="마이그레이션하지 않은 두 번째 임시 DB (마이그레이션 전 동작 확인용)")
ARGS = parser.parse_args()

# --- 안전장치: 실제 DB 설정이 끼어들지 않게 모듈을 불러오기 전에 환경 변수를 정합니다 ---
for key in ("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_SSLMODE", "DB_SSLROOTCERT", "PGPASSWORD"):
    os.environ[key] = ""
os.environ["DATABASE_URL"] = ARGS.database_url
os.environ["OPENAI_API_KEY"] = "test-disabled"

from psycopg.conninfo import conninfo_to_dict  # noqa: E402

for url in filter(None, [ARGS.database_url, ARGS.plain_url]):
    params = conninfo_to_dict(url)
    if params.get("host") not in ("127.0.0.1", "localhost") or not str(params.get("dbname", "")).startswith("qb_test"):
        sys.exit(f"안전장치: 로컬 qb_test* DB만 허용합니다. ({params.get('host')}/{params.get('dbname')})")

import db  # noqa: E402

assert db.DB_PATH == ARGS.database_url, "DB 주소가 테스트 DB가 아닙니다."

import llm  # noqa: E402

def _no_client():
    raise RuntimeError("점검 중에는 실제 OpenAI 클라이언트를 만들지 않습니다.")

llm._get_client = _no_client

import app as flask_app  # noqa: E402
import qb_db  # noqa: E402
import qb_generate  # noqa: E402
import qb_grading  # noqa: E402
import qb_migrate  # noqa: E402
import qb_service  # noqa: E402
import rag  # noqa: E402
import tutor  # noqa: E402

URL = ARGS.database_url
APP = flask_app.app
APP.config.update(DB_PATH=URL, TESTING=True)

RESULTS = []


def check(name, condition, detail=""):
    RESULTS.append((name, bool(condition), detail))
    print(f"[{'PASS' if condition else 'FAIL'}] {name}{f' - {detail}' if detail and not condition else ''}", flush=True)
    return bool(condition)


# ---------------------------------------------------------------------------
# 가짜 AI
# ---------------------------------------------------------------------------

FAKE = {"calls": 0, "gen_fail": 0, "gen_bad": False, "verify_reject": False, "grade_fail": False, "calculable": False}
SLOT_RE = re.compile(r'<slot id="(s\d+)" type="(\w+)\(.*?<concept name="([^"]*)">(.*?)</slot>', re.S)
PASSAGE_RE = re.compile(r'<passage id="([^"]+)" location="[^"]*">\n(.*?)\n</passage>', re.S)
COUNTER = [0]


def fake_llm(system, messages, schema, max_tokens=16000):
    FAKE["calls"] += 1
    content = messages[-1]["content"]
    if schema is qb_generate.OUTLINE_SCHEMA:
        ids = [m.group(1) for m in PASSAGE_RE.finditer(content)]
        title = re.search(r'<material title="([^"]*)"', content).group(1)
        concepts = []
        names = [("LoRA", ["Low-Rank Adaptation"]), ("어텐션", ["Attention"]), (f"{title} 핵심", [])]
        if "두번째" in title:
            names[0] = ("LORA", [])
        for n, (name, aliases) in enumerate(names):
            part = ids[n::3] or ids[:1]
            concepts.append({"name": name, "aliases": aliases, "summary": f"{name} 요약", "importance": 5 - n,
                             "passage_ids": part, "calculable": FAKE["calculable"] and n == 0})
        return {"concepts": concepts}
    if schema is qb_generate.GEN_SCHEMA:
        if FAKE["gen_fail"] > 0:
            FAKE["gen_fail"] -= 1
            raise llm.LLMError("가짜 AI 서버 오류")
        out = []
        for m in SLOT_RE.finditer(content):
            slot, qtype, concept, inner = m.group(1), m.group(2), m.group(3), m.group(4)
            passages = PASSAGE_RE.findall(inner)
            pid, text = passages[0]
            COUNTER[0] += 1
            unique = os.urandom(12).hex()
            sentence = text[:60]
            body = f"{concept}: {sentence} 다음 중 옳은 것은? ({unique})"
            if FAKE.get("similar_mode") == "copy":  # 기존 문제를 표현만 살짝 바꿈
                avoid = re.search(r"<avoid>\n- (.*?)\n", content)
                body = avoid.group(1).replace("옳은 것은?", "옳은 것은 무엇인가?")
            if FAKE.get("similar_mode") == "new":  # 다른 상황에서 같은 개념을 묻는 새 문제
                body = f"[사례 {COUNTER[0]}] 연구실 서버의 메모리가 부족한 상황에서 {concept}을(를) 적용하면 어떤 결과가 예상되는가? ({unique})"
            q = {"slot": slot, "skip_reason": "", "body": body,
                 "choices": [], "answer_index": -1, "ox_answer": "", "answer_text": "", "accepted_answers": [],
                 "explanation": text[:200], "choice_explanations": [], "rubric": [], "hint": "핵심 정의를 떠올려 봐요.",
                 "concept": concept, "concept_aliases": [], "evidence_ids": [pid], "evidence_quote": text[5:45]}
            if qtype == "multiple_choice":
                q.update(choices=[f"보기 {k} {unique[k:k+6]}" for k in range(4)], answer_index=COUNTER[0] % 4,
                         choice_explanations=[f"설명 {k}" for k in range(4)])
            elif qtype == "ox":
                q["ox_answer"] = "O"
            elif qtype == "short_answer":
                q["answer_text"] = "트랜스포머"
                q["accepted_answers"] = ["Transformer"]
            else:
                q["answer_text"] = text[:150]
                q["rubric"] = [{"criterion": "정의 설명", "points": 2}, {"criterion": "예시", "points": 1}]
            if FAKE["gen_bad"]:
                q["evidence_quote"] = "자료에 없는 지어낸 문장입니다 정말로"
            out.append(q)
        return {"questions": out}
    if schema is qb_generate.VERIFY_SCHEMA:
        slots = re.findall(r'<item slot="([^"]+)"', content)
        return {"results": [{"slot": s, "verdict": "wrong_answer" if FAKE["verify_reject"] else "ok", "reason": "검토"} for s in slots]}
    if schema is qb_grading.SHORT_SCHEMA:
        if FAKE["grade_fail"]:
            raise llm.LLMError("가짜 채점 오류")
        return {"verdict": "incorrect", "reason": "의미가 달라요"}
    if schema is qb_grading.ESSAY_SCHEMA:
        if FAKE["grade_fail"]:
            raise llm.LLMError("가짜 채점 오류")
        return {"criteria": [{"index": 0, "points": 1, "comment": "일부"}, {"index": 1, "points": 5, "comment": "과다 점수 시도"}],
                "correct_parts": ["정의"], "missing_concepts": ["예시"], "misconceptions": [], "improvement": "예시를 더해요"}
    if schema is tutor.CHAT_SCHEMA:
        return {"answer": "근거에 따르면 이렇습니다 [S1]", "grounded": True, "used_sources": ["S1"], "unsupported": []}
    raise AssertionError("알 수 없는 스키마")


llm.generate_json = fake_llm


# ---------------------------------------------------------------------------
# 준비
# ---------------------------------------------------------------------------

def reset_database(url):
    conn = db.get_connection(url)
    conn.autocommit = True
    conn.execute("DROP SCHEMA public CASCADE")
    conn.execute("CREATE SCHEMA public")
    conn.close()


def wait_set(set_id, user_id, timeout=180):
    end = time.time() + timeout
    while time.time() < end:
        row = qb_db.get_set(set_id, user_id, URL)
        if row["status"] not in ("queued", "generating") and set_id not in qb_generate.running_ids():
            return row
        time.sleep(0.3)
    raise TimeoutError(set_id)


def client_for(user_id):
    c = APP.test_client()
    with c.session_transaction() as s:
        s["user_id"] = user_id
    return c


PAGES_A = [
    "LoRA(Low-Rank Adaptation)는 사전학습된 가중치를 고정하고 저랭크 행렬 A와 B만 학습하는 미세조정 기법이다. 학습할 파라미터 수가 크게 줄어든다.",
    "어텐션 메커니즘은 쿼리와 키의 유사도로 가중치를 계산해 값 벡터를 가중합한다. 스케일드 닷 프로덕트 어텐션은 내적을 차원의 제곱근으로 나눈다.",
    "트랜스포머는 인코더와 디코더로 구성되며 셀프 어텐션과 피드포워드 층을 쌓는다. 위치 정보는 위치 인코딩으로 더한다.",
    "Prefix Tuning은 입력 앞에 학습 가능한 연속 벡터를 붙여 모델 파라미터는 고정한 채 과제에 맞춘다. 프롬프트 튜닝과 비슷하지만 모든 층에 접두사를 둔다.",
]
PAGES_A2 = [
    "두번째 자료: LORA 기법은 어댑터와 비교해 추론 지연이 없다는 장점이 있다. 학습 후 저랭크 행렬을 원래 가중치에 합칠 수 있기 때문이다.",
    "두번째 자료: 양자화는 가중치를 낮은 비트로 표현해 메모리를 줄인다. QLoRA는 4비트 양자화 모델에 LoRA를 적용한다.",
]


def main():
    print(f"테스트 DB: {db._safe_target(URL)}")
    reset_database(URL)
    info = db.init_db(URL)
    base_tables = info["tables"]
    check("기존 스키마 적용(12개 테이블)", base_tables == 12, str(base_tables))

    # --- 앱은 문제은행 마이그레이션을 자동 실행하지 않는다
    check("init_db가 문제은행 테이블을 만들지 않음", not qb_db.tables_ready(URL))
    c0 = APP.test_client()
    uid0 = db.add_user("premig", "x", URL)
    c0 = client_for(uid0)
    r = c0.get("/question-bank")
    check("마이그레이션 전 문제은행 화면은 안내만 표시", r.status_code == 200 and "qb_migrate.py --apply" in r.get_data(as_text=True))
    r = c0.get("/api/question-bank/sets")
    check("마이그레이션 전 API는 503", r.status_code == 503)

    # --- 명시적 마이그레이션 + 롤백 + 재적용
    check("qb_migrate --apply (로컬, --yes)", qb_migrate.main(["--apply", "--database-url", URL, "--yes"]) == 0)
    conn = db.get_connection(URL)
    tables = qb_migrate.existing_tables(conn)
    conn.close()
    check("문제은행 테이블 11개 생성", len(tables) == 11, str(tables))
    try:
        qb_migrate.main(["--apply", "--database-url", URL, "--yes"])
        check("중복 적용 거부", False)
    except SystemExit:
        check("중복 적용 거부", True)
    try:
        qb_migrate.main(["--apply", "--database-url", "postgresql://u@example.ap-southeast-2.rds.amazonaws.com:5432/x"])
        check("RDS 주소는 --allow-remote 없이 거부", False)
    except SystemExit:
        check("RDS 주소는 --allow-remote 없이 거부", True)
    check("qb_migrate --rollback", qb_migrate.main(["--rollback", "--database-url", URL, "--yes"]) == 0)
    conn = db.get_connection(URL)
    check("롤백 후 문제은행 테이블 0개", qb_migrate.existing_tables(conn) == [])
    n = conn.execute("SELECT count(*) AS n FROM information_schema.tables WHERE table_schema='public'").fetchone()["n"]
    check("롤백 후 기존 테이블 12개 유지", n == 12, str(n))
    conn.close()
    qb_db._ready.clear()
    qb_migrate.main(["--apply", "--database-url", URL, "--yes"])
    qb_db._ready.clear()

    # --- 사용자와 자료
    ua = db.add_user("alice", "x", URL)
    ub = db.add_user("bob", "x", URL)
    doc1 = db.add_document(ua, "lecture", "자연어처리 강의", "nlp.pdf", "1/a.pdf", PAGES_A, URL)
    doc2 = db.add_document(ua, "lecture", "두번째 자료", "nlp2.pdf", "1/b.pdf", PAGES_A2, URL)
    rag.index_document(doc1, ua, URL)  # doc1은 저장된 청크·임베딩 재사용 경로, doc2는 즉석 계산 경로
    empty_doc = db.add_document(ua, "lecture", "스캔본", "scan.pdf", "1/c.pdf", [""], URL)
    assign = db.add_document(ua, "assignment", "과제1", "hw.pdf", "1/d.pdf", ["과제: 어텐션을 구현하고 LoRA로 미세조정하라."], URL)
    segments = [{"start": 0.0, "end": 30.0, "text": "오늘은 어텐션의 쿼리 키 값 개념을 배웁니다. 쿼리와 키의 내적으로 점수를 구합니다."},
                {"start": 30.0, "end": 75.5, "text": "소프트맥스로 정규화한 가중치로 값 벡터를 더합니다. 이것이 어텐션 출력입니다."},
                {"start": 75.5, "end": 130.0, "text": "다음으로 LoRA의 저랭크 분해를 설명합니다. 랭크 r을 작게 두면 파라미터가 줄어듭니다."}]
    note = db.add_lecture_note(ua, "3주차 강의", "w3.m4a", " ".join(s["text"] for s in segments), URL,
                               segments_json=qb_generate.json.dumps(segments, ensure_ascii=False), duration=130.0)
    doc_b = db.add_document(ub, "lecture", "밥의 자료", "b.pdf", "2/a.pdf", ["밥의 비밀 자료 내용입니다. 다른 사용자는 보면 안 됩니다."], URL)

    ca, cb = client_for(ua), client_for(ub)
    mats = ca.get("/api/question-bank/sources").get_json()
    keys = {(m["type"], m["id"]) for m in mats}
    check("자료 목록: 자료실·과제·녹음 전사본 모두 포함", {("document", doc1), ("assignment", assign), ("lecture", note)} <= keys)
    check("자료 목록: 다른 사용자 자료 제외", ("document", doc_b) not in keys)
    scan = next(m for m in mats if m["id"] == empty_doc and m["type"] == "document")
    check("텍스트 없는 자료는 선택 불가 + 이유", not scan["available"] and scan["reason"])
    lec = next(m for m in mats if m["type"] == "lecture")
    check("타임스탬프 있는 전사본은 시간 범위 지원", lec["supports_time"])

    # --- 설정 검증
    def create(client, config, key=None):
        return client.post("/api/question-bank/sets", json={"request_key": key or os.urandom(8).hex(), "config": config})

    base = {"sources": [{"type": "document", "id": doc1}], "question_type": "multiple_choice", "difficulty": "medium",
            "question_count": 5, "question_style": "concept", "mode": "study"}
    r = create(ca, dict(base, question_count=51))
    check("문제 수 51 거부", r.status_code == 400)
    r = create(ca, dict(base, question_style="mixed", style_ratio={"concept": 50, "calculation": 30, "application": 30}))
    check("비율 합계 110% 거부", r.status_code == 400 and "100%" in r.get_json()["error"])
    r = create(ca, dict(base, sources=[{"type": "document", "id": doc_b}]))
    check("다른 사용자 자료로 생성 거부", r.status_code == 400)
    r = create(ca, dict(base, sources=[{"type": "document", "id": empty_doc}]))
    check("텍스트 없는 자료로 생성 거부", r.status_code == 400)
    r = create(ca, dict(base, sources=[{"type": "lecture", "id": note, "scope": {"type": "pages", "from": 1, "to": 2}}]))
    check("녹음 전사본에 페이지 범위 거부", r.status_code == 400)
    r = create(ca, dict(base, mode="exam", time_limit_minutes=0))
    check("시험 제한 시간 0분 거부", r.status_code == 400)
    materials = qb_service.materials_map(ua, URL)
    cfg, notices = qb_generate.normalize_config(dict(base, sources=[{"type": "document", "id": doc1}, {"type": "document", "id": doc1},
                                                                     {"type": "document", "id": doc2}], question_count=1), materials, "2026-12-15")
    check("중복 선택 자료는 한 번만", len(cfg["sources"]) == 2)
    check("자료 수보다 문제 수가 적으면 안내", any("일부 자료" in n for n in notices))
    check("문제집 이름 자동 생성", "자연어처리 강의" in cfg["title"] and "2026-12-15" in cfg["title"])
    cfg2, _ = qb_generate.normalize_config(dict(base, question_style={"concept": 0.4, "calculation": 0.3, "application": 0.3}), materials, "d")
    check("예시 JSON처럼 비율 객체(0.4…)도 수용", cfg2["question_style"] == "mixed" and cfg2["style_ratio"] == {"concept": 40, "calculation": 30, "application": 30})

    # --- 배분 로직
    ok = all(sum(qb_generate.allocate(n, {"a": 40, "b": 30, "c": 30}).values()) == n for n in range(1, 51))
    check("혼합 비율 배분 합계 = 문제 수 (1~50)", ok)
    check("20문항 40/30/30 → 8/6/6", qb_generate.allocate(20, {"a": 40, "b": 30, "c": 30}) == {"a": 8, "b": 6, "c": 6})

    # --- 문제 생성 (혼합형 10문항, 여러 자료) + 근거 위치 검증
    FAKE["calls"] = 0
    key = "idem-key-0001"
    config = {"title": "기말 대비", "sources": [{"type": "document", "id": doc1}, {"type": "document", "id": doc2},
                                                {"type": "lecture", "id": note}],
              "question_type": "mixed", "difficulty": "mixed", "question_count": 10, "question_style": "mixed",
              "style_ratio": {"concept": 40, "calculation": 30, "application": 30}, "mode": "study"}
    r = create(ca, config, key)
    check("문제 생성 요청 202", r.status_code == 202, r.get_data(as_text=True)[:200])
    set_id = r.get_json()["set"]["id"]
    r2 = create(ca, config, key)
    check("같은 요청 키 재전송(새로고침) 시 중복 생성 안 함", r2.status_code == 200 and r2.get_json()["set"]["id"] == set_id and not r2.get_json()["created"])
    row = wait_set(set_id, ua)
    check("생성 완료(ready)", row["status"] == "ready", f"{row['status']} {row['error']} {row['notices_json']}")
    questions = qb_db.list_questions(set_id, ua, URL)
    check("저장 문항 수 = 설정 문제 수", len(questions) == 10, str(len(questions)))
    check("계산 근거 부족 → 응용으로 전환 안내", any("계산 문제" in n and "응용" in n for n in qb_generate.json.loads(row["notices_json"])))
    check("계산 문항 억지 생성 없음", not any(q["style"] == "calculation" for q in questions))
    plan = qb_generate.json.loads(qb_db.get_set(set_id, ua, URL)["notices_json"])
    evidence = qb_db.question_evidence([q["id"] for q in questions], URL)
    pages_ok = True
    for q in questions:
        for e in evidence[q["id"]]:
            if e["source_kind"] == "lecture":
                pages_ok &= e["start_sec"] in (0.0, 30.0, 75.5) or e["start_sec"] is None
            else:
                text = db.get_page_text(e["document_id"], e["page_number"], ua, URL)
                pages_ok &= text is not None and qb_generate._compact(e["excerpt"])[:30] in qb_generate._compact(text)
    check("출제 근거 페이지·타임스탬프가 실제 자료와 일치", pages_ok)
    used_sources = {e["source_ref_id"] for q in questions for e in evidence[q["id"]]}
    check("여러 자료에서 고르게 출제(3개 자료 모두 사용)", used_sources == {doc1, doc2, note}, str(used_sources))
    mc = [q for q in questions if q["question_type"] == "multiple_choice"]
    positions = [q["answer"]["index"] for q in mc]
    check("객관식 정답 위치 분산(같은 번호 몰림 없음)", len(mc) < 2 or max(positions.count(i) for i in range(4)) <= -(-len(mc) // 4) + 1, str(positions))
    check("객관식 선택지 4개·정답 인덱스 범위", all(len(q["choices"]) == 4 and 0 <= q["answer"]["index"] < 4 for q in mc))
    types = {q["question_type"] for q in questions}
    check("혼합형: 여러 유형 생성", len(types) >= 3, str(types))
    conn = db.get_connection(URL)
    lora_concepts = conn.execute("SELECT DISTINCT m.concept_id FROM question_concept_map m JOIN question_concept_aliases a ON a.concept_id = m.concept_id "
                                 "WHERE a.user_id = %s AND a.alias_key IN ('lora', 'lowrankadaptation')", (ua,)).fetchall()
    conn.close()
    check("개념 정규화: LoRA / LORA / Low-Rank Adaptation → 한 개념", len(lora_concepts) <= 1, str(lora_concepts))
    calls_after_gen = FAKE["calls"]
    check("AI 호출 수 상한 이내", calls_after_gen <= qb_generate.MAX_CALLS, str(calls_after_gen))
    print(f"    (10문항 생성 AI 호출 {calls_after_gen}회: 개념 추출 3 + 생성/검토)")

    # --- 다시 생성할 때 개념 추출 결과 재사용
    FAKE["calls"] = 0
    r = ca.post(f"/api/question-bank/sets/{set_id}/duplicate", json={"request_key": "dup-key-0001"})
    dup_id = r.get_json()["set"]["id"]
    wait_set(dup_id, ua)
    outline_calls = FAKE["calls"]
    check("같은 설정 새 문제집: 핵심 개념 추출 재사용(추가 개념 추출 호출 없음)", outline_calls <= 2 * -(-10 // qb_generate.BATCH_SIZE) + 2, str(outline_calls))

    # --- API 실패 → 부분 저장 → 이어서 생성(성공 문항은 재생성 안 함)
    FAKE["gen_fail"] = 1
    r = create(ca, dict(base, question_count=10, sources=[{"type": "document", "id": doc1}]), "fail-key-0001")
    fail_id = r.get_json()["set"]["id"]
    row = wait_set(fail_id, ua)
    saved_first = qb_db.list_questions(fail_id, ua, URL)
    check("생성 호출 1회 실패해도 재시도로 완료 또는 부분 저장", row["status"] in ("ready", "partial"), row["status"])
    FAKE["gen_fail"] = 100
    r = create(ca, dict(base, question_count=6, sources=[{"type": "document", "id": doc1}]), "fail-key-0002")
    fail2 = r.get_json()["set"]["id"]
    row = wait_set(fail2, ua)
    check("계속 실패하면 failed + 무한 재시도 없음", row["status"] == "failed" and row["error"], f"{row['status']} {row['error']}")
    FAKE["gen_fail"] = 0
    r = ca.post(f"/api/question-bank/sets/{fail2}/resume")
    check("이어서 생성 202", r.status_code == 202)
    row = wait_set(fail2, ua)
    check("이어서 생성 후 ready", row["status"] == "ready" and row["saved_count"] == 6, f"{row['status']} {row['saved_count']}")

    # 일부 문항만 저장된 상태에서 이어서 생성 → 기존 문항 유지
    FAKE["verify_reject"] = True
    r = create(ca, dict(base, question_count=4, sources=[{"type": "document", "id": doc1}]), "partial-0001")
    p_id = r.get_json()["set"]["id"]
    row = wait_set(p_id, ua)
    check("검토 탈락이 계속되면 저장 안 함(근거 부족 문제 제외)", row["saved_count"] == 0 and row["status"] == "failed")
    FAKE["verify_reject"] = False
    FAKE["gen_bad"] = True
    r = create(ca, dict(base, question_count=3, sources=[{"type": "document", "id": doc1}]), "bad-quote-01")
    row = wait_set(r.get_json()["set"]["id"], ua)
    check("지어낸 근거 인용은 서버 검증에서 탈락", row["saved_count"] == 0)
    FAKE["gen_bad"] = False

    # 검증 함수 단위 점검
    slot = {"question_type": "multiple_choice", "difficulty": "easy", "style": "concept", "position": 0}
    ev = {"s0-E1": {"kind": "document", "ref_id": doc1, "document_id": doc1, "title": "t", "page_number": 1, "label": None,
                    "start_sec": None, "end_sec": None, "text": PAGES_A[0]}}
    good = {"skip_reason": "", "body": "LoRA 설명으로 옳은 것은?", "choices": ["가", "나", "다", "라"], "answer_index": 1,
            "explanation": PAGES_A[0], "choice_explanations": ["a", "b", "c", "d"], "evidence_ids": ["s0-E1"],
            "evidence_quote": PAGES_A[0][:30], "hint": "", "concept": "LoRA", "concept_aliases": []}
    check("검증: 정상 객관식 통과", qb_generate.validate_question(good, slot, ev)[0] is not None)
    check("검증: 선택지 3개 거부", qb_generate.validate_question(dict(good, choices=["가", "나", "다"]), slot, ev)[0] is None)
    check("검증: 정답 인덱스 4 거부", qb_generate.validate_question(dict(good, answer_index=4), slot, ev)[0] is None)
    check("검증: 없는 근거 id 거부", qb_generate.validate_question(dict(good, evidence_ids=["s9-E9"]), slot, ev)[0] is None)
    check("검증: 중복 선택지 거부", qb_generate.validate_question(dict(good, choices=["가", "가", "다", "라"]), slot, ev)[0] is None)
    check("검증: 근거와 무관한 해설 거부", qb_generate.validate_question(dict(good, explanation="전혀 다른 주제인 광합성과 엽록체"), slot, ev)[0] is None)
    check("중복 판정: 표현만 바꾼 문제", qb_generate.is_duplicate("LoRA의 장점으로 옳은 것은 무엇인가?", ["LoRA의 장점으로 옳은 것은 무엇인가요?"]))

    # --- 사용자 간 데이터 격리
    check("다른 사용자 문제집 조회 404", cb.get(f"/api/question-bank/sets/{set_id}").status_code == 404)
    check("다른 사용자 문제집 이름 변경 404", cb.patch(f"/api/question-bank/sets/{set_id}", json={"title": "x"}).status_code == 404)
    check("다른 사용자 문제집 삭제 404", cb.delete(f"/api/question-bank/sets/{set_id}").status_code == 404)
    check("다른 사용자 문제집 응시 404", cb.post(f"/api/question-bank/sets/{set_id}/attempts", json={}).status_code == 404)
    check("다른 사용자 문항으로 복습 응시 404", cb.post("/api/question-bank/attempts", json={"question_ids": [questions[0]["id"]]}).status_code == 404)
    check("다른 사용자 문항 AI 질문 404", cb.post(f"/api/question-bank/questions/{questions[0]['id']}/ask", json={"question": "?"}).status_code == 404)
    check("다른 사용자 문항 북마크 404", cb.patch(f"/api/question-bank/questions/{questions[0]['id']}/bookmark", json={"bookmarked": True}).status_code == 404)
    check("다른 사용자 문제집 목록은 비어 있음", cb.get("/api/question-bank/sets").get_json() == [])

    # --- 학습 모드 풀이
    r = ca.post(f"/api/question-bank/sets/{set_id}/attempts", json={})
    att = r.get_json()["id"]
    check("다른 사용자 응시 기록 조회 404", cb.get(f"/api/question-bank/attempts/{att}").status_code == 404)
    check("다른 사용자 답안 저장 404", cb.put(f"/api/question-bank/attempts/{att}/answers/{questions[0]['id']}", json={"response": None}).status_code == 404)
    state = ca.get(f"/api/question-bank/attempts/{att}").get_json()
    check("학습 모드: 제출 전 정답 미포함", all("answer" not in i["question"] for i in state["items"]))
    FAKE["calls"] = 0
    by_type = {}
    for item in state["items"]:
        by_type.setdefault(item["question"]["question_type"], item["question"])
    mcq = by_type.get("multiple_choice")
    if mcq:
        q_full = qb_db.get_questions([mcq["id"]], ua, URL)[mcq["id"]]
        wrong_index = (q_full["answer"]["index"] + 1) % 4
        r = ca.post(f"/api/question-bank/attempts/{att}/answers/{mcq['id']}/submit", json={"response": {"index": wrong_index}, "time_spent": 12})
        res = r.get_json()
        check("학습 모드 제출 직후 정답·해설·근거 공개", r.status_code == 200 and "answer" in res["question"] and res["question"]["evidence"])
        check("객관식 서버 채점: 오답", res["answer"]["verdict"] == "incorrect")
        r = ca.post(f"/api/question-bank/attempts/{att}/answers/{mcq['id']}/submit", json={"response": {"index": q_full["answer"]["index"]}})
        check("같은 문항 재제출 거부(409)", r.status_code == 409)
    check("객관식 채점에 AI 호출 없음", FAKE["calls"] == 0)
    h = ca.get(f"/api/question-bank/attempts/{att}/hint/{state['items'][1]['question']['id']}")
    check("학습 모드 힌트(저장된 힌트, AI 호출 없음)", h.status_code == 200 and FAKE["calls"] == 0)
    essay = by_type.get("essay")
    if essay:
        FAKE["grade_fail"] = True
        r = ca.post(f"/api/question-bank/attempts/{att}/answers/{essay['id']}/submit", json={"response": {"text": "LoRA는 저랭크 행렬만 학습한다."}})
        res = r.get_json()
        check("AI 채점 실패 → 오답 아님(failed)", res["answer"]["grading_status"] == "failed" and res["answer"].get("verdict") is None)
        conn = db.get_connection(URL)
        n = conn.execute("SELECT count(*) AS n FROM question_reviews WHERE question_id = %s", (essay["id"],)).fetchone()["n"]
        conn.close()
        check("채점 실패 문항은 오답노트에 등록 안 함", n == 0)
        FAKE["grade_fail"] = False
        r = ca.post(f"/api/question-bank/attempts/{att}/answers/{essay['id']}/regrade")
        res = r.get_json()
        check("다시 채점 성공(서술형 부분 점수, 기준별 배점 상한 적용)",
              res["answer"]["grading_status"] == "graded" and res["answer"]["earned"] == 2.0 and res["answer"]["verdict"] == "partial",
              str(res["answer"]))
        fb = res["answer"]["feedback"]
        check("서술형 피드백 항목(올바른 부분·누락 개념·개선 방향·AI 안내)", fb["correct_parts"] and fb["missing_concepts"] and fb["improvement"] and fb["ai_notice"])
    short = by_type.get("short_answer")
    if short:
        FAKE["calls"] = 0
        r = ca.post(f"/api/question-bank/attempts/{att}/answers/{short['id']}/submit", json={"response": {"text": " transformer "}})
        check("단답형: 대소문자·공백·허용 표기 일치는 AI 없이 정답", r.get_json()["answer"]["verdict"] == "correct" and FAKE["calls"] == 0)
    # 이어 풀기: 위치 저장 → 다시 열면 유지
    ca.post(f"/api/question-bank/attempts/{att}/position", json={"index": 3})
    state = ca.get(f"/api/question-bank/attempts/{att}").get_json()
    check("풀이 중단 후 이어 풀기: 위치·답 유지", state["current_index"] == 3 and any(i["answer"] for i in state["items"]))
    r = ca.post(f"/api/question-bank/sets/{set_id}/attempts", json={})
    check("진행 중 풀이가 있으면 새 시작 시 확인 요구(409)", r.status_code == 409)
    r = ca.post(f"/api/question-bank/attempts/{att}/submit", json={})
    result = ca.get(f"/api/question-bank/attempts/{att}/result").get_json()
    s = result["summary"]
    check("결과: 정답+부분+오답+미응답+대기 = 전체", s["correct"] + s["partial"] + s["incorrect"] + s["unanswered"] + s["pending"] == s["total"])
    expected_score = round(s["earned"] * 100 / s["max"], 1)
    check("결과: 점수 = 얻은 점수/배점", s["score"] == expected_score)
    check("결과: 정답률 = 정답 수/전체", s["accuracy"] == round(s["correct"] * 100 / s["total"], 1))
    check("결과: 유형·난이도·개념별 정답률 포함", all(s["groups"][k] for k in ("type", "difficulty", "concept")))
    att_row = qb_db.get_attempt(att, ua, URL)
    check("미응답 문항도 채점되어 응시 완료", att_row["status"] == "graded", att_row["status"])

    # --- 오답노트
    wn = ca.get("/api/question-bank/wrong-notes").get_json()
    check("틀린 문제 자동 등록", any(w["question"]["id"] == (mcq or {}).get("id") for w in wn))
    check("다른 사용자 오답노트 비어 있음", cb.get("/api/question-bank/wrong-notes").get_json() == [])
    target = mcq["id"]
    review_id = next(w["review_id"] for w in wn if w["question"]["id"] == target)
    check("다른 사용자 오답노트 수정 404", cb.patch(f"/api/question-bank/wrong-notes/{review_id}", json={"memo": "x"}).status_code == 404)
    # 같은 문제를 다시 틀림 → 누적 2회
    r = ca.post(f"/api/question-bank/sets/{set_id}/attempts", json={"kind": "retry_wrong", "from_attempt_id": att, "mode": "study"})
    retry = r.get_json()["id"]
    ca.post(f"/api/question-bank/attempts/{retry}/answers/{target}/submit", json={"response": {"index": wrong_index}})
    wn = ca.get("/api/question-bank/wrong-notes").get_json()
    item = next(w for w in wn if w["question"]["id"] == target)
    check("같은 문제 재오답: 중복 없이 누적 횟수 2", item["wrong_count"] == 2 and sum(1 for w in wn if w["question"]["id"] == target) == 1)
    ca.post(f"/api/question-bank/attempts/{retry}/submit", json={})
    # 복습에서 맞힘 → 이력 유지 + 상태 변경
    r = ca.post("/api/question-bank/attempts", json={"question_ids": [target]})
    rev = r.get_json()["id"]
    ca.post(f"/api/question-bank/attempts/{rev}/answers/{target}/submit", json={"response": {"index": q_full["answer"]["index"]}})
    item = next(w for w in ca.get("/api/question-bank/wrong-notes").get_json() if w["question"]["id"] == target)
    check("복습 정답: 오답 이력 유지 + 상태 '복습 중'", item["wrong_count"] == 2 and item["status"] == "reviewing" and item["review_correct"] == 1)
    r = ca.patch(f"/api/question-bank/wrong-notes/{review_id}", json={"status": "done", "memo": "정답은 저랭크 행렬"})
    item = next(w for w in ca.get("/api/question-bank/wrong-notes").get_json() if w["question"]["id"] == target)
    check("복습 완료 표시·메모 저장", item["status"] == "done" and item["memo"] == "정답은 저랭크 행렬")
    ca.post(f"/api/question-bank/attempts/{rev}/submit", json={})

    # --- 시험 모드: 정답 비노출, 시간 제한, 자동 제출
    r = create(ca, dict(base, question_count=4, mode="exam", time_limit_minutes=10, question_type="mixed"), "exam-key-0001")
    exam_set = r.get_json()["set"]["id"]
    wait_set(exam_set, ua)
    r = ca.post(f"/api/question-bank/sets/{exam_set}/attempts", json={})
    ex = r.get_json()["id"]
    raw = ca.get(f"/api/question-bank/attempts/{ex}").get_data(as_text=True)
    st = ca.get(f"/api/question-bank/attempts/{ex}").get_json()
    leaked = any(k in i["question"] for i in st["items"] for k in ("answer", "explanation", "hint", "evidence", "choice_explanations", "rubric"))
    check("시험 중 API 응답에 정답·해설·힌트·근거 없음", not leaked and '"explanation"' not in raw)
    check("시험: 남은 시간은 서버 기준(약 600초)", 590 <= st["remaining_seconds"] <= 600, str(st["remaining_seconds"]))
    eq = st["items"][0]["question"]
    check("시험 중 힌트 요청 403", ca.get(f"/api/question-bank/attempts/{ex}/hint/{eq['id']}").status_code == 403)
    check("시험 중 AI 질문 403", ca.post(f"/api/question-bank/questions/{eq['id']}/ask", json={"question": "정답?"}).status_code == 403)
    check("시험 중 문항별 채점 요청 403", ca.post(f"/api/question-bank/attempts/{ex}/answers/{eq['id']}/submit", json={"response": {"index": 0}}).status_code in (400, 403))
    first_resp = {"index": 0} if eq["question_type"] == "multiple_choice" else {"value": "O"} if eq["question_type"] == "ox" else {"text": "답"}
    r = ca.put(f"/api/question-bank/attempts/{ex}/answers/{eq['id']}", json={"response": first_resp, "flagged": True, "time_spent": 5})
    check("시험: 답안 저장·다시 확인 표시", r.status_code == 200)
    first_resp2 = first_resp if eq["question_type"] != "multiple_choice" else {"index": 1}
    r = ca.put(f"/api/question-bank/attempts/{ex}/answers/{eq['id']}", json={"response": first_resp2})
    check("시험: 제출 전 답안 수정", r.status_code == 200)
    st = ca.get(f"/api/question-bank/attempts/{ex}").get_json()
    check("새로고침 후 답안·표시 유지", st["items"][0]["answer"]["response"] == first_resp2 and st["items"][0]["answer"]["flagged"])
    check("시험 중 답안 응답에도 채점 결과 없음", "verdict" not in st["items"][0]["answer"])
    # 같은 문항이 오답노트에 있어도 시험 중에는 숨김
    conn = db.get_connection(URL)
    conn.execute("INSERT INTO question_reviews (user_id, question_id) VALUES (%s, %s) ON CONFLICT DO NOTHING", (ua, eq["id"]))
    conn.commit()
    conn.close()
    wn = ca.get("/api/question-bank/wrong-notes").get_json()
    locked = next(w for w in wn if w["question"]["id"] == eq["id"])
    check("시험 중 문항은 오답노트에서도 정답 숨김", locked["locked"] and "answer" not in locked["question"])
    # 제한 시간 종료 시뮬레이션
    conn = db.get_connection(URL)
    conn.execute("UPDATE question_attempts SET expires_at = now() - interval '1 second' WHERE id = %s", (ex,))
    conn.commit()
    conn.close()
    r = ca.put(f"/api/question-bank/attempts/{ex}/answers/{eq['id']}", json={"response": first_resp})
    check("제한 시간 후 답안 저장 거부(409)", r.status_code == 409)
    st = ca.get(f"/api/question-bank/attempts/{ex}").get_json()
    row = qb_db.get_attempt(ex, ua, URL)
    check("제한 시간 종료 시 서버 자동 제출", st["status"] != "in_progress" and row["auto_submitted"])
    check("자동 제출 시각은 종료 시각을 넘지 않음", row["submitted_at"] <= row["expires_at"])
    time.sleep(1.0)
    res = ca.get(f"/api/question-bank/attempts/{ex}/result").get_json()
    check("시험 제출 후 정답·해설 공개", all("answer" in i["question"] for i in res["items"]))
    check("미응답 문항 수 반영", res["summary"]["unanswered"] >= len(res["items"]) - 1)

    # --- 다시 풀기는 LLM을 부르지 않음 + 응시 기록 별도 저장
    FAKE["calls"] = 0
    r1 = ca.post(f"/api/question-bank/sets/{exam_set}/attempts", json={"mode": "study"}).get_json()["id"]
    ca.post(f"/api/question-bank/attempts/{r1}/submit", json={})
    r2 = ca.post(f"/api/question-bank/sets/{exam_set}/attempts", json={"mode": "study"}).get_json()["id"]
    ca.post(f"/api/question-bank/attempts/{r2}/submit", json={})
    hist = ca.get(f"/api/question-bank/sets/{exam_set}/attempts").get_json()
    check("같은 문제집 재응시: 기록 덮어쓰지 않고 별도 저장", len(hist) == 3, str(len(hist)))
    check("재응시에 AI 호출 없음(저장된 문제 사용)", FAKE["calls"] == 0)
    sets = ca.get("/api/question-bank/sets").get_json()
    es = next(x for x in sets if x["id"] == exam_set)
    check("문제집 목록: 응시 횟수·최근/최고 점수 집계", es["attempt_count"] == 3 and "best_score" in es)

    # --- 통계 정확성 (직접 계산과 비교)
    conn = db.get_connection(URL)
    rows = conn.execute("SELECT qa.verdict, qa.is_first FROM question_answers qa JOIN question_attempts a ON a.id = qa.attempt_id "
                        "WHERE a.user_id = %s AND qa.grading_status = 'graded'", (ua,)).fetchall()
    conn.close()
    an = ca.get("/api/question-bank/analysis").get_json()
    exp_acc = round(sum(r["verdict"] == "correct" for r in rows) * 100 / len(rows), 1)
    check("학습 분석: 총 풀이 문항 수 일치", an["stats"]["solved"] == len(rows), f"{an['stats']['solved']} vs {len(rows)}")
    check("학습 분석: 전체 정답률 일치", an["stats"]["accuracy"] == exp_acc, f"{an['stats']['accuracy']} vs {exp_acc}")
    firsts = [r for r in rows if r["is_first"]]
    exp_first = round(sum(r["verdict"] == "correct" for r in firsts) * 100 / len(firsts), 1) if firsts else None
    check("학습 분석: 최초 풀이 정답률 분리", an["stats"]["first_accuracy"] == exp_first, f"{an['stats']['first_accuracy']} vs {exp_first}")
    check("풀이 5회 미만 개념은 데이터 부족", all(c["status"] == "insufficient" for c in an["concepts"] if c["solves"] < 5))
    check("학습 분석: 날짜별 학습량", an["daily"] and an["daily"][-1]["solved"] > 0)
    check("다른 사용자 분석은 빈 기록 안내", cb.get("/api/question-bank/analysis").get_json()["empty"])

    # 취약 개념 추천: 한 개념을 5회 이상 틀리게 만든 뒤 확인
    weak_q = [q for q in qb_db.list_questions(set_id, ua, URL) if q["question_type"] == "multiple_choice"][:1]
    if weak_q:
        wq = weak_q[0]
        for _ in range(5):
            a_id = ca.post("/api/question-bank/attempts", json={"question_ids": [wq["id"]]}).get_json()["id"]
            ca.post(f"/api/question-bank/attempts/{a_id}/answers/{wq['id']}/submit", json={"response": {"index": (wq["answer"]["index"] + 1) % 4}})
            ca.post(f"/api/question-bank/attempts/{a_id}/submit", json={})
        an = ca.get("/api/question-bank/analysis").get_json()
        concept = next(c for c in an["concepts"] if c["name"] == wq["concept"])
        check("풀이 5회 이상·정답률 낮은 개념은 집중 학습 필요", concept["status"] == "focus", str(concept))
        rec = [r for r in an["recommendations"] if wq["concept"] in r["title"]]
        check("추천 학습: 이유 + 실행 버튼(오답 복습/유사 문제)", rec and rec[0]["reason"] and {a["action"] for a in rec[0]["actions"]} >= {"similar"})
        # 1) AI가 기존 문제를 표현만 바꿔 내면 서버가 걸러낸다
        FAKE["similar_mode"] = "copy"
        r = ca.post("/api/question-bank/similar", json={"request_key": "similar-copy", "question_ids": [wq["id"]], "count": 2})
        row = wait_set(r.get_json()["set"]["id"], ua)
        check("유사 문제: 기존 문제 표현만 바꾼 문항은 저장 안 함", row["saved_count"] == 0, f"{row['saved_count']}")
        # 2) 다른 상황의 새 문제는 저장된다
        FAKE["similar_mode"] = "new"
        r = ca.post("/api/question-bank/similar", json={"request_key": "similar-0001", "question_ids": [wq["id"]], "count": 3})
        sim_id = r.get_json()["set"]["id"]
        row = wait_set(sim_id, ua)
        FAKE["similar_mode"] = None
        cfg = qb_generate.json.loads(row["config_json"])
        check("유사 문제 생성: 같은 개념·응용·기존 문항 회피", row["status"] == "ready" and cfg["focus"]["concepts"] and cfg["focus"]["avoid"]
              and cfg["question_style"] == "application", f"{row['status']} {row['error']}")
    conn = db.get_connection(URL)
    todos = conn.execute("SELECT count(*) AS n FROM todos").fetchone()["n"]
    conn.close()
    check("추천·유사 문제 실행해도 대시보드 할 일 추가 없음", todos == 0)

    # --- AI 추가 질문 (기존 튜터 출처 검증 재사용)
    r = ca.post(f"/api/question-bank/questions/{target}/ask", json={"question": "왜 틀렸나요?"})
    res = r.get_json()
    check("AI 추가 질문: 근거 출처 포함 답변", r.status_code == 200 and res["cited"], str(res)[:200])
    check("AI 추가 질문 기록 저장", len(ca.get(f"/api/question-bank/questions/{target}/chat").get_json()) == 2)

    # --- 학습 자료 삭제 시 처리
    r = ca.post(f"/documents/{doc2}/delete")
    detail = ca.get(f"/api/question-bank/sets/{set_id}").get_json()
    check("자료 삭제 후에도 문제집 유지 + 삭제 표시", any(s["deleted"] for s in detail["sources"]))
    ev_after = qb_db.question_evidence([q["id"] for q in questions], URL)
    snap = [e for es in ev_after.values() for e in es if e["source_ref_id"] == doc2]
    check("삭제된 자료의 출제 근거 원문 스냅샷 유지", (not snap) or all(e["excerpt"] and e["deleted"] for e in snap))
    cfg, removed = qb_service.duplicate_config(ua, set_id, URL)
    check("같은 설정 새 문제집: 삭제된 자료 제외 + 안내", "두번째 자료" in removed and all(s["id"] != doc2 for s in cfg["sources"]))

    # --- 문제집 이름 변경·삭제
    check("문제집 이름 변경", ca.patch(f"/api/question-bank/sets/{dup_id}", json={"title": "새 이름"}).status_code == 200)
    check("문제집 삭제(응시·오답 CASCADE)", ca.delete(f"/api/question-bank/sets/{dup_id}").status_code == 200
          and ca.get(f"/api/question-bank/sets/{dup_id}").status_code == 404)

    # --- 기존 기능 회귀
    for path in ("/", "/tutor", "/library", "/search", "/lectures", "/settings", f"/documents/{doc1}", f"/lectures/{note}", f"/tutor/{assign}"):
        r = ca.get(path)
        check(f"기존 화면 {path} 200", r.status_code == 200, str(r.status_code))
    html = ca.get("/").get_data(as_text=True)
    check("사이드바에 '문제은행' 메뉴 1개", html.count(">문제은행</a>") == 1)
    check("대시보드에 문제은행 블록 없음", "question_bank" not in html.split("<main")[1] if "<main" in html else True)
    check("기존 일정 API 동작", ca.get("/api/schedule").status_code == 200)
    r = ca.post("/api/todos", json={"title": "할 일", "new_assignment_title": "과제X"})
    check("기존 할 일 추가 API 동작", r.status_code == 201)
    page = ca.get("/question-bank").get_data(as_text=True)
    check("문제은행 화면 4개 탭", all(t in page for t in ("문제 생성", "내 문제집", "오답노트", "학습 분석")))
    check("API 키·DB 주소가 화면에 노출되지 않음", "test-disabled" not in page and "55432" not in page)
    check("로그인 없이 API 접근 401", APP.test_client().get("/api/question-bank/sets").status_code == 401)

    # --- 결과 요약
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    print(f"\n결과: {passed}/{len(RESULTS)} 통과")
    for name, ok, detail in RESULTS:
        if not ok:
            print(f"  실패: {name} {detail}")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
