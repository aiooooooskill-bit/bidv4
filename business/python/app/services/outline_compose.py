"""Build the directory compilation from positions the model points at.

The model only says where the tender lists the response file's parts and which
listed part each scoring item or extra material belongs under. Titles, order,
evidence and form templates are copied from the source here, so they cannot
drift from it.
"""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

from .. import artifact_store

_MARKER = re.compile(r'^\s*(?:[-*+]\s+|#{1,6}\s+)')
_CHECK = re.compile(r'^[【\[]\s*([√✓☑xX]?)\s*[】\]]\s*')
_TAIL = re.compile(r'(?:[（(][^（）()]*[）)]|[；;。，,、\s])+$')
_ANNEX = re.compile(r'附件\s*[一二三四五六七八九十百\d]+')
_QUOTES = '《》「」【】'
_LEAD_IN = re.compile(r'以下|如下|包括|组成')
_STYLES = (('paren-cn', r'[（(][一二三四五六七八九十]+[）)]'), ('paren-num', r'[（(]\d+[）)]'),
           ('cn', r'[一二三四五六七八九十]+[、.．]'), ('num-num', r'\d+[.．]\d+'), ('num', r'\d+[、.．)）]'),
           ('check', r'[【\[]'))


class Skeleton(BaseModel):
    volume: str = Field(min_length=1, description='该册名称，按原文对这份响应文件的称呼')
    source: int = Field(default=1, ge=1, description='来源编号，d1 填 1')
    start: int = Field(ge=1, description='组成清单第一项所在行号')
    end: int = Field(ge=1, description='组成清单最后一项所在行号')
    part: str = Field(default='', description='原文把该册分为几个部分并分别列清单时，填这段清单所属部分的名称；否则不填')


class ScorePlacement(BaseModel):
    score: str = Field(pattern=r'^S[1-9]\d*$', description='评分解读中的评分编号')
    under: str = Field(description='所属清单条目的标题')


class Material(BaseModel):
    title: str = Field(min_length=1, description='原文要求提交的材料名称')
    under: str = Field(description='所属清单条目的标题')
    kind: Literal['证明', '正文'] = Field(description='已有证照、合同、报表等填证明；需要撰写的填正文')
    source: int = Field(default=1, ge=1, description='来源编号，d1 填 1')
    start: int = Field(ge=1, description='提出该要求的原文起始行号')
    end: int = Field(ge=1, description='提出该要求的原文结束行号')


def clean_title(line):
    """A listed part's title: no list marker, numbering, trailing notes or punctuation."""
    from ..tools.directory_direct import strip_title_number
    text = _MARKER.sub('', line.replace('**', '')).strip()
    check = _CHECK.match(text)
    if check:
        if not check[1]:
            return ''
        text = text[check.end():]
    text = strip_title_number(text)
    if text.endswith(('：', ':')) and _LEAD_IN.search(text):
        return ''
    return _TAIL.sub('', text.rstrip('：:')).strip()


def _style(raw):
    """How a list line is numbered; a change of style inside one list marks a deeper level."""
    indent = len(raw) - len(raw.lstrip())
    text = _MARKER.sub('', raw).lstrip()
    return next((name for name, pattern in _STYLES if re.match(pattern, text)), 'plain'), indent


def _core(title):
    return title.strip(_QUOTES + ' ')


def _headings(text):
    from ..parse.outline import outline_with_lines

    def walk(nodes):
        for node in nodes:
            yield node
            yield from walk(node['children'])
    return list(walk(outline_with_lines(text)))


