"""Document-local input discovery and authentic per-lot answer receipts."""
from __future__ import annotations

import json
import re
from pathlib import Path
from shutil import copy2
from tempfile import TemporaryDirectory

from .. import artifact_store
from ..markdown import iter_tables
from . import bidder, build_state, lot_analysis, lots, page_flow
from .errors import BusinessError
from ..tools.validate_analysis import citation_ranges
from ..tools.body_contract import is_pricing


def _path(tid):
    return artifact_store.meta_dir(tid) / 'lot-inputs.json'


def section_dependencies(tid):
    """Use registered section relationships; never infer them from similar titles."""
    if not lots.metadata(tid) or not _path(tid).is_file():
        return {}
    result = {}
    for field in json.loads(_path(tid).read_text()).get('fields', []):
        if field['origin'] == 'derived':
            for target in field['sections']:
                result.setdefault(target, []).extend(path for path in field.get('depends_on', [])
                                                     if path.startswith('body/') and path != target)
    return {path: sorted(set(dependencies)) for path, dependencies in result.items()}


def _basis(tid):
    lot, _ = lot_analysis.scope(tid)
    guide = artifact_store.work_dir(tid) / 'body/写作指引.md'
    return page_flow.digest({'lot': lot['label'], 'source': page_flow.analysis_source_version(tid),
                            'directory': page_flow.directory(tid), 'bidder': bidder.basis(tid),
                            'guide': page_flow.file_hash(guide) if guide.is_file() else None})


def _id(value):
    return 'input-' + page_flow.digest(value)[:16]


def _pricing_input(field, current):
    sections = [s for s in current['sections'] if s['path'] in field['sections']]
    return is_pricing(field['label']) or bool(sections) and all(is_pricing(s['title']) for s in sections)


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
    basis = _basis(tid)
    replan = bool(registered and registered['basis'] != basis)
    previous_inputs = _previous_inputs(tid, registered) if replan else registered.get('previous_inputs', {})
    if replan:
        registered = {}
    from .outline_reconciliation import project_requirements
    return {**project_requirements(tid), 'package': lot['label'], 'basis': basis, 'sections': result, 'slots': list(slots.values()), 'slot_groups': groups,
            'replan': replan, 'previous_inputs': previous_inputs,
            'registered': {'fields': registered.get('fields', []), 'section_decisions': registered.get('decisions', {})},
            'bidder': bidder.status(tid).get('snapshot'),
            'instructions': '按当前basis及实际sections/slots逐批登记，最终完整覆盖且不重复；同id机器项可定向更正，已有真实用户值保留。先读取主体和匹配资料；公司事实用asset，填实际asset_id和value；人员匹配成功也填comment提醒核对投入，未匹配用deferred留空批注。原文明示服务承诺和偏离用response填写默认承诺/无偏离、全部响应及evidence/comment；未知承诺参数用deferred，不提问、不因required待补阻断。默认响应不代表已证明的企业能力。报价原位留空仅批注。bidder/source为真实已有值，derived只处理有来源的生成规则；input仅留给授权范围外具体决策。模板外的正文义务也登记；section_decisions覆盖全部body路径。工具生成现有承诺文件和Word批注待办，正文写手须实际落批注。previous_inputs中的真实用户值保持，不重复问卷；未完成的章节/空位继续追加登记。'}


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


def _previous_inputs(tid, receipt):
    retained = dict(receipt.get('previous_inputs', {}))
    values = _values(tid)
    for field in receipt.get('fields', []):
        value = values.get(field['id'])
        if field['origin'] == 'input' and value and value['status'] in ('已确认', '默认响应', '明确待补'):
            retained[field['id']] = {'label': field['label'], **value}
    return retained


def user_content(tid, content, base_hash):
    """Explicit workbench edits may change values; a model cannot call this boundary."""
    if not lots.metadata(tid):
        return
    if not _path(tid).is_file():
        raise ValueError('请先根据本包实际模板登记输入，再编辑确认值')
    receipt = json.loads(_path(tid).read_text())
    if (receipt['basis'] != _basis(tid) or receipt['document_hash'] != base_hash
            or page_flow.file_hash(artifact_store.work_dir(tid) / 'body/关键事实与承诺.md') != base_hash):
        raise ValueError('本包输入依据或编辑版本已变化，请先重新生成承诺清单，再核对并保存')
    tables = list(iter_tables(content))
    values = _values(tid, content)
    if len(tables[0][2]) != len(receipt['fields']) or set(values) != {f['id'] for f in receipt['fields']}:
        raise ValueError('本包事实ID必须完整且唯一，请保留清单行，只编辑值、状态和来源')
    for f in receipt['fields']:
        value = values[f['id']]
        allowed = ('生成规则',) if f['origin'] == 'derived' else ('已确认', '默认响应', '明确待补')
        if value['status'] not in allowed or (value['status'] != '明确待补' and not value['value'].strip()):
            raise ValueError('填写实际值或保留默认响应；尚缺内容可留空标为明确待补，并在对应Word位置批注')
    return receipt


