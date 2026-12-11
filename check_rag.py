"""RAG 답변·출처 점검 스크립트 (대화 기록에는 저장하지 않습니다).

세 가지 상황으로 검색 결과, 최종 답변, 출처를 출력하고 자동 점검 결과를 보여줍니다.
  1. 자료에 답이 명확히 있는 질문
  2. 과제 요구사항과 강의 개념을 연결해야 하는 질문
  3. 등록된 자료에 답이 없는 질문

실행 (프로젝트 폴더에서):
    python check_rag.py
    python check_rag.py --document 1 --q1 "질문1" --q2 "질문2" --q3 "질문3"
AI를 실제로 호출하므로 질문마다 API 요금이 조금 듭니다. (3번처럼 근거가 없으면 AI를 부르지 않습니다.)
"""

import argparse
import os
import sys

from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

import db  # noqa: E402
import llm  # noqa: E402
import tutor  # noqa: E402

DEFAULTS = [
    ("1. 자료에 답이 명확히 있는 질문", "기획 의도에는 어떤 내용을 써야 하나요?"),
    ("2. 과제 요구사항과 강의 개념을 연결하는 질문", "서비스 구성도를 그릴 때 강의에서 배운 인공지능 서비스 구성도를 어떻게 참고하면 되나요?"),
    ("3. 자료에 답이 없는 질문", "블록체인 합의 알고리즘은 무엇인가요?"),
]


def pick_document(document_id):
    conn = db.get_connection()
    try:
        sql = "SELECT id, user_id, title FROM documents WHERE source_type = 'assignment'"
        rows = conn.execute(sql + (" AND id = %s" if document_id else " ORDER BY id"),
                            (document_id,) if document_id else ()).fetchall()
    finally:
        conn.close()
    if not rows:
        sys.exit("과제 PDF를 찾지 못했어요. --document 로 과제 문서 번호를 지정해 주세요.")
    return rows[0]


def check(case_number, result):
    """상황별 자동 점검. 문제가 있으면 메시지 목록을 돌려줍니다."""
    problems = []
    cited = result["cited"]
    weak = [c["id"] for c in cited if c.get("weak")]
    if "(근거 확인 안 됨)" in result["content"]:
        problems.append("AI가 보내지 않은 출처 번호를 붙인 문장이 있어요. (화면에는 '근거 확인 안 됨'으로 표시)")
    if weak:
        problems.append(f"답변 문장과 출처의 단어가 거의 겹치지 않아요: {', '.join(weak)}")
    if case_number == 1 and not cited:
        problems.append("답이 있어야 하는 질문인데 출처가 없어요.")
    if case_number == 2 and not ({"lecture", "assignment"} <= {c["kind"] for c in cited}):
        problems.append("과제(P)와 강의 자료(S) 출처가 둘 다 있어야 하는데 한쪽만 있어요.")
    if case_number == 3 and cited:
        problems.append("자료에 없는 질문인데 출처를 붙여 답했어요.")
    return problems


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--document", type=int, help="과제 문서 번호 (원문 화면 주소 /documents/<번호>)")
    for i in (1, 2, 3):
        parser.add_argument(f"--q{i}", help=f"{i}번 상황 질문")
    args = parser.parse_args()
    db.init_db()
    document = pick_document(args.document)
    print(f"과제: {document['title']} (문서 {document['id']})")

    total = 0
    for number, (label, default) in enumerate(DEFAULTS, start=1):
        question = getattr(args, f"q{number}") or default
        print("\n" + "=" * 70 + f"\n{label}\n질문: {question}\n" + "-" * 70)
        try:
            result = tutor.compose_answer(document["user_id"], document["id"], question)
        except llm.LLMError as error:
            print(f"AI 호출 실패: {error}")
            total += 1
            continue
        if len(result["queries"]) > 1:
            print("과제-개념 연결 검색어:", " / ".join(result["queries"][1:]))
        print("검색된 자료 (출처id | 종류 | 페이지 | 의미 점수 | 단어 일치 | 판정)")
        for r in result["retrieved"]:
            kind = "강의" if r["kind"] == "lecture" else "과제"
            verdict = "AI에 전달" if r["grounded"] else "제외"
            print(f"  {r['id'] or '-':>3} | {kind} | {r['title'][:20]} p.{r['page_number']} | "
                  f"{r['score']:.3f} | {r['lexical']:.0%} | {verdict}")
        print("\n답변:\n" + result["content"])
        print("\n답변에 쓴 출처:")
        for c in result["cited"] or []:
            kind = "강의 자료" if c["kind"] == "lecture" else "과제"
            print(f"  [{c['id']}] {kind} · {c['title']} p.{c['page_number']} (일치도 {c['support']:.0%})")
        if not result["cited"]:
            print("  (없음 - 참고 자료 근거 없음)")
        if result["unsupported"]:
            print("자료에 근거가 없어 답하지 않은 부분:", ", ".join(result["unsupported"]))
        problems = check(number, result)
        total += len(problems)
        print("\n점검:", "통과" if not problems else "")
        for p in problems:
            print("  ! " + p)
    print("\n" + "=" * 70 + f"\n발견한 문제: {total}건")


if __name__ == "__main__":
    main()
