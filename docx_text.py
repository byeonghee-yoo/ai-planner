"""Word(.docx)에서 제목, 문단, 목록, 표의 텍스트를 구역별로 뽑는 모듈.

AI는 쓰지 않습니다. Word 문서에는 고정된 페이지 번호가 없으므로, 제목(Heading) 스타일을 기준으로
문서를 '구역'으로 나눕니다. 각 구역은 PDF의 한 페이지처럼 저장·검색되고,
출처에는 페이지 번호 대신 "1. 개요 > 1.2 제출물" 같은 제목 경로나 "문단 3–10" 같은 위치를 표시합니다.

결과: [(표시용 위치, 텍스트), ...] 리스트. 문서 순서대로입니다.
"""

import re
import zipfile

from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from docx.table import Table
from docx.text.paragraph import Paragraph

MAX_SECTIONS = 500          # 구역 수 상한 (PDF의 300페이지 제한과 비슷한 역할)
MAX_SECTION_CHARS = 3000    # 한 구역이 이보다 길면 문단 경계에서 나눕니다.
MAX_LABEL_CHARS = 80

_HEADING_STYLE = re.compile(r"^(heading|제목)\s*(\d)$", re.IGNORECASE)


def _heading_level(paragraph):
    """제목이면 수준(0=문서 제목, 1~9)을, 아니면 None을 돌려줍니다."""
    name = (paragraph.style.name if paragraph.style is not None else "") or ""
    if name.strip().lower() in ("title", "제목"):
        return 0
    match = _HEADING_STYLE.match(name.strip())
    if match:
        return int(match.group(2))
    # 스타일 이름이 다르더라도 '개요 수준'이 지정된 문단은 제목으로 봅니다.
    p_pr = paragraph._p.pPr
    if p_pr is not None:
        outline = p_pr.find("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}outlineLvl")
        if outline is not None:
            value = outline.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}val")
            if value is not None and value.isdigit() and int(value) < 9:
                return int(value) + 1
    return None


def _list_level(paragraph):
    """목록 항목이면 들여쓰기 수준(0부터)을, 아니면 None을 돌려줍니다."""
    p_pr = paragraph._p.pPr
    if p_pr is not None and p_pr.numPr is not None:
        ilvl = p_pr.numPr.ilvl
        return int(ilvl.val) if ilvl is not None and ilvl.val is not None else 0
    name = (paragraph.style.name if paragraph.style is not None else "") or ""
    if name.lower().startswith("list") or "목록" in name:
        return 0
    return None


def _clean(text):
    return re.sub(r"[ \t ]+", " ", (text or "").replace("\x00", "")).strip()


def _table_text(table):
    """표를 '칸 | 칸 | 칸' 형태의 줄로 바꿉니다. 병합된 칸이 반복되는 것은 한 번만 씁니다."""
    lines = []
    for row in table.rows:
        cells, previous = [], None
        for cell in row.cells:
            text = _clean(" ".join(p.text for p in cell.paragraphs))
            # 칸 안에 표가 또 있으면 그 내용도 넣습니다.
            for inner in cell.tables:
                inner_text = _table_text(inner)
                if inner_text:
                    text = f"{text} {inner_text}".strip()
            if cell._tc is previous:
                continue
            previous = cell._tc
            cells.append(text)
        if any(cells):
            lines.append(" | ".join(cells))
    return "\n".join(lines)


def _blocks(document):
    """본문을 순서대로 읽어 ("heading", 수준, 텍스트) 또는 ("text", None, 텍스트)를 돌려줍니다."""
    for item in document.iter_inner_content():
        if isinstance(item, Paragraph):
            text = _clean(item.text)
            if not text:
                continue
            level = _heading_level(item)
            if level is not None:
                yield "heading", level, text
                continue
            list_level = _list_level(item)
            if list_level is not None:
                text = "  " * list_level + "- " + text
            yield "text", None, text
        elif isinstance(item, Table):
            text = _table_text(item)
            if text:
                yield "text", None, "[표]\n" + text


def _short(text):
    return text if len(text) <= MAX_LABEL_CHARS else text[: MAX_LABEL_CHARS - 1] + "…"


def _paragraph_range(first, last):
    return f"문단 {first}" if first == last else f"문단 {first}–{last}"


def extract_sections(file_obj):
    """.docx 파일 객체에서 [(위치 표시, 텍스트), ...]를 돌려줍니다.

    읽을 수 없거나 글자가 없는 문서는 사용자에게 보여줄 수 있는 메시지와 함께 ValueError를 냅니다.
    """
    try:
        document = Document(file_obj)
        blocks = list(_blocks(document))
    except (zipfile.BadZipFile, PackageNotFoundError, KeyError) as error:
        raise ValueError("Word 문서를 읽을 수 없어요. 파일이 손상되지 않았는지 확인해 주세요.") from error
    except ValueError as error:  # 매크로 문서(.docm)·서식 파일 등 내용 형식이 다른 경우
        raise ValueError("Word 문서(.docx) 형식이 아니라서 읽을 수 없어요. Word에서 .docx로 다시 저장해 주세요.") from error
    except Exception as error:  # 깨진 XML 등 라이브러리 안에서 여러 종류의 예외가 날 수 있습니다.
        raise ValueError("Word 문서를 읽을 수 없어요. 파일이 손상되지 않았는지 확인해 주세요.") from error

    if not blocks:
        raise ValueError("Word 문서에서 글자를 찾지 못했어요. 이미지로만 된 문서는 아직 지원하지 않아요.")

    sections = []
    path = []          # 현재 제목 경로 [(수준, 제목), ...]
    current = []       # 현재 구역의 줄 [(문단 번호 또는 None, 텍스트), ...]
    has_body = False
    paragraph_no = 0

    def flush():
        body = [n for n, _ in current if n is not None]
        if not body:
            return
        # 문서 제목(Title)은 하위 제목이 있으면 경로에서 뺍니다. 출처에 문서 이름이 이미 함께 나오기 때문입니다.
        titles = [title for lv, title in path if lv > 0] or [title for _, title in path]
        heading = " > ".join(titles)
        parts, part = [], []
        for item in current:
            if part and sum(len(t) for _, t in part) + len(item[1]) > MAX_SECTION_CHARS:
                parts.append(part)
                part = []
            part.append(item)
        parts.append(part)
        for part in parts:
            numbers = [n for n, _ in part if n is not None] or body[:1]
            position = _paragraph_range(numbers[0], numbers[-1])
            if heading:
                label = _short(heading) + (f" ({position})" if len(parts) > 1 else "")
            else:
                label = position
            sections.append((label, "\n".join(t for _, t in part)))

    for kind, level, text in blocks:
        if kind == "heading":
            if has_body:
                flush()
                current, has_body = [], False
            # 본문 없이 이어지는 제목(예: 장 제목 바로 뒤 절 제목)은 다음 구역에 함께 넣습니다.
            path = [(lv, title) for lv, title in path if lv < level] + [(level, text)]
            current.append((None, text))
        else:
            paragraph_no += 1
            current.append((paragraph_no, text))
            has_body = True
    flush()

    if not sections:
        # 제목만 있고 본문이 없는 문서: 제목들을 한 구역으로 저장합니다.
        sections = [("문서 제목", "\n".join(t for _, t in current))]
    if len(sections) > MAX_SECTIONS:
        raise ValueError(f"Word 문서가 너무 길어요. {MAX_SECTIONS}개 구역(약 300쪽) 이하로 나눠서 올려 주세요.")
    return sections
