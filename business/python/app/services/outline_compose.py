"""Compile source-ordered directory entries and evidence-backed business chapters."""
from __future__ import annotations

import re
from copy import deepcopy
from typing import Literal

from pydantic import BaseModel, Field

from .. import artifact_store
from .outline_reconciliation import (
    ID, reference_ids,
)

_MARKER = re.compile(r'^\s*(?:[-*+]\s+|#{1,6}\s+)')
_CHECK = re.compile(r'^[【\[]\s*([√✓☑xX]?)\s*[】\]]\s*')
_TAIL = re.compile(r'(?:[（(][^（）()]*[）)]|[；;。，,、\s])+$')
_LEAD_IN = re.compile(r'以下|如下|包括|组成')



class ScorePlacement(BaseModel):
    score: str = Field(pattern=r'^S[1-9]\d*$', description='评分解读中的评分编号')
    under: list[str] = Field(description='所属业务父章完整路径，从册名逐级填写；可指向 materials 新建节点，不能只填标题。现场评分留空数组。')
    title: str = Field(default='', description='简短的业务标题，保留响应主题，分值及评分细则放在概述')
    overview: str = Field(default='', description='一句话说明本章要响应的内容或证明要求')


class Material(BaseModel):
    title: str = Field(min_length=1, description='原文要求提交的材料名称')
    under: list[str] = Field(min_length=1, description='父节点的完整路径数组，从实际文件名开始逐级填写，例如 ["商务文件", "资格证明文件"]。直接放入文件时只填 ["商务文件"]；不用单个父章名称，不另套响应文件总节点。')
    kind: Literal['章节', '证明', '正文', '格式件'] = Field(description='业务父章填章节；已有证照和合同填证明；原格式件由台账绑定')
    source: int = Field(default=1, ge=1, description='来源编号，d1 填 1')
    start: int = Field(ge=1, description='提出该要求的原文起始行号；格式件填该格式标题所在行号')
    end: int = Field(ge=1, description='提出该要求的原文结束行号；格式件填该格式最后一行（含签署栏和填写说明）的行号')
    overview: str = Field(default='', description='一句话说明本节点交付内容及必要条件')


class ChapterNote(BaseModel):
    path: list[str] = Field(min_length=1, description='完整路径，整册说明只写册名，章节说明从册名开始逐层填写')
    overview: str = Field(min_length=1, max_length=160, description='说明本章应交付什么，简述适用条件或待核验事项')


class ObligationPlacement(BaseModel):
    obligation: ID
    path: list[str] = Field(min_length=1, description='绑定已创建节点的实际完整路径。新节点先在 materials 明确创建；绑定失败不自动补建。第一项为实际册名，随后逐级使用完整标题，保留括号和冒号内容。绑定整册时仅填册名。')
    source_path: list[str] | None = Field(default=None, min_length=2, description='模型确认是同一份实际材料、需要移动或融合已有节点时，填写该已有节点的完整来源路径。程序移到path；path已有节点时显式融合两者并保留子项和依据。不移动或融合时留空；不同包件/主体的同名材料不据名称合并。')


def clean_title(line):
    """Shorten a derived score heading, never a model-declared directory identity."""
    from ..tools.directory_direct import strip_title_number
    text = _MARKER.sub('', line.replace('**', '')).strip()
    check = _CHECK.match(text)
    if check:
        if not check[1]:
            return ''
        text = text[check.end():]
    text = strip_title_number(text)
    text = re.sub(r'^格式[一二三四五六七八九十百\d]+[、.：:]?\s+', '', text)
    if text.endswith(('：', ':')) and _LEAD_IN.search(text):
        return ''
    # A sentence describing what the file consists of is not itself an entry.
    if re.search(r'由.{2,40}组成', text):
        return ''
    head = re.split('[：:]', text, maxsplit=1)[0].strip()
    if len(head) >= 2 and head not in ('其他', '其它'):
        text = head
    return _TAIL.sub('', text.rstrip('：:')).strip()


def score_title(text):
    # Scoring explanations often contain sentence delimiters inside parentheses.
    text = re.sub(r'[（(].*$', '', text).strip() or text
    topic = re.split(r'[。；]|[，,]\s*(?=(?:全部|完全|同时|每|最高|最低|满足|不满足|满分|共计|提供).*(?:得|扣|分))', text, maxsplit=1)[0]
    return clean_title(topic) or topic.strip()


def _ref(source, start, end=None):
    return f'd{source}L{start}' + (f'-L{end}' if end and end != start else '')


