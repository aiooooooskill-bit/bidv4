"""Compile source-ordered directory entries and evidence-backed business chapters."""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

from .. import artifact_store
from .outline_reconciliation import (
    ID, RANGE, covers, is_response_checklist, is_submission_copy, reference_ids,
    submission_copy_error, title_key,
)

_MARKER = re.compile(r'^\s*(?:[-*+]\s+|#{1,6}\s+)')
_CHECK = re.compile(r'^[【\[]\s*([√✓☑xX]?)\s*[】\]]\s*')
_TAIL = re.compile(r'(?:[（(][^（）()]*[）)]|[；;。，,、\s])+$')
_QUOTES = '《》「」【】'
_LEAD_IN = re.compile(r'以下|如下|包括|组成')
_STYLES = (('paren-cn', r'[（(][一二三四五六七八九十]+[）)]'), ('paren-num', r'[（(]\d+[）)]'),
           ('cn', r'[一二三四五六七八九十]+[、.．]'), ('num-num', r'\d+[.．]\d+'), ('num', r'\d+[、.．)）]'),
           ('check', r'[【\[]'))


class ScorePlacement(BaseModel):
    score: str = Field(pattern=r'^S[1-9]\d*$', description='评分解读中的评分编号')
    under: str = Field(description='所属业务章节标题，可指向 materials 中已登记的章节')
    title: str = Field(default='', description='简短的业务标题，保留响应主题，分值及评分细则放在概述')
    overview: str = Field(default='', description='一句话说明本章要响应的内容或证明要求')


class Material(BaseModel):
    title: str = Field(min_length=1, description='原文要求提交的材料名称')
    under: str = Field(description='所属清单条目的标题')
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
    path: list[str] = Field(min_length=1, description='目录完整路径，从册名开始，逐级填写标题；绑定整册时仅填册名')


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


def _style(raw):
    """How a list line is numbered; a change of style inside one list marks a deeper level."""
    indent = len(raw) - len(raw.lstrip())
    text = _MARKER.sub('', raw).lstrip()
    return next((name for name, pattern in _STYLES if re.match(pattern, text)), 'plain'), indent


def _core(title):
    return title.strip(_QUOTES + ' ')


def _ref(source, start, end=None):
    return f'd{source}L{start}' + (f'-L{end}' if end and end != start else '')


