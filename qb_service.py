"""문제은행 서비스 계층: 자료 목록, 응시·채점 흐름, 결과, 오답노트, 학습 분석, 추천, AI 추가 질문.

화면용 데이터는 여기서 만들고, 정답·해설·힌트·근거를 응답에 넣을지(reveal)도 여기서만 결정합니다.
시험 모드로 진행 중인 문항은 어떤 API에서도 정답·해설·힌트·근거를 돌려주지 않습니다.
"""

import json
import math
import threading
import traceback
from datetime import datetime, timedelta

import db
import llm
import qb_db
import qb_generate
import qb_grading
import rag
import tutor

# ---------------------------------------------------------------------------
# 학습 자료 목록
# ---------------------------------------------------------------------------


def list_materials(user_id, db_path=db.DB_PATH):
    documents, notes = qb_db.list_material_rows(user_id, db_path)
    items = []
    for d in documents:
        word = (d["filename"] or "").lower().endswith(".docx")
        kind = "document" if d["source_type"] == "lecture" else "assignment"
        available = (d["text_chars"] or 0) > 0
        items.append({
            "type": kind, "id": d["id"], "title": d["title"], "filename": d["filename"],
            "kind_label": ("자료실" if kind == "document" else "과제 튜터") + (" · Word" if word else " · PDF"),
            "created_at": d["created_at"], "available": available,
            "reason": None if available else "추출된 텍스트가 없어요(스캔 PDF이거나 처리 실패). 원문 화면에서 '다시 처리'를 눌러 주세요.",
            "supports_pages": available and d["page_count"] > 1, "page_count": d["page_count"],
            "page_unit": "구역" if word else "페이지", "supports_time": False,
            "search_ready": d["chunk_count"] > 0, "text_chars": d["text_chars"],
        })
    for n in notes:
        available = (n["text_chars"] or 0) > 0
        items.append({
            "type": "lecture", "id": n["id"], "title": n["title"], "filename": n["filename"],
            "kind_label": "수업 녹음 전사본" + (" · 자료실 등록됨" if n["library_document_id"] else ""),
            "created_at": n["created_at"], "available": available,
            "reason": None if available else "음성 전사가 완료되지 않았거나 전사본이 비어 있어요.",
            "supports_pages": False, "page_count": 0, "page_unit": "",
            "supports_time": available and bool(n["has_segments"]), "duration": n["duration"],
            "search_ready": (n["chunk_count"] or 0) > 0, "text_chars": n["text_chars"],
        })
    return items


def materials_map(user_id, db_path=db.DB_PATH):
    return {(m["type"], m["id"]): m for m in list_materials(user_id, db_path)}


# ---------------------------------------------------------------------------
# 화면용 문항 데이터
# ---------------------------------------------------------------------------

def _iso(value):
    return value.isoformat() if hasattr(value, "isoformat") else value


def evidence_payload(e):
    return {"title": e["source_title"], "kind": e["source_kind"], "page_number": e["page_number"],
            "label": e["location_label"], "start_sec": e["start_sec"], "end_sec": e["end_sec"],
            "excerpt": e["excerpt"], "deleted": e["deleted"],
            "href": None if e["deleted"] else (
                f"/lectures/{e['lecture_note_id']}?t={e['start_sec']:g}#transcript" if e["lecture_note_id"] and e["start_sec"] is not None
                else f"/lectures/{e['lecture_note_id']}#transcript" if e["lecture_note_id"]
                else f"/documents/{e['document_id']}#p{e['page_number']}")}


def public_question(q, reveal=False, evidence=None):
    """문항을 화면용으로 만듭니다. reveal=False면 정답·해설·힌트·채점 기준·근거를 넣지 않습니다."""
    data = {"id": q["id"], "position": q["position"], "question_type": q["question_type"],
            "difficulty": q["difficulty"], "style": q["style"], "body": q["body"], "choices": q["choices"],
            "points": q["points"], "concept": q.get("concept"), "bookmarked": q["bookmarked"],
            "set_id": q["question_set_id"], "set_title": q.get("set_title"), "revealed": bool(reveal)}
    if reveal:
        data.update(answer=q["answer"], explanation=q["explanation"], choice_explanations=q["choice_explanations"],
                    rubric=q["rubric"], hint=q["hint"],
                    evidence=[evidence_payload(e) for e in (evidence or [])])
    return data


def answer_payload(a, reveal):
    if a is None:
        return None
    data = {"response": a["response"], "flagged": a["flagged"], "grading_status": a["grading_status"],
            "time_spent_sec": a["time_spent_sec"]}
    if reveal:
        data.update(verdict=a["verdict"], is_correct=a["is_correct"], earned=a["earned"], max_points=a["max_points"],
                    feedback=a["feedback"], is_first=a["is_first"])
    return data


# ---------------------------------------------------------------------------
# 응시
# ---------------------------------------------------------------------------

