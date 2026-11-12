"""Shared tender sources, explicit participation and independent per-lot analysis."""
import json
import shutil
import tempfile
import uuid
import re
from pathlib import Path

from .. import artifact_store, db
from ..file_lock import file_lock
from . import page_flow
from .errors import BusinessError


def metadata(tid):
    path = artifact_store.meta_dir(tid) / 'lot.json'
    return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else None


def copy_shared_inputs(parent, destination):
    source_root = artifact_store.task_dir(parent)
    selected = page_flow.source_selection(parent)
    names = [selected['main'], *[item['file'] for item in selected['supplements']]]
    (destination / 'sources').mkdir(parents=True, exist_ok=True)
    parse = destination / 'work/parse'
    parse.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source_root / 'work/parse/sources.json', parse / 'sources.json')
    for name in names:
        if not name:
            continue
        shutil.copy2(source_root / 'sources' / name, destination / 'sources' / name)
        source_parse = source_root / 'work/parse' / name
        if source_parse.is_dir():
            shutil.copytree(source_parse, parse / name, dirs_exist_ok=True)


def snapshot_version(tid):
    # Analysis belongs to each lot; editing it cannot expire its source snapshot.
    return page_flow.analysis_source_version(tid)


def selection(tid):
    path = artifact_store.meta_dir(tid) / 'lot-selection.json'
    if not path.is_file():
        return None
    value = json.loads(path.read_text(encoding='utf-8'))
    return value if value['version'] == snapshot_version(tid) else None


def candidates(tid):
    path = artifact_store.meta_dir(tid) / 'lot-candidates.json'
    if not path.is_file():
        return None
    value = json.loads(path.read_text(encoding='utf-8'))
    from .lot_analysis import sources, source_basis
    if value['source_version'] != page_flow.analysis_source_version(tid) or value.get('sources') != source_basis(sources(tid)):
        return None
    return value


def package_kind(tid):
    """Use the source-bound discovery result for the project and each lot."""
    lot = metadata(tid)
    parent = lot['parent_id'] if lot else tid
    result = candidates(parent)
    return result['kind'] if result else None


def candidate_description(tid,evidence):
    """Describe model-provided source line references using the current parsed files."""
    from .source_evidence import active, bind_line_reference, resolve, documents, LINE_REFERENCE_TOKEN
    if not re.search(LINE_REFERENCE_TOKEN,evidence):return evidence
    identifiers=evidence
    for doc in documents(tid,'analysis'):identifiers=identifiers.replace(doc['name'],'')
    references=list(dict.fromkeys(re.findall(LINE_REFERENCE_TOKEN,identifiers)))
    if not references:return evidence
    sources={};quotes=[]
    record=active(tid)
    for reference in references:
        key=bind_line_reference(tid,'analysis',reference,record['action_id'])
        value,text=resolve(tid,key,'analysis')
        if value['kind']!='tender':raise BusinessError(422,'采购包识别只能使用当前招标原文依据')
        place=f'L{value["start"]}'+(f'-L{value["end"]}' if value['end']!=value['start'] else '')
        sources.setdefault(value['name'],[]).append(place)
        quotes.append(''.join(text[a:b] for a,b in value['positions']))
    return '；'.join(name+'（'+'、'.join(lines)+'）' for name,lines in sources.items())+'：'+' '.join(quotes)


def confirm_none(tid, expected_version):
    if metadata(tid):
        raise BusinessError(422, '请在项目解读中确认标项')
    if snapshot_version(tid) != expected_version:
        raise BusinessError(409, '解读依据已变化，请刷新后重试')
    value = candidates(tid)
    if value and value['kind'] != 'uncertain':
        raise BusinessError(409, '标项识别结果已变化，请刷新后重试')
    from .lot_analysis import sources, source_basis
    value = {'kind': 'none', 'lots': [], 'source_version': page_flow.analysis_source_version(tid),
             'sources': source_basis(sources(tid)), 'confirmed_by_user': True}
    artifact_store._atomic_write(artifact_store.meta_dir(tid) / 'lot-candidates.json', json.dumps(value, ensure_ascii=False))
    return value


def info(tid):
    value = metadata(tid)
    if not value:
        return None
    parent = value['parent_id']
    current = bool(db.get_task(parent)) and snapshot_version(parent) == value['parent_version']
    current = current and snapshot_version(tid) == value['snapshot_version']
    source_current = current
    chosen = selection(parent)
    current = current and bool(chosen and tid in chosen['task_ids'])
    return {**value, 'parent_title': (db.get_task(parent) or {}).get('title'), 'source_current': source_current, 'current': current}


