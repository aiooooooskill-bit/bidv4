"""Versioned tender/bid comparison using the existing document parser and dsh loop."""
import json
from datetime import datetime, timezone
from pathlib import Path
from .. import artifact_store, document, runctx
from ..parse import write_atomic
from . import page_flow
from .errors import BusinessError

def _root(tid):
    return artifact_store.work_dir(tid) / 'review'

def selection(tid):
    path = _root(tid) / 'input.json'
    return json.loads(path.read_text()) if path.is_file() else {'mode': 'platform', 'bids': []}

def set_input(tid, bids):
    from .edit_guard import require_idle
    page_flow.require_task(tid)
    require_idle(tid)
    selected = page_flow.source_selection(tid)
    main = selected['main']
    names = {p.name for p in artifact_store.sources_dir(tid).iterdir() if p.is_file() and not p.name.startswith('.')}
    if not isinstance(bids, list) or not bids or any(not isinstance(n, str) or n not in names or n == main for n in bids) or len(set(bids)) != len(bids):
        raise BusinessError(422, '请选择与招标文件不同的投标文件')
    value = {'mode': 'external', 'bids': bids}
    # Bid documents must never participate in tender interpretation.
    page_flow.set_sources(tid, main, [s['file'] for s in selected['supplements'] if s['file'] not in bids])
    write_atomic(_root(tid) / 'input.json', json.dumps(value, ensure_ascii=False))
    return value

def inputs(tid):
    selected = page_flow.source_selection(tid)
    root = artifact_store.work_dir(tid)
    result = []
    for i, name in enumerate([selected['main'], *[s['file'] for s in selected['supplements']]]):
        if name:
            result.append({'id': 'tender-' + str(i), 'name': name, 'kind': 'tender', 'file': artifact_store.sources_dir(tid) / name})
    config = selection(tid)
    if config['mode'] == 'external':
        bids = [artifact_store.sources_dir(tid) / n for n in config['bids']]
    else:
        # Compare the current directory's chapters, never obsolete or duplicate assembled copies.
        from .build_state import sections
        bids = [root / s['path'] for s in sections(tid) if (root / s['path']).is_file()]
    for i, path in enumerate(bids):
        result.append({'id': 'bid-' + str(i), 'name': path.name, 'kind': 'bid', 'file': path})
    for item in result:
        if not item['file'].is_file():
            raise BusinessError(422, '审查文件不存在：' + item['name'])
        item['sha256'] = page_flow.file_hash(item['file'])
        item['parse_dir'] = _root(tid) / 'parse' / item['id']
    return result

def basis(tid):
    from .build_state import sections, read as build_state
    from .asset_usage import basis as asset_basis
    from .bidder import basis as bidder_basis
    root = artifact_store.work_dir(tid)
    selected = page_flow.source_selection(tid)
    config = selection(tid)
    names = [selected['main'], *[s['file'] for s in selected['supplements']], *config['bids']]
    sources = {n: page_flow.file_hash(artifact_store.sources_dir(tid) / n) if (artifact_store.sources_dir(tid) / n).is_file() else None for n in names if n}
    body = {s['path']: page_flow.file_hash(root / s['path']) if (root / s['path']).is_file() else None for s in sections(tid)} if config['mode'] == 'platform' else {}
    context = {'sources': sources, 'selection': {k: selected[k] for k in ('main', 'supplements')}, 'review_input': config, 'body': body,
               'directory': page_flow.directory(tid) if config['mode'] == 'platform' else None,
               'analysis': {p.name: page_flow.file_hash(p) for p in (root / 'analysis').glob('*.md')},
               'review_method': page_flow.digest({'service': page_flow.file_hash(Path(__file__)), 'markdown':page_flow.file_hash(Path(__file__).with_name('report_markdown.py')), 'skill': page_flow.file_hash(Path(__file__).parent.parent / 'skills/tender-review/SKILL.md')})}
    if config['mode'] == 'platform':
        context.update(planning={p.name: page_flow.file_hash(p) for p in (root / 'body').glob('*.md')},
                       planning_state=build_state(tid), assets=asset_basis(tid, ['guide', 'promises', *body]),
                       bidder=bidder_basis(tid))
        from .source_usage import basis as reference_basis
        context['references'] = reference_basis(tid, ['guide', 'promises', *body])
    return page_flow.digest(context)


def prepare(tid):
    docs = inputs(tid)
    if not any(d['kind'] == 'tender' for d in docs) or not any(d['kind'] == 'bid' for d in docs):
        raise BusinessError(422, '请先上传招标和投标文件，或完成平台标书正文制作')
    from . import review_annotations
    result = []
    for d in docs:
        result.append({'id': d['id'], 'prepared': document.prepare(d['file'], d['parse_dir'])})
        review_annotations.prepare(d)
    return result

def documents(tid):
    result = []
    for d in inputs(tid):
        md = d['parse_dir'] / (d['name'] + '.md')
        meta = d['parse_dir'] / (d['name'] + '.meta.json')
        if not md.is_file() or not meta.is_file() or json.loads(meta.read_text())['sha256'] != d['sha256']:
            raise BusinessError(422, '审查文件尚未完整解析：' + d['name'])
        from ..source_lines import iter_source_lines
        with md.open(encoding='utf-8', newline='') as stream:
            lines = sum(1 for _ in iter_source_lines(stream))
        from .review_annotations import descriptor
        result.append({k: d[k] for k in ('id', 'name', 'kind', 'sha256')} | {'path': str(md), 'outline_path': str(d['parse_dir'] / (d['name'] + '.outline.json')), 'lines': lines,
            'annotations': descriptor(d)})
    return result

