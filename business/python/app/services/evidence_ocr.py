"""Describe when a displayed source excerpt comes from image transcription."""
import json
import re
from pathlib import Path

from ..source_lines import split_source_lines

_PAGE = re.compile(r'^\s*<!--\s*p:(\d+)\s*-->\s*$')
_OCR = re.compile(r'^\s*>\s*\[视觉模型转写 p:(\d+)\]')
_UNKNOWN = '无法确认该依据的识别方式，请对照原件核验。'
_NATIVE = {'docx-native', 'docx-numbered', 'excel-values', 'txt-passthrough', 'md-passthrough',
           'pdf-toc', 'pdf-link-toc', 'pdf-printed-toc', 'pdf-numbered', 'pdf-plain'}


def evidence_ocr_notice(text: str, start: int, end: int, meta_path: Path, expected_source_sha: str) -> str | None:
    """Use parse metadata and actual page markers; never infer an unknown page."""
    try:
        meta = json.loads(meta_path.read_text(encoding='utf-8'))
        if not isinstance(meta, dict) or meta.get('sha256') != expected_source_sha:
            return _UNKNOWN
        conversion = meta.get('conversion')
        if not isinstance(conversion, str) or not conversion:
            return _UNKNOWN
    except (OSError, ValueError, TypeError):
        return _UNKNOWN

    lines = split_source_lines(text)
    selected = lines[start - 1:end]
    if any(re.search(r'!\[[^\]]*\]\(', line) for line in selected):
        return '该依据包含图片内容，图片中的信息请对照原件核验。'

    if conversion == 'vision':
        return '该依据由视觉模型识别转写，请对照原始图片核验。'

    markers = [(i, int(match.group(1))) for i, line in enumerate(lines, 1) if (match := _PAGE.fullmatch(line))]
    transcriptions = {int(match.group(1)) for line in lines if (match := _OCR.match(line))}
    if conversion == 'pdf-mixed':
        ocr_pages = meta.get('ocr_pages')
        total_pages = meta.get('pages')
        if (not isinstance(ocr_pages, list) or not ocr_pages or
                any(type(p) is not int or p < 1 for p in ocr_pages) or
                type(total_pages) is not int or total_pages < 1 or
                [page for _, page in markers] != list(range(1, total_pages + 1)) or
                set(ocr_pages) != transcriptions):
            return _UNKNOWN
        pages = set()
        for index, (line, page) in enumerate(markers):
            last = markers[index + 1][0] - 1 if index + 1 < len(markers) else len(lines)
            if line <= end and last >= start:
                pages.add(page)
        if not pages or start < markers[0][0]:
            return _UNKNOWN
        if pages.intersection(ocr_pages):
            return '该依据包含视觉模型识别转写内容，请对照原始 PDF 页面核验。'
        return None
    if transcriptions or conversion not in _NATIVE or meta.get('ocr_pages'):
        return _UNKNOWN
    return None