class ServiceError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def start_attempt(user_id, set_id, kind="full", mode=None, from_attempt_id=None, close_open=False, db_path=db.DB_PATH):
    qset = qb_db.get_set(set_id, user_id, db_path)
    if qset is None:
        raise ServiceError("문제집을 찾을 수 없어요.", 404)
    questions = qb_db.list_questions(set_id, user_id, db_path)
    if not questions:
        raise ServiceError("아직 풀 수 있는 문항이 없어요.", 409)
    mode = mode or qset["mode"]
    if mode not in ("study", "exam"):
        raise ServiceError("풀이 모드가 올바르지 않아요.")
    if kind == "full":
        ids = [q["id"] for q in questions]
    elif kind == "retry_wrong":
        source = qb_db.get_attempt(from_attempt_id, user_id, db_path) if from_attempt_id else None
        if source is None or source["question_set_id"] != set_id:
            raise ServiceError("이전 응시 기록을 찾을 수 없어요.", 404)
        answers = qb_db.get_answers(source["id"], db_path)
        valid = {q["id"] for q in questions}
        ids = [i for i in source["question_ids"] if i in valid and (answers.get(i) or {}).get("verdict") != "correct"]
        if not ids:
            raise ServiceError("다시 풀 틀린 문제가 없어요.", 409)
    else:
        raise ServiceError("응시 종류가 올바르지 않아요.")
    open_attempts = [a for a in qb_db.list_attempts(set_id, user_id, db_path) if a["status"] == "in_progress"]
    if open_attempts and not close_open and kind == "full":
        raise ServiceError("진행 중인 풀이가 있어요. 이어 풀거나, 제출하고 새로 시작해 주세요.", 409)
    for a in open_attempts if close_open else []:
        submit_attempt(user_id, a["id"], db_path=db_path)
    limit = None
    if mode == "exam":
        base = qset["time_limit_minutes"] or max(5, len(questions) * 2)
        limit = max(1, math.ceil(base * len(ids) / len(questions)))
    return qb_db.create_attempt(user_id, set_id, kind, mode, ids, limit, db_path)


def start_review(user_id, question_ids, mode="study", db_path=db.DB_PATH):
    """오답노트에서 고른 문항(여러 문제집 가능)으로 복습 응시를 만듭니다. 본인 문항만 허용합니다."""
    try:
        ids = list(dict.fromkeys(int(i) for i in question_ids))[:100]
    except (TypeError, ValueError):
        raise ServiceError("문항 id가 올바르지 않아요.") from None
    owned = qb_db.get_questions(ids, user_id, db_path)
    ids = [i for i in ids if i in owned]
    if not ids:
        raise ServiceError("다시 풀 문제를 선택해 주세요.", 404)
    if mode not in ("study", "exam"):
        mode = "study"
    limit = max(1, len(ids) * 2) if mode == "exam" else None
    return qb_db.create_attempt(user_id, None, "review", mode, ids, limit, db_path)


def _locked(user_id, db_path):
    return qb_db.active_exam_question_ids(user_id, db_path)


def close_expired(user_id, db_path=db.DB_PATH):
    """제한 시간이 지난 시험을 서버에서 자동 제출합니다(브라우저가 닫혀 있었어도)."""
    for attempt_id in qb_db.expired_exam_attempts(user_id, db_path):
        submit_attempt(user_id, attempt_id, auto=True, db_path=db_path)


def attempt_state(user_id, attempt_id, db_path=db.DB_PATH):
    close_expired(user_id, db_path)
    attempt = qb_db.get_attempt(attempt_id, user_id, db_path)
    if attempt is None:
        raise ServiceError("응시 기록을 찾을 수 없어요.", 404)
    questions = qb_db.get_questions(attempt["question_ids"], user_id, db_path)
    answers = qb_db.get_answers(attempt_id, db_path)
    locked = _locked(user_id, db_path)
    finished = attempt["status"] != "in_progress"
    revealable = [i for i in attempt["question_ids"] if i in questions and i not in locked and (
        finished or (attempt["mode"] == "study" and (answers.get(i) or {}).get("grading_status") == "graded"))]
    evidence = qb_db.question_evidence(revealable, db_path)
    items = []
    for i in attempt["question_ids"]:
        q = questions.get(i)
        if q is None:
            continue  # 문제집이 삭제된 문항
        reveal = i in revealable
        items.append({"question": public_question(q, reveal, evidence.get(i)),
                      "answer": answer_payload(answers.get(i), reveal)})
    remaining = None
    if attempt["expires_at"] is not None and not finished:
        remaining = max(0, int((attempt["expires_at"] - attempt["server_now"]).total_seconds()))
    return {
        "id": attempt["id"], "set_id": attempt["question_set_id"], "set_title": attempt["set_title"] or "오답 복습",
        "kind": attempt["kind"], "mode": attempt["mode"], "status": attempt["status"],
        "current_index": min(attempt["current_index"], max(0, len(items) - 1)), "remaining_seconds": remaining,
        "started_at": _iso(attempt["started_at"]), "expires_at": _iso(attempt["expires_at"]),
        "items": items,
    }


def _question_in_attempt(user_id, attempt_id, question_id, db_path):
    attempt = qb_db.get_attempt(attempt_id, user_id, db_path)
    if attempt is None or int(question_id) not in attempt["question_ids"]:
        raise ServiceError("문항을 찾을 수 없어요.", 404)
    q = qb_db.get_questions([question_id], user_id, db_path).get(int(question_id))
    if q is None:
        raise ServiceError("문항을 찾을 수 없어요.", 404)
    return attempt, q


