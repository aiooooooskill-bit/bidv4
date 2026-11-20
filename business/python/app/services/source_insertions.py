"""Track actual DOCX source insertions independently from execution readiness."""
from .. import artifact_store
from . import page_flow, writing_plan


def _plan(tid, path, rows=None):
    from .outline_contract import published_ledger
    if rows is None:
        try:
            rows = writing_plan.for_section(tid, path)
        except (ValueError, FileNotFoundError):
            rows = []
    rows = [{key: row[key] for key in writing_plan.COLUMNS} for row in rows]
    if not any(row['材料'].startswith('sources/') and row['材料'].lower().endswith('.docx') for row in rows):
        return '', []
    ledger = published_ledger(tid)
    from . import build_state
    section = next((s for s in build_state.sections(tid) if s['path'] == path), None)
    entries = build_state.section_deliverables(tid, [section]).get(path, {}) if ledger and section else {}
    templates = {(name, f'L{start}-L{end}') for entry in entries.values() if not entry.get('inherited')
                 for name, start, end in entry.get('template', [])}
    context = page_flow.digest({'section': path, 'rows': rows,
                               'sources': page_flow.source_basis(tid),
                               'directory': ledger['version'] if ledger else None})
    items = []
    for index, row in enumerate(rows):
        material = row['材料']
        if not material.startswith('sources/') or not material.lower().endswith('.docx'):
            continue
        name = writing_plan.source_name(material)
        if (name, row['采用范围']) not in templates:
            raise ValueError(path + '：指引原件范围与当前要求台账不一致，请先回查并修正台账及指引，不能独立覆盖模板范围')
        key = 'i' + page_flow.digest([context, index])[:20]
        items.append(dict(id=key, context=context, source=name, scope=row['采用范围'], row=index, extra=False))
    return context, items


def items(tid, path, stored=None):
    return _plan(tid, path)[1]


def apply(tid, path, value, events):
    """Called under the section publication lock; stale events never clear current items."""
    context, _ = _plan(tid, path)
    issues = value.setdefault('source_insertion_issues', {}).setdefault(path, {})
    for item, success, message in events:
        if item['context'] != context:
            raise ValueError('插入期间来源、目录或本节指引已变化，请按当前依据重新定位')
        if success:
            issues.pop(item['id'], None)
        else:
            issues[item['id']] = {**item, 'message': message}
    if not issues:
        value['source_insertion_issues'].pop(path, None)


def pending(tid, path, stored=None, doc=None):
    from . import build_state
    from ..tools.docx_ops import original_usage
    from docx import Document
    stored = build_state.read(tid) if stored is None else stored
    try:
        planned = items(tid, path, stored)
    except ValueError as error:
        return [dict(id='invalid-' + page_flow.digest(path)[:20], source='', scope='', message=str(error))]
    if not planned:
        return []
    target = artifact_store.work_dir(tid) / path
    if doc is None and target.is_file():
        doc = Document(target)
    receipts = original_usage(doc) if doc is not None else {}
    adopted = {receipt.get('item_id') for receipt in receipts.values()}
    issues = stored.get('source_insertion_issues', {}).get(path, {})
    return [dict(id=item['id'], source=item['source'], scope=item['scope'],
                 message=(issues.get(item['id']) or {}).get('message') or '原件尚未插入，引用待定位')
            for item in planned if item['id'] not in adopted]


def staged_result(tid, path, item, success, message=''):
    from . import section_write, build_state
    event = (item, success, message)
    if section_write.source_result(event):
        return
    with artifact_store.write_lock():
        value = build_state.read(tid)
        apply(tid, path, value, [event])
        build_state.save(tid, value)
