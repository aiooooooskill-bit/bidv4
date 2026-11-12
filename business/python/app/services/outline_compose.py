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
_SEPARATE = re.compile(r'分别|单独|独立|分开|各自')
_OPTIONAL = re.compile(r'可分册|可以分册|可分别|可以分别|可单独|可以单独')
_LEAD_IN = re.compile(r'以下|如下|包括|组成')
_STYLES = (('paren-cn', r'[（(][一二三四五六七八九十]+[）)]'), ('paren-num', r'[（(]\d+[）)]'),
           ('cn', r'[一二三四五六七八九十]+[、.．]'), ('num-num', r'\d+[.．]\d+'), ('num', r'\d+[、.．)）]'),
           ('check', r'[【\[]'))


class Skeleton(BaseModel):
    volume: str = Field(min_length=1, description='该册名称，按原文对这份响应文件的称呼')
    source: int = Field(default=1, ge=1, description='来源编号，d1 填 1')
    start: int = Field(ge=1, description='组成清单第一项所在行号')
    end: int = Field(ge=1, description='组成清单最后一项所在行号')
    separate_at: int | None = Field(default=None, ge=1, description='原文强制要求该册单独成文、单独装订或单独上传的条款所在行号；只写可分册或没有强制要求时不填')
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


class Template(BaseModel):
    under: str = Field(description='采用该表样的清单条目标题')
    source: int = Field(default=1, ge=1, description='来源编号，d1 填 1')
    start: int = Field(ge=1, description='表样标题所在行号')
    end: int = Field(ge=1, description='表样最后一行（含签署栏和填写说明）的行号')


class Module(BaseModel):
    under: str = Field(description='module_candidates 中的章节标题')
    blocks: list[str] = Field(description='该章节采用的候选素材标题，照抄 candidates 中的 title，按小节顺序排列；都不采用时填空数组')


def material_blocks(limit=200):
    """The writing-material blocks the user curated, most used first: the closed set modules are chosen from."""
    from .. import db
    files = {f['id']: f['file_name'] for f in db.mt_list_files()}
    blocks = sorted(db.mt_list_blocks(), key=lambda b: -(b.get('use_count') or 0))[:limit]
    # Blocks are chosen by title, so a repeated title keeps its most used block.
    unique = {}
    for b in blocks:
        unique.setdefault(b['title'], b)
    return [{'id': b['id'], 'title': b['title'], 'note': (b.get('note') or '')[:80], 'file': files.get(b['file_id'], '')}
            for b in unique.values()]


