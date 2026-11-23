"""Compose the writing guide from the published directory and the model's material choices.

What a section needs follows from its directory entry: a form keeps the tender's own template
range and a pricing section is only annotated.
The model only chooses, among materials that exist, which company original or writing block
serves a section; whatever is left unchosen is recorded as a gap.
"""
from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from .. import artifact_store, db
from . import writing_plan

ROW = '| {章节路径} | {用途} | {招标依据} | {材料} | {采用范围} | {要求年度} | {必要适配} | {缺口} |'


class MaterialAssessment(BaseModel):
    material: str = Field(min_length=1, description='实际精读的原始kb_ID/blk_ID，或明确授权撰写条目id')
    conclusion: Literal['适用', '部分适用', '不适用', '待核实']
    reason: str = Field(min_length=1, description='结合本项目、本包原文条件及原件实际内容说明，不能只重复标题')
    evidence: list[str] = Field(min_length=1, description='实际要求出处及材料页码、段落或表格位置；不得以候选摘要代替精读')


class Choice(BaseModel):
    section: str = Field(description='guide_candidates 返回的章节路径，逐字照抄')
    materials: list[str] = Field(description='最终采用ID的原生数组，不是待核实候选集。不适用或待核实的候选只记assessments，不放入materials；无可采用材料填[]。使用原始kb_ID/blk_ID或本节明确授权撰写的条目id，非文件名。')
    assessments: list[MaterialAssessment] = Field(description='原生对象数组，不能编码成JSON字符串。例如[{"material":"kb_真实ID","conclusion":"不适用","reason":"本包要求与原件差异","evidence":["d1L原文行号","原件页码"]}]。不适用或待核实不放入materials。')
    gap: str = Field(default='', description='未覆盖要求及实际检索情况，未采用材料时说明具体缺口；制作时落实Word批注')


def material_versions(materials):
    from .asset_usage import current_assets
    from .page_flow import file_hash
    from ..knowledge import store
    originals = current_assets([key for key in materials if key.startswith('kb_')])
    for key, version in originals.items():
        item = db.kb_get_item(key)
        path = store.kb_files_dir() / item['file_name'] if item else None
        version['sha256'] = file_hash(path) if path and path.is_file() else None
    return {**originals, **writing_plan.material_basis([{'材料': key} for key in materials if key.startswith('blk_')])}


def _cell(value):
    return str(value).replace('|', '｜').replace('\n', ' ').strip() or '—'


def material_blocks(limit=200):
    """The writing-material blocks the user curated, most used first."""
    from .. import db
    files = {f['id']: f['file_name'] for f in db.mt_list_files()}
    blocks = sorted(db.mt_list_blocks(), key=lambda b: -(b.get('use_count') or 0))[:limit]
    # Blocks are chosen by title, so a repeated title keeps its most used block.
    unique = {}
    for b in blocks:
        unique.setdefault(b['title'], b)
    return [{'id': b['id'], 'title': b['title'], 'note': (b.get('note') or '')[:80], 'file': files.get(b['file_id'], '')}
            for b in unique.values()]


