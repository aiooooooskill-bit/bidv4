"""Directory execution: current inputs, direct evidence and publication checks."""
from __future__ import annotations

import json

from .. import artifact_store
from ..config import data_dir
from ..read_scope import cached
from .errors import BusinessError


def path(tid):
    return data_dir() / 'outline-runs' / (tid + '.json')


def context_path(tid):
    return artifact_store.work_dir(tid) / 'outline/context.json'


def _inputs(tid):
    from .page_flow import file_hash
    root = artifact_store.task_dir(tid)
    return {str(p.relative_to(root)): file_hash(p)
            for folder in ('sources', 'work/analysis', 'work/parse')
            for p in sorted((root / folder).rglob('*')) if p.is_file()}


def _load(tid):
    p = path(tid)
    if not p.is_file():
        raise ValueError('请从目录阶段开始生成')
    return json.loads(p.read_text())


def _save(tid, value):
    artifact_store._atomic_write(path(tid), json.dumps(value, ensure_ascii=False, indent=2))


def published_compilation(tid):
    published = published_ledger(tid)
    if published is None:
        raise ValueError('原文交付台账未随当前目录发布，请重新编排并发布目录')
    return published['compilation']


def begin(tid, action_id):
    from .lot_analysis import DOCUMENTS
    from .page_flow import directory, source_selection
    task = artifact_store.task_dir(tid)
    selection = source_selection(tid)
    sources = [x for x in [selection['main'], *(s['file'] for s in selection['supplements'])] if x]
    current = directory(tid)
    baseline = current['content'] if current and current.get('user_saved_at') else None
    # Existing manually edited content must not be replaced without a reliable
    # representation of its node evidence and template locations.
    if baseline and baseline.get('registry'):
        raise ValueError('已有目录使用旧来源登记，自动生成不能覆盖；请先核对并另行处理现有目录')
    inputs = _inputs(tid)
    analysis = [f'work/analysis/{document}.md' for document in DOCUMENTS]
    if any(not (task/name).is_file() for name in analysis):
        raise ValueError('八份招标解读尚未全部生成')
    previous = _load(tid) if path(tid).is_file() else {}
    structure = previous.get('structure', []) if previous.get('inputs') == inputs else []
    published = previous.get('published')
    deliverables = previous.get('deliverables') if previous.get('inputs') == inputs else None
    compilation = previous.get('compilation') if deliverables is not None else None
    if not compilation and deliverables is not None and published and published.get('deliverables') == deliverables and published['inputs'] == inputs:
        compilation = published['compilation']
    value = {'action_id': action_id, 'inputs': inputs, 'sources': sources, 'baseline': baseline,
             'compilation': compilation, 'deliverables': deliverables, 'published': published, 'structure': structure,
             'compose': previous.get('compose') if compilation else None}
    _save(tid, value)
    from .outline_reconciliation import project_requirements
    context = {**project_requirements(tid), 'analysis_files': analysis,
               'sources': [{'source': number, 'name': name} for number, name in enumerate(sources, 1)],
               'baseline': baseline,
               'compilation_exists': bool(compilation),
               'source_deliverables': deliverables,
               'source_outline': structure,
               'delivery_checklist_path': 'work/analysis/requirements-submission.md'}
    artifact_store._atomic_write(context_path(tid), json.dumps(context, ensure_ascii=False, indent=2))
    return context


def register_deliverables(tid, session, items, structure):
    from . import outline_reconciliation, source_evidence

    with artifact_store.write_lock():
        record = source_evidence.active(tid, session, kinds=('outline',))
        value = _load(tid)
        if record['action_id'] != value['action_id'] or value['inputs'] != _inputs(tid):
            raise BusinessError(409, '当前目录执行或解读依据已变化，请重新启动目录生成')
        structure = [outline_reconciliation.SourceNode.model_validate(row).model_dump() for row in structure]
        previous = {**((value.get('published') or {}).get('deliverables') or {}),
                    **(value.get('deliverables') or {})}
        deliverables = outline_reconciliation.register(tid, items, previous, structure)
        if value.get('deliverables') != deliverables or value.get('structure') != structure:
            changes = [{'id': key, 'before': previous.get(key), 'after': item,
                        'reason': item.get('change_reason', '')}
                       for key, item in deliverables.items() if previous.get(key) != item]
            changes.extend({'id': key, 'before': item, 'after': None,
                            'reason': '本轮完整登记未包含此项，请模型回查是否确需移除，不能仅凭同名认定替代'}
                           for key, item in previous.items() if key not in deliverables)
            _save(tid, {**value, 'deliverables': deliverables, 'structure': structure,
                        'deliverable_changes': changes, 'compilation': None, 'compose': None})
    return deliverables


