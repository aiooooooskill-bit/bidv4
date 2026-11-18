"""Render the directory model's evidence-backed compilation."""
from __future__ import annotations

from collections import Counter
import re
import unicodedata
from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from ..markdown import list_items, markdown_text
from ..tools.analysis_report import Strict
from ..tools.directory_direct import strip_title_number
from . import lot_analysis, outline_reconciliation, outline_requirements, source_evidence
from .errors import BusinessError

Reference = Annotated[str, StringConstraints(pattern='^' + source_evidence.LINE_REFERENCE + '$')]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, pattern=r'^[^\r\n]+$')]


class FormatItem(Strict):
    kind: Literal['部分', '章节', '封面', '目录页', '正文', '格式件', '证明', '财报', '现场']
    title: Title
    evidence: list[Reference] = Field(min_length=1)
    children: list[FormatItem] = Field(default_factory=list, description='部分或章节下的材料，按目录顺序排列。')
    ordered_at: str | None = Field(default=None, pattern=r'^d[1-9]\d*L[1-9]\d*$', description='原文明示同级标题及顺序时填写该标题所在单行。title 使用该行的原文标题。')
    applies: Literal['必交', '有条件', '评分', '可选'] = '必交'
    scores: list[Annotated[str, StringConstraints(pattern=r'^S[1-9]\d*$')]] = Field(default_factory=list)
    years: list[Annotated[int, Field(ge=1900, le=2099)]] | Literal['待确认'] = Field(default_factory=list)
    template: list[Reference] = Field(default_factory=list, description='原表样从标题到最后一行的全部原文区间。由程序生成模板行。')
    note: str = ''
    obligations: list[outline_reconciliation.ID] = Field(default_factory=list)


class FormatFile(Strict):
    title: Title
    evidence: list[Reference] = Field(min_length=1)
    order: Annotated[str, StringConstraints(pattern=r'^d[1-9]\d*L[1-9]\d*-L[1-9]\d*$')] | None = Field(
        description='原文明确给出完整一级目录清单时，填写从第一个标题到最后一个标题的原文范围。没有这种清单则填 null。')
    obligations: list[outline_reconciliation.ID] = Field(default_factory=list)
    items: list[FormatItem] = Field(min_length=1, description='该册的一级标题，按招标原文顺序排列。')


class FormatCompilation(Strict):
    title: Title
    files: list[FormatFile] = Field(min_length=1)
    notes: str = ''


_TITLE_QUOTES = str.maketrans({'“': '"', '”': '"', '‘': "'", '’': "'"})
_TITLE_END = r'（(《》」】：:；;。'


def _fold_width(text):
    """Fold width variants and quotes only; other compatibility characters can identify different forms."""
    folded = ''.join(unicodedata.normalize('NFKC', char)
                     if unicodedata.decomposition(char).startswith(('<wide>', '<narrow>')) else char
                     for char in text.translate(_TITLE_QUOTES))
    return unicodedata.normalize('NFC', folded)


def _comparison_title(text):
    """Compare source and model text after folding width and quotes and dropping spaces; the source is never
    rewritten. Spaces are not a title boundary: tender titles such as 「附件十六  无利益冲突……」 contain them."""
    return ''.join(_fold_width(text).split())


_fold = _comparison_title


def _heading_texts(raw):
    from markdown_it.rules_block.table import escapedSplit

    cells = escapedSplit(raw) if raw.lstrip().startswith('|') else [raw]
    for cell in cells:
        literal = markdown_text(re.sub(r'^\s*(?:[-+*]|#{1,6})\s+', '', cell)).strip()
        # A ticked checklist entry is titled by the text after its box.
        literal = re.sub(r'^[【\[]\s*[√✓☑xX]\s*[】\]]\s*', '', literal)
        unnumbered = strip_title_number(literal)
        form = re.sub(r'^格式[一二三四五六七八九十百\d]+[、.：:]?\s+', '', unnumbered)
        for text in (literal, unnumbered, form):
            for candidate in (text, text.lstrip('《「【')):
                yield candidate


def _matches_heading(title, raw):
    title = _fold(title)
    if not title:
        return False
    for candidate in map(_fold, _heading_texts(raw)):
        if candidate.startswith(title):
            tail = candidate[len(title):]
            if not tail or re.match(f'[{_TITLE_END}]', tail):
                return True
    return False


def _letters(text):
    return re.sub(r'[^\w㐀-鿿]', '', text)


def _unnumbered_texts(raw):
    """Outline titles drop the list's own numbering, so only number-free readings of the cell count."""
    return [text for text in _heading_texts(raw) if strip_title_number(text) == text]


def _name_end(candidate, title):
    """Where the source text ends once it has spelled out the title, skipping the spaces the title may omit."""
    count = 0
    for index, char in enumerate(candidate):
        if count == len(title):
            return index
        if char.isspace():
            continue
        if char != title[count]:
            return None
        count += 1
    return len(candidate) if count == len(title) else None


def title_covered(title, requirement, raw):
    """The title is the whole source name, ending where the source itself breaks off (a space, bracket or colon);
    whatever the source cell says after it must appear in the requirement."""
    title, rest = _fold(title), _letters(_fold(requirement))
    if not title:
        return False
    for text in _unnumbered_texts(raw):
        candidate = re.sub(r'\s+', ' ', _fold_width(text)).strip()
        end = _name_end(candidate, title)
        if end is None:
            continue
        tail = candidate[end:]
        if (not tail or tail[0].isspace() or tail[0] in _TITLE_END) and _letters(_fold(tail)) in rest:
            return True
    return False


