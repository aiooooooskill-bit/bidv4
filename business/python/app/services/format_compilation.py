"""Render the directory model's evidence-backed compilation."""
from __future__ import annotations

from collections import Counter
import re
from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from ..tools.analysis_report import Strict
from . import outline_reconciliation, outline_requirements

Reference = str
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, pattern=r'^[^\r\n]+$')]


class FormatItem(Strict):
    kind: Literal['部分', '章节', '封面', '目录页', '正文', '格式件', '证明', '财报', '现场']
    title: Title
    evidence: list[Reference] = Field(default_factory=list)
    children: list[FormatItem] = Field(default_factory=list, description='部分或章节下的材料，按目录顺序排列。')
    ordered_at: str | None = Field(default=None, description='原文明示同级标题及顺序时填写该标题所在单行。title 使用该行的原文标题。')
    applies: Literal['必交', '有条件', '评分', '可选', '不适用'] = '必交'
    scores: list[Annotated[str, StringConstraints(pattern=r'^S[1-9]\d*$')]] = Field(default_factory=list)
    years: list[Annotated[int, Field(ge=1900, le=2099)]] | Literal['待确认'] = Field(default_factory=list)
    template: list[Reference] = Field(default_factory=list, description='原表样从标题到最后一行的全部原文区间。由程序生成模板行。')
    note: str = ''
    obligations: list[outline_reconciliation.ID] = Field(default_factory=list)


class FormatFile(Strict):
    title: Title
    evidence: list[Reference] = Field(default_factory=list)
    order: Annotated[str, StringConstraints(pattern=r'^d[1-9]\d*L[1-9]\d*-L[1-9]\d*$')] | None = Field(
        description='原文明确给出完整一级目录清单时，填写从第一个标题到最后一个标题的原文范围。没有这种清单则填 null。')
    obligations: list[outline_reconciliation.ID] = Field(default_factory=list)
    items: list[FormatItem] = Field(default_factory=list, description='该册的一级标题，按模型判断的顺序排列。')


class FormatCompilation(Strict):
    title: Title
    files: list[FormatFile] = Field(min_length=1)
    notes: str = ''


def report(tid, submission):
    plan = FormatCompilation.model_validate(submission)
    columns = outline_requirements.COLUMNS[:-1] + (outline_requirements.SOURCE_HEADING,
        outline_reconciliation.COLUMN, outline_reconciliation.ANCHOR_COLUMN)
    rows = []
    counts = Counter()
    prefixes = {'部分': 'P', '现场': 'D'}

    def add(item, location, parent_path):
        prefix = prefixes.get(item.kind, 'R')
        counts[prefix] += 1
        key = f'{prefix}{counts[prefix]}'

        evidence = list(item.evidence)
        source = line = None
        if item.ordered_at:
            match=re.fullmatch(r'd(\d+)L(\d+)',item.ordered_at)
            if match:
                source,line=map(int,match.groups())
            evidence.append(item.ordered_at)

        kind, title = item.kind, item.title
        if kind == '封面':
            kind, title = ('格式件' if item.template else '正文'), '封面'
        elif kind == '目录页':
            title = '目录'
        if item.children and kind not in ('部分', '章节'):
            kind = '章节'
        years = item.years if isinstance(item.years, str) else '、'.join(map(str, item.years))
        cells = [key, kind, title, '—' if kind == '现场' else location, item.applies, years or '—',
                 '、'.join(item.scores) or '—', item.note or '—', '是' if item.ordered_at else '—',
                 '、'.join(item.obligations) or '—', f'{source}:{line}' if source is not None else '—']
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
        rows.append({'cells': [key, '文件', file.title.replace('|', r'\|'), '—', '必交', '—', '—', '—', '—',
                               '、'.join(file.obligations) or '—', '—'],
                     'evidence_ids': list(dict.fromkeys([*file.evidence, *([file.order] if file.order else [])]))})
        for item in file.items:
            add(item, key, file.title)

    return {'title': plan.title, 'notes': plan.notes,
            'tables': [{'heading': '投标编排表', 'columns': list(columns), 'rows': rows}]}