def _candidates(query, catalog, generic=frozenset(), limit=5):
    """The material blocks that match a chapter's title and requirement, best first.

    Full-text ranking always returns something, so a block is only offered when it shares a
    distinctive word with the requirement: one from its title, or two from its title and note.
    Words that most blocks carry, or that most of this tender's requirements use, single out
    nothing and are not counted.
    """
    from collections import Counter
    from .. import db
    from ..knowledge import fts
    expression = fts.build_match_expr(query)
    if not expression or not catalog:
        return []

    def words(text):
        return {word for word in fts.query_words(text) if len(word) >= 2}

    described = {title: (words(title), words(title + ' ' + block['note'])) for title, block in catalog.items()}
    spread = Counter(word for _, every in described.values() for word in every)
    wanted = {word for word in words(query) if spread[word] <= max(1, len(catalog) // 4)} - generic
    by_id = {block['id']: title for title, block in catalog.items()}
    hits = db.kb_search_segments(expression, limit=60, domain='mt')
    ranked = dict.fromkeys(by_id[hit['material_id']] for hit in hits if hit.get('material_id') in by_id)
    return [title for title in ranked
            if described[title][0] & wanted or len(described[title][1] & wanted) >= 2][:limit]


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
    # A sentence describing what the file consists of is not itself an entry.
    if re.search(r'由.{2,40}组成', text):
        return ''
    head = re.split('[：:]', text, maxsplit=1)[0].strip()
    if len(head) >= 2 and head not in ('其他', '其它'):
        text = head
    return _TAIL.sub('', text.rstrip('：:')).strip()


def _lead_part(raw):
    """The part a lead-in sentence opens, as in “本项目技术文件由以下资料组成：”."""
    from ..tools.directory_direct import strip_title_number
    text = strip_title_number(_MARKER.sub('', raw).strip())
    found = re.match(r'(?:本项目)?(.{2,20}?)由以下', text)
    return found[1].strip() if found and text.endswith(('：', ':')) else ''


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


def compose(tid, session, skeleton, scores, materials, modules=(), templates=()):
    from ..tools.validate_analysis import citation_ranges
    from . import lot_analysis, outline_contract, outline_requirements

    # Tool arguments arrive as plain dictionaries after schema validation.
    skeleton = [Skeleton.model_validate(item) for item in skeleton]
    scores = [ScorePlacement.model_validate(item) for item in scores]
    materials = [Material.model_validate(item) for item in materials]
    modules = [Module.model_validate(item) for item in modules]
    templates = [Template.model_validate(item) for item in templates]
    sources = lot_analysis.sources(tid)
    names = list(sources)
    texts = [sources[name]['lines'] for name in names]

    def lines(source, *numbers):
        if source > len(texts):
            raise ValueError(f'来源编号 d{source} 不存在，本轮来源共 {len(texts)} 个')
        if any(number > len(texts[source - 1]) for number in numbers):
            raise ValueError(f'd{source} 共 {len(texts[source - 1])} 行，行号超出范围')
        return texts[source - 1]

    # Volumes are separate files only where the tender demands it; otherwise they are parts of one file.
    def demanded(part):
        if not part.separate_at:
            return False
        clause = lines(part.source, part.separate_at)[part.separate_at - 1]
        return bool(_SEPARATE.search(clause)) and not _OPTIONAL.search(clause)

    volumes = list(dict.fromkeys(part.volume.strip() for part in skeleton))
    kept = {part.volume.strip() for part in skeleton if demanded(part)}
    merged = [name for name in volumes if name not in kept]
    if len(volumes) > 1 and len(merged) > 1:
        skeleton = [part if part.volume.strip() in kept else
                    part.model_copy(update={'volume': '响应文件', 'part': part.part.strip() or part.volume.strip()})
                    for part in skeleton]
    else:
        merged = []

    files, index, skipped = {}, {}, []
    for part in skeleton:
        if part.end < part.start:
            raise ValueError('清单末行不能早于首行')
        text = lines(part.source, part.start, part.end)
        headings = _headings('\n'.join(text))
        file = files.setdefault(part.volume.strip(), {'evidence': [], 'items': []})
        file['evidence'].append(_ref(part.source, part.start, part.end))
        top = file['items']

        def open_part(name, reference):
            group = next((item for item in file['items'] if item['kind'] == '部分' and item['title'] == name), None)
            if not group:
                group = {'kind': '部分', 'title': name, 'evidence': [], 'children': []}
                file['items'].append(group)
                index.setdefault(name, group)
            if reference not in group['evidence']:
                group['evidence'].append(reference)
            return group['children']

        if part.part.strip():
            top = open_part(part.part.strip(), _ref(part.source, part.start, part.end))
        styles, owner = [], None
        for number in range(part.start, part.end + 1):
            raw = text[number - 1]
            title = clean_title(raw)
            if not title and _lead_part(raw):
                # A lead-in naming the volume itself introduces that volume's own list.
                if _lead_part(raw) != part.volume.strip():
                    top, styles, owner = open_part(_lead_part(raw), _ref(part.source, number)), [], None
                continue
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
                elif re.search('复印件|扫描件|影印件', raw):
                    item['kind'] = '证明'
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
    placed, unplaced, written, requirement = set(), [], {}, {}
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
            child = {'kind': '正文' if row['落实方式'] == '成文' else '证明', 'title': title,
                     'evidence': evidence, 'applies': '评分', 'scores': [item.score], 'children': []}
            attach_score(owner, row, child)
            written.setdefault(title, child)
            # What the chapter must answer is the scoring rule itself, as the tender words it.
            requirement.setdefault(title, [row['评分项'], *(line for name, start, end in cited
                                                            for line in sources[name]['lines'][start - 1:end])])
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

    for item in templates:
        lines(item.source, item.start, item.end)
        owner = parent(item.under)
        if owner and owner['kind'] in ('正文', '格式件') and not owner['children'] and item.end >= item.start:
            owner.update(kind='格式件', template=[_ref(item.source, item.start, item.end)])
        else:
            unplaced.append({'template': item.under, 'reason': '表样只能挂到清单中没有下级的条目'})

    # Each written chapter is offered the few material blocks that best match its requirement;
    # the chapter adopts some of them as its sections, and a block serves one chapter only.
    catalog = {block['title']: block for block in material_blocks()}
    chapters = {title: node for title, node in {**index, **written}.items() if node['kind'] == '正文'}
    from collections import Counter
    from ..knowledge import fts
    asked = {title: ' '.join([title, *requirement.get(title, [])]) for title in chapters}
    usage = Counter(word for text in asked.values() for word in set(fts.query_words(text)))
    generic = frozenset(word for word, count in usage.items() if count >= max(2, (len(asked) + 1) // 2))
    offers = {title: _candidates(text, catalog, generic) for title, text in asked.items()}
    unplaced_modules, used = [], set()
    for item in modules:
        cleaned = clean_title(item.under) or item.under.strip()
        target = chapters.get(cleaned)
        if not target:
            unplaced_modules.append({'under': item.under, 'reason': '不是 module_candidates 中列出的章节'})
            continue
        carried = None
        for key in dict.fromkeys(name.strip() for name in item.blocks):
            if key not in offers[cleaned]:
                unplaced_modules.append({'under': item.under, 'block': key, 'reason': '不在该章节的候选素材内'})
            elif key not in used:
                if carried is None:
                    carried = {name: target.pop(name) for name in ('scores', 'applies') if name in target}
                    target['kind'] = '章节'
                    if 'scores' in carried:
                        target['applies'] = '评分'
                used.add(key)
                target['children'].append({
                    'kind': '正文', 'title': key, 'evidence': list(target['evidence']), **carried,
                    'note': f"采用素材库「{key}」（{catalog[key]['file']}）"})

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
    arguments = {'skeleton': [item.model_dump() for item in skeleton], 'scores': [item.model_dump() for item in scores],
                 'materials': [item.model_dump() for item in materials],
                 'templates': [item.model_dump() for item in templates]}
    outline_contract._save(tid, {**value, 'compose': arguments})
    pending = [] if modules else [
        {'under': title, 'candidates': [{'title': name, 'note': catalog[name]['note']} for name in names]}
        for title, names in offers.items() if names]
    return {**result, 'saved': True, 'outline': outline, 'skipped_lines': skipped,
            **({'merged_volumes': merged, 'merged_reason': '原文没有强制要求这些册单独成文，已合成一册并各作为一个部分'} if merged else {}),
            **({'unplaced_modules': unplaced_modules} if unplaced_modules else {}),
            **({'module_candidates': pending,
                'next': '目录编排已保存并通过校验。module_candidates 是各撰写章节的候选素材，逐章取舍后调用 adopt_material_blocks；都不采用则直接调用 assemble_tender 发布'}
               if pending else {'next': '目录编排已保存并通过校验。核对 outline 后调用 assemble_tender 发布'})}


def adopt(tid, session, choices):
    """Re-compose the saved outline with the material blocks each chapter adopts."""
    from . import outline_contract
    arguments = outline_contract._load(tid).get('compose')
    if not arguments:
        raise ValueError('请先调用 compose_outline 编排本轮目录')
    return compose(tid, session, arguments['skeleton'], arguments['scores'], arguments['materials'],
                   [item for item in choices if Module.model_validate(item).blocks], arguments['templates'])
