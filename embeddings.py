"""로컬 임베딩 모듈 (외부 API 없이 PC에서 계산).

fastembed 라이브러리로 다국어(한국어 포함) 문장 임베딩 모델을 실행합니다.
처음 쓸 때 모델(약 220MB)을 인터넷에서 한 번 내려받아 instance/models/ 에 저장하고,
그 다음부터는 저장된 모델을 씁니다. 과제·강의 자료 텍스트는 외부로 보내지 않습니다.

모델을 바꾸려면 환경 변수 EMBEDDING_MODEL을 설정하세요.
모델을 바꾸면 기존 문서는 문서 화면의 "다시 처리" 버튼으로 다시 처리해야 검색됩니다.
"""

import os
import threading

import numpy as np

MODEL_NAME = os.environ.get("EMBEDDING_MODEL", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")
CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "instance", "models")

_model = None
_lock = threading.Lock()


class EmbeddingUnavailable(RuntimeError):
    """임베딩 모델을 쓸 수 없을 때 사용자에게 보여줄 메시지와 함께 냅니다."""


def _get_model():
    global _model
    with _lock:
        if _model is None:
            try:
                from fastembed import TextEmbedding
            except ImportError as error:
                raise EmbeddingUnavailable(
                    "임베딩 라이브러리가 없어요. 터미널에서 pip install -r requirements.txt 를 실행해 주세요."
                ) from error
            try:
                _model = TextEmbedding(MODEL_NAME, cache_dir=CACHE_DIR)
            except Exception as error:
                raise EmbeddingUnavailable(
                    "임베딩 모델을 불러오지 못했어요. 처음 한 번은 인터넷 연결이 필요해요. "
                    f"({type(error).__name__})"
                ) from error
        return _model


def _normalize(vectors):
    vectors = np.asarray(vectors, dtype=np.float32)
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    return vectors / np.maximum(norms, 1e-12)


def embed_passages(texts):
    """문서 조각 리스트를 길이 1로 맞춘 벡터 배열(행 = 조각)로 바꿉니다."""
    if not texts:
        return np.zeros((0, 0), dtype=np.float32)
    return _normalize(list(_get_model().embed(texts, batch_size=32)))


def embed_query(text):
    """검색어 하나를 길이 1로 맞춘 벡터로 바꿉니다."""
    return _normalize(list(_get_model().query_embed([text])))[0]


def to_blob(vector):
    return np.asarray(vector, dtype=np.float32).tobytes()


def from_blobs(blobs):
    return np.vstack([np.frombuffer(blob, dtype=np.float32) for blob in blobs])
