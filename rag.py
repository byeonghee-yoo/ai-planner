"""RAG 검색 모듈: 조각 나누기, 임베딩 저장, 유사도 검색.

- 조각은 페이지를 넘지 않게 나눕니다. 그래서 모든 조각이 정확한 페이지 번호를 가집니다.
- 검색 범위(source_types)를 명시해서, 과제 PDF와 강의 자료 검색을 서로 섞지 않습니다.
- 검색은 항상 로그인한 사용자 자신의 문서 안에서만 합니다.
- 문서를 지우면 조각도 DB에서 함께 지워지므로(ON DELETE CASCADE) 바로 검색에서 빠집니다.
- 자료실에 등록한 수업 녹취록도 강의 자료(source_type='lecture') 문서입니다. 녹취록 구간 묶음이
  한 "페이지"가 되므로, 조각마다 그 구간의 재생 시각(start_sec, end_sec)이 따라옵니다.
"""

import os
import re

import db
import embeddings

CHUNK_SIZE = 700      # 조각 하나의 최대 글자 수
CHUNK_OVERLAP = 150   # 앞 조각과 겹치게 할 글자 수 (문맥이 끊기지 않게)
TOP_K = 5

# 근거 후보 판정 기준
# 실제 자료로 점검해 보니 의미 점수(임베딩)만으로는 맞는 페이지가 기준에 못 미치거나(예: 0.43)
# 전혀 무관한 질문이 기준을 넘는 경우(예: 0.46)가 있었습니다. 그래서 질문의 핵심 단어가 자료에
# 실제로 들어 있는 비율(단어 일치)을 함께 봅니다.
MIN_LEXICAL = float(os.environ.get("RAG_MIN_LEXICAL", "0.3"))   # 핵심 단어 일치 비율 (0~1)
MIN_SCORE = float(os.environ.get("RAG_MIN_SCORE", "0.6"))       # 의미 점수가 이보다 높으면 단어 일치가 조금만 있어도 인정
MIN_LEXICAL_WITH_SCORE = 0.15  # 의미 점수가 높아도 핵심 단어가 하나도 없으면 인정하지 않습니다.
MIN_CHUNK_CHARS = 20
# 자료실에 등록한 수업 녹취록의 마지막 페이지(AI 요약·핵심 개념). 녹취록 원문이 주 검색 대상이고 이 페이지는 보조 정보라서,
# 근거 후보 중 원문·강의 자료 조각보다 항상 뒤에 놓습니다.
TRANSCRIPT_SUMMARY_LABEL = "AI 요약·핵심 개념 (보조 정보)"  # 제목 한 줄짜리 조각은 어떤 질문과도 비슷해 보여서 근거 후보에서 뺍니다.

# 질문에서 뺄 의문사·서술어와, 단어 끝에서 떼어낼 조사
_STOPWORDS = {
    "어떤", "어떻게", "무엇", "무엇인가", "뭔가", "뭐", "내용", "써야", "되나", "하나", "인가", "있나", "알려줘",
    "알려주세", "설명", "설명해", "해주세", "언제", "왜", "무슨", "하는", "하려면", "해야", "되는", "있는", "것",
    "수", "좀", "그", "이", "저", "참고해야", "적나", "적어야", "그리려면", "만드나", "쓰면", "써", "하면", "되",
    "있", "없", "같은", "대해", "대한", "관련", "주세", "만드", "만들", "만들려면",
}
_ENDINGS = sorted(["인가요", "인가", "나요", "에는", "에서", "으로", "에게", "까지", "부터", "이란", "란", "은", "는",
                   "이", "가", "을", "를", "에", "의", "와", "과", "도", "로", "요"], key=len, reverse=True)

_SENTENCE_END = re.compile(r"(?<=[.!?。？！])\s+|\n+")


def _sentences(text):
    """문장 단위로 나눕니다. 너무 긴 문장은 CHUNK_SIZE 길이로 자릅니다."""
    for sentence in _SENTENCE_END.split(text):
        sentence = " ".join(sentence.split())
        while len(sentence) > CHUNK_SIZE:
            yield sentence[:CHUNK_SIZE]
            sentence = sentence[CHUNK_SIZE - CHUNK_OVERLAP:]
        if sentence:
            yield sentence


def split_page(text):
    """한 페이지 텍스트를 CHUNK_SIZE 이하 조각 리스트로 나눕니다. 조각끼리 조금 겹칩니다."""
    chunks, current = [], []
    for sentence in _sentences(text):
        if current and len(" ".join(current + [sentence])) > CHUNK_SIZE:
            chunks.append(" ".join(current))
            overlap = []
            for previous in reversed(current):  # 끝 문장 몇 개를 다음 조각 앞에 다시 넣습니다.
                if len(" ".join([previous] + overlap)) > CHUNK_OVERLAP:
                    break
                overlap.insert(0, previous)
            current = overlap
        current.append(sentence)
    if current:
        chunks.append(" ".join(current))
    return chunks


def chunk_pages(pages):
    """[{"page_number", "text"}, ...]를 [(페이지 번호, 조각 번호, 조각 텍스트), ...]로 바꿉니다."""
    result = []
    for page in pages:
        for text in split_page(page["text"]):
            result.append((page["page_number"], len(result), text))
    return result


