"""Compose the writing guide from the published directory and the model's material choices.

What a section needs follows from its directory entry: a form keeps the tender's own template
range and a pricing section is only annotated.
The model only chooses, among materials that exist, which company original or writing block
serves a section; whatever is left unchosen is recorded as a gap.
"""
from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field

from .. import artifact_store, db
from . import writing_plan

ROW = '| {章节路径} | {用途} | {招标依据} | {材料} | {采用范围} | {要求年度} | {必要适配} | {缺口} |'


class Choice(BaseModel):
    section: str = Field(description='guide_candidates 返回的章节路径，逐字照抄')
    materials: list[str] = Field(description='该章节采用的候选名称，照抄 candidates 中的 name；都不适用时填空数组')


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
    from . import bidder, build_state, delivery_materials, outline_reconciliation, outline_requirements

    bidder_state = bidder.require_confirmed(tid)
    company = bidder_state['company_id']
    requirements = outline_requirements.read(tid)
    items = outline_requirements.placements(requirements)
    templates = outline_requirements.templates(requirements)
    sources = [path.name for path in artifact_store.sources_dir(tid).iterdir() if path.is_file()]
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
        entry['rewrite'] = rewrite_brief(section)
        template = templates.get(key)
        cited = next(iter(citation_ranges(template['依据'], sources, {'file': None})), None) if template else None
        proofs = delivery_materials.proof_rules(ledger[section['path']])
        entry['proofs'] = proofs
        if section.get('generated_checklist'):
            entry['rows'] = [{**base, '用途': '资料清单', '材料': '—', '采用范围': '—'}]
        elif body_contract.is_pricing(title):
            entry['rows'] = [{**base, '用途': '报价批注', '缺口': '报价内容由用户后续自行补充',
                              '材料': 'sources/' + cited[0] if cited else '—',
                              '采用范围': f'L{cited[1]}-L{cited[2]}' if cited else '—'}]
        elif kind == '格式件' and cited:
            scope = f'L{cited[1]}-L{cited[2]}'
            entry['rows'] = [{**base, '用途': '格式件', '材料': 'sources/' + cited[0], '采用范围': scope,
                              '必要适配': '只填已确认的投标主体和授权信息'}]
        elif title == '封面':
            entry['rows'] = [{**base, '用途': '排版', '材料': '—', '采用范围': '—'}]
        elif proofs or kind in ('证明', '财报') or section['delivery'] == '模板或附件填充':
            entry['need'] = '公司原件'
            year = section['accounting_year']
            # Candidates are the originals the library's own search ranks for this section, named
            # by the title and type their owner gave them; which of them fits is the model's call.
            found = ([item['id'] for item in originals] if proofs else
                     dict.fromkeys(hit['item_id'] for hit in search_assets(title, company_id=company, limit=8)))
            for item in filter(None, map(db.kb_get_item, found)):
                if (item['company_id'] == company and (not year or writing_plan.asset_years(item) == {year})
                        and all(not delivery_materials.mismatch(item, proof, bidder_state) for proof in proofs)):
                    name = item['title'] if titles[item['title']] == 1 else f"{item['title']}（{item['file_name']}）"
                    entry['candidates'][name] = {**item, 'note': type_name(item.get('doc_type'))}
            # One original the section names outright needs no choosing: the only credit record,
            # or the only original whose own title the section title contains.
            wanted = outline_reconciliation.title_key(title)
            names = {item['id']: outline_reconciliation.title_key(item['title']) for item in entry['candidates'].values()}
            named = [item for item in entry['candidates'].values()
                     if item['id'] not in returned.get(section['path'], {})
                     and (proofs or len(names[item['id']]) >= 4 and names[item['id']] in wanted)]
            if len(named) == 1 and section['path'] not in returned:
                entry['rows'] = [{**base, '用途': '原件证明', '材料': named[0]['id'], '采用范围': '整件'}]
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
    preserved = preserved_guide_rows(tid)
    for entry in result:
        # 已退回重选的章节不再沿用目录增量前的旧选材行。
        if entry['section'] in preserved and entry['section'] not in returned:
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
    row = {**base, '用途': '技术整章', '材料': block['id'], '必要适配': '仅替换已确认的项目名称'}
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
    expected = '、'.join(rule['label'] for rule in entry['proofs'])
    return [{**entry['base'], '用途': '原件证明' if proof else '技术整章', '材料': '—', '采用范围': '—',
             '缺口': '缺少' + (expected or f"{entry['title']}{'原件' if proof else '的适用素材'}")}]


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
                           'candidates': [{'name': name, **({'note': item['note']} if item.get('note') else {})}
                                          for name, item in entry['candidates'].items()]})
        else:
            listed.append({'section': entry['section'], 'title': entry['title'],
                           'decided': f"资料库中没有{entry['need']}候选，将登记为缺口"})
    for item, entry in zip(listed, entries):
        item['obligations'] = entry['obligations']
        if entry['proofs']:
            item['evidence_conditions'] = entry['proofs']
        if entry['returned']:
            item['returned'] = entry['returned']
        if entry['rewrite']:
            item['rewrite'] = entry['rewrite']
    return {'sections': listed,
            'next': '仅提交要采用的候选，未选章节登记缺口。指引已保存时，只重新提交已退回的章节。'}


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
    chosen = {}
    for choice in map(Choice.model_validate, choices):
        chosen.setdefault(normalize_work_path(choice.section).removeprefix('work/'), []).extend(choice.materials)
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
    selectable = {entry['section'] for entry in entries if entry['candidates']}
    paths = {entry['section'] for entry in entries}
    problems.extend(f'{path}：不在当前目录中' for path in sorted(chosen.keys() - paths))
    problems.extend(f'{path}：请仅提交该节候选中的选择' for path in sorted(chosen.keys() - selectable) if chosen[path])
    for entry in entries:
        path = entry['section']
        if current and path not in returned:
            rows.extend(previous[path])
            continue
        if entry['rows'] is not None:
            rows.extend(entry['rows'])
            continue
        try:
            picked = []
            for name in dict.fromkeys(item.strip() for item in chosen.get(path, [])):
                if name not in entry['candidates']:
                    problems.append(f'{path}：不在本节的候选内：{name}')
                else:
                    picked.append(entry['candidates'][name])
            if not picked:
                rows.extend(_gap(entry))
            elif entry['need'] == '公司原件':
                rows.extend({**entry['base'], '用途': '原件证明', '材料': item['id'], '采用范围': '整件'} for item in picked)
            else:
                if any(item['id'] == AUTHORED for item in picked):
                    rows.extend(_authored_rows(entry))
                for block in picked:
                    if block['id'] != AUTHORED:
                        rows.extend(_block_rows(entry['base'], block))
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
    problems = build_state.save_planned_guide(tid, session, record['action_id'], content, corrected=returned)
    if problems:
        return {'saved': False, 'blocked': True, 'issues': problems}
    return {'saved': True, 'reselected': sorted(returned), 'message': '写作指引及依据已保存。',
            'gaps': [f"{row['章节路径']}：{row['缺口']}" for row in rows if row['缺口'] != '—']}