def save_user_content(tid, content, base_hash):
    with artifact_store.write_lock():
        receipt = user_content(tid, content, base_hash)
        before, after = _values(tid), _values(tid, content)
        for field in receipt['fields']:
            if field['origin'] != 'derived' and before[field['id']] != after[field['id']]:
                field['origin'] = 'input'
        _write_documents(tid, content, receipt)


def _write_documents(tid, content, receipt):
    """Caller holds the publication lock; failed saves restore both existing files."""
    document = artifact_store.work_dir(tid) / 'body/关键事实与承诺.md'
    targets = (document, _path(tid))
    artifact_store.meta_dir(tid).mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.lot-input-save-', dir=artifact_store.meta_dir(tid)) as temporary:
        backups = {}
        for index, target in enumerate(targets):
            backup = Path(temporary) / str(index) if target.is_file() else None
            if backup is not None:
                copy2(target, backup)
            backups[target] = backup
        try:
            artifact_store._atomic_write(document, content)
            receipt['document_hash'] = page_flow.file_hash(document)
            artifact_store._atomic_write(_path(tid), json.dumps(receipt, ensure_ascii=False))
        except Exception:
            for target, backup in backups.items():
                if backup is None:
                    target.unlink(missing_ok=True)
                else:
                    backup.replace(target)
            raise


def _save_doc(tid, receipt, values):
    lot, _ = lot_analysis.scope(tid)
    text = [f'# {lot["label"]} · 关键事实与承诺', '', '| ID | 事项 | 状态 | 值 | 来源 |', '|---|---|---|---|---|']
    for field in receipt['fields']:
        value = values[field['id']]
        text.append('| ' + ' | '.join(_cell(x) for x in (field['id'], field['label'], value['status'], value['value'], value['source'])) + ' |')
    comments = [field for field in receipt['fields'] if field.get('comment')]
    if comments:
        text += ['', '## Word批注待办', '', '以下是正文写手须实际添加的Word批注，尚不代表已完成：', '']
        for field in comments:
            for section in field['sections']:
                text.append('- ' + _clean(section) + '｜' + _clean(field['label']) + '：' + _clean(field['comment']))
    unused = {key: value for key, value in receipt.get('previous_inputs', {}).items()
              if not any(field['id'] == key and field['label'] == value['label'] for field in receipt['fields'])}
    if unused:
        text += ['', '## 此前用户输入（本轮未采用，供核对）', '']
        text += ['> ' + _clean(value['label']) + '：' + _clean(value['value']) for value in unused.values()]
    content = '\n'.join(text) + '\n'
    _write_documents(tid, content, receipt)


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
    replan = bool(previous and previous['basis'] != basis)
    if previous:
        path = artifact_store.work_dir(tid) / 'body/关键事实与承诺.md'
        if previous['document_hash'] != page_flow.file_hash(path):
            raise BusinessError(409, '输入清单已被修改，请先读取当前内容，不能覆盖')
    available = {s['id']: s for s in current['slots']}
    groups = {g['id']: g['slot_ids'] for g in current['slot_groups']}
    fields = [{**f, 'slot_ids': [sid for key in f['slot_ids'] for sid in groups.get(key, [key])]} for f in fields]
    old_fields = previous['fields'] if previous and not replan else []
    updating = {field['id'] for field in fields}
    retained_values = _values(tid) if previous else {}
    protected = {field['id'] for field in old_fields if field['origin'] == 'input'
                 and retained_values.get(field['id'], {}).get('status') in ('已确认', '默认响应', '明确待补')}
    fields = [field for field in fields if field['id'] not in protected]
    old_fields = [field for field in old_fields if field['id'] not in updating or field['id'] in protected]
    previous_inputs = _previous_inputs(tid, previous) if replan else previous.get('previous_inputs', {}) if previous else {}
    fields = [{**field, 'origin': 'input'} if field['id'] in previous_inputs
              and previous_inputs[field['id']]['label'] == field['label'] else field for field in fields]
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
    fields = [{**f, 'origin': 'format', 'required': False} if _pricing_input(f, current) else f for f in fields]
    origins = {f['id']: 'format' if _pricing_input(f, current) else f['origin'] for f in [*old_fields, *fields]}
    values, meta = _values(tid) if previous and not replan else {}, list(old_fields)
    data = lot_analysis.sources(tid)
    for field in fields:
        field.setdefault('comment', '')
        if not field['sections'] or not set(field['sections']) <= section_paths:
            raise BusinessError(422, '输入项必须关联当前真实章节')
        if any(available[s]['section'] not in field['sections'] for s in field['slot_ids']):
            raise BusinessError(422, '模板空位与关联章节不一致')
        origin, value, source = field['origin'], '', ''
        pricing = _pricing_input(field, current)
        if pricing:
            value, source = '', '报价不处理，仅在原文添加Word批注请用户后续补充'
        elif origin == 'derived':
            dependencies = field.get('depends_on', [])
            if not field['slot_ids'] or not field.get('rule', '').strip() or not dependencies:
                raise BusinessError(422, '生成规则须关联真实模板空位、说明rule并声明depends_on；不能代替缺失用户事实')
            if any(d not in section_paths and (d not in origins or origins[d] in ('derived', 'format', 'deferred')) for d in dependencies):
                raise BusinessError(422, '生成规则只能依赖实际成稿或有来源的事实，不能循环或引用待补内容')
            value, source = field['rule'], '生成依赖：' + '、'.join(dependencies)
        elif origin == 'asset':
            from .. import db
            item = db.kb_get_item(field.get('asset_id', ''))
            if not item or item['company_id'] != bidder.require_confirmed(tid)['company_id']:
                raise BusinessError(422, '匹配资料须属于当前已确认投标主体')
            value, source = field.get('value', ''), item['id'] + '｜' + item['title']
        elif origin == 'response':
            value = field.get('value', '')
            source = '招标要求及用户授权的默认响应策略'
            if field.get('evidence'):
                _, cited = lot_analysis.select(tid, field['evidence'], data)
                source += '｜' + cited
            field['comment'] = field.get('comment') or '本项按招标要求默认承诺／无偏离并全部响应，请核对实际履约安排和偏离情况。'
        elif origin == 'deferred':
            value, source = '', '待补，仅Word批注，不单独询问'
            field['comment'] = field.get('comment') or ('本项尚未取得可采用内容，请补充核对：' + field['label'])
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
        if origin == 'input':
            retained = previous_inputs.get(field['id'])
            if retained and retained['label'] == field['label']:
                value, source = retained['value'], retained['source']
        retained = previous_inputs.get(field['id'])
        state = ('明确待补' if pricing or origin == 'deferred' else '默认响应' if origin == 'response'
                 else retained['status'] if origin == 'input' and retained and retained['label'] == field['label']
                 else '待确认' if origin == 'input' else '生成规则' if origin == 'derived' else '已确认')
        values[field['id']] = {'status': state, 'value': value, 'source': source}
        meta.append({k: field[k] for k in ('id', 'label', 'sections', 'slot_ids', 'required', 'origin', 'comment')})
    with artifact_store.write_lock():
        current_receipt = json.loads(_path(tid).read_text()) if _path(tid).is_file() else None
        if current_receipt != previous:
            raise BusinessError(409, '输入登记已由另一调用更新，请重新读取后只追加未登记部分')
        if previous and previous['document_hash'] != page_flow.file_hash(artifact_store.work_dir(tid) / 'body/关键事实与承诺.md'):
            raise BusinessError(409, '输入清单已被编辑，请重新核对，未覆盖')
        if _basis(tid) != basis:
            raise BusinessError(409, '登记期间依据已变化，请重新读取当前输入')
        if replan:
            from .workbench import _push_restore_point
            _push_restore_point(artifact_store.work_dir(tid) / 'body/关键事实与承诺.md')
        receipt = {'basis': basis, 'fields': meta,
                   'decisions': {**(previous['decisions'] if previous and not replan else {}), **section_decisions},
                   'answers': previous['answers'] if previous and not replan else {}, 'previous_inputs': previous_inputs}
        _save_doc(tid, receipt, values)
    return status(tid)


