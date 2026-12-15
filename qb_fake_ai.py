"""가짜 AI (점검·화면 확인용). 실제 OpenAI를 호출하지 않고, 프롬프트 형식에 맞는 구조화된 답을 돌려줍니다.

check_question_bank.py 와 qb_local_server.py(--fake-ai)에서 llm.generate_json 대신 씁니다.
"""

import os
import re

import llm
import qb_generate
import qb_grading
import tutor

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
