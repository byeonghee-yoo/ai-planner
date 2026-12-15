"""문제은행 화면과 API (Flask Blueprint).

- 로그인 확인과 다른 사이트 요청 차단은 app.py의 before_request가 이 Blueprint에도 그대로 적용합니다.
- 모든 API는 로그인한 사용자 본인의 데이터만 다룹니다. 남의 문제집 id를 넣으면 404입니다.
- 문제은행 테이블이 없으면(마이그레이션 전) 화면은 안내만 보여주고 API는 503을 돌려줍니다.
"""

import json
import re
from datetime import date

from flask import Blueprint, g, jsonify, render_template, request

import embeddings
import llm
import qb_db
import qb_generate
import qb_service
from qb_service import ServiceError

bp = Blueprint("qb", __name__)


def _path():
    from flask import current_app
    return current_app.config["DB_PATH"]


def _error(message, status=400):
    return jsonify(error=message), status


def _body():
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else None


def _iso(value):
    return value.isoformat() if hasattr(value, "isoformat") else value


@bp.before_request
def _require_tables():
    if not request.path.startswith("/api/question-bank"):
        return None
    if not qb_db.tables_ready(_path()):
        return _error("문제은행 데이터베이스가 아직 준비되지 않았어요. 관리자가 'python qb_migrate.py --apply'를 실행해야 해요.", 503)
    return None


@bp.errorhandler(ServiceError)
def _service_error(error):
    return _error(str(error), error.status)


@bp.errorhandler(llm.LLMError)
def _llm_error(error):
    return _error(str(error), 502)


@bp.errorhandler(embeddings.EmbeddingUnavailable)
def _embedding_error(error):
    return _error(str(error), 503)


# ---------------------------------------------------------------------------
# 화면
# ---------------------------------------------------------------------------

@bp.get("/question-bank")
def page():
    return render_template("question_bank.html", page="question_bank", title="문제은행",
                           ready=qb_db.tables_ready(_path()))


# ---------------------------------------------------------------------------
# 자료와 문제집
# ---------------------------------------------------------------------------

@bp.get("/api/question-bank/sources")
def api_sources():
    return jsonify(qb_service.list_materials(g.user["id"], _path()))


def _set_payload(row, detail=False):
    data = {k: _iso(v) for k, v in row.items() if k not in ("config_json", "notices_json", "sources", "open_attempt")}
    data["config"] = json.loads(row["config_json"])
    data["notices"] = json.loads(row.get("notices_json") or "[]")
    for key in ("best_score", "last_score"):
        if data.get(key) is not None:
            data[key] = round(float(data[key]), 1)
    if row.get("open_attempt"):
        data["open_attempt"] = json.loads(row["open_attempt"])
    if detail:
        data["sources"] = [{"kind": s["source_kind"], "id": s["source_ref_id"], "title": s["title"],
                            "scope": json.loads(s["scope_json"]), "deleted": s["deleted"]} for s in row["sources"]]
    return data


def _today():
    return date.today().strftime("%Y-%m-%d")


def _request_key(body):
    key = str(body.get("request_key") or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,80}", key):
        raise ServiceError("요청 키가 올바르지 않아요. 페이지를 새로 고친 뒤 다시 시도해 주세요.")
    return key


def _create(body, raw_config, parent_set_id=None):
    key = _request_key(body)
    materials = qb_service.materials_map(g.user["id"], _path())
    try:
        config, notices = qb_generate.normalize_config(raw_config, materials, _today())
    except qb_generate.ConfigError as error:
        raise ServiceError(str(error)) from None
    sources = [{"kind": s["type"], "id": s["id"], "title": s["title"], "scope": s["scope"]} for s in config["sources"]]
    set_id, created = qb_db.create_set(g.user["id"], config, sources, key, parent_set_id, _path())
    if created:
        qb_db.update_set(set_id, _path(), notices_json=json.dumps(notices, ensure_ascii=False), stage="대기 중")
        qb_generate.start(set_id, g.user["id"], _path())
    row = qb_db.get_set(set_id, g.user["id"], _path())
    return jsonify(set=_set_payload(row, True), created=created), 202 if created else 200


@bp.post("/api/question-bank/sets")
def api_create_set():
    body = _body()
    if body is None:
        return _error("JSON 형식으로 보내 주세요.")
    return _create(body, body.get("config") if isinstance(body.get("config"), dict) else body)


@bp.get("/api/question-bank/sets")
def api_list_sets():
    qb_db.mark_stale_generations(_path(), running=qb_generate.running_ids())
    return jsonify([_set_payload(r) for r in qb_db.list_sets(g.user["id"], _path())])


