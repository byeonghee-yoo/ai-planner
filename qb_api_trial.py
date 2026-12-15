"""문제은행 문제 생성 품질·비용 검증 (임시 로컬 PostgreSQL 전용).

두 가지 방식이 있습니다.

1) 예상만 하기 (기본, 유료 API 호출 없음)
       python qb_api_trial.py --dry-run --counts 10,20,50
   가짜 AI로 전체 흐름을 돌리면서, 실제로 OpenAI에 보낼 프롬프트를 그대로 만들어 글자 수를 재고
   호출 횟수·예상 토큰·예상 비용을 계산합니다.

2) 실제 API로 검증 (유료, 승인 후에만)
       python qb_api_trial.py --real --confirm-cost
   .env의 OPENAI_API_KEY·OPENAI_MODEL로 실제 문제 10개를 만들고, 호출별 실제 토큰 사용량·비용·시간과
   생성된 문제 전체(정답·해설·근거 원문과 페이지)를 보고서로 남깁니다.

공통
- DB는 instance/qb-local 의 임시 PostgreSQL(127.0.0.1:55432)만 씁니다. .env의 RDS 설정은 쓰지 않습니다.
- 시험 자료: 이 PC에 있는 강의 PDF 3개(qb_local.DEFAULT_PDFS). 실행할 때마다 새 시험 계정을 만들어
  이전 실행의 개념 추출 결과를 재사용하지 않게 합니다(처음 생성할 때의 실제 비용을 재기 위해).
- 조건: 자료 3개, 10문항, 유형·난이도·출제 방식 모두 혼합, 학습 모드.
- 보고서: instance/qb-local/trials/ 아래 .md 와 .json (Git에 올라가지 않음)
- 단가(USD / 1M 토큰)는 옵션으로 바꿀 수 있습니다. 기본값은 gpt-6.2-astra 공개 단가 기준 입력 8, 캐시 입력 0.4, 출력 40.
"""

import argparse
import datetime as dt
import itertools
import json
import os
import re
import sys
import threading
import time

import qb_local

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
mode = parser.add_mutually_exclusive_group()
mode.add_argument("--dry-run", action="store_true", help="유료 호출 없이 예상치만 계산 (기본)")
mode.add_argument("--real", action="store_true", help="실제 OpenAI API 호출 (--confirm-cost 필요)")
parser.add_argument("--confirm-cost", action="store_true", help="실제 API 비용 발생에 동의")
parser.add_argument("--counts", default="10", help="dry-run에서 예상할 문제 수 목록 (예: 10,20,50)")
parser.add_argument("--count", type=int, default=10, help="실제 실행 문제 수 (기본 10)")
parser.add_argument("--pdf", action="append", help="자료 PDF 경로 (3번 지정하면 기본 자료 대신 사용)")
parser.add_argument("--price-input", type=float, default=8.0)
parser.add_argument("--price-cached", type=float, default=0.4)
parser.add_argument("--price-output", type=float, default=40.0)
parser.add_argument("--max-real-calls", type=int, default=15, help="실제 실행 AI 호출 상한 (안전장치, 비용 상한 역할)")
ARGS = parser.parse_args()
REAL = bool(ARGS.real)
if REAL and not ARGS.confirm_cost:
    sys.exit("실제 API는 비용이 들어요. 예상 비용을 확인했다면 --confirm-cost 를 함께 붙여 주세요.")

qb_local.isolate_environment(allow_real_ai=REAL)

import db  # noqa: E402
import llm  # noqa: E402
import qb_db  # noqa: E402
import qb_generate  # noqa: E402
import qb_migrate  # noqa: E402
import rag  # noqa: E402

assert db.DB_PATH == qb_local.URL, "임시 로컬 DB가 아닙니다."
URL = qb_local.URL

# ---------------------------------------------------------------------------
# AI 호출 기록
# ---------------------------------------------------------------------------

CALLS = []
_lock = threading.Lock()
_local = threading.local()
KIND = {id(qb_generate.OUTLINE_SCHEMA): "핵심 개념 추출", id(qb_generate.GEN_SCHEMA): "문제 생성",
        id(qb_generate.VERIFY_SCHEMA): "정답·근거 검토"}

