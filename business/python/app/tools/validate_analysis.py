"""检查非空 Markdown 和可直接绑定的引用范围，不判定业务内容。"""
from __future__ import annotations
import json
import re
from pathlib import Path
from .. import runctx
from ..artifact_store import work_dir
from ..source_lines import split_source_lines
from ..services.errors import BusinessError
_L_RANGE = re.compile(r'L(\d+)(?:\s*[-–]\s*L?(\d+))?|第\s*(\d+)(?:\s*[-–—~～至]\s*(?:第\s*)?(\d+))?\s*行')


def _split_top(cell: str, seps: str, known: list[str]) -> list[str]:
    """实际来源文件名保持整名，其他位置只在括号深度 0 处分割。
    括号内「L52；后果见同文件 须知 20.1（L210）」是行文注释。
    """
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    names = _known_file_spans(cell, known)
    for index, ch in enumerate(cell):
        if any(start <= index < end for start, end, _ in names):
            buf.append(ch)
            continue
        if ch in '（([':
            depth += 1
        elif ch in '）)]':
            depth = max(0, depth - 1)
        if ch in seps and depth == 0:
            parts.append(''.join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append(''.join(buf))
    return parts

def _match_known_file(seg: str, known: list[str]) -> str | None:
    for start, end, source in _known_file_spans(seg, known):
        if start == 0 and (end == len(seg) or seg[end:end + 1] in (' ', '（', '(')):
            return source
    return None


def _known_file_spans(seg: str, known: list[str]) -> list[tuple[int, int, str | None]]:
    spans = []
    originals = set(known) - {''}
    candidates = [(name, None if any(other + '.md' == name for other in originals) else name) for name in originals]
    candidates.extend((name + '.md', name) for name in originals if name + '.md' not in originals)
    for name, source in sorted(candidates, key=lambda pair: len(pair[0]), reverse=True):
        if not name:
            continue
        for match in re.finditer(re.escape(name), seg):
            start, end = match.span()
            before, after = seg[start - 1:start] if start else '', seg[end:end + 1]
            if (before and re.match(r'[\w.-]', before)) or (after and re.match(r'[\w.-]', after) and not _L_RANGE.match(seg,end)):
                continue
            if not any(start < old_end and end > old_start for old_start, old_end, _ in spans):
                spans.append((start, end, source))
    return sorted(spans)


_FILENAME_END = re.compile(r'\.[A-Za-z][A-Za-z0-9]{1,7}(?=\s|[（(，,；;、/]|$)')


def _citation_events(seg: str, known: list[str]):
    spans = _known_file_spans(seg, known)
    events = [(start, 'file', name) for start, _, name in spans]
    for pattern, kind in ((re.compile(r'(?<!\w)同文件'), 'same'), (_FILENAME_END, 'unknown'), (_L_RANGE, 'line')):
        for match in pattern.finditer(seg):
            if not any(start <= match.start() < end for start, end, _ in spans):
                events.append((match.start(), kind, int(match.group(1) or match.group(3)) if kind == 'line' else None))
                if kind == 'line' and (match.group(2) or match.group(4)):
                    events.append((match.start() + 1, kind, int(match.group(2) or match.group(4))))
    return sorted(events), spans


def _citation_segment(seg: str, known: list[str], anchor: str | None, previous: str | None):
    events, spans = _citation_events(seg, known)
    pending = set()
    references = []
    ambiguous = False
    for _, kind, value in events:
        if kind == 'line':
            references.append((anchor, value))
            if anchor is None:
                previous = None
            pending.clear()
        else:
            next_source = value if kind == 'file' else previous if kind == 'same' else None
            pending.add(next_source)
            ambiguous |= len(pending - {None}) > 1
            anchor = next_source if len(pending) == 1 else None
            previous = anchor
    return references, anchor, previous, any(kind == 'unknown' for _, kind, _ in events), ambiguous, spans


def _expand_citation_cell(cell: str, known: list[str], table_anchor: dict) -> str:
    """登记表脱离原表前，按已确认来源和同表锚展开「同文件」及 / 继承。"""
    result = []
    for part in _split_top(cell.strip(), '；;', known):
        anchor = None
        for raw in _split_top(part, '/', known):
            seg = raw.strip()
            if not seg:
                continue
            previous = table_anchor['file']
            inherited = anchor
            _, anchor, previous, unknown, ambiguous, _ = _citation_segment(seg, known, anchor, previous)
            if unknown or ambiguous:
                anchor = None
                previous = None
            elif seg.startswith('同文件') and table_anchor['file']:
                seg = table_anchor['file'] + ' ' + seg[len('同文件'):].lstrip()
            elif not _match_known_file(seg, known) and inherited:
                seg = inherited + ' ' + seg
            table_anchor['file'] = previous
            result.append(seg)
    return '；'.join(result)


def citation_ranges(cell: str, known: list[str], table_anchor: dict):
    """Use the same segment inheritance and filename exclusions as validation."""
    known = list(known)
    from ..services.source_evidence import LINE_REFERENCE_TOKEN
    direct = list(re.finditer(LINE_REFERENCE_TOKEN, cell))
    if direct:
        result = []
        for match in direct:
            value = re.fullmatch(r'[dD](\d+)[lL](\d+)(?:\s*(?:[-–—~～]|至|到)\s*(?:[dD](\d+))?[lL]?(\d+))?', match[0])
            ordinal, lo, other, hi = value.groups()
            if int(ordinal) <= len(known) and (not other or other == ordinal):
                result.append((known[int(ordinal)-1], int(lo), int(hi or lo)))
        return result
    ranges = []
    cell = re.sub(r'https?://[^\s）)\]】>，。；;]+', '', cell)
    for part in _split_top(cell.strip(), '；;', known):
        anchor = None
        for raw in _split_top(part, '/', known):
            seg = raw.strip()
            if not seg:
                continue
            refs, anchor, previous, unknown, ambiguous, spans = _citation_segment(seg, known, anchor, table_anchor['file'])
            if unknown or ambiguous:
                raise ValueError('依据包含未知或歧义来源')
            table_anchor['file'] = previous
            index = 0
            for match in _L_RANGE.finditer(seg):
                if any(start <= match.start() < end for start, end, _ in spans):
                    continue
                source = refs[index][0]
                lo, hi = int(match[1] or match[3]), int(match[2] or match[4] or match[1] or match[3])
                index += 2 if match[2] or match[4] else 1
                if not source or lo < 1 or hi < lo:
                    raise ValueError('依据来源或行号区间无效')
                ranges.append((source, lo, hi))
    return ranges


def inline_citation_text(text: str, known: list[str]) -> str:
    """Keep source locators and omit preceding business-table row numbers."""
    spans = _known_file_spans(text, known)
    if not spans:
        return text
    first = spans[0][0]
    prefix = _L_RANGE.sub(lambda match: ' ' * len(match[0]) if match[3] else match[0], text[:first])
    return prefix + text[first:]


def validate_analysis() -> str:
    """检查当前任务已生成的 Markdown 文件及明确来源行号范围，不判定业务质量。"""
    try:
        ctx = runctx.current_run()
        task_id = ctx.task_id if ctx else None
        if not task_id:
            return '[校验失败] 缺少任务上下文：要点产物在当前任务的 work/analysis/ 下'
        from ..services import lots, lot_analysis
        if lots.metadata(task_id):
            result = lot_analysis.status(task_id)
            if not result['ok']:
                raise BusinessError(422, '本包解读未完成：' + '；'.join(result['issues']))
            return '[校验通过] 本包八份解读均绑定当前原文片段；业务完整性仍须阅读全文判定'
        wroot = work_dir(task_id)
        adir = wroot / 'analysis'
        if not adir.is_dir():
            return '[校验失败] work/analysis/ 不存在——请先按 tender-analysis 技能产出要点文档'
        files = sorted(adir.glob('*.md'))
        if not files:
            return '[校验失败] work/analysis/ 下没有 .md 产物'
        known: list[str] = []
        src_lines: dict[str, int] = {}
        sources_note = ''
        sources_path = wroot / 'parse' / 'sources.json'
        if sources_path.is_file():
            try:
                data = json.loads(sources_path.read_text(encoding='utf-8'))
                known = [data.get('main') or ''] + [s.get('file', '') for s in data.get('supplements', [])]
                known = [f for f in known if f]
                for fn in known:
                    md = wroot / 'parse' / fn / f'{fn}.md'
                    if md.is_file():
                        src_lines[fn] = len(split_source_lines(md.read_bytes().decode('utf-8', errors='replace')))
            except (json.JSONDecodeError, ValueError):
                sources_note = 'sources.json 无法解析：文件名集合与行号上限校验已跳过'
        else:
            sources_note = 'sources.json 不存在：文件名集合与行号上限校验已跳过'
        return validate_analysis_files(adir, known, src_lines, sources_note)
    except BusinessError:
        raise
    except Exception as e:
        return f'[校验失败] {type(e).__name__}: {e}'


def validate_analysis_files(adir: Path, known: list[str], src_lines: dict[str, int], sources_note: str = '') -> str:
    """Check document availability and report locatable citation problems without imposing a table schema."""
    files = sorted(adir.glob('*.md'))
    if not files:
        return '[校验失败] 没有招标要点产物'
    issues = []
    warnings = []
    for path in files:
        content = path.read_text(encoding='utf-8')
        if not content.strip():
            issues.append(f'{path.name} 内容为空')
            continue
        for lineno, line in enumerate(content.splitlines(), 1):
            spans = _known_file_spans(line, known)
            # Only bind a range when the source is unambiguous on this line.
            if len({name for _, _, name in spans}) != 1:
                continue
            name = spans[0][2]
            for match in _L_RANGE.finditer(line):
                for value in match.groups():
                    if value and name in src_lines and int(value) > src_lines[name]:
                        warnings.append(f'{path.name}:{lineno} 引用 {name} 的 L{value} 超出解析结果 {src_lines[name]} 行，请核对')
    if sources_note:
        warnings.append(sources_note)
    if issues:
        result = [f'[校验未通过] 共 {len(issues)} 处问题：', *(f'- {item}' for item in issues)]
    else:
        result = [f'[校验通过] {adir.name}/ 共 {len(files)} 份非空 Markdown；未验证业务内容或完整性']
    result.extend(f'⚠️ {warning}' for warning in warnings)
    return '\n'.join(result)