def list_lots(parent):
    page_flow.require_task(parent)
    if metadata(parent):
        raise BusinessError(422, '标项工作空间不能再创建标项')
    result = []
    for task in db.list_tasks():
        value = metadata(task['id'])
        if value and value['parent_id'] == parent:
            result.append({'task': task, **info(task['id'])})
    return result


def archive_project(parent):
    """Move the project and all lot workspaces together before deleting indexes."""
    from .. import company_store
    with file_lock(artifact_store.task_dir(parent)):
        tids = [item['task']['id'] for item in list_lots(parent)] + [parent]
        moved = []
        try:
            for tid in tids:
                source, target = artifact_store.task_dir(tid), artifact_store.archive_task_dir(tid)
                if target.exists():
                    raise BusinessError(409, '归档位置已存在，未覆盖任何文件')
                if source.exists():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    source.rename(target)
                    moved.append((source, target))
            with company_store.transaction() as conn:
                for tid in tids:
                    conn.execute('DELETE FROM artifact_index WHERE task_id=?', (tid,))
                    conn.execute('DELETE FROM tasks WHERE id=?', (tid,))
            return {'ok': True}
        except BaseException:
            for source, target in reversed(moved):
                target.rename(source)
            raise


def _create(parent, label, expected_version, options=None):
    page_flow.require_task(parent)
    if metadata(parent):
        raise BusinessError(422, '标项工作空间不能再创建标项')
    if not isinstance(label, str) or not label.strip() or len(label.strip()) > 200:
        raise BusinessError(422, '请填写标项名称')
    label = label.strip()
    version = snapshot_version(parent)
    if version != expected_version:
        raise BusinessError(409, '解读依据已变化，请刷新后重新选择标项')
    if any(item['label'] == label for item in list_lots(parent)):
        raise BusinessError(409, '该标项已有工作空间')
    tid = 't_' + uuid.uuid4().hex
    root = artifact_store.task_dir(tid)
    try:
        artifact_store.ensure_task_skeleton(tid)
        copy_shared_inputs(parent, root)
        if snapshot_version(parent) != version:
            raise BusinessError(409, '复制期间解读依据已变化，请重试')
        from .bidder import row
        from .. import company_store
        bidder = row(parent)
        db.create_task(label, task_id=tid)
        if bidder:
            with company_store.transaction() as conn:
                conn.execute('INSERT INTO project_bidder VALUES(?,?,?,?,?,?)',
                    (tid, bidder['company_id'], bidder['signer_id'], bidder['sign_date'], bidder['snapshot'], bidder['revision']))
        value = {'parent_id': parent, 'label': label, 'parent_version': version, 'options': options,
                 'snapshot_version': snapshot_version(tid)}
        artifact_store._atomic_write(artifact_store.meta_dir(tid) / 'lot.json', json.dumps(value, ensure_ascii=False))
        return {'task': db.get_task(tid), **value, 'current': True}
    except Exception:
        if db.get_task(tid):
            db.delete_task(tid)
        shutil.rmtree(root, ignore_errors=True)
        from ..config import data_dir
        shutil.rmtree(data_dir() / 'evidence-versions' / tid, ignore_errors=True)
        raise


