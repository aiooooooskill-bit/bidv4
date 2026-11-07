"""Document-local input discovery and authentic per-lot answer receipts."""
from __future__ import annotations

import json
import re

from .. import artifact_store
from ..markdown import iter_tables
from . import bidder, build_state, lot_analysis, lots, page_flow
from .errors import BusinessError
from ..tools.validate_analysis import citation_ranges


def _path(tid):
    return artifact_store.meta_dir(tid) / 'lot-inputs.json'


def _basis(tid):
    lot, _ = lot_analysis.scope(tid)
    guide = artifact_store.work_dir(tid) / 'body/写作指引.md'
    return page_flow.digest({'lot': lot['label'], 'source': page_flow.analysis_source_version(tid),
                            'directory': page_flow.directory(tid), 'bidder': bidder.basis(tid),
                            'guide': page_flow.file_hash(guide) if guide.is_file() else None})


def _id(value):
    return 'input-' + page_flow.digest(value)[:16]


def context(tid):
    lot, _ = lot_analysis.scope(tid)
    directory = page_flow.directory(tid)
    if not directory:
        raise BusinessError(409, '请先发布本包当前目录')
    data = lot_analysis.sources(tid)
    sections = build_state.sections(tid)
    slots = {}
    from ..tools.body_contract import _iter_nodes, section_identity, document_name
    nodes = {(document_name(doc), section_identity(node)): node for doc in directory['content']['response_documents']
             for node in _iter_nodes(doc['directory'])}
    result = []
    for section in sections:
        node = nodes[(section['volume'], section['title'])]
        found = []
        if node.get('交付形态') in ('模板或附件填充', '混合'):
            refs = citation_ranges(node.get('依据', ''), list(data), {'file': None})
            for name, start, end in refs:
                text = '\n'.join(data[name]['lines'][start - 1:end])
                for table_line, headers, rows in iter_tables(text):
                    for line, cells in rows:
                        for col, cell in enumerate(cells):
                            if cell.strip():
                                continue
                            left = next((v for v in reversed(cells[:col]) if v.strip()), '')
                            header = headers[col] if headers and col < len(headers) else ''
                            label = ' / '.join(dict.fromkeys(x for x in (left, header) if x))
                            # Group repeated blanks of the same actual field, not by a global field vocabulary.
                            key = _id([section['path'], name, start + table_line - 1, col, label])
                            slot = slots.setdefault(key, {'id': key, 'label': label, 'section': section['path'],
                                                       'source': name, 'lines': [], 'column': col + 1})
                            slot['lines'].append(start + line - 1)
                            if key not in found:
                                found.append(key)
                for offset, raw in enumerate(text.splitlines(), start):
                    if re.search(r'_{2,}|【\s*】|（\s{2,}）', raw):
                        key = _id([section['path'], name, offset, raw])
                        slots[key] = {'id': key, 'label': raw.strip(), 'section': section['path'],
                                      'source': name, 'lines': [offset]}
                        found.append(key)
        result.append({'path': section['path'], 'title': node['目录名称'],
                       'delivery': node.get('交付形态'), 'source': node.get('依据', ''), 'slots': found})
    groups = [{'id': 'group-' + _id(s['path']), 'section': s['path'], 'slot_ids': s['slots']} for s in result if s['slots']]
    registered = json.loads(_path(tid).read_text()) if _path(tid).is_file() else {}
    return {'package': lot['label'], 'basis': _basis(tid), 'sections': result, 'slots': list(slots.values()), 'slot_groups': groups,
            'registered': {'fields': registered.get('fields', []), 'section_decisions': registered.get('decisions', {})},
            'bidder': bidder.status(tid).get('snapshot'),
            'instructions': 'plan_lot_inputs.basis必须逐字复制本结果的64位basis版本值，不能填写说明文字。按实际章节逐批追加登记，section_decisions填写本批实际path的取舍。只追加registered中尚未登记的事项。最终必须覆盖sections中每个path（含无slot的封面等章节）及所有slot且恰好一次；未完整时工具返回remaining_sections/remaining_slots，必须继续原生plan_lot_inputs，不能只用文字声明下一步。所有slot恰好分配一次，可按同一事实/生成规则合并多个slot。若同一章节所有空位确实共用一条生成规则，可在slot_ids中直接引用slot_groups的group id，程序展开完整覆盖；不能同时引用该组和其成员。同一章节有多种事实仍分别关联实际slot。input等待用户；bidder/source须有真实来源；format仅用于无标签纯排版空白。derived用于由本清单事实或实际成稿生成的序号、定位、响应说明等，必须填写rule和depends_on（真实事实id或body路径），不记录为已确认事实。条件性填写在rule写明条件并依赖相应用户事实；不能把缺失报价、资质证明、人员或履约承诺作为derived跳过。正文承诺缺值也登记input。不预设业务字段；不要让用户填写页码或其他成稿才能确定的内容。'}


