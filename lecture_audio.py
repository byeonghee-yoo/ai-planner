"""수업 녹음 복습: 녹음 파일 → 타임스탬프 녹취록 → 구간이 연결된 요약 → 내 강의 자료(RAG)로 보강.

- 음성 변환은 OpenAI 음성 변환(Speech to text) API, 요약·보강은 기존 llm.py(ChatGPT)를 사용합니다.
  API 키는 기존 OPENAI_API_KEY(.env)를 백엔드에서만 씁니다. 별도 키는 필요 없습니다.
- 타임스탬프: OpenAI 문서상 구간(segment) 타임스탬프는 whisper-1 + verbose_json에서만 제공됩니다.
  그래서 기본 모델은 whisper-1입니다. 다른 모델(gpt-transcribe 등)은 시간 정보 없이 텍스트만 돌려주며,
  이때는 시간을 임의로 만들지 않고 '시간 정보 없음'으로 표시합니다.
- 원본 오디오는 static이 아닌 instance/uploads/<사용자 id>/audio/ 에 저장하고, 소유자 확인 후에만 재생합니다.

환경 변수로 바꿀 수 있는 값:
- OPENAI_TRANSCRIBE_MODEL    : 음성 변환 모델 (기본 whisper-1)
- OPENAI_TRANSCRIBE_LANGUAGE : 강의 언어 코드 (예: ko). 비워 두면 자동 감지
"""

import io
import json
import os

import openai

import db
import embeddings
import llm
import rag

TRANSCRIBE_MODEL = os.environ.get("OPENAI_TRANSCRIBE_MODEL", "whisper-1").strip() or "whisper-1"
LANGUAGE = os.environ.get("OPENAI_TRANSCRIBE_LANGUAGE", "").strip().lower()
TIMESTAMP_MODELS = ("whisper-1",)  # 문서상 구간 타임스탬프(verbose_json)를 주는 모델

# OpenAI 음성 변환 API가 받는 형식과 파일 크기 한도 (공식 문서 기준: 25MB)
SUPPORTED_EXTENSIONS = ("flac", "m4a", "mp3", "mp4", "mpeg", "mpga", "ogg", "wav", "webm")
MIME_TYPES = {"flac": "audio/flac", "m4a": "audio/mp4", "mp3": "audio/mpeg", "mp4": "audio/mp4", "mpeg": "audio/mpeg",
              "mpga": "audio/mpeg", "ogg": "audio/ogg", "wav": "audio/wav", "webm": "audio/webm"}
MAX_BYTES = 25 * 1024 * 1024
MAX_MB = MAX_BYTES // (1024 * 1024)

SUMMARY_MAX_CHARS = 120_000  # 아주 긴 녹취록은 앞부분만 요약에 넣습니다.


class AudioError(ValueError):
    """사용자에게 보여줄 메시지와 함께 냅니다."""


