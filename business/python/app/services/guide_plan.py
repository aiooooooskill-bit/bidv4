"""Compose the writing guide from the published directory and the model's material choices.

What a section needs follows from its directory entry: a form keeps the tender's own template
range, a pricing section is only annotated, a block adopted in the outline is already bound.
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
    materials: list[str] = Field(default_factory=list, description='该章节采用的候选名称，照抄 candidates 中的 name；都不适用时填空数组')


def _cell(value):
    return str(value).replace('|', '｜').replace('\n', ' ').strip() or '—'


def _sections(tid):
    """Each body section with what the directory already settles and what is left to choose."""
    from collections import Counter
    from ..knowledge.search import search_assets
    from ..knowledge.types import type_name
    from ..tools import body_contract
    from ..tools.validate_analysis import citation_ranges
    from . import bidder, build_state, outline_compose, outline_requirements

    company = bidder.require_confirmed(tid)['company_id']
    requirements = outline_requirements.read(tid)
    items = outline_requirements.placements(requirements)
    templates = outline_requirements.templates(requirements)
    sources = [path.name for path in artifact_store.sources_dir(tid).iterdir() if path.is_file()]
    blocks = {block['title']: block for block in outline_compose.material_blocks()}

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
    for section in build_state.sections(tid):
        key = section['requirement_ids'][-1] if section['requirement_ids'] else None
        row = items.get(key, {})
        title, kind = section['display_title'], row.get('类型', '')
        base = {'章节路径': section['path'], '招标依据': section['evidence'], '要求年度': section['accounting_year'] or '—',
                '必要适配': '—', '缺口': '—'}
        entry = {'section': section['path'], 'title': title, 'base': base, 'rows': None, 'candidates': {}}
        template = templates.get(key)
        cited = next(iter(citation_ranges(template['依据'], sources, {'file': None})), None) if template else None
        if body_contract.is_pricing(title):
            entry['rows'] = [{**base, '用途': '报价批注', '缺口': '报价内容由用户后续自行补充',
                              '材料': 'sources/' + cited[0] if cited else '—',
                              '采用范围': f'L{cited[1]}-L{cited[2]}' if cited else '—'}]
        elif kind == '格式件' and cited:
            scope = f'L{cited[1]}-L{cited[2]}'
            try:
                writing_plan.template_range(tid, cited[0], scope, section['evidence'])
                entry['rows'] = [{**base, '用途': '格式件', '材料': 'sources/' + cited[0], '采用范围': scope,
                                  '必要适配': '只填已确认的投标主体和授权信息'}]
            except ValueError as error:
                # The range was pointed at in the outline; a guide cannot repair it, so it is named as a gap.
                entry['rows'] = [{**base, '用途': '格式件', '材料': '—', '采用范围': '—',
                                  '缺口': f'原文格式范围 {scope} 需核对：{error}'}]
        elif title == '封面':
            entry['rows'] = [{**base, '用途': '排版', '材料': '—', '采用范围': '—'}]
        elif kind in ('证明', '财报') or section['delivery'] == '模板或附件填充':
            entry['need'] = '公司原件'
            year = section['accounting_year']
            # Candidates are the originals the library's own search ranks for this section, named
            # by the title and type their owner gave them; which of them fits is the model's call.
            found = dict.fromkeys(hit['item_id'] for hit in search_assets(title, company_id=company, limit=8))
            for item in filter(None, map(db.kb_get_item, found)):
                if item['company_id'] == company and (not year or writing_plan.asset_years(item) == {year}):
                    name = item['title'] if titles[item['title']] == 1 else f"{item['title']}（{item['file_name']}）"
                    entry['candidates'][name] = {**item, 'note': type_name(item.get('doc_type'))}
        elif row.get('说明', '').startswith('采用素材库') and title in blocks:
            entry['rows'] = _block_rows(base, blocks[title])
        else:
            entry['need'] = '撰写素材'
            for name in outline_compose._candidates(title + ' ' + source_text(section['evidence']), blocks):
                entry['candidates'][name] = blocks[name]
        result.append(entry)
    return result


def _block_rows(base, block):
    """One row per outermost complete chapter the block authorises."""
    from ..knowledge import materials_lib
    stored = db.mt_get_block(block['id'])
    file = db.mt_get_file(stored['file_id'])
    row = {**base, '用途': '技术整章', '材料': block['id'], '必要适配': '仅替换已确认的项目名称'}
    if Path(file['file_name']).suffix.lower() == '.pdf':
        return [{**row, '采用范围': '整件'}]
    chapters = materials_lib.chapter_candidates(stored)
    if len(chapters) == 1:
        return [{**row, '采用范围': '整章'}]
    outer = [name for name, (lo, hi) in chapters.items()
             if not any(other != name and start <= lo and hi <= stop for other, (start, stop) in chapters.items())]
    return [{**row, '采用范围': name} for name in outer]


def _gap(entry):
    proof = entry.get('need') == '公司原件'
    return [{**entry['base'], '用途': '原件证明' if proof else '技术整章', '材料': '—', '采用范围': '—',
             '缺口': f"缺少{entry['title']}{'原件' if proof else '的适用素材'}"}]


def candidates(tid):
    listed = []
    for entry in _sections(tid):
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
    return {'sections': listed,
            'next': '对列有 candidates 的章节逐个取舍，调用 plan_guide 提交；其余章节程序已确定，不需要填写'}


def plan(tid, session, choices):
    from ..work_paths import normalize_work_path
    from . import build_state, source_evidence

    record = source_evidence.active(tid, session, kinds=('guide', 'body', 'build'))
    if record['kind'] != 'guide' and build_state.snapshot(tid)['build_preparation']['guide'] == 'ready':
        # Sections are written against the saved guide; re-planning under them would orphan that work.
        return {'saved': False, 'message': '写作指引已就绪并用于本轮制作，直接复用，不重新选材'}
    chosen = {}
    for choice in map(Choice.model_validate, choices):
        chosen.setdefault(normalize_work_path(choice.section).removeprefix('work/'), []).extend(choice.materials)
    rows, ignored, used = [], [], set()
    entries = _sections(tid)
    known = {entry['section'] for entry in entries}
    ignored += [{'section': path, 'reason': '不是当前待写章节'} for path in chosen if path not in known]
    for entry in entries:
        if entry['rows'] is not None:
            rows += entry['rows']
            continue
        picked = []
        for name in dict.fromkeys(item.strip() for item in chosen.get(entry['section'], [])):
            if name in entry['candidates']:
                picked.append(entry['candidates'][name])
            else:
                ignored.append({'section': entry['section'], 'material': name, 'reason': '不在该章节的候选内'})
        if not picked:
            rows += _gap(entry)
        elif entry['need'] == '公司原件':
            rows += [{**entry['base'], '用途': '原件证明', '材料': item['id'], '采用范围': '整件'} for item in picked]
        else:
            fresh = [block for block in picked if block['id'] not in used]
            used.update(block['id'] for block in fresh)
            ignored += [{'section': entry['section'], 'material': block['title'], 'reason': '该素材已被前面的章节采用'}
                        for block in picked if block not in fresh]
            if not fresh:
                rows += _gap(entry)
            for block in fresh:
                rows += _block_rows(entry['base'], block)
    header = '| ' + ' | '.join(writing_plan.COLUMNS) + ' |\n|' + '---|' * len(writing_plan.COLUMNS)
    content = '# 写作指引\n\n## 逐章选材计划\n\n' + header + '\n' + '\n'.join(
        ROW.format(**{column: _cell(row[column]) for column in writing_plan.COLUMNS}) for row in rows) + '\n'
    problems = build_state.guide_reference_issues(tid, content)
    if problems:
        return {'saved': False, 'issues': problems, 'ignored': ignored}
    build_state.begin_guide_candidate(tid, record['action_id'])
    draft = artifact_store.work_dir(tid) / 'body/.guide-drafts' / (record['action_id'] + '.md')
    artifact_store._atomic_write(draft, content)
    message = build_state.submit_guide_candidate(tid, session, record['action_id'])
    # The saved guide is the only copy; a leftover draft would be mistaken for a pending candidate.
    draft.unlink(missing_ok=True)
    return {'saved': message.startswith('[校验通过]'), 'message': message, 'ignored': ignored,
            'gaps': [f"{row['章节路径']}：{row['缺口']}" for row in rows if row['缺口'] != '—']}