def _clean(value):
    return re.sub(r'\s+', ' ', str(value)).strip()


def _cell(value):
    return _clean(value).replace('\\', '\\\\').replace('|', '\\|')


def _values(tid, content=None):
    path = artifact_store.work_dir(tid) / 'body/关键事实与承诺.md'
    if not path.is_file():
        return {}
    tables = list(iter_tables(path.read_text() if content is None else content))
    if len(tables) != 1 or tables[0][1] != ['ID', '事项', '状态', '值', '来源']:
        raise BusinessError(409, '本包输入清单已被编辑，请先核对，未覆盖')
    return {cells[0]: {'status': cells[2], 'value': cells[3], 'source': cells[4]} for _, cells in tables[0][2] if len(cells) == 5}


def user_content(tid, content, base_hash, *, saved=False):
    """Explicit workbench edits may change values; a model cannot call this boundary."""
    if not lots.metadata(tid):
        return
    if not _path(tid).is_file():
        raise ValueError('请先根据本包实际模板登记输入，再编辑确认值')
    receipt = json.loads(_path(tid).read_text())
    if receipt['basis'] != _basis(tid) or receipt['document_hash'] != base_hash:
        raise ValueError('本包输入依据或编辑版本已变化，请重新核对')
    tables = list(iter_tables(content))
    values = _values(tid, content)
    if len(tables[0][2]) != len(receipt['fields']) or set(values) != {f['id'] for f in receipt['fields']}:
        raise ValueError('本包事实ID必须完整且唯一，请保留清单行，只编辑值、状态和来源')
    for f in receipt['fields']:
        value = values[f['id']]
        allowed = ('生成规则',) if f['origin'] == 'derived' else ('已确认', '明确待补')
        if value['status'] not in allowed or not value['value'].strip() or (f['required'] and f['origin'] != 'derived' and value['status'] != '已确认'):
            raise ValueError('请填写实际值并标为已确认；非必需事项可明确待补，必需事项不能留空')
    if saved:
        receipt['document_hash'] = page_flow.file_hash(artifact_store.work_dir(tid) / 'body/关键事实与承诺.md')
        artifact_store._atomic_write(_path(tid), json.dumps(receipt, ensure_ascii=False))


def _save_doc(tid, receipt, values):
    lot, _ = lot_analysis.scope(tid)
    text = [f'# {lot["label"]} · 关键事实与承诺', '', '| ID | 事项 | 状态 | 值 | 来源 |', '|---|---|---|---|---|']
    for field in receipt['fields']:
        value = values[field['id']]
        text.append('| ' + ' | '.join(_cell(x) for x in (field['id'], field['label'], value['status'], value['value'], value['source'])) + ' |')
    content = '\n'.join(text) + '\n'
    artifact_store._atomic_write(artifact_store.work_dir(tid) / 'body/关键事实与承诺.md', content)
    receipt['document_hash'] = page_flow.file_hash(artifact_store.work_dir(tid) / 'body/关键事实与承诺.md')
    artifact_store._atomic_write(_path(tid), json.dumps(receipt, ensure_ascii=False))