def status(tid):
    if not _path(tid).is_file():
        return {'ok': False, 'pending': [], 'error': '请先用lot_input_context读取实际模板并用plan_lot_inputs登记本包输入'}
    receipt = json.loads(_path(tid).read_text())
    path = artifact_store.work_dir(tid) / 'body/关键事实与承诺.md'
    if receipt['basis'] != _basis(tid) or not path.is_file() or receipt['document_hash'] != page_flow.file_hash(path):
        return {'ok': False, 'pending': [], 'error': '本包输入依据或人工内容已变化，请用lot_input_context读取当前依据并重新登记；此前用户值保留供核对'}
    values = _values(tid)
    current = context(tid)
    consumed = {sid for f in receipt['fields'] for sid in f['slot_ids']}
    remaining_sections = [s['path'] for s in current['sections'] if s['path'] not in receipt['decisions']]
    remaining_slots = [s for s in current['slots'] if s['id'] not in consumed]
    if remaining_sections or remaining_slots:
        return {'ok': False, 'complete': False, 'pending': [], 'remaining_sections': remaining_sections,
                'remaining_slots': remaining_slots, 'slot_groups': current['slot_groups'],
                'error': '输入计划尚未完整，请继续plan_lot_inputs只追加剩余章节/slot；全部登记后才开放原生提问，不能写正文'}
    pending = [f for f in receipt['fields'] if f['origin'] == 'input' and not _pricing_input(f, current)
               and values[f['id']]['status'] == '待确认']
    return {'ok': not pending, 'complete': True,
            'pending': [{'id': f['id'], 'question': f['label'], 'required': f['required'],
                         'previous_value': values[f['id']]['value']} for f in pending],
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