def deliverable_changes(tid):
    return [{'id': item['id'], 'before': item['before'], 'after': item['after'], 'reason': item['reason']}
            for item in _load(tid).get('deliverable_changes', []) if item['before'] is not None]


def published_ledger(tid):
    return cached(_published_ledger, tid, copy_result=True)


def _published_ledger(tid):
    from .page_flow import directory

    if not path(tid).is_file():
        return None
    published = _load(tid).get('published') or {}
    current = directory(tid)
    if (current and published.get('version') and
            current['content'].get('deliverables_version') == published['version']
            and published['inputs'] == _inputs(tid)):
        return published


def published_deliverables(tid):
    published = published_ledger(tid)
    if published is None:
        raise ValueError('原文交付台账未随当前目录发布，请重新编排并发布目录')
    return published['deliverables']


def check_deliverables(tid, content, rows):
    from .outline_reconciliation import reconcile
    published = published_ledger(tid)
    if published is None or content.get('deliverables_version') != published['version']:
        raise ValueError('原文交付台账未随当前目录发布，请重新编排并发布目录')
    return reconcile(published['deliverables'], rows, content['response_documents'], published['sources'])


def submit(tid, session, compilation, *, expected, compose):
    from . import format_compilation, outline_requirements, source_evidence
    from .report_markdown import render

    record = source_evidence.active(tid, session, kinds=('outline',))
    value = _load(tid)
    if value != expected or value['action_id'] != record['action_id'] or value['inputs'] != _inputs(tid):
        raise BusinessError(409, '目录执行或解读依据已变化，请重新启动目录生成')
    content, _ = render(format_compilation.report(tid, compilation), task_id=tid,
                        action_id=record['action_id'], mode='analysis')
    candidate = {**value, 'compilation': content, 'compose': compose}
    rows = outline_requirements.compilation_rows(tid, content)
    # This checks two representations of the same field, not the business
    # correctness of a model-selected source range.
    from ..tools.validate_analysis import citation_ranges
    from .outline_reconciliation import row_ids
    templates = outline_requirements.templates(rows)
    for row in rows:
        if row['类型'] == '模板':
            continue
        expected_ranges = {tuple(ref) for key in row_ids(row)
                           for ref in value['deliverables'].get(key, {}).get('template', [])}
        actual_ranges = set(citation_ranges(templates[row['编号']]['依据'], value['sources'], {'file': None})) if row['编号'] in templates else set()
        if expected_ranges != actual_ranges:
            raise ValueError('模板范围须与已登记台账一致，请先回查原文修正对应台账项：' + row['事项'])
    docs = _validated(tid, candidate, rows=rows)
    with artifact_store.write_lock():
        latest = source_evidence.active(tid, session, kinds=('outline',))
        if latest['action_id'] != record['action_id'] or _load(tid) != value or value['inputs'] != _inputs(tid):
            raise BusinessError(409, '目录执行或解读依据已变化，请重新启动目录生成')
        _save(tid, candidate)
    return {'ok': True, 'volumes': [doc['name'] for doc in docs]}


def _paths(nodes, parent=()):
    counts = {}
    for node in nodes:
        name = node['目录名称']
        counts[name] = counts.get(name, 0) + 1
        item = (*parent, (name, counts[name]))
        yield item, node
        yield from _paths(node.get('children', []), item)