def compose(tid, session, scores, materials, obligations=(), notes=()):
    from ..tools.validate_analysis import citation_ranges
    from . import lot_analysis, outline_contract, outline_requirements

    # Tool arguments arrive as plain dictionaries after schema validation.
    scores = [ScorePlacement.model_validate(item) for item in scores]
    materials = [Material.model_validate(item) for item in materials]
    obligations = [ObligationPlacement.model_validate(item) for item in obligations]
    notes = [ChapterNote.model_validate(item) for item in notes]
    saved = outline_contract._load(tid)
    deliverables = saved.get('deliverables')
    if not deliverables:
        raise ValueError('请先调用 write_source_deliverables 登记原文交付项')
    sources = lot_analysis.sources(tid)
    names = list(sources)
    texts = [sources[name]['lines'] for name in names]

    def lines(source, *numbers):
        if source > len(texts):
            raise ValueError(f'来源编号 d{source} 不存在，本轮来源共 {len(texts)} 个')
        if any(number > len(texts[source - 1]) for number in numbers):
            raise ValueError(f'd{source} 共 {len(texts[source - 1])} 行，行号超出范围')
        return texts[source - 1]

    files, index = {}, {}
    branch = []
    source_paths = {}
    for row in saved['structure']:
        title = row['title']
        if row['level'] == '文件':
            file = {'evidence': row['evidence'].copy(), 'items': []}
            files[title] = file
            branch = [(title, file['items'], file)]
            source_paths[(title,)] = None
            continue
        level = int(row['level'])
        branch = branch[:level]
        kind = {'封面': '封面', '目录': '目录页', '目录页': '目录页'}.get(title, '正文')
        if kind == '正文' and re.search(r'复印件|扫描件|影印件|截图', title):
            kind = '证明'
        node = {'kind': kind, 'title': title, 'evidence': row['evidence'].copy(),
                'ordered_at': row['anchor'], 'children': []}
        if level > 1:
            owner = branch[-1][2]
            owner['kind'] = '部分' if level == 2 else '章节'
        branch[-1][1].append(node)
        branch.append((title, node['children'], node))
        source_paths[tuple(part[0] for part in branch)] = row['anchor']
        index.setdefault(title, node)

    # Bind source-ordered entries and volumes before the model supplies any extra placements.
    canonical = {}
    origin = {path: (names[int(source) - 1], int(line), int(line))
              for path, anchor in source_paths.items() if anchor
              for source, line, _ in [re.fullmatch(RANGE, anchor).groups()]}
    for key, entry in deliverables.items():
        if entry['state'] == '不适用':
            continue
        matches = [path for path in source_paths if title_key(path[-1]) == title_key(entry['title'])
                   and (len(path) == 1) == (entry['kind'] == '文件')
                   and (path not in origin or covers([origin[path]], entry['evidence']))]
        if len(matches) == 1:
            canonical[key] = matches[0]

    for item in obligations:
        expected = canonical.get(item.obligation)
        entry = deliverables.get(item.obligation)
        path = tuple(item.path)
        if expected and path != expected:
            return {'ok': False, 'saved': False, 'issues': [
                f'{item.obligation} 按原文已绑定到 ' + ' / '.join(expected)
            ]}
        if entry and is_response_checklist(path[-1]) and not is_response_checklist(entry['title']):
            return {'ok': False, 'saved': False, 'issues': [
                f'{item.obligation}「{entry["title"]}」不能绑定到原文资料清单'
            ]}
    obligations = [item for item in obligations if item.obligation not in canonical]
    obligations.extend(ObligationPlacement(obligation=key, path=path) for key, path in canonical.items())

    def parent(name):
        cleaned = clean_title(name) or name.strip()
        if cleaned in index:
            return index[cleaned]
        close = [item for title, item in index.items() if _core(cleaned) and _core(cleaned) in title]
        return close[0] if len(close) == 1 else None

    def attach(owner, child):
        if 'items' in owner:
            owner['items'].append(child)
            return
        owner.pop('template', None)
        if owner['kind'] != '部分':
            owner['kind'] = '章节'
        owner['children'].append(child)

    unplaced = []
    for item in materials:
        lines(item.source, item.start, item.end)
        owner = parent(item.under) or files.get(item.under)
        title = clean_title(item.title) or item.title.strip()
        if is_submission_copy(item.title) or is_submission_copy(title):
            raise ValueError(submission_copy_error(item.title))
        if item.end < item.start:
            raise ValueError(f'「{title}」的依据末行不能早于首行')
        if owner and (owner.get('title') or item.under) == title:
            unplaced.append({'material': title, 'reason': '清单已有同名条目，交付项直接绑定该条目'})
        elif not owner or owner.get('kind') == '格式件' or is_response_checklist(owner.get('title', '')):
            unplaced.append({'material': title, 'reason': '所属条目不存在，或是不能加子章的表样、资料清单'})
        elif all(child['title'] != title for child in owner.get('items', owner.get('children', []))):
            reference = _ref(item.source, item.start, item.end)
            child = {'kind': item.kind, 'title': title, 'evidence': [reference], 'children': [],
                     'note': item.overview,
                     **({'template': [reference]} if item.kind == '格式件' else {})}
            attach(owner, child)
            index.setdefault(title, child)

    def locate(path):
        node = files.get(path[0])
        for title in path[1:]:
            if not node:
                break
            matches = [child for child in node.get('items', node.get('children', [])) if child['title'] == title]
            node = matches[0] if len(matches) == 1 else None
        return node

    for item in obligations:
        entry = deliverables.get(item.obligation)
        if not entry or entry['state'] == '可选' or entry['kind'] not in ('正文', '证明', '格式件'):
            continue
        title = entry['title']
        target = locate(item.path)
        if target and (len(item.path) == 1 or target.get('kind') in ('部分', '章节')):
            # The model supplies the business parent; the ledger owns the leaf title.
            if title_key(item.path[-1]) != title_key(title):
                item.path = [*item.path, title]
            elif not target.get('children') and 'items' not in target:
                target['kind'] = entry['kind']
                if entry['template']:
                    target['template'] = reference_ids(names, entry['template'])
        if len(item.path) < 2 or locate(item.path):
            continue
        owner = locate(item.path[:-1])
        if (not owner or owner.get('kind') in ('格式件', '证明', '封面', '目录页')
                or is_response_checklist(owner.get('title', ''))
                or item.path[-1] != title):
            continue
        child = {'kind': entry['kind'], 'title': title, 'evidence': reference_ids(names, entry['evidence']),
                 'children': []}
        if entry['template']:
            child['template'] = reference_ids(names, entry['template'])
        attach(owner, child)
        index.setdefault(title, child)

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
    scores = [*scores, *(ScorePlacement(score=key, under='') for key, row in rows.items()
                         if row['落实方式'] == '现场' and key not in listed)]
    for item in scores:
        row = rows.get(item.score)
        if not row:
            unplaced.append({'score': item.score, 'reason': '评分解读中没有这个编号'})
            continue
        if item.score in placed or row['落实方式'] == '计算':
            continue
        cited = list(citation_ranges(row['依据'], names, {'file': None}))
        evidence = [_ref(names.index(name) + 1, start, end) for name, start, end in cited]
        title = item.title.strip() or score_title(row['评分项'])
        if is_submission_copy(title):
            raise ValueError(submission_copy_error(title))
        if len(title) > 36 or re.search(r'\d+\s*分|[。；\n]', title):
            unplaced.append({'score': item.score, 'reason': '标题应为短业务名称，评分条件及分值写入 overview'})
            continue
        if row['落实方式'] == '现场':
            first_file['items'].append({'kind': '现场', 'title': title, 'evidence': evidence,
                                        'applies': '评分', 'scores': [item.score]})
            placed.add(item.score)
            continue
        owner = parent(item.under)
        if not owner or is_response_checklist(owner['title']):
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

    placeable = list(index)
    if unplaced or missing:
        return {'ok': False, 'saved': False, 'unplaced': unplaced, 'missing_scores': missing,
                'placeable_under': placeable,
                'next': '目录尚未保存。按 placeable_under 中的标题补全归属后，带上完整的 scores、materials 重新调用'}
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
        matches = targets.get(tuple(item.path), [])
        entry = deliverables.get(item.obligation)
        if not entry or item.obligation in bound or len(matches) != 1:
            issue = f'{item.obligation} 的交付项或目录路径无效、重复或不唯一：' + ' / '.join(item.path)
            return {'ok': False, 'saved': False, 'issues': [issue], 'directory_paths': [list(path) for path in targets]}
        bound.add(item.obligation)
        node = matches[0]
        node.setdefault('obligations', []).append(item.obligation)
        node['evidence'].extend(reference_ids(names, entry['evidence']))
        if 'kind' in node:
            if (not node['children'] and entry['kind'] in ('正文', '证明')
                    and node['kind'] in ('正文', '证明', '章节')):
                node['kind'] = entry['kind']
            if entry['state'] in ('必交', '已触发'):
                node['applies'] = '必交'
            elif entry['state'] == '待确认':
                node.update(applies='有条件', note=entry['note'])
            elif entry['state'] == '不适用':
                raise ValueError(f'{item.obligation}「{entry["title"]}」本轮不适用，请移除目录绑定')
            elif entry['state'] == '可选' and not node.get('scores') and node['kind'] in ('正文', '证明', '格式件'):
                node['applies'] = '可选'
            if entry['note'] and not node.get('note'):
                node['note'] = entry['note']
        if entry['template']:
            expected = reference_ids(names, entry['template'])
            if node.get('template') and set(node['template']) != set(expected):
                raise ValueError(f'{item.obligation}「{entry["title"]}」的表样与交付台账不一致')
            if node.get('kind') not in ('正文', '格式件', '财报', '封面') or node.get('children'):
                raise ValueError(f'{item.obligation}「{entry["title"]}」须绑定到独立格式件')
            if node['kind'] == '正文':
                node['kind'] = '格式件'
            node['template'] = expected
    file_notes = []
    for item in notes:
        matches = targets.get(tuple(item.path), [])
        if len(matches) != 1:
            raise ValueError('节点概述的目录路径无效或不唯一：' + ' / '.join(item.path))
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
    return {**result, 'saved': True, 'outline': outline,
            'next': '核对目录层级和各节点说明后调用 assemble_tender 发布'}