def extension_of(filename):
    name = (filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def check_file(filename, size):
    """업로드한 파일 이름과 크기를 확인합니다. 문제가 있으면 AudioError."""
    if not filename:
        raise AudioError("녹음 파일을 선택해 주세요.")
    ext = extension_of(filename)
    if ext not in SUPPORTED_EXTENSIONS:
        raise AudioError(f"지원하지 않는 파일 형식이에요. {', '.join(SUPPORTED_EXTENSIONS)} 파일만 올릴 수 있어요.")
    if size == 0:
        raise AudioError("빈 파일이에요. 녹음이 제대로 저장됐는지 확인해 주세요.")
    if size > MAX_BYTES:
        raise AudioError(f"파일이 너무 커요. {MAX_MB}MB 이하만 올릴 수 있어요. "
                         "녹음을 나누거나 mp3·m4a처럼 압축된 형식(모노, 낮은 비트레이트)으로 바꿔 올려 주세요.")
    return ext


def fmt_time(seconds):
    seconds = int(seconds or 0)
    h, rest = divmod(seconds, 3600)
    return f"{h}:{rest // 60:02d}:{rest % 60:02d}" if h else f"{rest // 60:02d}:{rest % 60:02d}"


# ---------------------------------------------------------------------------
# 음성 → 녹취록
# ---------------------------------------------------------------------------

def transcribe(data, filename):
    """음성 bytes를 녹취록으로 바꿉니다.

    돌려주는 값: {"text", "segments": [{"id", "start", "end", "text"}] 또는 [], "duration", "model"}
    segments는 API가 실제로 준 구간만 담습니다. 시간 정보가 없으면 빈 목록입니다.
    """
    ext = check_file(filename, len(data))
    audio = io.BytesIO(data)
    audio.name = f"lecture.{ext}"  # API가 확장자로 형식을 판단합니다.
    options = {}
    if TRANSCRIBE_MODEL in TIMESTAMP_MODELS:
        options.update(response_format="verbose_json", timestamp_granularities=["segment"])
    if LANGUAGE:
        if TRANSCRIBE_MODEL.startswith("gpt-transcribe"):  # gpt-transcribe는 languages(목록)를 받습니다.
            options["extra_body"] = {"languages": [LANGUAGE]}
        else:
            options["language"] = LANGUAGE
    try:
        result = llm._get_client().audio.transcriptions.create(model=TRANSCRIBE_MODEL, file=audio, **options)
    except openai.AuthenticationError as error:
        raise llm.LLMError("API 키가 올바르지 않아요. .env의 OPENAI_API_KEY를 확인해 주세요.") from error
    except openai.PermissionDeniedError as error:
        raise llm.LLMError(f"이 API 키로는 음성 변환 모델({TRANSCRIBE_MODEL})을 쓸 수 없어요.") from error
    except openai.NotFoundError as error:
        raise llm.LLMError(f"음성 변환 모델({TRANSCRIBE_MODEL})을 찾을 수 없어요. "
                           ".env의 OPENAI_TRANSCRIBE_MODEL 값을 확인해 주세요.") from error
    except openai.RateLimitError as error:
        raise llm.LLMError("요청이 너무 많거나 사용 한도(크레딧)를 넘었어요. 잠시 뒤 다시 시도해 주세요.") from error
    except openai.BadRequestError as error:
        raise AudioError("녹음 파일을 읽지 못했어요. 파일이 손상됐거나 확장자와 실제 형식이 다를 수 있어요. "
                         f"({error.message})") from error
    except openai.APIStatusError as error:
        raise llm.LLMError(f"음성 변환 서버 오류가 났어요. 잠시 뒤 다시 시도해 주세요. ({error.status_code})") from error
    except openai.APIConnectionError as error:
        raise llm.LLMError("음성 변환 서버에 연결할 수 없어요. 인터넷 연결을 확인해 주세요.") from error
    except openai.OpenAIError as error:
        raise llm.LLMError("OPENAI_API_KEY가 설정되지 않았어요. .env 파일에 키를 넣고 서버를 다시 켜 주세요.") from error

    text = (getattr(result, "text", None) or "").strip()
    segments = []
    for seg in getattr(result, "segments", None) or []:
        get = seg.get if isinstance(seg, dict) else (lambda k, s=seg: getattr(s, k, None))
        start, end, seg_text = get("start"), get("end"), (get("text") or "").strip()
        if isinstance(start, (int, float)) and isinstance(end, (int, float)) and seg_text:
            segments.append({"id": len(segments), "start": round(float(start), 2), "end": round(float(end), 2),
                             "text": seg_text})
    if not text:
        raise AudioError("녹음에서 말소리를 찾지 못했어요. 녹음에 강의 소리가 들어 있는지 확인해 주세요.")
    return {"text": text, "segments": segments, "duration": getattr(result, "duration", None),
            "model": TRANSCRIBE_MODEL}


# ---------------------------------------------------------------------------
# 녹취록 → 구간이 연결된 요약
# ---------------------------------------------------------------------------

_IDS = {"type": "array", "items": {"type": "integer"}}


def _obj(**props):
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


SUMMARY_SCHEMA = _obj(
    overall_summary=_obj(text={"type": "string"}, segment_ids=_IDS),
    key_concepts={"type": "array", "items": _obj(name={"type": "string"}, explanation={"type": "string"}, segment_ids=_IDS)},
    examples={"type": "array", "items": _obj(description={"type": "string"}, segment_ids=_IDS)},
    review_questions={"type": "array", "items": _obj(question={"type": "string"}, segment_ids=_IDS)},
)

SUMMARY_SYSTEM = """너는 대학생의 복습을 돕는 조교야. 수업 녹취록을 읽고 한국어로 정리해.
- overall_summary: 수업 전체 흐름을 3~6문장으로 요약
- key_concepts: 수업의 핵심 개념 3~8개. name은 개념 이름, explanation은 녹취록에 근거한 1~3문장 설명
- examples: 강의자가 든 예시·사례 0~6개. 녹취록에 예시가 없으면 빈 목록
- review_questions: 스스로 답해 보며 복습할 질문 3~6개
- segment_ids: 녹취록이 [S번호] 구간으로 나뉘어 있으면, 각 항목의 근거가 된 구간 번호를 1~4개 적어.
  구간 번호가 없는 녹취록이면 빈 목록으로 둬. 없는 번호를 만들지 마.
녹취록에 없는 내용은 지어내지 마. 음성 인식 오류로 보이는 단어는 문맥에 맞게 바로잡되, 확실하지 않으면 그대로 둬."""


def _transcript_for_prompt(note):
    segments = note.get("segments") or []
    if segments:
        text = "\n".join(f"[S{s['id']}] ({fmt_time(s['start'])}~{fmt_time(s['end'])}) {s['text']}" for s in segments)
    else:
        text = note["transcript"]
    if len(text) > SUMMARY_MAX_CHARS:
        return text[:SUMMARY_MAX_CHARS] + "\n\n(녹취록이 길어 앞부분만 넣었어요.)"
    return text


def time_ranges(segment_ids, segments):
    """구간 번호들을 실제 구간 시간으로 바꾸고, 이어지는 구간은 하나로 합칩니다. 없는 번호는 버립니다."""
    by_id = {s["id"]: s for s in segments}
    ranges = []
    for i in sorted({i for i in segment_ids if i in by_id}):
        if ranges and ranges[-1]["last_id"] == i - 1:
            ranges[-1].update(end=by_id[i]["end"], last_id=i)
        else:
            ranges.append({"start": by_id[i]["start"], "end": by_id[i]["end"], "last_id": i})
    return [{"start": r["start"], "end": r["end"], "label": f"{fmt_time(r['start'])}~{fmt_time(r['end'])}"}
            for r in ranges]


def summarize(note):
    """note(segments 포함)로 요약을 만듭니다. 각 항목의 times는 실제 구간 시간에서만 계산합니다."""
    result = llm.generate_json(SUMMARY_SYSTEM, [{"role": "user", "content": "수업 녹취록:\n\n" + _transcript_for_prompt(note)}],
                               SUMMARY_SCHEMA, max_tokens=8000)
    segments = note.get("segments") or []
    for item in [result["overall_summary"], *result["key_concepts"], *result["examples"], *result["review_questions"]]:
        item["times"] = time_ranges(item.pop("segment_ids", []), segments)
    result["has_timestamps"] = bool(segments)
    return result


# ---------------------------------------------------------------------------
# 내 강의 자료(RAG)로 설명 보강
# ---------------------------------------------------------------------------

ENRICH_SCHEMA = _obj(notes={"type": "array", "items": _obj(
    concept={"type": "string"}, explanation={"type": "string"}, material_ids=_IDS)})

ENRICH_SYSTEM = """너는 대학생의 복습을 돕는 조교야. 수업 핵심 개념 목록과, 학생이 올린 강의 자료에서 찾은 발췌문 [M번호]가 주어져.
각 개념에 대해 발췌문에 실제로 관련 내용이 있을 때만, 발췌문을 근거로 수업 설명을 보강하는 2~4문장 설명을 한국어로 써.
material_ids에는 근거로 쓴 발췌문 번호만 넣어. 관련 발췌문이 없는 개념은 목록에서 빼. 발췌문에 없는 내용은 지어내지 마."""


def enrich(user_id, summary, db_path=db.DB_PATH):
    """핵심 개념으로 '이 사용자 본인'의 강의 자료(source_type='lecture')만 검색해 설명을 보강합니다.

    summary에 material_status("ok" / "none" / "unavailable")와 material_notes를 채워 돌려줍니다.
    """
    concepts = summary.get("key_concepts") or []
    queries = [f"{c['name']} {c['explanation'][:80]}" for c in concepts]
    try:
        hits = [h for h in rag.search_many(user_id, queries, ("lecture",), db_path, per_query=3, limit=8) if h["grounded"]]
    except embeddings.EmbeddingUnavailable as error:
        summary.update(material_status="unavailable", material_message=str(error), material_notes=[])
        return summary
    if not hits:
        summary.update(material_status="none", material_notes=[])
        return summary

    labels = {}
    for h in hits:
        if h["document_id"] not in labels:
            labels[h["document_id"]] = db.get_page_labels(h["document_id"], user_id, db_path)
    excerpts = "\n\n".join(f"[M{i}] {h['title']} p.{h['page_number']}\n{h['text']}" for i, h in enumerate(hits))
    concept_text = "\n".join(f"- {c['name']}: {c['explanation']}" for c in concepts)
    result = llm.generate_json(ENRICH_SYSTEM, [{"role": "user", "content":
                               f"수업 핵심 개념:\n{concept_text}\n\n강의 자료 발췌문:\n\n{excerpts}"}],
                               ENRICH_SCHEMA, max_tokens=4000)
    notes = []
    for n in result["notes"]:
        ids = [i for i in dict.fromkeys(n["material_ids"]) if 0 <= i < len(hits)]
        if not ids:  # 근거 발췌문이 없는 보강은 버립니다.
            continue
        sources = [{"document_id": hits[i]["document_id"], "title": hits[i]["title"],
                    "page_number": hits[i]["page_number"],
                    "location": labels[hits[i]["document_id"]].get(hits[i]["page_number"]) or f"p.{hits[i]['page_number']}"}
                   for i in ids]
        notes.append({"concept": n["concept"], "explanation": n["explanation"], "sources": sources})
    summary.update(material_status="ok" if notes else "none", material_notes=notes)
    return summary


def load_json(value, default=None):
    try:
        return json.loads(value) if value else default
    except ValueError:
        return default