def _validated(tid, value, *, rows=None):
    from ..tools.directory_direct import attach_direct_evidence, parse_direct_documents
    from . import outline_reconciliation, outline_requirements
    if value['inputs'] != _inputs(tid):
        raise ValueError('来源或解读已变化，本轮目录依据失效')
    if value.get('deliverables') is None:
        raise ValueError('请先调用 write_source_deliverables 登记原文交付项')
    if not value.get('compilation'):
        raise ValueError('请先提交本轮目录编排')
    rows = outline_requirements.compilation_rows(tid, value['compilation']) if rows is None else rows
    docs = parse_direct_documents(outline_requirements.scaffold(rows))
    old = value.get('baseline')
    if old:
        before = old.get('response_documents', [])
        if [d['name'] for d in before] != [d['name'] for d in docs]:
            raise ValueError('已有目录的分册名称或顺序发生变化')
        for prior, fresh in zip(before, docs):
            front = (*outline_requirements.FRONT_PAGES, '目录页')
            actual = [p for p, _ in _paths(fresh.get('directory', [])) if p[-1][0] not in front]
            old_paths = [p for p, _ in _paths(prior.get('directory', [])) if p[-1][0] not in front]
            from collections import Counter
            old_groups = Counter((p[:-1], p[-1][0]) for p in old_paths)
            new_groups = Counter((p[:-1], p[-1][0]) for p in actual)
            if any(old_groups[group] and count > 1 and count != old_groups[group]
                   for group, count in new_groups.items()):
                raise ValueError('已有同级章节新增重名项，无法安全确认正文归属；请在目录编辑器中添加')
            if [p for p in actual if p in old_paths] != old_paths:
                raise ValueError('已有目录节点或顺序发生变化，请先核对人工内容')
            old_nodes = dict(_paths(prior.get('directory', [])))
            for node_path, node in _paths(fresh.get('directory', [])):
                if node_path in old_nodes and node_path[-1][0] not in front:
                    # Existing edited metadata belongs to the user. Retain it
                    # even if the newly generated draft omits or rewrites it.
                    node.update({k: v for k, v in old_nodes[node_path].items()
                                 if k not in ('目录名称', 'children', 'level')})
                    # Keep the previous content identity when a later sibling or
                    # another branch introduces a duplicate display title.
                    node['章节标识'] = old_nodes[node_path].get('章节标识') or old_nodes[node_path]['目录名称']
    attach_direct_evidence(docs, value['sources'], artifact_store.work_dir(tid))
    outline_reconciliation.reconcile(value['deliverables'], rows, docs, value['sources'])
    return docs


def check(tid):
    value = _load(tid)
    docs = _validated(tid, value)
    return {'ok': True, 'action_id': value['action_id'], 'volumes': [d['name'] for d in docs]}


def require_publish(tid, content):
    from . import outline_requirements
    value = _load(tid)
    if not value.get('compilation'):
        raise ValueError('请先提交本轮目录编排')
    rows = outline_requirements.compilation_rows(tid, value['compilation'])
    docs = _validated(tid, value, rows=rows)
    if content.get('response_documents') != docs:
        raise ValueError('发布目录与当前工作稿不一致')
    if content.get('delivery_checklist') != outline_requirements.delivery_checklist(rows):
        raise ValueError('递交与现场事项须沿用本轮解读和目录编排')
    return value


def publication(tid, content):
    from .page_flow import digest
    value = require_publish(tid, content)
    published = {key: value[key] for key in ('inputs', 'sources', 'compilation', 'deliverables')}
    published['version'] = digest(published)
    return value, {**published, 'action_id': value['action_id']}


def record_publication(tid, value, published):
    from .outline_requirements import compilation_rows, scaffold
    draft = scaffold(compilation_rows(tid, published['compilation']))
    artifact_store._atomic_write(artifact_store.work_dir(tid)/'outline/tender-response-docs.md', draft)
    _save(tid, {**value, 'published': published})


def status(tid, action_id):
    try:
        value = _load(tid)
        if value['action_id'] != action_id:
            raise ValueError('当前目录执行已变化')
        if (value.get('published') or {}).get('action_id') != action_id:
            raise ValueError('目录编排已通过校验，请调用 assemble_tender 发布' if value.get('compilation')
                             else '请调用 compose_outline 编排本轮目录' if value.get('deliverables')
                             else '请先调用 write_source_deliverables 登记原文交付项')
        from .page_flow import directory
        current = directory(tid)
        if not current:
            raise ValueError('目录尚未发布')
        if not published_ledger(tid):
            raise ValueError('当前目录未与原文交付台账同步发布，请重试 assemble_tender')
        require_publish(tid, current['content'])
        return {'ok': True}
    except (ValueError, OSError, KeyError) as error:
        return {'ok': False, 'error': str(error)}