def evidence_documents(tid):
    docs = documents(tid)
    return {d['id']: d for doc in docs for d in (doc, doc['annotations']) if d is not None}

def prepared_documents(tid):
    docs = documents(tid)
    # Deliver every annotation once with the preparation receipt. Later batch
    # calls and report/state polling keep only the canonical paths and ranges.
    return {'documents': docs, 'annotation_evidence': [d | {'text': source_excerpt(d['path'], 1, d['lines'])}
            for doc in docs if (d := doc['annotations']) is not None]}

def source_excerpt(path, start, end):
    from itertools import islice
    from ..source_lines import iter_source_lines
    with Path(path).open(encoding='utf-8', newline='') as stream:
        return '\n'.join(islice(iter_source_lines(stream), start - 1, end))


def _record(tid):
    from ..config import data_dir
    paths = data_dir() / 'actions' / tid
    records = [json.loads(p.read_text()) for p in paths.glob('*.json') if p.name != 'latest.json']
    return max((r for r in records if r['kind'] == 'review'), key=lambda r: r['created_at'], default=None)


def _paths(tid, action_id):
    if not action_id or Path(action_id).name != action_id:
        raise ValueError('审查执行编号无效')
    root = _root(tid) / 'runs'
    return root / (action_id[:16] + '.md'), root / (action_id + '.json')


def save(tid, session, report):
    record = _record(tid)
    if not record or record['session_id'] != session or record.get('stopped_at') or record.get('end_seq') is not None or record['input_version'] != basis(tid):
        raise BusinessError(409, '当前审查执行或文件版本已变化，未写入报告')
    from .report_markdown import render
    markdown, binding = render(report,task_id=tid,action_id=record['action_id'],mode='review')
    path, _ = _paths(tid, record['action_id'])
    from .source_evidence import publish
    publish(tid,path.relative_to(artifact_store.work_dir(tid)).as_posix(),markdown,binding)
    return {'ok': True, 'path': str(path.relative_to(artifact_store.task_dir(tid)))}


def finish(tid, session):
    record = _record(tid)
    if not record or record['session_id'] != session or record.get('stopped_at') or record['input_version'] != basis(tid):
        raise BusinessError(409, '审查执行或文件版本已变化，报告未保存')
    path, meta = _paths(tid, record['action_id'])
    if not path.is_file() or not path.read_text(encoding='utf-8').strip():
        raise ValueError('本轮未生成审查 Markdown 报告')
    from .report_markdown import for_task
    if path.read_text() != for_task(tid, 'review', path.read_text()):
        raise BusinessError(422, '最终审查MD未遵守表格在前、文字在后的统一标准')
    docs = list(evidence_documents(tid).values())
    for doc in docs:
        doc['parse_sha256'] = page_flow.file_hash(Path(doc['path']))
    value = {'session_id': session, 'action_id': record['action_id'], 'input_version': record['input_version'],
             'created_at': datetime.now(timezone.utc).isoformat(), 'completed': True,
             'report_hash': page_flow.file_hash(path), 'documents': docs}
    from .source_evidence import validate_markdown
    value['references']=validate_markdown(tid,path.read_text(),'review',record['action_id'],path.relative_to(artifact_store.work_dir(tid)).as_posix())
    from .source_evidence import bound_document
    value['evidence_bindings']=bound_document(tid,path.relative_to(artifact_store.work_dir(tid)).as_posix(),path.read_text())['cells']
    write_atomic(meta, json.dumps(value, ensure_ascii=False))
    return {'ok': True}


def evidence(task_id: str, action_id: str, reference_id: str):
    page_flow.require_task(task_id)
    path, meta = _paths(task_id, action_id)
    if not meta.is_file() or not path.is_file():
        raise BusinessError(404, '审查报告不存在')
    report = json.loads(meta.read_text())
    if not report.get('completed') or report['report_hash'] != page_flow.file_hash(path) or report['input_version'] != basis(task_id):
        raise BusinessError(409, '审查报告或文件版本已变化，请重新审核后查看依据')
    if reference_id not in report.get('references',[]):raise BusinessError(422,'依据不属于本轮报告')
    from .source_evidence import excerpt
    return excerpt(task_id,reference_id,'review')


def snapshot(tid):
    config = selection(tid)
    current = basis(tid)
    record = _record(tid)
    envelope = None
    status = 'unreviewed'
    if record:
        path, meta = _paths(tid, record['action_id'])
        if meta.is_file() and path.is_file():
            envelope = json.loads(meta.read_text(encoding='utf-8'))
            if envelope.get('completed') and envelope.get('report_hash') == page_flow.file_hash(path):
                envelope['markdown'] = path.read_text(encoding='utf-8')
            else:
                envelope = None
        status = 'running' if not record.get('finished_state') else record['finished_state']
        if record.get('stopped_at'): status = 'stopped'
        if record.get('finished_state') == 'completed':
            status = 'reviewed' if envelope else 'failed'
        if status == 'reviewed' and envelope['input_version'] != current: status = 'stale'
    return {'mode': config['mode'], 'bids': config['bids'], 'status': status, 'input_version': current, 'report': envelope}


def list_state(tid):
    value = snapshot(tid)
    return {k: value[k] for k in ('status', 'mode')}
