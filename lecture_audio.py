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


def _mp4_info(data):
    """M4A/MP4의 최상위 상자 순서와 오디오 코덱 이름을 돌려줍니다. (형식 정보만 읽고 소리 내용은 보지 않습니다.)"""
    boxes, moov, pos = [], b"", 0
    while pos + 8 <= len(data) and len(boxes) < 20:
        size = int.from_bytes(data[pos:pos + 4], "big")
        kind = data[pos + 4:pos + 8].decode("latin-1")
        if size == 1 and pos + 16 <= len(data):
            size = int.from_bytes(data[pos + 8:pos + 16], "big")
        elif size == 0:  # 파일 끝까지 이어지는 상자
            size = len(data) - pos
        boxes.append(kind)
        if kind == "moov":
            moov = data[pos:pos + size]
        if size < 8:
            break
        pos += size
    brand = data[8:12].decode("latin-1") if data[4:8] == b"ftyp" else "?"
    codec = next((c.decode() for c in (b"mp4a", b"alac", b"ac-3", b"ec-3", b"Opus", b"samr", b"sowt", b"lpcm")
                  if c in moov), "?")
    return f"brand={brand}, boxes={'/'.join(boxes)}, codec={codec}"


def _relabel_3gp(data):
    """3GP 형식(ftyp brand가 3gp/3g2)으로 저장된 .m4a 녹음의 형식 표시(ftyp 상자)만 M4A로 바꿉니다.

    일부 휴대폰 녹음 앱은 AAC 소리를 3GP 컨테이너에 담고 확장자만 .m4a로 저장합니다.
    OpenAI 음성 변환 API는 3GP를 지원 형식으로 받지 않아 'Invalid file format'(400)을 냅니다.
    3GP와 M4A는 같은 MP4 구조이므로, 파일 맨 앞 ftyp 상자의 brand 글자만 같은 길이로 바꿉니다.
    상자 크기와 소리 데이터(mdat)는 그대로라서 재인코딩·손실이 없고, 저장하는 원본 파일도 바꾸지 않습니다.
    """
    if data[4:8] != b"ftyp" or data[8:11] not in (b"3gp", b"3g2"):
        return data, False
    size = int.from_bytes(data[:4], "big")
    if size < 16 or size > len(data) or (size - 16) % 4:
        return data, False
    count = (size - 16) // 4
    compatible = (b"M4A " + b"isom" + b"mp42" + b"isom" * count)[:count * 4]
    header = data[:8] + b"M4A " + (0).to_bytes(4, "big") + compatible
    return header + data[size:], True


def _log_audio_info(original_name, upload_name, ext, mime, data):
    """디버깅용: 음성 변환 API로 보내는 파일 정보를 서버 터미널에 남깁니다. 파일 내용과 API 키는 출력하지 않습니다."""
    head = data[:12]
    if head[4:8] == b"ftyp":
        kind = "MP4/M4A 컨테이너 (" + _mp4_info(data) + ")"
    elif head[:3] == b"ID3" or (len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0):
        kind = "MP3"
    elif head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        kind = "WAV"
    elif head[:4] == b"fLaC":
        kind = "FLAC"
    elif head[:4] == b"OggS":
        kind = "OGG"
    elif head[:4] == b"\x1a\x45\xdf\xa3":
        kind = "WebM/Matroska"
    else:
        kind = "알 수 없음 (앞 4바이트 " + head[:4].hex() + ")"
    print(f"[lecture_audio] 원본 파일명={original_name!r}, 전송 파일명={upload_name}, 확장자={ext}, MIME={mime}, "
          f"크기={len(data):,}바이트, 실제 형식={kind}, 모델={TRANSCRIBE_MODEL}", flush=True)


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
    # 파일 이름·MIME 타입을 직접 정해 (이름, bytes, MIME) 형태로 넘깁니다.
    # BytesIO만 넘기면 MIME 타입을 OS의 mimetypes(Windows는 레지스트리)가 추측해서 PC마다 값이 달라질 수 있습니다.
    upload_name, mime = f"lecture.{ext}", MIME_TYPES[ext]
    _log_audio_info(filename, upload_name, ext, mime, data)
    send_data, relabeled = _relabel_3gp(data) if ext in ("m4a", "mp4") else (data, False)
    if relabeled:
        print(f"[lecture_audio] 3GP 형식(.{ext})이라 ftyp brand만 M4A로 바꿔 전송합니다. "
              f"(크기 {len(send_data):,}바이트, 소리 데이터는 그대로)", flush=True)
    audio = (upload_name, send_data, mime)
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
        # 보강은 PDF·Word 강의 자료로만 합니다. 자료실에 등록한 수업 녹취록(자기 자신 포함)은 빼요.
        hits = [h for h in rag.search_many(user_id, queries, ("lecture",), db_path, per_query=3, limit=8,
                                           include_transcripts=False) if h["grounded"]]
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