def _candidates(query, catalog, limit=5):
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
    wanted = {word for word in words(query) if spread[word] <= max(1, len(catalog) // 4)}
    by_id = {block['id']: title for title, block in catalog.items()}
    hits = db.kb_search_segments(expression, limit=60, domain='mt')
    ranked = dict.fromkeys(by_id[hit['material_id']] for hit in hits if hit.get('material_id') in by_id)
    return [title for title in ranked
            if described[title][0] & wanted or len(described[title][1] & wanted) >= 2][:limit]


def _page_request(tid):
    """The current revise/body action's selected sections and the user's own page instruction."""
    import json
    from ..config import data_dir
    action = data_dir() / 'actions' / tid / 'latest.json'
    record = json.loads(action.read_text()) if action.is_file() else {}
    request = (record.get('instruction') or '').strip()
    if record.get('kind') not in ('revise', 'body') or record.get('read_only') or not request \
            or record.get('end_seq') is not None or record.get('stopped_at'):
        return set(), ''
    return set(record.get('section_paths') or ()), request


def _sections(tid):
    """Resolve directory formats and list actual original or writing-material choices."""
    from collections import Counter
    from ..knowledge.search import search_assets
    from ..knowledge.types import type_name
    from ..tools import body_contract
    from ..tools.validate_analysis import citation_ranges
    from . import bidder, build_state, outline_reconciliation, outline_requirements

    bidder_state = bidder.require_confirmed(tid)
    company = bidder_state['company_id']
    requirements = outline_requirements.read(tid)
    items = outline_requirements.placements(requirements)
    from .source_evidence import documents
    sources = [doc['name'] for doc in documents(tid, 'analysis')]
    blocks = {block['title']: block for block in material_blocks()}
    originals = [item for item in db.kb_list_items() if item['company_id'] == company]
    titles = Counter(item['title'] for item in originals)
    parsed = {}

    def source_text(evidence):
        lines = []
        for name, start, end in citation_ranges(evidence, sources, {'file': None}) if evidence != '—' else []:
            if name not in parsed:
                path = artifact_store.work_dir(tid) / 'parse' / name / (name + '.md')
                parsed[name] = path.read_text(encoding='utf-8').split('\n') if path.is_file() else []
            lines += parsed[name][start - 1:end]
        return ' '.join(lines)

    result = []
    sections = build_state.sections(tid)
    ledger = build_state.section_deliverables(tid, sections)
    from .lot_analysis import sources as source_data
    data = source_data(tid)
    returned = build_state.read(tid).get('returned_materials', {})
    page_paths, page_request = _page_request(tid)
    for section in sections:
        if section['path'] in page_paths:
            # 修改或重新生成本章时页面原话也是对本章的撰写授权来源；是否采用由模型按原话判断。
            section = {**section, 'rewrite_request': '；'.join(
                text for text in (section.get('rewrite_request'), page_request) if text)}
        key = section['requirement_ids'][-1] if section['requirement_ids'] else None
        row = items.get(key, {})
        title, kind = section['display_title'], row.get('类型', '')
        base = {'章节路径': section['path'], '招标依据': section['evidence'], '要求年度': section['accounting_year'] or '—',
                '必要适配': '—', '缺口': '—'}
        entry = {'section': section['path'], 'title': title, 'base': base, 'rows': None, 'candidates': {}, 'obligations': list(ledger[section['path']])}
        entry['source_requirements'] = outline_reconciliation.source_context(ledger[section['path']], data)
        entry['rewrite'] = rewrite_brief(section)
        cited = list(dict.fromkeys(tuple(ref) for item in ledger[section['path']].values()
                                  if not item.get('inherited') for ref in item.get('template', [])))
        template = bool(cited)
        if section.get('generated_checklist'):
            entry['rows'] = [{**base, '用途': '资料清单', '材料': '—', '采用范围': '—'}]
        elif body_contract.is_pricing(title):
            entry['rows'] = [{**base, '用途': '报价批注', '缺口': '报价内容由用户后续自行补充',
                              '材料': 'sources/' + name, '采用范围': f'L{start}-L{end}'}
                             for name, start, end in cited] if cited else [{**base, '用途': '报价批注',
                              '缺口': '报价内容由用户后续自行补充', '材料': '—', '采用范围': '—'}]
        elif template and cited:
            entry['rows'] = [{**base, '用途': '格式件', '材料': 'sources/' + name, '采用范围': f'L{start}-L{end}',
                              '必要适配': '保留完整原格式，填写已知项目、主体、签署信息及本轮默认响应；未知空位批注，报价按报价例外处理'} for name, start, end in cited]
        elif kind == '格式件':
            entry['rows'] = [{**base, '用途': '格式件', '材料': '—', '采用范围': '—',
                              '缺口': '原表样范围待定位，回查招标附件；不得改用技术素材代替'}]
        elif title == '封面':
            entry['rows'] = [{**base, '用途': '排版', '材料': '—', '采用范围': '—'}]
        elif kind in ('证明', '财报') or section['delivery'] == '模板或附件填充':
            entry['need'] = '公司原件'
            found = dict.fromkeys([*(hit['item_id'] for hit in search_assets(title, company_id=company, limit=8)), *(item['id'] for item in originals)])
            for item in filter(None, map(db.kb_get_item, found)):
                if item['company_id'] == company:
                    name = item['title'] if titles[item['title']] == 1 else f"{item['title']}（{item['file_name']}）"
                    entry['candidates'][name] = {**item, 'note': type_name(item.get('doc_type'))}
        else:
            entry['need'] = '撰写素材'
            for name in _candidates(title + ' ' + source_text(section['evidence']), blocks):
                entry['candidates'][name] = blocks[name]
            if section.get('rewrite_request'):
                # 用户在删除章节时填写的重写指令即对本章的撰写授权；素材不适用时按指令撰写，不硬套无关素材。
                entry['candidates'][AUTHORED] = {'id': AUTHORED, 'title': AUTHORED, 'note': '按用户重写指令撰写本章（用户授权撰写）'}
        entry['returned'] = returned.get(section['path'], {})
        entry['candidates'] = {name: item for name, item in entry['candidates'].items()
                               if item['id'] not in entry['returned']}
        result.append(entry)
    from .directory_update import preserved_guide_rows
    from .page_flow import digest
    preserved = preserved_guide_rows(tid)
    for entry in result:
        # 已退回重选的章节不再沿用目录增量前的旧选材行。
        if entry['section'] in preserved and entry['section'] not in returned:
            old_review = build_state.read(tid).get('guide_assessments', {}).get(entry['section'], {})
            required = any(row['材料'].startswith(('kb_', 'blk_')) and row['用途'] in ('原件证明', '技术整章') for row in preserved[entry['section']])
            if not required or (old_review.get('requirements_hash') == digest(entry['source_requirements'])
                                and old_review.get('material_versions') == material_versions(old_review.get('materials', []))):
                entry['rows'] = preserved[entry['section']]
    return result


AUTHORED = '按重写指令撰写'


def _authored_rows(entry):
    request = (entry['rewrite'] or {}).get('request', '')
    return [{**entry['base'], '用途': '用户授权撰写', '材料': '—', '采用范围': '—',
             '必要适配': '按用户重写指令撰写：' + request}]


def _block_rows(base, block):
    """One row per outermost complete chapter the block authorises."""
    from ..knowledge import materials_lib
    stored = db.mt_get_block(block['id'])
    file = db.mt_get_file(stored['file_id']) if stored else None
    if not file:
        raise ValueError('选中的素材块或原件记录不存在：' + block['title'])
    row = {**base, '用途': '技术整章', '材料': block['id'], '必要适配': '采用适用完整章节及图表，按本项目原文适配名称、期限和服务承诺；未知参数留空批注，不照搬额外承诺，不改历史案例事实'}
    if Path(file['file_name']).suffix.lower() == '.pdf':
        return [{**row, '采用范围': '整件'}]
    chapters = materials_lib.chapter_candidates(stored)
    if not chapters:
        raise ValueError(f'素材原件 {file["file_name"]} 的已授权范围内没有完整一级或二级章节')
    if len(chapters) == 1:
        return [{**row, '采用范围': '整章'}]
    outer = [name for name, (lo, hi) in chapters.items()
             if not any(other != name and start <= lo and hi <= stop for other, (start, stop) in chapters.items())]
    return [{**row, '采用范围': name} for name in outer]


def _gap(entry):
    proof = entry.get('need') == '公司原件'
    return [{**entry['base'], '用途': '原件证明' if proof else '技术整章', '材料': '—', '采用范围': '—',
             '缺口': ('尚未采用' + entry['title'] + '原件；按实际检索结果核对，未匹配部分留空加Word批注' if proof else
                    '未匹配' + entry['title'] + '的适用素材；按本项目要求推理撰写，并用Word批注说明撰写范围供核对')}]


def rewrite_brief(section):
    """Requirements of chapters the user deleted into this one, plus the user's own rewrite request."""
    merged = [{key: item[key] for key in ('目录名称', '要求编号', '依据', '节点概述') if item.get(key)}
              for item in section.get('merged_requirements') or []]
    brief = {**({'request': section['rewrite_request']} if section.get('rewrite_request') else {}),
             **({'merged_requirements': merged} if merged else {})}
    return brief or None


def _active(tid, session):
    from . import source_evidence
    from .errors import BusinessError
    record = source_evidence.active(tid, session, kinds=('guide', 'body', 'build', 'revise'))
    if record['kind'] == 'revise' and record.get('read_only'):
        raise BusinessError(409, '本轮为只读核验，不能重新选材')
    return record


def candidates(tid, session):
    # Other stages retain their existing read-only candidate listing.
    import json
    from ..config import data_dir
    action = data_dir() / 'actions' / tid / 'latest.json'
    record = json.loads(action.read_text()) if action.is_file() else {}
    if record.get('kind') == 'revise':
        record = _active(tid, session)
    listed = []
    entries = _sections(tid)
    if record.get('kind') == 'revise':
        entries = [entry for entry in entries if entry['section'] in record['section_paths']]
    for entry in entries:
        if entry['rows'] is not None:
            listed.append({'section': entry['section'], 'title': entry['title'],
                           'decided': entry['rows'][0]['用途'] + '（程序已按目录确定）'})
        elif entry['candidates']:
            listed.append({'section': entry['section'], 'title': entry['title'], 'need': entry['need'],
                           'candidates': [{'id': item['id'], 'name': name, **({'note': item['note']} if item.get('note') else {})}
                                          for name, item in entry['candidates'].items()]})
        else:
            listed.append({'section': entry['section'], 'title': entry['title'], 'need': entry['need'],
                           'candidates': [], 'notice': '本次推荐未定位适用资料；可继续检索并按真实ID采用，不能据此认定资料库没有'})
    for item, entry in zip(listed, entries):
        item['obligations'] = entry['obligations']
        item['source_requirements'] = entry['source_requirements']
        if entry['returned']:
            item['returned'] = entry['returned']
        if entry['rewrite']:
            item['rewrite'] = entry['rewrite']
    return {'sections': listed,
            'next': '精读并判断适用后提交原始kb_ID/blk_ID，不局限推荐列表。确实没有适用材料才留空；已有指引只提交已退回章节。'}


def return_material(tid, session, path, material, reason):
    from ..work_paths import normalize_work_path
    from . import build_state
    from .errors import BusinessError

    with artifact_store.write_lock():
        record = _active(tid, session)
        path = normalize_work_path(path).removeprefix('work/')
        if record['kind'] == 'revise' and path not in record['section_paths']:
            raise BusinessError(409, '只能退回本轮所选章节的材料')
        rows = writing_plan.for_section(tid, path)
        selected = any(row['材料'] == material for row in rows) if material.startswith(('kb_', 'blk_')) else (
            material == '—' and any(row['材料'] == '—' and row['缺口'] != '—' for row in rows))
        if not reason.strip() or not selected:
            raise BusinessError(422, '请指定已选的公司原件或素材 ID（缺口填 —），并写明退回原因')
        value = build_state.read(tid)
        value.setdefault('returned_materials', {}).setdefault(path, {})[material] = reason.strip()
        build_state.save(tid, value)
    return {'returned': True, 'section': path, 'next': '重新读取 guide_candidates，并为本节提交 plan_guide'}


def plan(tid, session, choices):
    from ..work_paths import normalize_work_path
    from . import build_state

    record = _active(tid, session)
    returned = build_state.read(tid).get('returned_materials', {})
    current = build_state.snapshot(tid)['build_preparation']['guide'] == 'ready'
    if record['kind'] == 'revise':
        if not current:
            return {'saved': False, 'issues': ['修改阶段只能重选现有就绪指引中已退回的本轮章节']}
        returned = {path: rejected for path, rejected in returned.items() if path in record['section_paths']}
    if current and not returned:
        return {'saved': False, 'message': '写作指引已就绪；确认选错时先调用 return_guide_material 退回具体原件'}
    chosen, assessments = {}, {}
    for choice in map(Choice.model_validate, choices):
        path = normalize_work_path(choice.section).removeprefix('work/')
        if path in chosen:
            return {'saved': False, 'issues': ['同一章节集中提交一次材料及适用结论：' + path]}
        chosen[path] = choice.materials
        assessments[path] = choice
    if record['kind'] == 'revise' and chosen.keys() - set(record['section_paths']):
        return {'saved': False, 'issues': ['只能重选本轮所选章节的材料']}
    rows, problems, blocked = [], [], []
    entries = _sections(tid)
    if current and chosen.keys() - returned.keys():
        return {'saved': False, 'issues': ['只能重选已退回的章节：' + '、'.join(sorted(returned))]}
    if current and not returned.keys() <= chosen.keys():
        return {'saved': False, 'issues': ['请为每个已退回章节明确提交新选择；确实缺料时传空 materials：' + '、'.join(sorted(returned.keys() - chosen.keys()))]}
    previous = {}
    if returned:
        for row in writing_plan.read(tid):
            previous.setdefault(row['章节路径'], []).append(row)
    selectable = {entry['section'] for entry in entries if entry['rows'] is None}
    paths = {entry['section'] for entry in entries}
    problems.extend(f'{path}：不在当前目录中' for path in sorted(chosen.keys() - paths))
    problems.extend(f'{path}：本节采用招标原表样或已有固定选材，请先核对实际用途' for path in sorted(chosen.keys() - selectable) if chosen[path])
    for entry in entries:
        path = entry['section']
        if current and path not in returned:
            rows.extend(previous[path])
            continue
        if entry['rows'] is not None:
            rows.extend(entry['rows'])
            continue
        try:
            choice = assessments.get(path)
            if choice is None:
                problems.append(path + '：请精读本节要求与实际材料，提交适用结论；确实未匹配也说明缺口')
                continue
            decisions = {item.material: item for item in choice.assessments}
            if len(decisions) != len(choice.assessments):
                problems.append(path + '：同一材料只登记一个适用结论')
                continue
            picked = []
            offered = {item['id']: item for item in entry['candidates'].values()}
            for key in dict.fromkeys(item.strip() for item in chosen.get(path, [])):
                if key not in decisions or decisions[key].conclusion not in ('适用', '部分适用'):
                    problems.append(f'{path}：采用材料须先登记模型精读的适用结论与出处：{key}')
                    continue
                item = offered.get(key)
                if item is None and key.startswith('kb_'):
                    from .bidder import require_confirmed
                    item = db.kb_get_item(key)
                    if item and item['company_id'] != require_confirmed(tid)['company_id']:
                        problems.append(f'{path}：资料不属于当前投标主体：{key}')
                        continue
                elif item is None and key.startswith('blk_'):
                    item = db.mt_get_block(key)
                if item is None:
                    problems.append(f'{path}：未找到真实资料ID：{key}；请使用检索返回的原始kb_ID/blk_ID，不填名称')
                else:
                    picked.append(item)
            if not picked:
                if not choice.gap.strip():
                    problems.append(path + '：未采用材料时说明实际检索及未覆盖要求，不直接认定资料库没有')
                rows.extend([{**row, '缺口': choice.gap.strip() or row['缺口']} for row in _gap(entry)])
            else:
                if any(item['id'] == AUTHORED for item in picked):
                    rows.extend(_authored_rows(entry))
                for block in picked:
                    if block['id'].startswith('kb_'):
                        rows.append({**entry['base'], '用途': '原件证明', '材料': block['id'], '采用范围': '整件'})
                    elif block['id'] != AUTHORED:
                        rows.extend(_block_rows(entry['base'], block))
                if choice.gap.strip():
                    for row in rows:
                        if row['章节路径'] == path:
                            row['缺口'] = choice.gap.strip()
        except (ValueError, OSError) as error:
            blocked.append(f'{path}：{error}')
    if blocked:
        return {'saved': False, 'blocked': True, 'issues': blocked}
    used = {}
    for row in rows:
        if row['用途'] == '技术整章' and row['材料'].startswith('blk_'):
            path = row['章节路径']
            first = used.setdefault(row['材料'], path)
            if first != path:
                message = f'{path}：同一素材已在 {first} 采用，请为本节选择其他适用素材'
                if message not in problems:
                    problems.append(message)
    if problems:
        return {'saved': False, 'issues': problems}
    header = '| ' + ' | '.join(writing_plan.COLUMNS) + ' |\n|' + '---|' * len(writing_plan.COLUMNS)
    previous_file = artifact_store.work_dir(tid) / 'body/写作指引.md'
    if build_state.read(tid).get('directory_update') and previous_file.is_file():
        from .directory_update import render_guide
        content = render_guide(previous_file.read_text(), rows)
    else:
        content = '# 写作指引\n\n## 逐章选材计划\n\n' + header + '\n' + '\n'.join(
            ROW.format(**{column: _cell(row[column]) for column in writing_plan.COLUMNS}) for row in rows) + '\n'
    from .page_flow import digest
    reviews = {path: {**choice.model_dump(exclude={'section', 'materials'}),
                      'materials': choice.materials, 'obligations': next(e['obligations'] for e in entries if e['section'] == path),
                      'requirements_hash': digest(next(e['source_requirements'] for e in entries if e['section'] == path)),
                      'material_versions': material_versions(choice.materials)}
               for path, choice in assessments.items() if path in selectable}
    all_reviews = {**build_state.read(tid).get('guide_assessments', {}), **reviews}
    content = content.split('\n## 材料适用性核实', 1)[0]
    if all_reviews:
        content += '\n## 材料适用性核实\n\n' + '\n'.join(
            f'- {path}｜{item["material"]}｜{item["conclusion"]}｜{_cell(item["reason"])}｜依据：{_cell("；".join(item["evidence"]))}'
            for path, review in all_reviews.items() for item in review['assessments']) + '\n'
    problems = build_state.save_planned_guide(tid, session, record['action_id'], content, corrected=returned, assessments=reviews)
    if problems:
        return {'saved': False, 'blocked': True, 'issues': problems}
    return {'saved': True, 'reselected': sorted(returned), 'message': '写作指引及依据已保存。',
            'gaps': [f"{row['章节路径']}：{row['缺口']}" for row in rows if row['缺口'] != '—']}