@bp.get("/api/question-bank/sets/<int:set_id>")
def api_get_set(set_id):
    row = qb_db.get_set(set_id, g.user["id"], _path())
    if row is None:
        return _error("문제집을 찾을 수 없어요.", 404)
    if row["status"] in ("generating", "queued") and set_id not in qb_generate.running_ids():
        qb_db.mark_stale_generations(_path(), running=qb_generate.running_ids())
        row = qb_db.get_set(set_id, g.user["id"], _path())
    return jsonify(_set_payload(row, True))


@bp.post("/api/question-bank/sets/<int:set_id>/resume")
def api_resume_set(set_id):
    row = qb_db.get_set(set_id, g.user["id"], _path())
    if row is None:
        return _error("문제집을 찾을 수 없어요.", 404)
    if row["status"] not in ("failed", "partial"):
        return _error("이어서 생성할 수 있는 상태가 아니에요.", 409)
    if not qb_generate.start(set_id, g.user["id"], _path(), resume=True):
        return _error("이미 생성 중이에요.", 409)
    return jsonify(_set_payload(qb_db.get_set(set_id, g.user["id"], _path()), True)), 202


@bp.patch("/api/question-bank/sets/<int:set_id>")
def api_rename_set(set_id):
    body = _body() or {}
    title = str(body.get("title") or "").strip()
    if not title or len(title) > 200:
        return _error("문제집 이름은 1~200자로 입력해 주세요.")
    if not qb_db.rename_set(set_id, g.user["id"], title, _path()):
        return _error("문제집을 찾을 수 없어요.", 404)
    return jsonify(id=set_id, title=title)


@bp.delete("/api/question-bank/sets/<int:set_id>")
def api_delete_set(set_id):
    result = qb_db.delete_set(set_id, g.user["id"], _path())
    if result == "generating":
        return _error("생성 중인 문제집은 끝난 뒤에 삭제할 수 있어요.", 409)
    if not result:
        return _error("문제집을 찾을 수 없어요.", 404)
    return jsonify(id=set_id)


@bp.post("/api/question-bank/sets/<int:set_id>/duplicate")
def api_duplicate_set(set_id):
    body = _body() or {}
    config, removed = qb_service.duplicate_config(g.user["id"], set_id, _path())
    response, status = _create(body, config, parent_set_id=set_id)
    if removed:
        data = response.get_json()
        data["removed_sources"] = removed
        return jsonify(data), status
    return response, status


@bp.get("/api/question-bank/sets/<int:set_id>/questions")
def api_set_questions(set_id):
    """문제집 문항 미리보기(정답 없이). 정답·해설은 풀이 결과 화면에서만 봅니다."""
    if qb_db.get_set(set_id, g.user["id"], _path()) is None:
        return _error("문제집을 찾을 수 없어요.", 404)
    return jsonify([qb_service.public_question(q) for q in qb_db.list_questions(set_id, g.user["id"], _path())])


# ---------------------------------------------------------------------------
# 응시
# ---------------------------------------------------------------------------

@bp.post("/api/question-bank/sets/<int:set_id>/attempts")
def api_start_attempt(set_id):
    body = _body() or {}
    attempt_id = qb_service.start_attempt(g.user["id"], set_id, body.get("kind", "full"), body.get("mode"),
                                          body.get("from_attempt_id"), bool(body.get("close_open")), _path())
    return jsonify(id=attempt_id), 201


@bp.get("/api/question-bank/sets/<int:set_id>/attempts")
def api_list_attempts(set_id):
    return jsonify(qb_service.list_attempt_history(g.user["id"], set_id, _path()))


@bp.post("/api/question-bank/attempts")
def api_start_review():
    body = _body() or {}
    ids = body.get("question_ids")
    if not isinstance(ids, list):
        return _error("다시 풀 문제를 선택해 주세요.")
    return jsonify(id=qb_service.start_review(g.user["id"], ids, body.get("mode", "study"), _path())), 201


@bp.get("/api/question-bank/attempts/<int:attempt_id>")
def api_attempt(attempt_id):
    return jsonify(qb_service.attempt_state(g.user["id"], attempt_id, _path()))


@bp.put("/api/question-bank/attempts/<int:attempt_id>/answers/<int:question_id>")
def api_save_answer(attempt_id, question_id):
    body = _body()
    if body is None:
        return _error("JSON 형식으로 보내 주세요.")
    return jsonify(qb_service.save_answer(g.user["id"], attempt_id, question_id, body, _path()))


@bp.post("/api/question-bank/attempts/<int:attempt_id>/answers/<int:question_id>/submit")
def api_submit_answer(attempt_id, question_id):
    body = _body()
    if body is None:
        return _error("JSON 형식으로 보내 주세요.")
    return jsonify(qb_service.submit_study_answer(g.user["id"], attempt_id, question_id, body, _path()))


