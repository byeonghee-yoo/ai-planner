"""PDF에서 페이지별 텍스트를 뽑는 모듈.

AI는 쓰지 않습니다. 결과는 페이지 순서대로 된 문자열 리스트이며,
리스트의 0번이 PDF의 1페이지입니다. 페이지 번호는 나중에 답변 출처 표시에 씁니다.

한글 문서(한컴오피스 등에서 변환한 PDF)는 띄어쓰기가 글자 사이 간격으로만 들어 있는 경우가 많아,
글자 위치로 띄어쓰기를 되살리는 pdfplumber로 추출합니다.
pdfplumber가 어떤 페이지에서 글자를 못 찾으면 그 페이지만 pypdf로 다시 시도합니다.
"""

import re

import pdfplumber
from pypdf import PdfReader

MAX_PAGES = 300


def _clean(text, page_number):
    """줄 끝 공백, 3줄 이상 연속된 빈 줄, 맨 끝의 쪽 번호만 있는 줄을 정리합니다."""
    text = (text or "").replace("\x00", "")
    lines = [line.rstrip() for line in text.splitlines()]
    while lines and not lines[-1].strip():
        lines.pop()
    if lines and lines[-1].strip() == str(page_number):
        lines.pop()
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def extract_pages(file_obj):
    """PDF 파일 객체에서 페이지별 텍스트 리스트를 돌려줍니다.

    읽을 수 없는 PDF, 암호가 걸린 PDF, 너무 긴 PDF, 글자가 하나도 없는 PDF(스캔본 등)는
    사용자에게 보여줄 수 있는 메시지와 함께 ValueError를 냅니다.
    """
    try:
        reader = PdfReader(file_obj)
        if reader.is_encrypted:
            raise ValueError("암호가 걸린 PDF는 읽을 수 없어요. 암호를 해제한 뒤 올려 주세요.")
        if len(reader.pages) > MAX_PAGES:
            raise ValueError(f"PDF는 {MAX_PAGES}페이지까지 올릴 수 있어요.")
        file_obj.seek(0)
        pages = []
        with pdfplumber.open(file_obj) as pdf:
            for number, page in enumerate(pdf.pages, start=1):
                text = _clean(page.extract_text(), number)
                if not text:
                    text = _clean(reader.pages[number - 1].extract_text(), number)
                pages.append(text)
    except ValueError:
        raise
    except Exception as error:  # 깨진 PDF는 라이브러리 안에서 여러 종류의 예외를 낼 수 있습니다.
        raise ValueError("PDF를 읽을 수 없어요. 파일이 손상되지 않았는지 확인해 주세요.") from error

    if not pages:
        raise ValueError("페이지가 없는 PDF예요.")
    if not any(pages):
        raise ValueError("PDF에서 글자를 찾지 못했어요. 스캔한 이미지 PDF는 아직 지원하지 않아요.")
    return pages