def _fused(target, origin):
    """Apply an explicit model-directed fusion without losing either node's associations."""
    result = deepcopy(target)
    for field in ('evidence', 'template', 'scores', 'obligations'):
        if target.get(field) or origin.get(field):
            result[field] = list(dict.fromkeys([*target.get(field, []), *origin.get(field, [])]))
    result['note'] = '；'.join(dict.fromkeys(filter(None, (target.get('note'), origin.get('note')))))
    if target.get('applies') and origin.get('applies') and target['applies'] != origin['applies']:
        raise ValueError('两个节点的适用状态不同，请模型明确保留的状态后再融合')
    if origin.get('applies') and not result.get('applies'):
        result['applies'] = origin['applies']
    if origin.get('ordered_at') and not result.get('ordered_at'):
        result['ordered_at'] = origin['ordered_at']
    children = result.setdefault('children', [])
    for child in origin.get('children', []):
        matches = [item for item in children if item['title'] == child['title']]
        if any(item == child for item in matches):
            continue
        if matches:
            raise ValueError('同名子项内容或来源不同，请模型先明确子项取舍：' + child['title'])
        children.append(deepcopy(child))
    if children:
        result['kind'] = '章节'
    return result


def compose(tid, session, scores, materials, obligations=(), notes=()):
    from . import lot_analysis, outline_contract, outline_requirements

    # Tool arguments arrive as plain dictionaries after schema validation.
    scores = [ScorePlacement.model_validate(item) for item in scores]
    materials = [Material.model_validate(item) for item in materials]
    obligations = [ObligationPlacement.model_validate(item) for item in obligations]
    notes = [ChapterNote.model_validate(item) for item in notes]
    saved = outline_contract._load(tid)
    deliverables = saved.get('deliverables')
    if deliverables is None:
        raise ValueError('请先调用 write_source_deliverables 登记原文交付项')
    sources = lot_analysis.sources(tid)
    names = list(sources)

    files = {}
    from .outline_reconciliation import source_ranges
    for row in saved['structure']:
        path = row['path']
        file = files.setdefault(path[0], {'evidence': [], 'items': []})
        if len(path) == 1:
            file['evidence'] = list(dict.fromkeys([*file['evidence'], *row['evidence']]))
            continue
        owner = file
        for depth, title in enumerate(path[1:], 1):
            children = owner.get('items', owner.get('children', []))
            node = next((child for child in children if child['title'] == title), None)
            if node is None:
                node = {'kind': {'封面': '封面', '目录': '目录页', '目录页': '目录页'}.get(title, '正文'),
                        'title': title, 'evidence': [], 'children': []}
                children.append(node)
            if 'kind' in owner:
                owner['kind'] = '章节'
            if depth == len(path) - 1:
                node['evidence'] = list(dict.fromkeys([*node['evidence'], *row['evidence']]))
                refs = [ref for raw in row['evidence'] for ref in source_ranges(raw, names, sources)]
                anchor = _ref(names.index(refs[0][0]) + 1, refs[0][1]) if refs else None
                node['ordered_at'] = anchor
            owner = node

    declared = {item.obligation for item in obligations}

    def attach(owner, child):
        if 'items' in owner:
            owner['items'].append(child)
            return
        if owner['kind'] != '部分':
            owner['kind'] = '章节'
        owner['children'].append(child)

    if not files:
        files['响应文件'] = {'evidence': [], 'items': []}

    def locate(path):
        node = files.get(path[0])
        for title in path[1:]:
            if not node:
                break
            matches = [child for child in node.get('items', node.get('children', [])) if child['title'] == title]
            node = matches[0] if len(matches) == 1 else None
        return node

    unplaced, file_notes = [], []

    def supplement(node, item, reference):
        node['evidence'] = list(dict.fromkeys([*node['evidence'], reference]))
        if 'items' in node:
            if item.overview:
                file_notes.append(f'{item.title}：{item.overview}')
            return
        node['kind'] = '章节' if node['children'] else item.kind
        if item.overview:
            node['note'] = '；'.join(dict.fromkeys(filter(None, (node.get('note'), item.overview))))

    for item in materials:
        owner = locate(item.under)
        title = item.title.strip()
        if owner and (owner.get('title') or item.under[-1]) == title:
            supplement(owner, item, _ref(item.source, item.start, item.end))
        elif not owner:
            unplaced.append({'material': title, 'path': item.under, 'reason': '父节点完整路径不存在或不唯一；请按实际文件与目录逐级填写'})
        else:
            reference = _ref(item.source, item.start, item.end)
            matches = [child for child in owner.get('items', owner.get('children', [])) if child['title'] == title]
            if len(matches) > 1:
                unplaced.append({'material': title, 'reason': '同级同名条目不唯一，请用要求编号和完整路径绑定'})
                continue
            if matches:
                supplement(matches[0], item, reference)
                continue
            child = {'kind': item.kind, 'title': title, 'evidence': [reference], 'children': [],
                     'note': item.overview}
            attach(owner, child)

    invalid_moves = set()
    for item in obligations:
        if not item.source_path or item.obligation not in deliverables:
            continue
        origin = locate(item.source_path)
        target = locate(item.path)
        if origin is target and origin is not None:
            continue
        owner = locate(item.path[:-1]) if len(item.path) > 1 else None
        if (origin is None or owner is None or
                item.path[:len(item.source_path)] == item.source_path):
            invalid_moves.add(id(item))
            unplaced.append({'obligation': item.obligation, 'source_path': item.source_path,
                             'path': item.path, 'reason': '移动或融合的来源/目标路径无效，或目标位于来源节点内部'})
            continue
        if target is not None:
            try:
                fused = _fused(target, origin)
            except ValueError as error:
                invalid_moves.add(id(item))
                unplaced.append({'obligation': item.obligation, 'source_path': item.source_path,
                                 'path': item.path, 'reason': str(error)})
                continue
            target.clear()
            target.update(fused)
        else:
            origin['title'] = item.path[-1]
            attach(owner, origin)
        previous = locate(item.source_path[:-1])
        previous.get('items', previous.get('children', [])).remove(origin)

        # Other explicitly declared bindings may still use the node's former path.
        for placement in obligations:
            if placement.path[:len(item.source_path)] == item.source_path:
                placement.path = [*item.path, *placement.path[len(item.source_path):]]
        for score in scores:
            if score.under[:len(item.source_path)] == item.source_path:
                score.under = [*item.path, *score.under[len(item.source_path):]]

    for item in obligations:
        if id(item) in invalid_moves:
            continue
        entry = deliverables.get(item.obligation)
        if (not entry or entry['state'] == '不适用' or
                entry['state'] == '可选' and item.obligation not in declared or
                entry['kind'] not in ('正文', '证明', '格式件')):
            continue
        target = locate(item.path)
        if target and len(item.path) > 1 and not target.get('children'):
            target['kind'] = entry['kind']
            if entry['template']:
                target['template'] = list(dict.fromkeys([*target.get('template', []), *reference_ids(names, entry['template'])]))

    groups = {}

    def attach_score(owner, row, child):
        """Scores of one major item under the same parent stay together under that major item."""
        major = row['评分大项']
        peers = groups.setdefault((id(owner), major), [])
        peers.append(child)
        if major in ('', '—', owner['title']) or len(peers) == 1:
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
    placed = set()
    form_paths = {tuple(item.path) for item in obligations if deliverables.get(item.obligation, {}).get('template')}

    def bound_forms(items, prefix):
        for node in items:
            path = (*prefix, node['title'])
            if path in form_paths:
                yield id(node)
            yield from bound_forms(node.get('children', []), path)

    form_nodes = {key for name, file in files.items() for key in bound_forms(file['items'], (name,))}
    first_file = next(iter(files.values()))
    listed = {item.score for item in scores}
    # On-site scores have no chapter to choose; they are registered without being asked for.
    scores = [*scores, *(ScorePlacement(score=key, under=[]) for key, row in rows.items()
                         if row['落实方式'] == '现场' and key not in listed)]
    for item in scores:
        row = rows.get(item.score)
        if not row:
            unplaced.append({'score': item.score, 'reason': '评分解读中没有这个编号'})
            continue
        if item.score in placed or row['落实方式'] == '计算':
            continue
        from .outline_reconciliation import source_ranges
        cited = source_ranges(row['依据'], names, sources)
        evidence = [_ref(names.index(name) + 1, start, end) for name, start, end in cited]
        title = item.title.strip() or score_title(row['评分项'])
        if row['落实方式'] == '现场':
            first_file['items'].append({'kind': '现场', 'title': title, 'evidence': evidence,
                                        'applies': '评分', 'scores': [item.score]})
            placed.add(item.score)
            continue
        owner = locate(item.under) if item.under else None
        if not owner or 'kind' not in owner:
            unplaced.append({'score': item.score, '评分项': row['评分项'], 'reason': '请使用实际业务章节作为评分父章'})
            continue
        if owner['kind'] == '格式件' or id(owner) in form_nodes:
            # The tender's own form is where this score is answered.
            owner.setdefault('scores', []).append(item.score)
            owner.setdefault('score_notes', []).append(f'{item.score} {item.overview or row["评分项"]}')
            owner['note'] = '；'.join(dict.fromkeys(owner['score_notes']))
        else:
            child = {'kind': '正文' if row['落实方式'] == '成文' else '证明', 'title': title,
                     'evidence': evidence, 'applies': '评分', 'scores': [item.score], 'children': [],
                     'note': item.overview or row['评分项']}
            same = [node for node in owner['children'] if node['title'] == title and node['kind'] == child['kind']]
            if len(same) == 1:
                same[0].setdefault('scores', []).append(item.score)
                same[0]['evidence'].extend(evidence)
                same[0]['note'] = child['note']
            else:
                attach_score(owner, row, child)
        placed.add(item.score)
    missing = [{'score': key, '评分项': row['评分项']} for key, row in rows.items()
               if row['落实方式'] != '计算' and key not in placed and all(u.get('score') != key for u in unplaced)]

    compilation = {'title': '投标编排', 'files': [
        {'title': name, 'evidence': file['evidence'], 'order': None, 'items': file['items']}
        for name, file in files.items()]}

    targets = {}
    def register_target(node, path):
        targets.setdefault(path, []).append(node)
        for child in node.get('items', node.get('children', [])):
            register_target(child, (*path, child['title']))

    for file in compilation['files']:
        register_target(file, (file['title'],))
    arguments = {'scores': [item.model_dump() for item in scores],
                 'materials': [item.model_dump() for item in materials],
                 'obligations': [item.model_dump() for item in obligations], 'notes': [item.model_dump() for item in notes]}
    bound = set()
    for item in obligations:
        if id(item) in invalid_moves:
            continue
        matches = targets.get(tuple(item.path), [])
        entry = deliverables.get(item.obligation)
        binding = (item.obligation, tuple(item.path))
        if binding in bound:
            continue
        if not entry or len(matches) != 1:
            issue = f'{item.obligation} 的交付项或目录路径无效、重复或不唯一：' + ' / '.join(item.path)
            unplaced.append({'obligation': item.obligation, 'reason': issue})
            continue
        bound.add(binding)
        node = matches[0]
        node['obligations'] = list(dict.fromkeys([*node.get('obligations', []), item.obligation]))
        node['evidence'].extend(reference_ids(names, entry['evidence']))
        if 'kind' in node:
            if entry['kind'] in ('部分', '章节'):
                node['kind'] = entry['kind']
            if (not node['children'] and entry['kind'] in ('正文', '证明', '格式件')
                    and node['kind'] in ('正文', '证明', '章节')):
                node['kind'] = entry['kind']
            if entry['state'] in ('必交', '已触发'):
                node['applies'] = '必交'
            elif entry['state'] in ('有条件', '待确认'):
                node.update(applies='有条件', note='；'.join(dict.fromkeys(filter(None, (node.get('note'), entry['note'])))))
            elif entry['state'] == '不适用':
                node.update(applies='不适用', note='；'.join(dict.fromkeys(filter(None, (node.get('note'), entry['note'] or '模型标记本项不适用')))))
            elif entry['state'] == '可选' and not node.get('scores') and node['kind'] in ('正文', '证明', '格式件'):
                node['applies'] = '可选'
            if entry['note'] and entry['note'] not in node.get('note', ''):
                node['note'] = '；'.join(filter(None, (node.get('note'), entry['note'])))
        if entry['template']:
            expected = reference_ids(names, entry['template'])
            if node['kind'] == '正文':
                node['kind'] = '格式件'
            node['template'] = list(dict.fromkeys([*node.get('template', []), *expected]))
    for item in notes:
        matches = targets.get(tuple(item.path), [])
        if len(matches) != 1:
            unplaced.append({'note': item.overview, 'path': item.path, 'reason': '节点概述尚未定位'})
            continue
        node = matches[0]
        if node.get('applies') != '有条件':
            overview = ' '.join(item.overview.split())
            if 'items' in node:
                file_notes.append(f'{item.path[0]}：{overview}')
            else:
                node['note'] = '；'.join([overview, *node.get('score_notes', [])])
    if file_notes:
        compilation['notes'] = '\n\n'.join(file_notes)
    for matching in targets.values():
        for node in matching:
            node.pop('score_notes', None)
    try:
        result = outline_contract.submit(tid, session, compilation, expected=saved, compose=arguments)
    except ValueError as error:
        return {'ok': False, 'saved': False, 'issues': [str(error)], 'directory_paths': [list(path) for path in targets]}
    value = outline_contract._load(tid)
    draft = outline_requirements.scaffold(outline_requirements.compilation_rows(tid, value['compilation']))
    outline = [re.sub(r'\s*::.*$', '', line) for line in draft.splitlines() if line.strip() and line != '## 目录']
    notices = []
    if not saved['structure']:
        notices.append('本轮未登记原文明示目录路径；请结合原文核对，不能将默认封面和目录视为内容齐全。')
    return {**result, 'saved': True, 'outline': outline, 'directory_paths': [list(path) for path in targets],
            'unplaced': unplaced, 'missing_scores': missing, 'notices': notices,
            'next': '核对目录层级和各节点说明后调用 assemble_tender 发布'}