def save_answer(user_id, attempt_id, question_id, body, db_path=db.DB_PATH):
    close_expired(user_id, db_path)
    _attempt, q = _question_in_attempt(user_id, attempt_id, question_id, db_path)
    set_response = "response" in body
    try:
        response = qb_grading.clean_response(q, body.get("response")) if set_response else None
    except ValueError as error:
        raise ServiceError(str(error)) from None
    flagged = body.get("flagged") if isinstance(body.get("flagged"), bool) else None
    time_add = body.get("time_spent") if isinstance(body.get("time_spent"), int) and not isinstance(body.get("time_spent"), bool) else 0
    status = qb_db.save_answer(attempt_id, user_id, q["id"], response, flagged, time_add, db_path, set_response=set_response)
    if status == "closed":
        raise ServiceError("이미 제출됐거나 제한 시간이 끝난 풀이예요.", 409)
    if status == "missing":
        raise ServiceError("문항을 찾을 수 없어요.", 404)
    if status == "graded":
        raise ServiceError("이미 채점한 문항이에요.", 409)
    if isinstance(body.get("index"), int) and not isinstance(body.get("index"), bool):
        qb_db.set_current_index(attempt_id, user_id, body["index"], db_path)
    return {"ok": True}


def submit_study_answer(user_id, attempt_id, question_id, body, db_path=db.DB_PATH):
    """학습 모드: 한 문항을 제출하면 바로 채점하고 정답·해설을 돌려줍니다."""
    attempt, q = _question_in_attempt(user_id, attempt_id, question_id, db_path)
    if attempt["mode"] != "study":
        raise ServiceError("시험 모드에서는 문항별로 채점하지 않아요. 전체 제출을 해 주세요.", 403)
    if attempt["status"] != "in_progress":
        raise ServiceError("이미 제출된 풀이예요.", 409)
    try:
        response = qb_grading.clean_response(q, body.get("response"))
    except ValueError as error:
        raise ServiceError(str(error)) from None
    if qb_grading.is_blank(q, response):
        raise ServiceError("답을 입력하거나 선택해 주세요.")
    existing = qb_db.get_answers(attempt_id, db_path).get(q["id"])
    if existing and existing["grading_status"] == "graded":
        raise ServiceError("이미 채점한 문항이에요.", 409)
    time_add = body.get("time_spent") if isinstance(body.get("time_spent"), int) and not isinstance(body.get("time_spent"), bool) else 0
    qb_db.save_answer(attempt_id, user_id, q["id"], response, None, time_add, db_path)
    evidence = qb_db.question_evidence([q["id"]], db_path).get(q["id"], [])
    result = qb_grading.grade(q, response, evidence)
    qb_db.record_grade(attempt_id, user_id, q["id"], result, attempt["kind"], db_path)
    answer = qb_db.get_answers(attempt_id, db_path).get(q["id"])
    reveal = result["grading_status"] == "graded" and q["id"] not in _locked(user_id, db_path)
    return {"question": public_question(q, reveal, evidence), "answer": answer_payload(answer, True)}


def regrade_question(user_id, attempt_id, question_id, db_path=db.DB_PATH):
    """채점 실패(failed/pending) 문항을 다시 채점합니다."""
    attempt, q = _question_in_attempt(user_id, attempt_id, question_id, db_path)
    answer = qb_db.get_answers(attempt_id, db_path).get(q["id"])
    if answer is None or answer["grading_status"] not in ("failed", "pending"):
        raise ServiceError("다시 채점할 문항이 아니에요.", 409)
    evidence = qb_db.question_evidence([q["id"]], db_path).get(q["id"], [])
    result = qb_grading.grade(q, answer["response"], evidence)
    qb_db.record_grade(attempt_id, user_id, q["id"], result, attempt["kind"], db_path)
    if attempt["status"] != "in_progress":
        _complete(user_id, attempt_id, db_path)
    answer = qb_db.get_answers(attempt_id, db_path).get(q["id"])
    reveal = result["grading_status"] == "graded" and q["id"] not in _locked(user_id, db_path)
    return {"question": public_question(q, reveal, evidence), "answer": answer_payload(answer, True)}


_grading = set()
_grading_lock = threading.Lock()


def submit_attempt(user_id, attempt_id, auto=False, db_path=db.DB_PATH, background=True):
    """전체 제출. 객관식·O/X·단답(일치)은 즉시, AI 채점이 필요한 문항은 백그라운드로 채점합니다."""
    attempt = qb_db.get_attempt(attempt_id, user_id, db_path)
    if attempt is None:
        raise ServiceError("응시 기록을 찾을 수 없어요.", 404)
    if attempt["status"] == "in_progress":
        if not qb_db.finalize_attempt(attempt_id, user_id, auto, db_path):
            attempt = qb_db.get_attempt(attempt_id, user_id, db_path)
    return grade_attempt(user_id, attempt_id, db_path, background=background)


