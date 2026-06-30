from __future__ import annotations

import json
import os
import secrets
import shutil
import tempfile
import threading
import time
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET


BASE_DIR = Path(__file__).resolve().parent
FAQ_FILE = Path(os.environ.get("FAQ_XLSX_PATH", BASE_DIR / "data" / "hightech_faq.xlsx"))
QUESTION_LOG_FILE = BASE_DIR / "data" / "user_questions.json"

HEADERS = ["faq_id", "category", "question", "answer", "tags", "language", "document_type", "source"]
DEFAULT_LANGUAGE = "fr"
DEFAULT_DOCUMENT_TYPE = "faq"
FAQ_LANGUAGE = os.environ.get("FAQ_LANGUAGE", DEFAULT_LANGUAGE).lower().strip() or DEFAULT_LANGUAGE
SUPPORTED_LANGUAGES = ("fr", "en", "ar")
MULTILINGUAL_HEADERS = [
    "question_fr", "question_en", "question_ar",
    "answer_fr", "answer_en", "answer_ar",
]

NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
NS = {"m": NS_MAIN, "r": NS_REL}
XML_NS = "http://www.w3.org/XML/1998/namespace"

ET.register_namespace("", NS_MAIN)
ET.register_namespace("r", NS_REL)

WRITE_LOCK = threading.Lock()
QUESTION_LOCK = threading.Lock()
CACHE_LOCK = threading.RLock()
_faq_cache: tuple[list[str], list[dict[str, str]]] | None = None
_faq_cache_mtime = 0.0


def col_to_idx(cell_ref: str) -> int:
    letters = "".join(ch for ch in cell_ref if ch.isalpha())
    idx = 0
    for ch in letters:
        idx = idx * 26 + (ord(ch.upper()) - 64)
    return idx - 1


def idx_to_col(idx: int) -> str:
    col = ""
    idx += 1
    while idx:
        idx, remainder = divmod(idx - 1, 26)
        col = chr(65 + remainder) + col
    return col


def get_first_sheet_path(zf: zipfile.ZipFile) -> str:
    if "xl/workbook.xml" not in zf.namelist():
        return "xl/worksheets/sheet1.xml"
    workbook = ET.fromstring(zf.read("xl/workbook.xml"))
    sheet = workbook.find(".//m:sheets/m:sheet", NS)
    if sheet is None:
        return "xl/worksheets/sheet1.xml"
    rel_id = sheet.attrib.get(f"{{{NS_REL}}}id")
    if not rel_id or "xl/_rels/workbook.xml.rels" not in zf.namelist():
        return "xl/worksheets/sheet1.xml"
    rels = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
    for rel in rels.findall(f"{{{NS_PKG_REL}}}Relationship"):
        if rel.attrib.get("Id") == rel_id:
            target = rel.attrib.get("Target", "worksheets/sheet1.xml").lstrip("/")
            return target if target.startswith("xl/") else "xl/" + target
    return "xl/worksheets/sheet1.xml"