if REAL:
    if not os.environ.get("OPENAI_API_KEY"):
        sys.exit(".env에 OPENAI_API_KEY가 없어요.")
    _real_client = llm._get_client

    class _Completions:
        def create(self, **kwargs):
            response = _real_client().chat.completions.create(**kwargs)
            _local.usage = response.usage
            _local.model = getattr(response, "model", None)
            return response

    class _Chat:
        completions = _Completions()

    class _Client:
        chat = _Chat()

    llm._get_client = lambda: _Client()
    inner = llm.generate_json
else:
    from qb_fake_ai import fake_llm
    inner = fake_llm


def _hangul(text):
    return len(re.findall(r"[가-힣ㄱ-ㆎ]", text))


def estimate_tokens(text):
    """보수적 추정: 한글 1글자 ≈ 1토큰, 그 밖의 글자 3.5자 ≈ 1토큰. 실제 실행에서는 API가 알려 준 값을 씁니다."""
    h = _hangul(text)
    return round(h + (len(text) - h) / 3.5)


def recorded(system, messages, schema, max_tokens=16000):
    kind = KIND.get(id(schema), "기타")
    with _lock:
        if REAL and len(CALLS) >= ARGS.max_real_calls:
            raise llm.LLMError("시험 실행 AI 호출 상한에 도달했어요.")
    prompt = system + "\n" + "\n".join(m["content"] for m in messages)
    entry = {"kind": kind, "input_chars": len(prompt), "input_tokens_est": estimate_tokens(prompt),
             "max_tokens": max_tokens, "started": time.time()}
    if not REAL:
        entry["user_prompt"] = messages[-1]["content"]  # 예상 모드: 실제로 보낼 사용자 프롬프트 예시 보관(JSON 보고서)
    _local.usage = None
    try:
        result = inner(system, messages, schema, max_tokens)
        entry["ok"] = True
        entry["output_chars"] = len(json.dumps(result, ensure_ascii=False))
        if kind == "문제 생성":
            entry["items"] = len(result.get("questions") or [])
        elif kind == "정답·근거 검토":
            entry["items"] = len(result.get("results") or [])
            entry["verdicts"] = [r.get("verdict") for r in result.get("results") or []]
        return result
    except llm.LLMError as error:
        entry["ok"] = False
        entry["error"] = str(error)
        raise
    finally:
        entry["seconds"] = round(time.time() - entry.pop("started"), 2)
        usage = getattr(_local, "usage", None)
        if usage is not None:
            details_in = getattr(usage, "prompt_tokens_details", None)
            details_out = getattr(usage, "completion_tokens_details", None)
            entry.update(input_tokens=usage.prompt_tokens, output_tokens=usage.completion_tokens,
                         cached_tokens=getattr(details_in, "cached_tokens", 0) or 0,
                         reasoning_tokens=getattr(details_out, "reasoning_tokens", 0) or 0,
                         model=getattr(_local, "model", None))
        with _lock:
            CALLS.append(entry)


llm.generate_json = recorded


def cost_of(entry):
    if "input_tokens" not in entry:
        return None
    cached = entry["cached_tokens"]
    return ((entry["input_tokens"] - cached) * ARGS.price_input + cached * ARGS.price_cached
            + entry["output_tokens"] * ARGS.price_output) / 1_000_000


# ---------------------------------------------------------------------------
# 준비
# ---------------------------------------------------------------------------

def prepare():
    qb_local.ensure_cluster()
    qb_local.use_local_uploads(db)
    qb_local.ensure_schema(db, qb_migrate)
    stamp = dt.datetime.now().strftime("%Y%m%d%H%M%S")
    user_id = db.add_user(f"trial{stamp}{time.time_ns() % 100000}{'r' if REAL else 'd'}", "!unusable", URL)
    pdfs = qb_local.DEFAULT_PDFS
    if ARGS.pdf:
        if len(ARGS.pdf) != 3:
            sys.exit("--pdf 는 3번 지정해 주세요.")
        pdfs = [(os.path.splitext(os.path.basename(p))[0], p) for p in ARGS.pdf]
    started = time.time()
    docs = []
    for title, path in pdfs:
        doc_id, _ = qb_local.import_pdf(db, rag, user_id, title, path)
        docs.append(doc_id)
    print(f"자료 3개 등록·임베딩(로컬 모델, 비용 없음): {time.time() - started:.1f}초")
    return user_id, docs