def grade_attempt(user_id, attempt_id, db_path=db.DB_PATH, background=True, retry_failed=False):
    attempt = qb_db.get_attempt(attempt_id, user_id, db_path)
    questions = qb_db.get_questions(attempt["question_ids"], user_id, db_path)
    answers = qb_db.get_answers(attempt_id, db_path)
    ai_needed = []
    for qid in attempt["question_ids"]:
        q = questions.get(qid)
        if q is None:
            continue
        a = answers.get(qid)
        status = a["grading_status"] if a else "ungraded"
        if status == "graded":
            continue
        if status in ("pending", "failed") and not retry_failed:
            continue  # 이미 AI 채점 대기 중이거나 실패한 문항은 '다시 채점'에서만 처리합니다.
        response = a["response"] if a else None
        if qb_grading.needs_ai(q, response):
            ai_needed.append(q)
            qb_db.record_grade(attempt_id, user_id, qid, {"grading_status": "pending", "max_points": q["points"],
                                                          "response": response}, attempt["kind"], db_path)
        else:
            qb_db.record_grade(attempt_id, user_id, qid, qb_grading.grade(q, response), attempt["kind"], db_path)
    _complete(user_id, attempt_id, db_path)
    if ai_needed:
        if background:
            with _grading_lock:
                if attempt_id in _grading:
                    return {"status": "grading"}
                _grading.add(attempt_id)
            threading.Thread(target=_grade_ai_safe, args=(user_id, attempt_id, attempt["kind"], ai_needed, db_path),
                             daemon=True, name=f"qb-grade-{attempt_id}").start()
        else:
            _grade_ai(user_id, attempt_id, attempt["kind"], ai_needed, db_path)
    return {"status": qb_db.get_attempt(attempt_id, user_id, db_path)["status"]}


def _grade_ai_safe(user_id, attempt_id, kind, questions, db_path):
    try:
        _grade_ai(user_id, attempt_id, kind, questions, db_path)
    except Exception:
        traceback.print_exc()
    finally:
        with _grading_lock:
            _grading.discard(attempt_id)


def _grade_ai(user_id, attempt_id, kind, questions, db_path):
    answers = qb_db.get_answers(attempt_id, db_path)
    evidence = qb_db.question_evidence([q["id"] for q in questions], db_path)
    for q in questions:
        a = answers.get(q["id"])
        result = qb_grading.grade(q, a["response"] if a else None, evidence.get(q["id"], []))
        qb_db.record_grade(attempt_id, user_id, q["id"], result, kind, db_path)
    _complete(user_id, attempt_id, db_path)


def retry_failed_grading(user_id, attempt_id, db_path=db.DB_PATH):
    attempt = qb_db.get_attempt(attempt_id, user_id, db_path)
    if attempt is None:
        raise ServiceError("응시 기록을 찾을 수 없어요.", 404)
    if attempt["status"] == "in_progress":
        raise ServiceError("아직 제출하지 않은 풀이예요.", 409)
    return grade_attempt(user_id, attempt_id, db_path, retry_failed=True)


def _complete(user_id, attempt_id, db_path):
    attempt = qb_db.get_attempt(attempt_id, user_id, db_path)
    if attempt is None or attempt["status"] == "in_progress":
        return
    questions = qb_db.get_questions(attempt["question_ids"], user_id, db_path)
    answers = qb_db.get_answers(attempt_id, db_path)
    maximum = sum(q["points"] for q in questions.values())
    earned = sum((answers.get(i) or {}).get("earned") or 0 for i in questions)
    pending = any((answers.get(i) or {}).get("grading_status") != "graded" for i in questions)
    qb_db.complete_attempt(attempt_id, user_id, earned, maximum, pending, db_path)


def _rate(correct, total):
    return round(correct * 100 / total, 1) if total else None


def attempt_result(user_id, attempt_id, db_path=db.DB_PATH):
    state = attempt_state(user_id, attempt_id, db_path)
    if state["status"] == "in_progress":
        raise ServiceError("아직 제출하지 않은 풀이예요.", 409)
    attempt = qb_db.get_attempt(attempt_id, user_id, db_path)
    counts = {"correct": 0, "partial": 0, "incorrect": 0, "unanswered": 0, "pending": 0}
    groups = {"type": {}, "difficulty": {}, "concept": {}}
    earned = maximum = 0.0
    time_sum = 0
    for item in state["items"]:
        q, a = item["question"], item["answer"] or {}
        maximum += q["points"]
        time_sum += a.get("time_spent_sec") or 0
        status = a.get("grading_status") or "ungraded"
        verdict = a.get("verdict") if status == "graded" else None
        if verdict is None:
            counts["pending"] += 1
        else:
            counts[verdict] += 1
            earned += a.get("earned") or 0
        for group, key in (("type", q["question_type"]), ("difficulty", q["difficulty"]),
                           ("concept", q.get("concept") or "(개념 없음)")):
            bucket = groups[group].setdefault(key, {"total": 0, "correct": 0, "graded": 0})
            bucket["total"] += 1
            if verdict is not None:
                bucket["graded"] += 1
                bucket["correct"] += verdict == "correct"
    for group in groups.values():
        for bucket in group.values():
            bucket["accuracy"] = _rate(bucket["correct"], bucket["graded"])
    total = len(state["items"])
    if attempt["mode"] == "exam" and attempt["submitted_at"]:
        duration = int((attempt["submitted_at"] - attempt["started_at"]).total_seconds())
    else:
        duration = time_sum
    state["summary"] = {
        "total": total, **counts,
        "score": round(earned * 100 / maximum, 1) if maximum else None,
        "earned": round(earned, 2), "max": round(maximum, 2),
        "accuracy": _rate(counts["correct"], total),
        "duration_sec": max(0, duration), "auto_submitted": attempt["auto_submitted"],
        "groups": groups,
        "rules": "점수 = 얻은 점수 합 ÷ 전체 배점 × 100 (서술형 3점, 부분 점수 있음 / 그 외 1점). "
                 "정답률 = 정답 문항 수 ÷ 전체 문항 수 × 100 (부분 정답·미응답은 정답 수에 넣지 않음).",
        "ai_notice": qb_grading.AI_NOTICE if any(i["question"]["question_type"] in ("short_answer", "essay")
                                                 for i in state["items"]) else None,
    }
    return state