def index_document(document_id, user_id, db_path=db.DB_PATH):
    """사용자 자신의 문서를 조각으로 나누고 임베딩해서 저장합니다. 저장한 조각 수를 돌려줍니다.

    모델을 쓸 수 없으면 embeddings.EmbeddingUnavailable을 냅니다. 이때 기존 조각은 그대로 둡니다.
    """
    document = db.get_document(document_id, user_id, db_path)
    if document is None:
        raise LookupError("문서를 찾을 수 없습니다.")
    chunks = chunk_pages(document["pages"])
    vectors = embeddings.embed_passages([text for _, _, text in chunks])
    rows = [
        (page_number, index, text, embeddings.to_blob(vector))
        for (page_number, index, text), vector in zip(chunks, vectors)
    ]
    db.replace_chunks(document_id, rows, embeddings.MODEL_NAME, db_path)
    return len(rows)


def query_units(query):
    """질문의 핵심 단어를 비교 단위로 바꿉니다.

    한글은 띄어쓰기와 조사가 자료마다 달라서 두 글자씩(예: 기획의도 -> 기획, 획의, 의도) 비교하고,
    영어·코드(st.slider 등)는 단어 그대로 비교합니다.
    """
    units = []
    for token in re.findall(r"[가-힣]+|[a-z0-9_.]+", query.lower()):
        token = token.strip(".")
        if re.match(r"[가-힣]", token):
            for ending in _ENDINGS:
                if len(token) > len(ending) + 1 and token.endswith(ending):
                    token = token[: -len(ending)]
                    break
            if token in _STOPWORDS or token in _ENDINGS or len(token) < 2:
                continue
            units += [token[i:i + 2] for i in range(len(token) - 1)]
        elif len(token) > 1 and token not in {"st"}:
            units.append(token)
    return list(dict.fromkeys(units))


def lexical_score(units, text):
    """질문의 핵심 단어 중 자료에 들어 있는 비율(0~1). 공백은 무시합니다."""
    if not units:
        return 0.0
    compact = re.sub(r"\s+", "", (text or "").lower())
    return sum(unit in compact for unit in units) / len(units)


def _hit(row, score, units):
    lexical = lexical_score(units, row["text"])
    long_enough = len(re.sub(r"\s+", "", row["text"])) >= MIN_CHUNK_CHARS
    return {
        "document_id": row["document_id"],
        "title": row["title"],
        "source_type": row["source_type"],
        "page_number": row["page_number"],
        # 수업 녹취록이면 노트 id와 구간 시각이 있습니다. PDF·Word는 None입니다.
        "lecture_note_id": row.get("lecture_note_id"),
        "label": row.get("label"),
        "start_sec": row.get("start_sec"),
        "end_sec": row.get("end_sec"),
        "auxiliary": bool(row.get("lecture_note_id")) and row.get("label") == TRANSCRIPT_SUMMARY_LABEL,
        "text": row["text"],
        "score": round(float(score), 3),
        "lexical": round(lexical, 2),
        # 근거 후보: 핵심 단어가 충분히 겹치거나, 의미 점수가 높고 핵심 단어도 어느 정도 있을 때
        "grounded": long_enough and (lexical >= MIN_LEXICAL
                                     or (float(score) >= MIN_SCORE and lexical >= MIN_LEXICAL_WITH_SCORE)),
    }


def _rank(rows, scores, units, top_k):
    """의미 점수와 단어 일치를 반씩 더한 점수로 순위를 매깁니다."""
    hits = [_hit(row, score, units) for row, score in zip(rows, scores)]
    hits.sort(key=lambda h: (h["grounded"], not h["auxiliary"], 0.5 * h["score"] + 0.5 * h["lexical"]), reverse=True)
    return hits[:top_k]


def search(user_id, query, source_types, db_path=db.DB_PATH, top_k=TOP_K, document_id=None, include_transcripts=True):
    """사용자 자신의 문서 중 source_types 유형에서 query와 가까운 조각을 순위대로 돌려줍니다.

    각 결과: {"document_id", "title", "source_type", "page_number", "text", "score", "lexical", "grounded"}
    score는 의미 점수, lexical은 핵심 단어 일치 비율, grounded는 근거 후보인지 여부입니다.
    """
    rows = db.list_chunk_vectors(user_id, source_types, embeddings.MODEL_NAME, db_path, document_id,
                                 include_transcripts=include_transcripts)
    if not rows or not query.strip():
        return []
    scores = embeddings.from_blobs([row["embedding"] for row in rows]) @ embeddings.embed_query(query)
    return _rank(rows, scores, query_units(query), top_k)


def search_many(user_id, queries, source_types, db_path=db.DB_PATH, per_query=3, limit=8, include_transcripts=True):
    """여러 검색어로 찾아, 같은 조각은 가장 좋은 결과 하나만 남기고 순위대로 limit개까지 돌려줍니다."""
    queries = [q for q in queries if q and q.strip()]
    rows = db.list_chunk_vectors(user_id, source_types, embeddings.MODEL_NAME, db_path,
                                 include_transcripts=include_transcripts)
    if not rows or not queries:
        return []
    matrix = embeddings.from_blobs([row["embedding"] for row in rows])
    best = {}
    for query in queries:
        for hit in _rank(rows, matrix @ embeddings.embed_query(query), query_units(query), per_query):
            key = (hit["document_id"], hit["page_number"], hit["text"])
            old = best.get(key)
            if old is None or (hit["grounded"], hit["score"] + hit["lexical"]) > (old["grounded"], old["score"] + old["lexical"]):
                best[key] = hit
    ranked = sorted(best.values(), key=lambda h: (h["grounded"], not h["auxiliary"], h["score"] + h["lexical"]), reverse=True)
    return ranked[:limit]
