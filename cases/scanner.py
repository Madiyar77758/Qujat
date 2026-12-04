"""Сканер документов без ИИ: достаёт текст прямо из файла (Word и PDF) и считает простую статистику."""

import io
from dataclasses import dataclass, field

from ai_integration.service import DOCX_MIME, docx_read

MAX_PDF_PAGES = 100        # больше страниц за раз не читаем
MAX_SHOWN_CHARS = 200_000  # столько знаков показываем на странице, остальное обрезаем


@dataclass
class ScanResult:
    kind: str
    parts: list = field(default_factory=list)   # [(заголовок, текст)]: страницы PDF или весь текст Word
    stats: list = field(default_factory=list)   # [(название, значение)]
    notes: list = field(default_factory=list)   # пояснения для пользователя
    ok: bool = True                             # False, если файл прочитать не удалось


def _size(data):
    kb = len(data) / 1024
    return f"{kb:.0f} КБ" if kb < 1024 else f"{kb / 1024:.1f} МБ"


def _scan_word(data):
    result = ScanResult("Word (.docx)")
    try:
        text, paragraphs, tables = docx_read(data)
    except Exception:
        result.ok = False
        result.notes.append("Не удалось прочитать файл Word. Возможно, он повреждён.")
        return result
    result.stats = [("Размер", _size(data)), ("Абзацев", paragraphs), ("Таблиц", tables),
                    ("Слов", len(text.split())), ("Знаков", len(text))]
    if text:
        result.parts.append(("Текст документа", text))
    else:
        result.notes.append("В файле Word нет текста.")
    return result


def _scan_pdf(data):
    from pypdf import PdfReader

    result = ScanResult("PDF")
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            result.ok = False
            result.notes.append("PDF защищён паролем, прочитать его нельзя.")
            return result
        total = len(reader.pages)
        pages = [(f"Страница {number}", (page.extract_text() or "").strip())
                 for number, page in enumerate(reader.pages[:MAX_PDF_PAGES], start=1)]
    except Exception:
        result.ok = False
        result.notes.append("Не удалось прочитать PDF. Возможно, файл повреждён.")
        return result
    with_text = sum(1 for _, text in pages if text)
    all_text = "\n".join(text for _, text in pages if text)
    result.parts = pages
    result.stats = [("Размер", _size(data)), ("Страниц", total), ("Страниц с текстом", with_text),
                    ("Слов", len(all_text.split())), ("Знаков", len(all_text))]
    if total > MAX_PDF_PAGES:
        result.notes.append(f"Показаны первые {MAX_PDF_PAGES} страниц из {total}.")
    if with_text == 0:
        result.notes.append("В этом PDF нет текстового слоя: страницы похожи на картинки (скан). "
                            "Сайт сам такой текст прочитать не может, его распознаёт только ИИ при анализе.")
    elif with_text < len(pages):
        result.notes.append("На некоторых страницах нет текста: возможно, там только картинки.")
    return result


def _scan_image(data):
    result = ScanResult("Фото (PNG или JPEG)")
    result.stats = [("Размер", _size(data))]
    result.notes.append("Текст на фото сайт сам не читает: для этого нужно распознавание изображений. "
                        "Его делает ИИ при анализе.")
    return result


def _trim(result):
    """Не даём странице разрастись: показываем не больше MAX_SHOWN_CHARS знаков."""
    left, parts, cut = MAX_SHOWN_CHARS, [], False
    for title, text in result.parts:
        if len(text) > left:
            text, cut = text[:left], True
        left -= len(text)
        parts.append((title, text))
    result.parts = parts
    if cut:
        result.notes.append("Текст очень длинный, показано только начало.")


def scan_file(data: bytes, mime_type: str) -> ScanResult:
    if mime_type == DOCX_MIME:
        result = _scan_word(data)
    elif mime_type == "application/pdf":
        result = _scan_pdf(data)
    else:
        result = _scan_image(data)
    _trim(result)
    return result