def list_attempt_history(user_id, set_id, db_path=db.DB_PATH):
    if qb_db.get_set(set_id, user_id, db_path) is None:
        raise ServiceError("문제집을 찾을 수 없어요.", 404)
    close_expired(user_id, db_path)
    rows = []
    for a in qb_db.list_attempts(set_id, user_id, db_path):
        rows.append({"id": a["id"], "kind": a["kind"], "mode": a["mode"], "status": a["status"],
                     "started_at": _iso(a["started_at"]), "submitted_at": _iso(a["submitted_at"]),
                     "question_count": len(a["question_ids"]),
                     "score": round(float(a["score_earned"]) * 100 / float(a["score_max"]), 1)
                     if a["score_max"] and a["score_earned"] is not None else None})
    return rows


# ---------------------------------------------------------------------------
# 오답노트
# ---------------------------------------------------------------------------

def wrong_notes(user_id, db_path=db.DB_PATH):
    close_expired(user_id, db_path)
    reviews = qb_db.list_reviews(user_id, db_path)
    questions = qb_db.get_questions([r["question_id"] for r in reviews], user_id, db_path)
    locked = _locked(user_id, db_path)
    evidence = qb_db.question_evidence([i for i in questions if i not in locked], db_path)
    items = []
    for r in reviews:
        q = questions.get(r["question_id"])
        if q is None:
            continue
        reveal = q["id"] not in locked
        items.append({
            "review_id": r["review_id"], "question": public_question(q, reveal, evidence.get(q["id"])),
            "my_answer": r["last_answer"] if reveal else None, "wrong_count": r["wrong_count"],
            "last_wrong_at": _iso(r["last_wrong_at"]), "last_solved_at": _iso(r["last_solved_at"]),
            "status": r["status"], "memo": r["memo"], "review_correct": r["review_correct"], "locked": not reveal,
        })
    return items


def update_wrong_note(user_id, review_id, body, db_path=db.DB_PATH):
    status = body.get("status")
    if status is not None and status not in ("pending", "reviewing", "done"):
        raise ServiceError("복습 상태가 올바르지 않아요.")
    memo = body.get("memo")
    if memo is not None:
        if not isinstance(memo, str):
            raise ServiceError("메모 형식이 올바르지 않아요.")
        if len(memo) > 2000:
            raise ServiceError("메모는 2000자까지 쓸 수 있어요.")
    if not qb_db.update_review(review_id, user_id, status, memo, db_path):
        raise ServiceError("오답노트 항목을 찾을 수 없어요.", 404)
    return {"ok": True}


# ---------------------------------------------------------------------------
# 유사 문제 / 동일 설정 새 문제집
# ---------------------------------------------------------------------------

def similar_config(user_id, question_ids=None, concept=None, count=5, difficulty=None, db_path=db.DB_PATH, today=""):
    """유사 문제 생성용 설정: 원래 문항의 문제집 자료(삭제되지 않은 것)에서, 같은 개념을 다른 상황에 적용하게 합니다."""
    questions = list(qb_db.get_questions(question_ids or [], user_id, db_path).values())
    if not questions and not concept:
        raise ServiceError("유사 문제를 만들 문항이나 개념을 선택해 주세요.")
    concepts = list(dict.fromkeys([q["concept"] for q in questions if q.get("concept")] + ([concept] if concept else [])))
    set_ids = list(dict.fromkeys(q["question_set_id"] for q in questions))
    if not set_ids and concept:
        set_ids = _sets_with_concept(user_id, concept, db_path)
    sources = []
    for set_id in set_ids:
        qset = qb_db.get_set(set_id, user_id, db_path)
        for s in (qset or {}).get("sources", []):
            if not s["deleted"] and {"type": s["source_kind"], "id": s["source_ref_id"]} not in [{"type": x["type"], "id": x["id"]} for x in sources]:
                sources.append({"type": s["source_kind"], "id": s["source_ref_id"]})
    if not sources:
        raise ServiceError("원래 문제집의 학습 자료가 모두 삭제돼서 유사 문제를 만들 수 없어요.", 409)
    types = {q["question_type"] for q in questions}
    diffs = {q["difficulty"] for q in questions}
    name = concepts[0] if concepts else "선택한 문제"
    return {
        "title": f"{name[:40]} 유사 문제 ({today})",
        "sources": sources[:20],
        "question_type": types.pop() if len(types) == 1 else "mixed",
        "difficulty": difficulty or (diffs.pop() if len(diffs) == 1 else "mixed"),
        "question_count": max(1, min(20, int(count))),
        "question_style": "application",
        "mode": "study",
        "focus": {"concepts": concepts[:5], "avoid": [q["body"] for q in questions][:20],
                  "note": "같은 개념을 다른 상황과 조건에서 적용"},
    }