def plan(tid, basis, fields, section_decisions):
    current = context(tid)
    if not re.fullmatch(r'[0-9a-f]{64}', basis):
        raise BusinessError(422, 'basis不是包名或说明文字，必须逐字复制lot_input_context返回的64位basis。本轮basis=' + current['basis'] + '；请保留同一轮上下文的slots和sections，不自行编造')
    if basis != current['basis']:
        raise BusinessError(409, '本包原文、目录、主体或指引已变化，请重新读取输入上下文')
    section_paths = {s['path'] for s in current['sections']}
    if not set(section_decisions) <= section_paths or any(not v.strip() for v in section_decisions.values()):
        raise BusinessError(422, '须对当前全部章节说明所需输入或已有依据：' + json.dumps({
            'unknown': sorted(set(section_decisions) - section_paths),
            'empty': [k for k,v in section_decisions.items() if not v.strip()]}, ensure_ascii=False))
    previous = json.loads(_path(tid).read_text()) if _path(tid).is_file() else None
    if previous:
        path = artifact_store.work_dir(tid) / 'body/关键事实与承诺.md'
        if previous['basis'] != basis or previous['document_hash'] != page_flow.file_hash(path):
            raise BusinessError(409, '输入计划依据或人工内容已变化，不能追加覆盖')
        if status(tid).get('complete'):
            raise BusinessError(409, '已完成本包输入登记，请复用并通过原生问答确认，不能重建覆盖')
        if any(k in previous['decisions'] and v != previous['decisions'][k] for k,v in section_decisions.items()):
            raise BusinessError(409, '已有章节取舍须保留，请只追加未登记章节')
    available = {s['id']: s for s in current['slots']}
    groups = {g['id']: g['slot_ids'] for g in current['slot_groups']}
    fields = [{**f, 'slot_ids': [sid for key in f['slot_ids'] for sid in groups.get(key, [key])]} for f in fields]
    old_fields = previous['fields'] if previous else []
    consumed = [sid for f in [*old_fields, *fields] for sid in f['slot_ids']]
    if len(consumed) != len(set(consumed)) or not set(consumed) <= set(available):
        invalid = sorted(set(consumed) - set(available))
        repeated = sorted({key for key in consumed if consumed.count(key) > 1})
        raise BusinessError(422, '必须逐项覆盖本轮实际模板空位；只修正以下关联，不重建已正确事项：' +
                            json.dumps({'unknown': invalid, 'duplicate': repeated}, ensure_ascii=False))
    if not fields and not section_decisions:
        raise BusinessError(422, '请追加实际章节取舍或编制输入，不能提交空登记')
    ids = [f['id'] for f in [*old_fields, *fields]]
    if len(ids) != len(set(ids)) or any(not re.fullmatch(r'[a-zA-Z0-9_-]{1,80}', k) for k in ids):
        raise BusinessError(422, '事实标识须为本任务内不重复的字母、数字、下划线或连字符')
    origins = {f['id']: f['origin'] for f in [*old_fields, *fields]}
    values, meta = _values(tid) if previous else {}, list(old_fields)
    data = lot_analysis.sources(tid)
    for field in fields:
        if not field['sections'] or not set(field['sections']) <= section_paths:
            raise BusinessError(422, '输入项必须关联当前真实章节')
        if any(available[s]['section'] not in field['sections'] for s in field['slot_ids']):
            raise BusinessError(422, '模板空位与关联章节不一致')
        origin, value, source = field['origin'], '', ''
        if origin == 'derived':
            dependencies = field.get('depends_on', [])
            if not field['slot_ids'] or not field.get('rule', '').strip() or not dependencies:
                raise BusinessError(422, '生成规则须关联真实模板空位、说明rule并声明depends_on；不能代替缺失用户事实')
            if any(d not in section_paths and (d not in origins or origins[d] in ('derived', 'format')) for d in dependencies):
                raise BusinessError(422, '生成规则只依赖实际成稿body路径或本清单input/bidder/source事实，不能循环或引用不存在的输入')
            value, source = field['rule'], '生成依赖：' + '、'.join(dependencies)
        elif origin == 'format':
            if not field['slot_ids'] or any(available[s]['label'] for s in field['slot_ids']):
                raise BusinessError(422, '带实际字段标签的空位不能作为纯排版跳过')
            value, source = '纯排版空白', '模板结构'
        elif origin == 'bidder':
            value = current['bidder']
            for key in field['snapshot_path'].split('.'):
                if not key or not isinstance(value, dict) or key not in value:
                    raise BusinessError(422, '主体路径不对应已确认快照')
                value = value[key]
            if isinstance(value, (dict, list)) or not _clean(value):
                raise BusinessError(422, '主体快照未提供该事实，须向用户确认')
            source = '已确认投标主体'
        elif origin == 'source':
            if not field.get('evidence'):
                raise BusinessError(422, '原文已有值必须给出真实原文片段')
            if field['evidence'].get('exclude'):
                raise BusinessError(422, '编制输入须选择真实值，不能通过排除条款生成事实')
            value, source = lot_analysis.select(tid, field['evidence'], data)
        elif origin != 'input':
            raise BusinessError(422, '未知输入来源')
        value = _clean(value)
        values[field['id']] = {'status': '待确认' if origin == 'input' else '生成规则' if origin == 'derived' else '已确认', 'value': value, 'source': source}
        meta.append({k: field[k] for k in ('id', 'label', 'sections', 'slot_ids', 'required', 'origin')})
    with artifact_store.write_lock():
        current_receipt = json.loads(_path(tid).read_text()) if _path(tid).is_file() else None
        if current_receipt != previous:
            raise BusinessError(409, '输入登记已由另一调用更新，请重新读取后只追加未登记部分')
        if previous and previous['document_hash'] != page_flow.file_hash(artifact_store.work_dir(tid) / 'body/关键事实与承诺.md'):
            raise BusinessError(409, '输入清单已被编辑，请重新核对，未覆盖')
        receipt = {'basis': basis, 'fields': meta, 'decisions': {**(previous['decisions'] if previous else {}), **section_decisions}, 'answers': {}}
        _save_doc(tid, receipt, values)
    return status(tid)