def _template(raw, title, headings, skip):
    """The form the tender itself points to: its cited annex, else a heading with the same title."""
    from ..tools.directory_direct import strip_title_number
    outside = [h for h in headings if not skip[0] <= h['start_line'] <= skip[1]]
    for label in _ANNEX.findall(raw):
        label = re.sub(r'\s', '', label)
        for heading in outside:
            if re.match(re.escape(label) + r'(?![一二三四五六七八九十百\d])', re.sub(r'\s', '', heading['标题'])):
                return heading['start_line'], heading['end_line']
    for heading in outside:
        name = re.sub(r'^附件\s*[一二三四五六七八九十百\d]*\s*[：:、.]?\s*', '', heading['标题'])
        if _core(clean_title(strip_title_number(name))) == _core(title) and heading['end_line'] > heading['start_line']:
            return heading['start_line'], heading['end_line']
    return None


def _ref(source, start, end=None):
    return f'd{source}L{start}' + (f'-L{end}' if end and end != start else '')


def compose(tid, session, skeleton, scores, materials):
    from ..tools.validate_analysis import citation_ranges
    from . import lot_analysis, outline_contract, outline_requirements

    # Tool arguments arrive as plain dictionaries after schema validation.
    skeleton = [Skeleton.model_validate(item) for item in skeleton]
    scores = [ScorePlacement.model_validate(item) for item in scores]
    materials = [Material.model_validate(item) for item in materials]
    sources = lot_analysis.sources(tid)
    names = list(sources)
    texts = [sources[name]['lines'] for name in names]

    def lines(source, *numbers):
        if source > len(texts):
            raise ValueError(f'来源编号 d{source} 不存在，本轮来源共 {len(texts)} 个')
        if any(number > len(texts[source - 1]) for number in numbers):
            raise ValueError(f'd{source} 共 {len(texts[source - 1])} 行，行号超出范围')
        return texts[source - 1]

    files, index, skipped = {}, {}, []
    for part in skeleton:
        if part.end < part.start:
            raise ValueError('清单末行不能早于首行')
        text = lines(part.source, part.start, part.end)
        headings = _headings('\n'.join(text))
        file = files.setdefault(part.volume.strip(), {'evidence': [], 'items': []})
        file['evidence'].append(_ref(part.source, part.start, part.end))
        top = file['items']
        if part.part.strip():
            name = part.part.strip()
            group = next((item for item in file['items'] if item['kind'] == '部分' and item['title'] == name), None)
            if not group:
                group = {'kind': '部分', 'title': name, 'evidence': [], 'children': []}
                file['items'].append(group)
                index.setdefault(name, group)
            group['evidence'].append(_ref(part.source, part.start, part.end))
            top = group['children']
        styles, owner = [], None
        for number in range(part.start, part.end + 1):
            raw = text[number - 1]
            title = clean_title(raw)
            if not title or title in index:
                if raw.strip():
                    skipped.append(f'L{number} {raw.strip()[:40]}')
                continue
            item = {'kind': '正文', 'title': title, 'evidence': [_ref(part.source, number)],
                    'ordered_at': _ref(part.source, number), 'children': []}
            if title == '封面':
                item['kind'] = '封面'
            elif title == '目录':
                item['kind'] = '目录页'
            else:
                found = _template(raw, title, headings, (part.start, part.end))
                if found:
                    item.update(kind='格式件', template=[_ref(part.source, *found)])
                index[title] = item
            style = _style(raw)
            if style not in styles:
                styles.append(style)
            if styles.index(style) and owner:
                owner.pop('template', None)
                owner['kind'] = '部分' if top is file['items'] else '章节'
                owner['children'].append(item)
            else:
                top.append(item)
                owner = item if item['kind'] not in ('封面', '目录页') else None
    if not index:
        raise ValueError('所给行范围内没有可用的清单条目，请回读原文确认组成清单所在行')

    def parent(name):
        cleaned = clean_title(name) or name.strip()
        if cleaned in index:
            return index[cleaned]
        close = [item for title, item in index.items() if _core(cleaned) and _core(cleaned) in title]
        return close[0] if len(close) == 1 else None

    def attach(owner, child):
        owner.pop('template', None)
        if owner['kind'] != '部分':
            owner['kind'] = '章节'
        owner['children'].append(child)

    groups = {}

    def attach_score(owner, row, child):
        """Scores of one major item under the same parent stay together under that major item."""
        major = row['评分大项']
        peers = groups.setdefault((id(owner), major), [])
        peers.append(child)
        if major in ('', '—') or len(peers) == 1:
            attach(owner, child)
        elif len(peers) == 2:
            first = peers[0]
            position = owner['children'].index(first)
            owner['children'][position] = {'kind': '章节', 'title': clean_title(major) or major, 'applies': '评分',
                                           'evidence': first['evidence'] + child['evidence'], 'children': [first, child]}
            groups[(id(owner), major, 'node')] = owner['children'][position]
        else:
            node = groups[(id(owner), major, 'node')]
            node['children'].append(child)
            node['evidence'] += child['evidence']

    evaluation = (artifact_store.work_dir(tid) / 'analysis/evaluation.md').read_text(encoding='utf-8')
    rows = {row['评分编号']: row for row in outline_requirements._scores(evaluation)}
    placed, unplaced = set(), []
    first_file = next(iter(files.values()))
    for item in scores:
        row = rows.get(item.score)
        if not row:
            unplaced.append({'score': item.score, 'reason': '评分解读中没有这个编号'})
            continue
        if item.score in placed or row['落实方式'] == '计算':
            continue
        evidence = [_ref(names.index(name) + 1, start, end)
                    for name, start, end in citation_ranges(row['依据'], names, {'file': None})]
        title = clean_title(row['评分项']) or row['评分项']
        if row['落实方式'] == '现场':
            first_file['items'].append({'kind': '现场', 'title': title, 'evidence': evidence,
                                        'applies': '评分', 'scores': [item.score]})
            placed.add(item.score)
            continue
        owner = parent(item.under)
        if not owner:
            unplaced.append({'score': item.score, '评分项': row['评分项'], 'reason': '所属条目不在清单内'})
            continue
        if owner['kind'] == '格式件':
            # The tender's own form is where this score is answered.
            owner.setdefault('scores', []).append(item.score)
            owner['note'] = '、'.join(owner['scores']) + ' 在本表内分别响应'
        else:
            attach_score(owner, row, {'kind': '正文' if row['落实方式'] == '成文' else '证明', 'title': title,
                                      'evidence': evidence, 'applies': '评分', 'scores': [item.score]})
        placed.add(item.score)
    missing = [{'score': key, '评分项': row['评分项']} for key, row in rows.items()
               if row['落实方式'] != '计算' and key not in placed and all(u.get('score') != key for u in unplaced)]

    for item in materials:
        lines(item.source, item.start, item.end)
        owner = parent(item.under)
        title = clean_title(item.title) or item.title.strip()
        if not owner or owner['kind'] == '格式件':
            unplaced.append({'material': title, 'reason': '所属条目不在清单内或已是原格式表单'})
        elif all(child['title'] != title for child in owner['children']):
            attach(owner, {'kind': item.kind, 'title': title,
                           'evidence': [_ref(item.source, item.start, item.end)]})

    placeable = list(index)
    if unplaced or missing:
        return {'ok': False, 'saved': False, 'unplaced': unplaced, 'missing_scores': missing,
                'placeable_under': placeable,
                'next': '目录尚未保存。按 placeable_under 中的标题补全归属后，带上完整的 skeleton、scores、materials 重新调用'}
    compilation = {'title': '投标编排', 'files': [
        {'title': name, 'evidence': file['evidence'], 'order': None, 'items': file['items']}
        for name, file in files.items() if file['items']]}
    result = outline_contract.submit(tid, session, compilation)
    value = outline_contract._load(tid)
    draft = outline_requirements.scaffold(outline_requirements.compilation_rows(tid, value['compilation']))
    outline = [re.sub(r'\s*::.*$', '', line) for line in draft.splitlines() if line.strip() and line != '## 目录']
    return {**result, 'saved': True, 'outline': outline, 'skipped_lines': skipped,
            'next': '目录编排已保存并通过校验。核对 outline 后调用 assemble_tender 发布'}