def _sets_with_concept(user_id, concept, db_path):
    conn = db.get_connection(db_path)
    try:
        key = qb_db.concept_key(concept)
        rows = conn.execute(
            """
            SELECT DISTINCT q.question_set_id FROM question_concept_aliases al
            JOIN question_concept_map m ON m.concept_id = al.concept_id
            JOIN questions q ON q.id = m.question_id
            JOIN question_sets s ON s.id = q.question_set_id AND s.user_id = al.user_id
            WHERE al.user_id = %s AND al.alias_key = %s
            """, (user_id, key)).fetchall()
        return [r["question_set_id"] for r in rows]
    finally:
        conn.close()


def duplicate_config(user_id, set_id, db_path=db.DB_PATH):
    qset = qb_db.get_set(set_id, user_id, db_path)
    if qset is None:
        raise ServiceError("문제집을 찾을 수 없어요.", 404)
    config = json.loads(qset["config_json"])
    alive = {(s["source_kind"], s["source_ref_id"]) for s in qset["sources"] if not s["deleted"]}
    removed = [s["title"] for s in qset["sources"] if s["deleted"]]
    config["sources"] = [s for s in config["sources"] if (s["type"], s["id"]) in alive]
    if not config["sources"]:
        raise ServiceError("이 문제집에 쓴 학습 자료가 모두 삭제돼서 같은 설정으로 만들 수 없어요.", 409)
    config["title"] = ""
    config["scope"] = "all" if config.get("scope") not in ("all", "pages", "time", "keywords") else config["scope"]
    return config, removed


# ---------------------------------------------------------------------------
# 학습 분석과 추천 (통계·규칙 기반, LLM 사용 안 함)
# ---------------------------------------------------------------------------

MIN_SOLVES = 5


def _status(accuracy, solves):
    if solves < MIN_SOLVES:
        return "insufficient"
    if accuracy >= 80:
        return "good"
    if accuracy >= 60:
        return "review"
    return "focus"


def analysis(user_id, db_path=db.DB_PATH):
    close_expired(user_id, db_path)
    rows = qb_db.stats_rows(user_id, db_path)
    summary = qb_db.stats_summary(user_id, db_path)
    if not rows:
        return {"empty": True, "summary": summary,
                "message": "아직 채점된 풀이 기록이 없어요. 문제집을 풀면 실제 기록으로 통계와 추천을 보여 드려요."}
    concept_meta = qb_db.concept_rows(user_id, db_path)
    total = len(rows)
    answered = [r for r in rows if r["verdict"] != "unanswered"]
    correct = sum(1 for r in rows if r["verdict"] == "correct")
    timed = [r["time_spent_sec"] for r in rows if r["time_spent_sec"]]

    daily = {}
    for r in rows:
        day = r["answered_at"].date().isoformat() if r["answered_at"] else "unknown"
        d = daily.setdefault(day, {"date": day, "solved": 0, "correct": 0, "time_sec": 0})
        d["solved"] += 1
        d["correct"] += r["verdict"] == "correct"
        d["time_sec"] += r["time_spent_sec"] or 0
    daily_list = sorted(daily.values(), key=lambda d: d["date"])[-30:]
    for d in daily_list:
        d["accuracy"] = _rate(d["correct"], d["solved"])

    concepts = {}
    for r in rows:
        cid = r["concept_id"]
        if cid is None:
            continue
        c = concepts.setdefault(cid, {"id": cid, "solves": 0, "correct": 0, "wrong": 0, "time": [], "last": None,
                                      "first_total": 0, "first_correct": 0, "review_total": 0, "review_correct": 0,
                                      "difficulties": set(), "question_ids": set(), "wrong_ids": set()})
        c["solves"] += 1
        ok = r["verdict"] == "correct"
        c["correct"] += ok
        c["wrong"] += not ok
        c["question_ids"].add(r["question_id"])
        if not ok:
            c["wrong_ids"].add(r["question_id"])
        if r["time_spent_sec"]:
            c["time"].append(r["time_spent_sec"])
        if r["answered_at"] and (c["last"] is None or r["answered_at"] > c["last"]):
            c["last"] = r["answered_at"]
        if r["is_first"]:
            c["first_total"] += 1
            c["first_correct"] += ok
        else:
            c["review_total"] += 1
            c["review_correct"] += ok
        if ok:
            c["difficulties"].add(r["difficulty"])
    concept_list = []
    for cid, c in concepts.items():
        meta = concept_meta.get(cid, {})
        first_acc = _rate(c["first_correct"], c["first_total"])
        acc = _rate(c["correct"], c["solves"])
        basis = first_acc if first_acc is not None else acc
        concept_list.append({
            "id": cid, "name": meta.get("name", "(이름 없음)"), "question_count": meta.get("question_count", 0),
            "solves": c["solves"], "correct": c["correct"], "wrong": c["wrong"], "accuracy": acc,
            "first_total": c["first_total"], "first_accuracy": first_acc,
            "review_total": c["review_total"], "review_accuracy": _rate(c["review_correct"], c["review_total"]),
            "avg_time_sec": round(sum(c["time"]) / len(c["time"]), 1) if c["time"] else None,
            "last_studied_at": _iso(c["last"]), "status": _status(basis or 0, c["solves"]),
            "solved_hard": "hard" in c["difficulties"],
            "difficulties": sorted(meta.get("difficulties") or []),
            "question_ids": sorted(c["question_ids"]), "wrong_question_ids": sorted(c["wrong_ids"]),
        })
    concept_list.sort(key=lambda c: (c["status"] != "focus", c["status"] != "review", c["first_accuracy"] or 0))

    def group(key):
        out = {}
        for r in rows:
            b = out.setdefault(r[key], {"total": 0, "correct": 0})
            b["total"] += 1
            b["correct"] += r["verdict"] == "correct"
        for b in out.values():
            b["accuracy"] = _rate(b["correct"], b["total"])
        return out

    stats = {
        "set_count": summary["set_count"], "solved": total, "answered": len(answered),
        "accuracy": _rate(correct, total), "avg_score": round(summary["avg_score"], 1) if summary["avg_score"] is not None else None,
        "avg_time_sec": round(sum(timed) / len(timed), 1) if timed else None,
        "total_time_sec": sum(r["time_spent_sec"] or 0 for r in rows),
        "review_count": summary["review_count"],
        "review_done_rate": _rate(summary["review_done"], summary["review_count"]),
        "first_accuracy": _rate(sum(1 for r in rows if r["is_first"] and r["verdict"] == "correct"),
                                sum(1 for r in rows if r["is_first"])),
        "repeat_accuracy": _rate(sum(1 for r in rows if not r["is_first"] and r["verdict"] == "correct"),
                                 sum(1 for r in rows if not r["is_first"])),
    }
    return {"empty": False, "stats": stats, "daily": daily_list, "concepts": concept_list,
            "by_type": group("question_type"), "by_difficulty": group("difficulty"),
            "recommendations": recommendations(user_id, concept_list, db_path),
            "thresholds": {"good": 80, "review": 60, "min_solves": MIN_SOLVES}}