# ---------------------------------------------------------------------------
# 수업 녹취록을 자료실(RAG) 문서로 바꾸기. 음성 인식 API는 다시 부르지 않고 저장된 녹취록 구간만 씁니다.
# ---------------------------------------------------------------------------

TRANSCRIPT_PAGE_CHARS = 700  # rag.CHUNK_SIZE와 같게 둬서 한 구간 묶음이 대개 조각 하나가 되게 합니다(조각 = 정확한 시각).
SUMMARY_LABEL = rag.TRANSCRIPT_SUMMARY_LABEL


def transcript_pages(note, summary=None):
    """노트의 저장된 녹취록으로 자료실 "페이지" 목록을 만듭니다.

    돌려주는 값: (pages, labels, times)  - db.add_transcript_document에 그대로 넘깁니다.
    - 타임스탬프가 있으면 이어진 구간을 TRANSCRIPT_PAGE_CHARS 글자까지 묶어 한 페이지로 만들고,
      라벨은 "03:12~05:40", times는 (시작 초, 끝 초)입니다.
    - 타임스탬프가 없으면 녹취록 텍스트를 같은 길이로 나누고 시각은 비워 둡니다(시간을 지어내지 않음).
    - 요약이 있으면 전체 요약과 핵심 개념을 마지막 한 페이지(보조 정보)로 붙입니다. 검색의 주 대상은 녹취록입니다.
    """
    pages, labels, times = [], [], []
    segments = note.get("segments") or load_json(note.get("segments_json"), []) or []
    group = []

    def flush():
        if group:
            start, end = group[0]["start"], group[-1]["end"]
            pages.append(" ".join(s["text"] for s in group))
            labels.append(f"{fmt_time(start)}~{fmt_time(end)}")
            times.append((start, end))
            group.clear()

    if segments:
        for seg in segments:
            text = (seg.get("text") or "").strip()
            if not text:
                continue
            if group and len(" ".join(s["text"] for s in group)) + 1 + len(text) > TRANSCRIPT_PAGE_CHARS:
                flush()
            group.append({"start": seg["start"], "end": seg["end"], "text": text})
        flush()
    else:
        parts = rag.split_page(note.get("transcript") or "")
        for i, text in enumerate(parts, start=1):
            pages.append(text)
            labels.append(f"녹취록 {i}/{len(parts)} (시간 정보 없음)")
            times.append((None, None))

    summary = summary if summary is not None else load_json(note.get("summary_json"))
    if summary and summary.get("key_concepts") is not None:
        lines = []
        overall = (summary.get("overall_summary") or {}).get("text")
        if overall:
            lines.append(f"전체 요약: {overall}")
        for c in summary.get("key_concepts") or []:
            lines.append(f"핵심 개념 - {c.get('name', '')}: {c.get('explanation', '')}")
        if lines:
            pages.append("\n".join(lines))
            labels.append(SUMMARY_LABEL)
            times.append((None, None))
    return pages, labels, times


def load_json(value, default=None):
    try:
        return json.loads(value) if value else default
    except ValueError:
        return default