def status(tid):
    if not _path(tid).is_file():
        return {'ok': False, 'pending': [], 'error': '请先用lot_input_context读取实际模板并用plan_lot_inputs登记本包输入'}
    receipt = json.loads(_path(tid).read_text())
    path = artifact_store.work_dir(tid) / 'body/关键事实与承诺.md'
    if receipt['basis'] != _basis(tid) or not path.is_file() or receipt['document_hash'] != page_flow.file_hash(path):
        return {'ok': False, 'pending': [], 'error': '本包输入依据或人工内容已变化，请先核对，未自动覆盖'}
    values = _values(tid)
    current = context(tid)
    consumed = {sid for f in receipt['fields'] for sid in f['slot_ids']}
    remaining_sections = [s['path'] for s in current['sections'] if s['path'] not in receipt['decisions']]
    remaining_slots = [s for s in current['slots'] if s['id'] not in consumed]
    if remaining_sections or remaining_slots:
        return {'ok': False, 'complete': False, 'pending': [], 'remaining_sections': remaining_sections,
                'remaining_slots': remaining_slots, 'slot_groups': current['slot_groups'],
                'error': '输入计划尚未完整，请继续plan_lot_inputs只追加剩余章节/slot；全部登记后才开放原生提问，不能写正文'}
    pending = [f for f in receipt['fields'] if values[f['id']]['status'] == '待确认' or
               (f['required'] and values[f['id']]['status'] == '明确待补')]
    return {'ok': not pending, 'complete': True, 'pending': [{'id': f['id'], 'question': f['label'], 'required': f['required']} for f in pending],
            'deferred': [f['label'] for f in receipt['fields'] if values[f['id']]['status'] == '明确待补'],
            'error': '本包编制输入尚未确认，请按pending中的事实id集中原生提问；结束本轮等待页面答复' if pending else None}


def answer(tid, action_id, batches):
    """Called only by the native page answer boundary, never a model-facing tool."""
    if not _path(tid).is_file():
        return
    with artifact_store.write_lock():
        readiness = status(tid)
        if readiness.get('error') and not readiness['pending']:
            raise BusinessError(409, readiness['error'])
        receipt, values = json.loads(_path(tid).read_text()), _values(tid)
        fields = {f['id']: f for f in receipt['fields']}
        changed = False
        for batch in batches:
            for reply in batch['answers']:
                key = reply['id']
                if key not in fields:
                    continue
                signature = page_flow.digest([action_id, batch['callId'], reply])
                previous = receipt['answers'].get(key)
                if previous:
                    if previous != signature and values[key]['status'] == '已确认':
                        raise BusinessError(409, '该事实已有其他答复，未覆盖')
                    if previous == signature:
                        continue
                value = _clean(reply.get('custom') or '；'.join(reply['selected']))
                if not reply.get('custom') and value in ('确认填写', '填写具体值', '确认', '已提供'):
                    raise BusinessError(422, '请选择自定义并填写实际值，不能将操作选项当作确认事实')
                deferred = '暂不提供' in reply['selected'] or bool(re.search(r'待确认|待补|暂不提供|未确定|不知道', value))
                if not value:
                    raise BusinessError(422, '请填写具体值或明确选择暂不提供')
                values[key] = {'status': '明确待补' if deferred else '已确认', 'value': value,
                               'source': '用户明确待补' if deferred else '用户答复'}
                receipt['answers'][key] = signature
                changed = True
        if changed:
            _save_doc(tid, receipt, values)
    if status(tid)['ok']:
        build_state.record_preparation(tid, 'promises')


def require(tid):
    if not lots.metadata(tid):
        return
    result = status(tid)
    if not result['ok']:
        raise BusinessError(409, result['error'])