NEXT_DIFFICULTY = {"easy": "medium", "medium": "hard"}


def recommendations(user_id, concept_list, db_path=db.DB_PATH):
    """실제 풀이 기록만으로 만드는 규칙 기반 추천. 기록이 부족하면 빈 목록(가상 추천을 만들지 않음).

    추천을 실행해도 대시보드 할 일이나 과제 일정에는 아무것도 추가하지 않습니다.
    """
    recs = []
    for c in concept_list:
        if c["status"] in ("focus", "review"):
            basis = c["first_accuracy"] if c["first_accuracy"] is not None else c["accuracy"]
            label = "최초 풀이 정답률" if c["first_accuracy"] is not None else "정답률"
            recs.append({
                "kind": "weak_concept", "priority": 0 if c["status"] == "focus" else 1,
                "title": f"{c['name']} {'집중 학습' if c['status'] == 'focus' else '복습'}",
                "reason": f"'{c['name']}' 개념의 {label}이 {basis:g}%예요 (풀이 {c['solves']}회).",
                "actions": ([{"label": "관련 오답 복습하기", "action": "review",
                              "question_ids": c["wrong_question_ids"][:20]}] if c["wrong_question_ids"] else []) +
                           [{"label": "유사 문제 5개 생성하기", "action": "similar", "concept": c["name"],
                             "question_ids": (c["wrong_question_ids"] or c["question_ids"])[:5], "count": 5}],
            })
        elif c["status"] == "good" and not c["solved_hard"]:
            current = max((d for d in c["difficulties"] if d in NEXT_DIFFICULTY), key=list(NEXT_DIFFICULTY).index, default=None)
            target = NEXT_DIFFICULTY.get(current) if current else None
            if target:
                recs.append({
                    "kind": "level_up", "priority": 3,
                    "title": f"{c['name']} 더 높은 난이도 도전",
                    "reason": f"'{c['name']}' 정답률이 {c['accuracy']:g}%로 안정적이에요. "
                              f"{qb_generate.DIFFICULTY_LABELS[target]} 난이도 문제에 도전해 보세요.",
                    "actions": [{"label": f"{qb_generate.DIFFICULTY_LABELS[target]} 난이도 5문제 생성하기", "action": "similar",
                                 "concept": c["name"], "question_ids": c["question_ids"][:5], "count": 5,
                                 "difficulty": target}],
                })
    reviews = qb_db.list_reviews(user_id, db_path)
    frequent = [r for r in reviews if r["wrong_count"] >= 2 and r["status"] != "done"]
    if frequent:
        recs.append({
            "kind": "frequent_wrong", "priority": 1, "title": "자주 틀리는 문제 다시 풀기",
            "reason": f"두 번 이상 틀린 문제가 {len(frequent)}개 있어요.",
            "actions": [{"label": "자주 틀린 문제 풀기", "action": "review",
                         "question_ids": [r["question_id"] for r in sorted(frequent, key=lambda r: -r["wrong_count"])][:20]}],
        })
    now = datetime.now().astimezone()
    stale = [r for r in reviews if r["status"] == "pending" and r["last_wrong_at"]
             and now - r["last_wrong_at"] > timedelta(days=7)]
    if stale:
        recs.append({
            "kind": "stale_review", "priority": 2, "title": "오랫동안 복습하지 않은 오답",
            "reason": f"틀린 뒤 7일 넘게 복습하지 않은 문제가 {len(stale)}개 있어요.",
            "actions": [{"label": "오래된 오답 복습하기", "action": "review",
                         "question_ids": [r["question_id"] for r in stale][:20]}],
        })
    recs.sort(key=lambda r: r["priority"])
    return recs[:8]