def run_once(user_id, docs, count):
    from app import app

    client = app.test_client()
    with client.session_transaction() as s:
        s["user_id"] = user_id
    config = {"sources": [{"type": "document", "id": d} for d in docs], "question_type": "mixed",
              "difficulty": "mixed", "question_style": "mixed", "question_count": count, "mode": "study"}
    first_call = len(CALLS)
    started = time.time()
    r = client.post("/api/question-bank/sets", json={"request_key": f"trial-{time.time_ns()}", "config": config})
    if r.status_code not in (200, 202):
        sys.exit(f"문제집 생성 요청 실패: {r.status_code} {r.get_data(as_text=True)}")
    set_id = r.get_json()["set"]["id"]
    stages = []
    last = None
    while True:
        row = qb_db.get_set(set_id, user_id, URL)
        if row["stage"] != last:
            stages.append((round(time.time() - started, 1), row["stage"]))
            last = row["stage"]
        if row["status"] not in ("queued", "generating") and set_id not in qb_generate.running_ids():
            break
        time.sleep(0.2)
    total = time.time() - started
    return set_id, row, CALLS[first_call:], total, stages


# ---------------------------------------------------------------------------
# 보고서
# ---------------------------------------------------------------------------

def _counter(values):
    out = {}
    for v in values:
        out[v] = out.get(v, 0) + 1
    return out