@bp.post("/api/question-bank/attempts/<int:attempt_id>/answers/<int:question_id>/regrade")
def api_regrade_answer(attempt_id, question_id):
    return jsonify(qb_service.regrade_question(g.user["id"], attempt_id, question_id, _path()))


@bp.post("/api/question-bank/attempts/<int:attempt_id>/position")
def api_position(attempt_id):
    body = _body() or {}
    index = body.get("index")
    if not isinstance(index, int) or isinstance(index, bool):
        return _error("위치가 올바르지 않아요.")
    if qb_db.get_attempt(attempt_id, g.user["id"], _path()) is None:
        return _error("응시 기록을 찾을 수 없어요.", 404)
    qb_db.set_current_index(attempt_id, g.user["id"], index, _path())
    return jsonify(ok=True)


@bp.post("/api/question-bank/attempts/<int:attempt_id>/submit")
def api_submit_attempt(attempt_id):
    body = _body() or {}
    return jsonify(qb_service.submit_attempt(g.user["id"], attempt_id, bool(body.get("auto")), _path()))


@bp.post("/api/question-bank/attempts/<int:attempt_id>/regrade")
def api_regrade_attempt(attempt_id):
    return jsonify(qb_service.retry_failed_grading(g.user["id"], attempt_id, _path()))


@bp.get("/api/question-bank/attempts/<int:attempt_id>/result")
def api_result(attempt_id):
    return jsonify(qb_service.attempt_result(g.user["id"], attempt_id, _path()))


@bp.get("/api/question-bank/attempts/<int:attempt_id>/hint/<int:question_id>")
def api_hint(attempt_id, question_id):
    return jsonify(qb_service.hint(g.user["id"], attempt_id, question_id, _path()))


# ---------------------------------------------------------------------------
# 문항: 북마크, AI 추가 질문, 유사 문제
# ---------------------------------------------------------------------------

@bp.patch("/api/question-bank/questions/<int:question_id>/bookmark")
def api_bookmark(question_id):
    body = _body() or {}
    if not isinstance(body.get("bookmarked"), bool):
        return _error("bookmarked는 true 또는 false여야 해요.")
    if not qb_db.set_bookmark(question_id, g.user["id"], body["bookmarked"], _path()):
        return _error("문항을 찾을 수 없어요.", 404)
    return jsonify(id=question_id, bookmarked=body["bookmarked"])


@bp.get("/api/question-bank/questions/<int:question_id>/chat")
def api_chat(question_id):
    if not qb_db.get_questions([question_id], g.user["id"], _path()):
        return _error("문항을 찾을 수 없어요.", 404)
    if question_id in qb_db.active_exam_question_ids(g.user["id"], _path()):
        return _error("시험이 끝난 뒤에 볼 수 있어요.", 403)
    return jsonify([{"role": m["role"], "content": m["content"], "sources": m["sources"],
                     "created_at": _iso(m["created_at"])} for m in qb_db.list_chat(g.user["id"], question_id, _path())])


@bp.post("/api/question-bank/questions/<int:question_id>/ask")
def api_ask(question_id):
    body = _body() or {}
    return jsonify(qb_service.ask(g.user["id"], question_id, str(body.get("question") or ""), _path()))


@bp.post("/api/question-bank/similar")
def api_similar():
    body = _body()
    if body is None:
        return _error("JSON 형식으로 보내 주세요.")
    count = body.get("count", 5)
    if not isinstance(count, int) or isinstance(count, bool) or not 1 <= count <= 20:
        return _error("유사 문제 개수는 1~20개로 입력해 주세요.")
    difficulty = body.get("difficulty")
    if difficulty not in (None, *qb_generate.DIFFICULTIES):
        return _error("난이도가 올바르지 않아요.")
    ids = body.get("question_ids") if isinstance(body.get("question_ids"), list) else []
    config = qb_service.similar_config(g.user["id"], ids, body.get("concept"), count, difficulty, _path(), _today())
    return _create(body, config)


# ---------------------------------------------------------------------------
# 오답노트, 학습 분석
# ---------------------------------------------------------------------------

@bp.get("/api/question-bank/wrong-notes")
def api_wrong_notes():
    return jsonify(qb_service.wrong_notes(g.user["id"], _path()))


@bp.patch("/api/question-bank/wrong-notes/<int:review_id>")
def api_update_wrong_note(review_id):
    return jsonify(qb_service.update_wrong_note(g.user["id"], review_id, _body() or {}, _path()))


@bp.get("/api/question-bank/analysis")
def api_analysis():
    return jsonify(qb_service.analysis(g.user["id"], _path()))