# ---------------------------------------------------------------------------
# AI 추가 질문 (기존 과제 튜터의 답변 규칙·출처 검증 로직 재사용)
# ---------------------------------------------------------------------------

ASK_SYSTEM = f"""너는 학생이 푼 문제를 이해하도록 돕는 튜터야. 이번 질문에 대해 주어진 자료만 근거로 답해.
- <question_context>: 학생이 푼 문제와 정답·해설 (참고용, 출처 id로 쓰지 마)
- <lecture_materials>: 문제의 출제 근거와, 학생 자료에서 찾은 관련 부분 (id S1, S2 …)

규칙
- 자료에 있는 내용으로만 답해. 각 문장 끝에 그 문장을 실제로 뒷받침하는 자료 id만 [S1]처럼 붙이고, 같은 id를 used_sources에 넣어.
- 자료로 답할 수 없는 부분은 추측하지 말고 "참고 자료에 근거가 없다"고 말하고 unsupported에 적어. 전체를 답할 수 없으면 grounded를 false로 해.
- 한국어로, 간결하게.
- {tutor.DATA_RULE}"""


def ask(user_id, question_id, text, db_path=db.DB_PATH):
    q = qb_db.get_questions([question_id], user_id, db_path).get(int(question_id))
    if q is None:
        raise ServiceError("문항을 찾을 수 없어요.", 404)
    if q["id"] in _locked(user_id, db_path):
        raise ServiceError("시험이 끝난 뒤에 질문할 수 있어요.", 403)
    text = (text or "").strip()[:1000]
    if not text:
        raise ServiceError("질문을 입력해 주세요.")
    evidence = qb_db.question_evidence([q["id"]], db_path).get(q["id"], [])
    sources = []
    for e in evidence:
        sources.append({"id": f"S{len(sources) + 1}", "kind": "lecture", "title": e["source_title"],
                        "page_number": e["page_number"], "location": e["location_label"] or "", "text": e["excerpt"],
                        "evidence": True})
    try:
        hits = rag.search(user_id, f"{q.get('concept') or ''} {text}", ["lecture", "assignment"], db_path, top_k=3)
    except Exception:
        hits = []
    known = {s["text"] for s in sources}
    for h in hits:
        if h["grounded"] and h["text"] not in known:
            sources.append({"id": f"S{len(sources) + 1}", "kind": "lecture", "document_id": h["document_id"],
                            "title": h["title"], "page_number": h["page_number"], "location": h.get("label") or "",
                            "text": h["text"]})
    if not sources:
        answer = {"content": tutor.NO_GROUND_MESSAGE, "cited": []}
        qb_db.add_chat(user_id, q["id"], "user", text, None, db_path)
        qb_db.add_chat(user_id, q["id"], "assistant", answer["content"], [], db_path)
        return answer
    context = (f"문제: {q['body']}\n" + (f"선택지: {' / '.join(q['choices'])}\n" if q["choices"] else "") +
               f"정답: {qb_generate._answer_display(q)}\n해설: {q['explanation']}")
    material = "\n".join(f'<source id="{s["id"]}" title="{qb_generate._attr(s["title"])}" '
                         f'location="{qb_generate._attr(s["location"] or ("p." + str(s["page_number"])))}">\n{s["text"]}\n</source>'
                         for s in sources)
    history = qb_db.list_chat(user_id, q["id"], db_path)[-6:]
    messages = [{"role": m["role"], "content": m["content"]} for m in history]
    messages.append({"role": "user", "content": f"<question_context>\n{context}\n</question_context>\n\n"
                                                f"<lecture_materials>\n{material}\n</lecture_materials>\n\n학생 질문: {text}"})
    reply = llm.generate_json(ASK_SYSTEM, messages, tutor.CHAT_SCHEMA)
    content = str(reply.get("answer", "")).strip() or tutor.NO_GROUND_MESSAGE
    used = tutor._clean_ids(reply.get("used_sources"), {s["id"] for s in sources})
    content, cited = tutor._check_citations(content, used, sources)
    if not reply.get("grounded") or not cited:
        cited = []
        content = tutor._MARKER.sub("", content).strip()
    cited = [{k: c.get(k) for k in ("id", "title", "page_number", "location", "weak")} for c in cited]
    qb_db.add_chat(user_id, q["id"], "user", text, None, db_path)
    qb_db.add_chat(user_id, q["id"], "assistant", content, cited, db_path)
    return {"content": content, "cited": cited}


def hint(user_id, attempt_id, question_id, db_path=db.DB_PATH):
    """학습 모드 힌트. 생성 때 함께 저장한 힌트를 돌려주므로 AI를 다시 부르지 않습니다."""
    attempt, q = _question_in_attempt(user_id, attempt_id, question_id, db_path)
    if attempt["mode"] != "study" or q["id"] in _locked(user_id, db_path):
        raise ServiceError("시험 모드에서는 힌트를 볼 수 없어요.", 403)
    return {"hint": q["hint"] or "이 문항에는 힌트가 없어요. 출제 근거가 된 개념을 다시 떠올려 보세요."}