def report(user_id, set_id, row, calls, total, stages, out_dir):
    config = json.loads(row["config_json"])
    questions = qb_db.list_questions(set_id, user_id, URL)
    evidence = qb_db.question_evidence([q["id"] for q in questions], URL)
    conn = db.get_connection(URL)
    try:
        plan_raw = conn.execute("SELECT plan_json FROM question_sets WHERE id = %s AND user_id = %s",
                                (set_id, user_id)).fetchone()["plan_json"]
    finally:
        conn.close()
    plan = json.loads(plan_raw or "{}")
    titles = {s["source_ref_id"]: s["title"] for s in qb_db.get_set(set_id, user_id, URL)["sources"]}
    tl = {"multiple_choice": "객관식", "ox": "O/X", "short_answer": "단답형", "essay": "서술형"}
    dl = qb_generate.DIFFICULTY_LABELS
    sl = qb_generate.STYLE_LABELS

    lines = [f"# 문제 생성 {'실제 API' if REAL else '예상(가짜 AI)'} 검증 보고서", "",
             f"- 실행 시각: {dt.datetime.now():%Y-%m-%d %H:%M:%S}",
             f"- 모델: {llm.MODEL}" + (f" (응답 모델명: {calls[0].get('model')})" if calls and calls[0].get("model") else ""),
             f"- 조건: 자료 {len(config['sources'])}개, {config['question_count']}문항, 유형·난이도·출제 방식 혼합, 학습 모드",
             f"- 결과 상태: {row['status']} · 저장 {len(questions)}/{config['question_count']}문항",
             f"- 전체 생성 소요 시간: {total:.1f}초", ""]
    notices = json.loads(row["notices_json"] or "[]")
    if notices or row["error"]:
        lines += ["## 안내·오류", ""] + [f"- {n}" for n in notices] + ([f"- 오류: {row['error']}"] if row["error"] else []) + [""]

    # 호출·토큰·비용
    lines += ["## AI 호출 내역", "", "| # | 작업 | 성공 | 입력 토큰 | (캐시) | 출력 토큰 | (추론) | 시간(초) | 비용(USD) |",
              "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    sums = {"in": 0, "cached": 0, "out": 0, "reason": 0, "cost": 0.0, "sec": 0.0}
    for n, c in enumerate(calls, start=1):
        cost = cost_of(c)
        if cost is not None:
            sums["in"] += c["input_tokens"]
            sums["cached"] += c["cached_tokens"]
            sums["out"] += c["output_tokens"]
            sums["reason"] += c["reasoning_tokens"]
            sums["cost"] += cost
        sums["sec"] += c["seconds"]
        lines.append(f"| {n} | {c['kind']} | {'O' if c.get('ok') else 'X'} | "
                     f"{c.get('input_tokens', '~' + str(c['input_tokens_est']))} | {c.get('cached_tokens', '-')} | "
                     f"{c.get('output_tokens', '-')} | {c.get('reasoning_tokens', '-')} | {c['seconds']} | "
                     f"{f'{cost:.4f}' if cost is not None else '-'} |")
    lines += ["", f"- 호출 수: {len(calls)}회 (" + ", ".join(f"{k} {v}회" for k, v in _counter(c['kind'] for c in calls).items()) + ")"]
    if REAL:
        krw = sums["cost"] * 1450
        lines += [f"- 토큰 합계: 입력 {sums['in']:,} (캐시 {sums['cached']:,}) · 출력 {sums['out']:,} (그중 추론 {sums['reason']:,})",
                  f"- 비용 합계: ${sums['cost']:.4f} (약 {krw:,.0f}원, 1달러=1,450원 가정)"]
    lines += [f"- AI 호출 시간 합계: {sums['sec']:.1f}초 · 로컬 처리(자료 읽기·근거 검색·서버 검증·저장): {max(0.0, total - sums['sec']):.1f}초", ""]
    lines += ["### 단계 진행 (생성 시작부터 초)", ""] + [f"- {t}초: {s or '완료'}" for t, s in stages] + [""]

    # 배분과 조건 충족
    per_source = _counter(titles.get(e[0]["source_ref_id"], "?") for e in (evidence[q["id"]] for q in questions) if e)
    expected_type = qb_generate.allocate(config["question_count"], config["type_ratio"])
    expected_diff = qb_generate.allocate(config["question_count"], config["difficulty_ratio"])
    planned_style = _counter(s["style"] for s in plan.get("slots", []))
    lines += ["## 배분과 설정 조건", "",
              "| 항목 | 설정(배분 목표) | 실제 저장 |", "| --- | --- | --- |"]
    for k, v in expected_type.items():
        lines.append(f"| 유형 {tl[k]} | {v} | {sum(1 for q in questions if q['question_type'] == k)} |")
    for k, v in expected_diff.items():
        lines.append(f"| 난이도 {dl[k]} | {v} | {sum(1 for q in questions if q['difficulty'] == k)} |")
    for k in ("concept", "calculation", "application"):
        lines.append(f"| 출제 방식 {sl[k]} | {config['style_ratio'].get(k, 0)}% → 계획 {planned_style.get(k, 0)} | "
                     f"{sum(1 for q in questions if q['style'] == k)} |")
    lines += ["", "자료별 출제 문항 수(근거 기준): " + ", ".join(f"{k} {v}" for k, v in per_source.items()), ""]
    mc = [q for q in questions if q["question_type"] == "multiple_choice"]
    lines.append("객관식 정답 위치: " + (", ".join(f"{i + 1}번 {sum(1 for q in mc if q['answer']['index'] == i)}" for i in range(4)) if mc else "-"))
    retried = [s for s in plan.get("slots", []) if s.get("tries", 0) > 1 or s.get("status") != "done"]
    if retried:
        lines += ["", "재시도·탈락한 문항 자리:"] + [f"- 자리 {s['position'] + 1}: 시도 {s['tries']}회, 상태 {s['status']}, 마지막 사유: {s.get('last_reason') or '-'}" for s in retried]
    pairs = sorted(((qb_generate.similarity(a["body"], b["body"]), a["position"] + 1, b["position"] + 1)
                    for a, b in itertools.combinations(questions, 2)), reverse=True)[:3]
    lines += ["", "문제 간 유사도 상위 3쌍(글자 2-gram Jaccard, 0.6 이상이면 중복으로 제외): " +
              ", ".join(f"{x}번-{y}번 {s:.2f}" for s, x, y in pairs), ""]

    # 문제 전체
    lines += ["## 생성된 문제 전체", ""]
    for q in questions:
        lines += [f"### {q['position'] + 1}. [{tl[q['question_type']]} · 난이도 {dl[q['difficulty']]} · {sl[q['style']]}] {q['concept'] or ''}", "",
                  q["body"], ""]
        if q["question_type"] == "multiple_choice":
            for i, (c, why) in enumerate(zip(q["choices"], q["choice_explanations"] or [])):
                mark = " ✅ 정답" if i == q["answer"]["index"] else ""
                lines += [f"{i + 1}. {c}{mark}", f"   - {why}"]
        elif q["question_type"] == "ox":
            lines.append(f"정답: {q['answer']['value']}")
        elif q["question_type"] == "short_answer":
            lines.append(f"정답: {q['answer']['text']}" + (f" (허용: {', '.join(q['answer']['accepted'])})" if q['answer']['accepted'] else ""))
        else:
            lines.append(f"모범 답안: {q['answer']['model_answer']}")
            lines += [f"- 채점 기준({r['points']}점): {r['criterion']}" for r in q["rubric"] or []]
        lines += ["", f"해설: {q['explanation']}", f"힌트: {q['hint'] or '-'}", ""]
        for e in evidence[q["id"]]:
            where = e["location_label"] or (f"p.{e['page_number']}" if e["page_number"] else "")
            lines += [f"> 근거 · {titles.get(e['source_ref_id'], e.get('source_title') or '?')} {where}", ">",
                      "> " + (e["excerpt"] or "").replace("\n", " ")[:700], ""]
    os.makedirs(out_dir, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    base = os.path.join(out_dir, f"trial-{'real' if REAL else 'dry'}-{config['question_count']}q-{stamp}")
    with open(base + ".md", "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    with open(base + ".json", "w", encoding="utf-8") as f:
        json.dump({"set_id": set_id, "status": row["status"], "total_seconds": total, "calls": calls, "stages": stages,
                   "questions": [{k: v for k, v in q.items() if k not in ("created_at",)} for q in questions]},
                  f, ensure_ascii=False, indent=1, default=str)
    return base + ".md", sums


# 예상 출력 토큰(보이는 JSON 기준, 추론 토큰 제외): 실측 전 가정값
OUT_EST = {"핵심 개념 추출": 1500, "문제 생성": 750, "정답·근거 검토": 70}


def estimate(calls):
    """가짜 AI 실행 기록으로 예상 토큰·비용을 계산합니다. 추론 토큰은 호출당 0~4,000으로 범위를 둡니다."""
    tin = sum(c["input_tokens_est"] for c in calls)
    tout = 0
    for c in calls:
        per = OUT_EST.get(c["kind"], 500)
        tout += per * (c.get("items") or 1) if c["kind"] != "핵심 개념 추출" else per
    low = (tin * ARGS.price_input + tout * ARGS.price_output) / 1_000_000
    high = (tin * ARGS.price_input + (tout + 4000 * len(calls)) * ARGS.price_output) / 1_000_000
    return tin, tout, low, high


def main():
    user_id, docs = prepare()
    out_dir = os.path.join(qb_local.LOCAL_DIR, "trials")
    counts = [ARGS.count] if REAL else [int(x) for x in ARGS.counts.split(",") if x.strip()]
    for count in counts:
        # 처음 생성할 때의 비용을 재도록, 이 시험 계정의 이전 문제집(개념 추출 캐시 포함)을 지우고 시작합니다(임시 DB).
        conn = db.get_connection(URL)
        try:
            conn.execute("DELETE FROM question_sets WHERE user_id = %s", (user_id,))
            conn.commit()
        finally:
            conn.close()
        set_id, row, calls, total, stages = run_once(user_id, docs, count)
        path, sums = report(user_id, set_id, row, calls, total, stages, out_dir)
        print(f"\n[{count}문항] 상태 {row['status']} · 호출 {len(calls)}회 · {total:.1f}초 · 보고서: {path}")
        by_kind = _counter(c["kind"] for c in calls)
        print("  호출 구성: " + ", ".join(f"{k} {v}회" for k, v in by_kind.items()))
        if REAL:
            print(f"  실제 토큰: 입력 {sums['in']:,} (캐시 {sums['cached']:,}) · 출력 {sums['out']:,} (추론 {sums['reason']:,})"
                  f" · 비용 ${sums['cost']:.4f}")
        else:
            tin, tout, low, high = estimate(calls)
            print(f"  예상 입력 토큰 약 {tin:,} · 예상 출력 토큰 약 {tout:,} (+ 추론 토큰 0~{4000 * len(calls):,})")
            print(f"  예상 비용 ${low:.3f} ~ ${high:.3f} (약 {low * 1450:,.0f}원 ~ {high * 1450:,.0f}원)")
            for c in calls:
                print(f"    - {c['kind']}: 입력 {c['input_chars']:,}자 ≈ {c['input_tokens_est']:,}토큰" +
                      (f", 문항 {c['items']}개" if c.get("items") else ""))


if __name__ == "__main__":
    main()