def read_shared_strings(zf: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in zf.namelist():
        return []
    root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
    return ["".join(t.text or "" for t in item.findall(".//m:t", NS)) for item in root.findall("m:si", NS)]


def get_cell_text(cell: ET.Element, shared_strings: list[str]) -> str:
    cell_type = cell.attrib.get("t")
    if cell_type == "inlineStr":
        return "".join(t.text or "" for t in cell.findall(".//m:t", NS)).strip()
    value = cell.find("m:v", NS)
    raw = "" if value is None or value.text is None else value.text
    if cell_type == "s" and raw:
        idx = int(raw)
        return shared_strings[idx].strip() if 0 <= idx < len(shared_strings) else ""
    if cell_type == "b":
        return "true" if raw == "1" else "false"
    return raw.strip()


def first_non_empty(item: dict[str, str], keys: list[str]) -> tuple[str, str]:
    for key in keys:
        value = item.get(key, "").strip()
        if value:
            return value, key
    return "", ""


def normalize_faq_row(item: dict[str, str]) -> dict[str, str]:
    question, question_key = first_non_empty(
        item,
        ["question", f"question_{FAQ_LANGUAGE}", "question_fr", "question_en", "question_ar"],
    )
    answer, answer_key = first_non_empty(
        item,
        ["answer", f"answer_{FAQ_LANGUAGE}", "answer_fr", "answer_en", "answer_ar"],
    )
    language = item.get("language", "").strip()
    if not language and question_key.startswith("question_"):
        language = question_key.removeprefix("question_")
    if not language and answer_key.startswith("answer_"):
        language = answer_key.removeprefix("answer_")
    if language not in SUPPORTED_LANGUAGES:
        language = DEFAULT_LANGUAGE

    normalized = {
        "faq_id": item.get("faq_id", "").strip(),
        "category": item.get("category", "").strip(),
        "question": question,
        "answer": answer,
        "tags": item.get("tags", "").strip(),
        "language": language or DEFAULT_LANGUAGE,
        "document_type": item.get("document_type", "").strip() or DEFAULT_DOCUMENT_TYPE,
        "source": item.get("source", "").strip(),
    }
    for key in MULTILINGUAL_HEADERS:
        normalized[key] = item.get(key, "").strip()
    if question and not normalized.get(f"question_{normalized['language']}"):
        normalized[f"question_{normalized['language']}"] = question
    if answer and not normalized.get(f"answer_{normalized['language']}"):
        normalized[f"answer_{normalized['language']}"] = answer
    return normalized


def parse_sheet_rows(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    if not path.exists():
        raise FileNotFoundError(f"FAQ file not found: {path}")
    with zipfile.ZipFile(path) as zf:
        shared_strings = read_shared_strings(zf)
        sheet_path = get_first_sheet_path(zf)
        root = ET.fromstring(zf.read(sheet_path))
    raw_rows: list[list[str]] = []
    for row in root.findall(".//m:sheetData/m:row", NS):
        values: list[str] = []
        for cell in row.findall("m:c", NS):
            idx = col_to_idx(cell.attrib.get("r", "A1"))
            while len(values) <= idx:
                values.append("")
            values[idx] = get_cell_text(cell, shared_strings)
        raw_rows.append(values)
    if not raw_rows:
        return HEADERS, []
    headers = [h.strip() for h in raw_rows[0] if h and h.strip()] or HEADERS
    faqs = []
    for values in raw_rows[1:]:
        raw_item = {h: values[i].strip() if i < len(values) else "" for i, h in enumerate(headers)}
        item = normalize_faq_row(raw_item)
        if item.get("question") or item.get("answer"):
            faqs.append(item)
    return headers, faqs


def invalidate_faq_cache() -> None:
    global _faq_cache, _faq_cache_mtime
    with CACHE_LOCK:
        _faq_cache = None
        _faq_cache_mtime = 0.0


def get_faqs_cached() -> tuple[list[str], list[dict[str, str]]]:
    global _faq_cache, _faq_cache_mtime
    mtime = FAQ_FILE.stat().st_mtime
    with CACHE_LOCK:
        if _faq_cache is None or mtime != _faq_cache_mtime:
            _faq_cache = parse_sheet_rows(FAQ_FILE)
            _faq_cache_mtime = mtime
        return _faq_cache


def xml_text(parent: ET.Element, text: str) -> ET.Element:
    node = ET.SubElement(parent, f"{{{NS_MAIN}}}t")
    if text != text.strip():
        node.set(f"{{{XML_NS}}}space", "preserve")
    node.text = text
    return node


def make_cell(row_number: int, col_index: int, value: str, numeric: bool = False) -> ET.Element:
    ref = f"{idx_to_col(col_index)}{row_number}"
    cell = ET.Element(f"{{{NS_MAIN}}}c", {"r": ref})
    value = "" if value is None else str(value)
    if numeric and value.isdigit():
        node = ET.SubElement(cell, f"{{{NS_MAIN}}}v")
        node.text = value
        return cell
    cell.set("t", "inlineStr")
    inline = ET.SubElement(cell, f"{{{NS_MAIN}}}is")
    xml_text(inline, value)
    return cell


def value_for_header(values: dict[str, str], header: str) -> str:
    if header in values:
        return values.get(header, "")
    if header.startswith("question_"):
        lang = header.removeprefix("question_")
        return values.get("question", "") if values.get("language", DEFAULT_LANGUAGE) == lang else ""
    if header.startswith("answer_"):
        lang = header.removeprefix("answer_")
        return values.get("answer", "") if values.get("language", DEFAULT_LANGUAGE) == lang else ""
    return ""


def make_row(row_number: int, headers: list[str], values: dict[str, str] | None = None) -> ET.Element:
    row = ET.Element(f"{{{NS_MAIN}}}row", {"r": str(row_number)})
    for col_index, header in enumerate(headers):
        cell_value = header if values is None else value_for_header(values, header)
        row.append(make_cell(row_number, col_index, cell_value, numeric=header == "faq_id" and values is not None))
    return row


def final_workbook_headers(headers: list[str]) -> list[str]:
    final_headers = [h for h in headers if h and h.strip()]
    if not final_headers:
        return HEADERS
    if any(h in final_headers for h in MULTILINGUAL_HEADERS):
        required = [
            "faq_id", "category",
            "question_fr", "question_en", "question_ar",
            "answer_fr", "answer_en", "answer_ar",
            "tags", "source",
        ]
    else:
        required = HEADERS
    for header in required:
        if header not in final_headers:
            final_headers.append(header)
    return final_headers


def write_faqs(path: Path, headers: list[str], faqs: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path) as zf:
        sheet_path = get_first_sheet_path(zf)
        xml_files = {info.filename: zf.read(info.filename) for info in zf.infolist()}
        zip_infos = zf.infolist()

    root = ET.fromstring(xml_files[sheet_path])
    sheet_data = root.find("m:sheetData", NS)
    if sheet_data is None:
        sheet_data = ET.SubElement(root, f"{{{NS_MAIN}}}sheetData")
    for child in list(sheet_data):
        sheet_data.remove(child)

    final_headers = final_workbook_headers(headers)

    sheet_data.append(make_row(1, final_headers))
    for index, faq in enumerate(faqs, start=2):
        sheet_data.append(make_row(index, final_headers, faq))

    dimension = root.find("m:dimension", NS)
    if dimension is not None:
        last_ref = f"{idx_to_col(len(final_headers) - 1)}{len(faqs) + 1}"
        dimension.set("ref", f"A1:{last_ref}")

    xml_files[sheet_path] = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    handle = tempfile.NamedTemporaryFile(delete=False, dir=path.parent, suffix=".xlsx")
    temp_path = Path(handle.name)
    handle.close()
    try:
        with zipfile.ZipFile(temp_path, "w", compression=zipfile.ZIP_DEFLATED) as out:
            written: set[str] = set()
            for info in zip_infos:
                if info.filename in written:
                    continue
                out.writestr(info, xml_files[info.filename])
                written.add(info.filename)
            for name, data in xml_files.items():
                if name not in written:
                    out.writestr(name, data)
        shutil.move(str(temp_path), str(path))
        if path.resolve() == FAQ_FILE.resolve():
            invalidate_faq_cache()
    finally:
        if temp_path.exists():
            temp_path.unlink()


def clean_payload(payload: dict[str, object], existing: dict[str, str] | None = None) -> dict[str, str]:
    item = dict(existing or {})
    for h in HEADERS:
        item.setdefault(h, "")
    for h in MULTILINGUAL_HEADERS:
        item.setdefault(h, "")
    for key, value in payload.items():
        if key in HEADERS:
            item[key] = "" if value is None else str(value).strip()
    item["language"] = item.get("language") or DEFAULT_LANGUAGE
    item["document_type"] = item.get("document_type") or DEFAULT_DOCUMENT_TYPE
    if item["language"] not in SUPPORTED_LANGUAGES:
        item["language"] = DEFAULT_LANGUAGE
    if "question" in payload:
        item[f"question_{item['language']}"] = item.get("question", "")
    if "answer" in payload:
        item[f"answer_{item['language']}"] = item.get("answer", "")
    return item


def validate_faq(item: dict[str, str]) -> list[str]:
    errors = []
    if not item.get("question"):
        errors.append("La question est obligatoire.")
    if not item.get("answer"):
        errors.append("La réponse est obligatoire.")
    return errors


def next_faq_id(faqs: list[dict[str, str]]) -> str:
    max_id = 0
    for faq in faqs:
        try:
            max_id = max(max_id, int(str(faq.get("faq_id", "0"))))
        except ValueError:
            continue
    return str(max_id + 1)


def load_user_questions() -> list[dict[str, object]]:
    if not QUESTION_LOG_FILE.exists():
        return []
    try:
        with QUESTION_LOG_FILE.open("r", encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        return []
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


def save_user_questions(items: list[dict[str, object]]) -> None:
    QUESTION_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        "w", delete=False, dir=QUESTION_LOG_FILE.parent, encoding="utf-8", suffix=".json"
    )
    temp_path = Path(handle.name)
    try:
        with handle:
            json.dump(items, handle, ensure_ascii=False, indent=2)
        shutil.move(str(temp_path), str(QUESTION_LOG_FILE))
    finally:
        if temp_path.exists():
            temp_path.unlink()


def feedback_review_reason(response: dict[str, object]) -> str:
    if bool(response.get("translation_missing")):
        return "translation_missing"
    if not bool(response.get("found")):
        return "faq_gap"
    return "answered"


def compact_response_suggestions(response: dict[str, object], limit: int = 3) -> list[dict[str, object]]:
    suggestions = response.get("suggestions", [])
    if not isinstance(suggestions, list):
        return []
    compacted: list[dict[str, object]] = []
    for suggestion in suggestions[:limit]:
        if not isinstance(suggestion, dict):
            continue
        compacted.append({
            "faq_id": suggestion.get("faq_id", ""),
            "question": suggestion.get("question", ""),
            "category": suggestion.get("category", ""),
            "score": suggestion.get("score", 0),
            "translation_missing": bool(suggestion.get("translation_missing")),
        })
    return compacted


def log_user_question(question: str, response: dict[str, object]) -> None:
    question = question.strip()
    if not question:
        return
    review_reason = feedback_review_reason(response)
    item = {
        "id": f"{int(time.time() * 1000)}-{secrets.token_hex(4)}",
        "question": question,
        "asked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "found": bool(response.get("found")),
        "needs_review": review_reason != "answered",
        "review_reason": review_reason,
        "translation_missing": bool(response.get("translation_missing")),
        "detected_language": response.get("detected_language", ""),
        "answer_language": response.get("answer_language", ""),
        "score": response.get("score", 0),
        "matched_question": response.get("matched_question", ""),
        "category": response.get("category", ""),
        "suggestions": compact_response_suggestions(response),
    }
    with QUESTION_LOCK:
        items = load_user_questions()
        items.insert(0, item)
        save_user_questions(items[:300])


def delete_user_question(question_id: str) -> bool:
    with QUESTION_LOCK:
        items = load_user_questions()
        kept = [i for i in items if str(i.get("id", "")) != question_id]
        if len(kept) == len(items):
            return False
        save_user_questions(kept)
        return True