def heading_candidates(raw):
    """Names the source line itself offers, cut at its first space or at its first bracket or colon, for error replies."""
    found = []
    for candidate in _unnumbered_texts(raw):
        head = re.split(f'[{_TITLE_END}]', candidate, maxsplit=1)[0].strip()
        for title in (head.split()[0] if head.split() else '', re.sub(r'\s+', ' ', head)):
            if title and not re.fullmatch(r'[\d/\-—.、]+', title) and title not in found:
                found.append(title)
    return found


def report(tid, submission):
    plan = FormatCompilation.model_validate(submission)
    sources = list(lot_analysis.sources(tid).values())
    columns = outline_requirements.COLUMNS[:-1] + (outline_requirements.SOURCE_HEADING,
        outline_reconciliation.COLUMN, outline_reconciliation.ANCHOR_COLUMN)
    rows, errors = [], []
    counts = Counter()
    source_order = {}
    prefixes = {'部分': 'P', '现场': 'D'}

    def add(item, location, parent_path):
        label = f'「{parent_path} / {item.title}」'
        prefix = prefixes.get(item.kind, 'R')
        counts[prefix] += 1
        key = f'{prefix}{counts[prefix]}'

        evidence = list(item.evidence)
        if item.ordered_at:
            source, line = map(int, re.fullmatch(r'd(\d+)L(\d+)', item.ordered_at).groups())
            if (source > len(sources) or line > len(sources[source - 1]['lines'])
                    or not _matches_heading(item.title, sources[source - 1]['lines'][line - 1])):
                errors.append(f'{label}的标题未逐字出现在 {item.ordered_at}，请回读该行并保留原文标题')
            group = (location, source)
            if group in source_order and line <= source_order[group][0]:
                errors.append(f'{label}须按原文行序排在「{source_order[group][1]}」之前')
            source_order[group] = (line, item.title)
            evidence.append(item.ordered_at)

        kind, title = item.kind, item.title
        if kind == '封面':
            kind, title = ('格式件' if item.template else '正文'), '封面'
        elif kind == '目录页':
            title = '目录'
        if item.template and kind not in ('格式件', '财报'):
            errors.append(f'{label}的 template 只用于原文格式件、财报或有原格式的封面')
        if item.children and kind not in ('部分', '章节'):
            errors.append(f'{label}是{kind}，不能含 children。需要保留子项时使用章节')
        years = item.years if isinstance(item.years, str) else '、'.join(map(str, item.years))
        cells = [key, kind, title, '—' if kind == '现场' else location, item.applies, years or '—',
                 '、'.join(item.scores) or '—', item.note or '—', '是' if item.ordered_at else '—',
                 '、'.join(item.obligations) or '—', f'{source}:{line}' if item.ordered_at else '—']
        rows.append({'cells': [cell.replace('|', r'\|') for cell in cells],
                     'evidence_ids': list(dict.fromkeys(evidence))})
        if item.template:
            counts['T'] += 1
            rows.append({'cells': [f'T{counts["T"]}', '模板', title.replace('|', r'\|') + '原格式', key,
                                  item.applies, '—', '—', '—', '—', '—', '—'],
                         'evidence_ids': list(dict.fromkeys(item.template))})
        for child in item.children:
            add(child, key, parent_path + ' / ' + item.title)

    for index, file in enumerate(plan.files, 1):
        key = f'F{index}'
        if file.order:
            source, first, last = map(int, re.fullmatch(r'd(\d+)L(\d+)-L(\d+)', file.order).groups())
            if source > len(sources) or not first <= last <= len(sources[source - 1]['lines']):
                errors.append(f'「{file.title}」的原文目录范围 {file.order} 无效')
            else:
                raw = sources[source - 1]['lines'][first - 1:last]
                entries = list_items('\n'.join(raw))
                if entries:
                    depth = min(entry.depth for entry in entries)
                    top_level = [entry for entry in entries if entry.depth == depth]
                    if top_level[0].line != 1 or top_level[-1].end_line != len(raw):
                        errors.append(f'「{file.title}」的 order={file.order} 须从原文清单第一项到最后一项。'
                                      '只有招标原文要求单独成文的文件才放入 files。附件中的表样挂到对应材料的 template')
                    else:
                        expected = [f'd{source}L{first + entry.line - 1}' for entry in top_level]
                        if [item.ordered_at for item in file.items if item.kind != '现场'] != expected:
                            errors.append(f'「{file.title}」的一级 items 须逐项绑定原文目录行：' + '、'.join(expected)
                                          + '。新增材料归已有标题的 children')
        rows.append({'cells': [key, '文件', file.title.replace('|', r'\|'), '—', '必交', '—', '—', '—', '—',
                               '、'.join(file.obligations) or '—', '—'],
                     'evidence_ids': list(dict.fromkeys([*file.evidence, *([file.order] if file.order else [])]))})
        for item in file.items:
            add(item, key, file.title)

    if errors:
        raise BusinessError(422, '\n'.join(errors))
    return {'title': plan.title, 'notes': plan.notes,
            'tables': [{'heading': '投标编排表', 'columns': list(columns), 'rows': rows}]}
