"""올린 파일의 형식을 확인하고, 형식에 맞는 모듈(pdf_text, docx_text)로 텍스트를 뽑습니다.

결과는 (확장자, 텍스트 리스트, 위치 표시 리스트)입니다.
- PDF: 텍스트 리스트는 페이지별이고, 위치 표시는 None입니다. (화면에는 p.번호로 표시)
- Word: 텍스트 리스트는 구역별이고, 위치 표시는 "1. 개요 > 1.2 제출물" 또는 "문단 3–10"입니다.
지원하지 않는 형식이나 읽을 수 없는 파일은 사용자에게 보여줄 메시지와 함께 ValueError를 냅니다.
"""

import os

import docx_text
import pdf_text

SUPPORTED_TEXT = "PDF 또는 Word(.docx) 파일만 올릴 수 있어요."
_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"   # 예전 Office 형식(.doc, 암호 걸린 .docx 등)


def file_kind(filename, head):
    """파일 이름과 앞부분 바이트로 'pdf' 또는 'docx'를 돌려줍니다. 지원하지 않으면 ValueError."""
    ext = os.path.splitext(filename or "")[1].lower()
    if head.startswith(b"%PDF-"):
        return "pdf"
    if ext == ".docx":
        if head.startswith(b"PK\x03\x04"):
            return "docx"
        if head.startswith(_OLE_MAGIC):
            raise ValueError("암호가 걸린 Word 문서이거나, 이름만 .docx인 예전 Word(.doc) 파일이라서 읽을 수 없어요. "
                             "암호를 해제하거나 Word에서 .docx로 다시 저장해 주세요.")
        raise ValueError("Word(.docx) 파일이 아니거나 손상된 파일이에요.")
    if ext == ".doc":
        raise ValueError("예전 Word(.doc) 형식은 지원하지 않아요. Word에서 '다른 이름으로 저장'으로 .docx 파일을 만든 뒤 올려 주세요.")
    if ext == ".pdf":
        raise ValueError("PDF 파일이 아니거나 손상된 파일이에요.")
    shown = ext or "확장자 없음"
    raise ValueError(f"지원하지 않는 파일 형식({shown})이에요. {SUPPORTED_TEXT}")


def extract(file_obj, kind):
    """형식에 맞게 텍스트를 뽑아 (텍스트 리스트, 위치 표시 리스트 또는 None)을 돌려줍니다."""
    if kind == "pdf":
        return pdf_text.extract_pages(file_obj), None
    sections = docx_text.extract_sections(file_obj)
    return [text for _, text in sections], [label for label, _ in sections]


def kind_of_stored(stored_path):
    """저장된 파일 경로의 확장자로 형식을 돌려줍니다."""
    return "docx" if stored_path.lower().endswith(".docx") else "pdf"