def refresh(parent, tid, expected_version):
    """Replace only shared inputs; keep each lot's body and published files."""
    page_flow.require_task(parent)
    page_flow.require_task(tid)
    with file_lock(artifact_store.task_dir(parent)), file_lock(artifact_store.task_dir(tid)):
        old = metadata(tid)
        if not old or old['parent_id'] != parent:
            raise BusinessError(404, '标项不属于当前项目')
        if snapshot_version(parent) != expected_version:
            raise BusinessError(409, '解读依据已变化，请刷新后重试')
        parent_root, child_root = artifact_store.task_dir(parent), artifact_store.task_dir(tid)
        old_sources = page_flow.source_selection(tid)
        new_sources = page_flow.source_selection(parent)
        names = lambda value: {value['main'], *[s['file'] for s in value['supplements']]} - {''}
        old_names, new_names = names(old_sources), names(new_sources)
        from .review import selection
        if new_names.intersection(selection(tid)['bids']):
            raise BusinessError(409, '新招标文件与标项中的受审投标文件同名，请先处理文件名')
        if any((child_root / 'sources' / name).exists() for name in new_names - old_names):
            raise BusinessError(409, '新招标文件与标项中的其他文件同名，请先处理文件名')
        from ..config import data_dir
        temp = Path(tempfile.mkdtemp(prefix='.lot-refresh-', dir=child_root))
        swaps = []
        try:
            copy_shared_inputs(parent, temp / 'new')
            if snapshot_version(parent) != expected_version:
                raise BusinessError(409, '复制期间解读依据已变化，请重试')
            targets = [(child_root / 'work/parse', temp / 'new/work/parse')]
            targets += [(child_root / 'sources' / name, temp / 'new/sources' / name if name in new_names else None)
                        for name in old_names | new_names]
            for index, (target, replacement) in enumerate(targets):
                target.parent.mkdir(parents=True, exist_ok=True)
                backup = temp / 'backup' / str(index)
                backup.parent.mkdir(parents=True, exist_ok=True)
                existed = target.exists()
                if existed:
                    target.rename(backup)
                swaps.append((target, backup, existed))
                if replacement is not None:
                    replacement.rename(target)
            if snapshot_version(parent) != expected_version:
                raise BusinessError(409, '更新期间解读依据已变化，请重试')
            value = {**old, 'parent_version': expected_version, 'snapshot_version': snapshot_version(tid)}
            artifact_store._atomic_write(artifact_store.meta_dir(tid) / 'lot.json', json.dumps(value, ensure_ascii=False))
            return {**value, 'current': True}
        except BaseException:
            for target, backup, existed in reversed(swaps):
                if target.is_dir(): shutil.rmtree(target)
                elif target.exists(): target.unlink()
                if existed: backup.rename(target)
            raise
        finally:
            shutil.rmtree(temp, ignore_errors=True)


def select(parent, labels, expected_version, request_id, options=None):
    from .edit_guard import require_idle
    page_flow.require_task(parent)
    if metadata(parent):
        raise BusinessError(422, '请在采购项目中选择参与包')
    if not isinstance(labels, list) or not labels or any(not isinstance(n, str) or not n.strip() or len(n.strip()) > 200 for n in labels):
        raise BusinessError(422, '请至少选择一个采购包')
    labels = [n.strip() for n in labels]
    if len(labels) != len(set(labels)):
        raise BusinessError(422, '采购包名称不能重复')
    try:
        request_id = uuid.UUID(request_id).hex
    except (ValueError, TypeError, AttributeError):
        raise BusinessError(422, '选择请求标识无效')
    with file_lock(artifact_store.task_dir(parent)):
        require_idle(parent)
        if snapshot_version(parent) != expected_version:
            raise BusinessError(409, '招标来源已变化，请重新核对采购包')
        identified = candidates(parent)
        if not identified or identified['kind'] not in ('multiple', 'uncertain'):
            raise BusinessError(409, '采购包识别结果已变化，请重新读取')
        receipt = artifact_store.meta_dir(parent) / 'lot-selections' / (request_id + '.json')
        intent = {'labels': labels, 'version': expected_version}
        if receipt.is_file():
            previous = json.loads(receipt.read_text())
            if previous['intent'] != intent:
                raise BusinessError(409, '同一请求的选包内容已变化')
            if selection(parent) != previous['result']:
                raise BusinessError(409, '参与包选择已被后续操作更新')
            return previous['result']
        existing = list_lots(parent)
        for item in existing:
            require_idle(item['task']['id'])
        created = []
        task_ids = []
        try:
            for label in labels:
                old = next((item for item in existing if item['label'] == label), None)
                if old:
                    if old['parent_version'] != expected_version or snapshot_version(old['task']['id']) != expected_version:
                        raise BusinessError(409, '该包来源已变化，请先更新项目依据：' + label)
                    task_ids.append(old['task']['id'])
                else:
                    item = _create(parent, label, expected_version, options)
                    created.append(item['task']['id'])
                    task_ids.append(item['task']['id'])
            value = {'version': expected_version, 'labels': labels, 'task_ids': task_ids, 'request_id': request_id}
            artifact_store._atomic_write(receipt, json.dumps({'intent': intent, 'result': value}, ensure_ascii=False))
            artifact_store._atomic_write(artifact_store.meta_dir(parent) / 'lot-selection.json', json.dumps(value, ensure_ascii=False))
            return value
        except BaseException:
            receipt.unlink(missing_ok=True)
            for tid in created:
                db.delete_task(tid)
                shutil.rmtree(artifact_store.task_dir(tid), ignore_errors=True)
            raise
