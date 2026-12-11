"""OpenAI(ChatGPT) API 호출 모듈.

API 키는 코드에 넣지 않습니다. 환경 변수 OPENAI_API_KEY에서 읽습니다
(프로젝트 폴더의 .env 파일에 적어 두면 app.py가 실행될 때 불러옵니다. .env는 Git에 올라가지 않습니다).

환경 변수로 바꿀 수 있는 값:
- OPENAI_MODEL            : 사용할 모델 (기본 gpt-6.2-astra)
- OPENAI_REASONING_EFFORT : 생각하는 깊이 low / medium / high (비워 두면 모델 기본값)
"""

import json
import os
import threading
import traceback

import openai

MODEL = os.environ.get("OPENAI_MODEL", "gpt-6.2-astra")
EFFORT = os.environ.get("OPENAI_REASONING_EFFORT", "").strip()

_client = None
_lock = threading.Lock()


class LLMError(RuntimeError):
    """AI 호출이 실패했을 때 사용자에게 보여줄 메시지와 함께 냅니다."""


def _get_client():
    global _client
    with _lock:
        if _client is None:
            _client = openai.OpenAI()  # OPENAI_API_KEY 환경 변수를 자동으로 읽습니다.
        return _client


def generate_json(system, messages, schema, max_tokens=16000):
    """ChatGPT에게 schema 형식의 JSON으로만 답하게 하고, 파싱한 dict를 돌려줍니다."""
    # OpenAI는 system 프롬프트를 messages 맨 앞의 메시지로 받습니다.
    chat = [{"role": "system", "content": system}] + list(messages)
    options = {}
    if EFFORT:
        options["reasoning_effort"] = EFFORT
    try:
        response = _get_client().chat.completions.create(
            model=MODEL,
            messages=chat,
            max_completion_tokens=max_tokens,
            response_format={
                "type": "json_schema",
                "json_schema": {"name": "result", "schema": schema, "strict": True},
            },
            **options,
        )
    except openai.AuthenticationError as error:
        raise LLMError("API 키가 올바르지 않아요. .env의 OPENAI_API_KEY를 확인해 주세요.") from error
    except openai.PermissionDeniedError as error:
        raise LLMError("이 API 키로는 해당 모델을 쓸 수 없어요.") from error
    except openai.RateLimitError as error:
        raise LLMError("요청이 너무 많거나 사용 한도(크레딧)를 넘었어요. 잠시 뒤 다시 시도해 주세요.") from error
    except openai.BadRequestError as error:
        raise LLMError(f"AI 요청 형식에 문제가 있어요. ({error.message})") from error
    except openai.APIStatusError as error:
        raise LLMError(f"AI 서버 오류가 났어요. 잠시 뒤 다시 시도해 주세요. ({error.status_code})") from error
    except openai.APIConnectionError as error:
        raise LLMError("AI 서버에 연결할 수 없어요. 인터넷 연결을 확인해 주세요.") from error
    except openai.OpenAIError as error:  # 키가 아예 설정되지 않은 경우 등
        raise LLMError("OPENAI_API_KEY가 설정되지 않았어요. .env 파일에 키를 넣고 서버를 다시 켜 주세요.") from error
    except TypeError as error:  # 설치된 파이썬 패키지끼리 버전이 맞지 않는 경우 (예: 오래된 brotli)
        traceback.print_exc()  # 원인을 찾을 수 있게 서버 터미널에 자세한 오류 위치를 남깁니다.
        raise LLMError(f"설치된 파이썬 패키지 버전이 맞지 않아요. 'pip install -U -r requirements.txt'를 실행한 뒤 서버를 다시 켜 주세요. ({error})") from error

    choice = response.choices[0]
    if getattr(choice.message, "refusal", None):
        raise LLMError("AI가 이 요청에는 답하지 않았어요.")
    if choice.finish_reason == "length":
        raise LLMError("답변이 너무 길어 중간에 끊겼어요. 다시 시도해 주세요.")
    try:
        return json.loads(choice.message.content)
    except (TypeError, ValueError) as error:
        raise LLMError("AI 답변을 읽지 못했어요. 다시 시도해 주세요.") from error
