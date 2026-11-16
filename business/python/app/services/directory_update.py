"""Directory edits define a bounded update, never permission to rewrite the whole tender."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path

from .. import artifact_store
from ..tools.body_contract import document_name, section_identity, multi_volume, volume_key, sanitize_name
from . import build_state, page_flow
from .errors import BusinessError


def _entries(content):
    result = {}
    for doc in content['response_documents']:
        volume = document_name(doc)
        prefix = 'body/' + (volume_key(volume) + '/' if multi_volume(content) else '')
        def walk(nodes, parents=()):
            for index, node in enumerate(nodes):
                identity = section_identity(node)
                key = volume + '\0' + identity
                result[key] = {'node': node, 'parents': parents, 'index': index,
                               'path': prefix + sanitize_name(identity) + '.docx',
                               'title': node['目录名称'], 'volume': volume}
                walk(node.get('children') or [], (*parents, key))
        walk(doc.get('directory') or [])
    return result


def _semantic(node):
    return {k: v for k, v in node.items() if k not in ('目录名称', '章节标识', 'level', '_id', 'children')}


def _context(tid):
    from . import bidder, asset_usage, source_usage
    paths = ['guide', 'promises', *[s['path'] for s in build_state.sections(tid)]]
    return {'source': page_flow.outline_input_version(tid), 'bidder': bidder.basis(tid),
            'assets': asset_usage.basis(tid, paths), 'references': source_usage.basis(tid, paths)}


def normalize_edit(previous, content):
    """Deleting every child converts that particular container to a writing target."""
    before, after = _entries(previous), _entries(content)
    for key, item in after.items():
        old = before.get(key)
        if not old or not old['node'].get('children') or item['node'].get('children'):
            continue
        descendants = {k for k, entry in before.items() if key in entry['parents']}
        if descendants and descendants.isdisjoint(after) and item['node'].get('交付形态') == '目录容器':
            item['node']['交付形态'] = '正文编写'


def capture(tid, previous):
    existing = build_state.read(tid).get('directory_update')
    if existing:
        return existing
    root = artifact_store.work_dir(tid)
    state = build_state.snapshot(tid)
    bodies = {}
    for section in state['body_sections']:
        path = root / section['path']
        bodies[section['path']] = {'ready': section['status'] == 'ready',
                                  'hash': page_flow.file_hash(path) if path.is_file() else None}
    if not any(body['hash'] for body in bodies.values()):
        return None  # Nothing written yet: the ordinary first build owns every chapter.
    guide = root / 'body/写作指引.md'
    promises = root / 'body/关键事实与承诺.md'
    return {'baseline': deepcopy(previous), 'context': _context(tid), 'bodies': bodies,
            'guide': guide.read_text() if guide.is_file() else None,
            'promises': promises.read_text() if promises.is_file() else None,
            'prepared_versions': []}


def record_edit(tid, previous, *, captured=None):
    value = build_state.read(tid)
    update = deepcopy(captured if captured is not None else capture(tid, previous))
    if update is None:
        return
    value['directory_update'] = update
    build_state.save(tid, value)


def snapshot(tid, body_paths=None):
    update = build_state.read(tid).get('directory_update')
    empty = {'version': '', 'pending': False, 'added': [], 'rewritten': [], 'removed': [], 'retained': [], 'structural': []}
    current = page_flow.directory(tid)
    if not update or not current:
        return empty
    content = current['content']
    before, after = _entries(update['baseline']), _entries(content)
    deleted = set(before) - set(after)
    if body_paths is None:
        body_paths = {s['path'] for s in build_state.sections(tid)}
    plan = {**empty, 'version': page_flow.digest({'baseline': update['baseline'], 'content': content}),
            'pending': False}
    for key, item in after.items():
        original = key
        prior = before.get(original)
        descriptor = {k: item[k] for k in ('path', 'title', 'volume')}
        collapsed = bool(prior and prior['node'].get('children') and not item['node'].get('children')
                         and {k for k, entry in before.items() if original in entry['parents']} <= deleted)
        changed = bool(prior and _semantic(prior['node']) != _semantic(item['node']))
        if item['path'] in body_paths:
            if collapsed or changed:
                merged = item['node'].get('整合要求') != prior['node'].get('整合要求') or item['node'].get('重写要求') != prior['node'].get('重写要求')
                reason = ('并入已删除章节的要求，按重写要求重写' if merged else
                          '子标题全部删除，按父章自身要求重写' if collapsed else '本章写作要求已变化')
                plan['rewritten'].append({**descriptor, 'reason': reason})
            elif not prior:
                plan['added'].append(descriptor)
            else:
                plan['retained'].append({**descriptor, 'baseline_path': prior['path']})
        if prior and (prior['title'] != item['title'] or prior['parents'] != item['parents'] or prior['index'] != item['index']):
            plan['structural'].append(descriptor)
    for key in deleted:
        item = before[key]
        if item['path'] in update['bodies']:
            history = update.get('retired_files', {}).get(item['path']) or 'directory-history/' + plan['version'][:16] + '/' + item['path']
            plan['removed'].append({**{k: item[k] for k in ('path', 'title', 'volume')}, 'history_path': history})
    for category in ('added', 'rewritten', 'removed', 'retained', 'structural'):
        plan[category].sort(key=lambda item: item['path'])
    plan['pending'] = bool(plan['added'] or plan['rewritten'] or plan['removed'] or plan['structural']
                           or update['baseline'] != content
                           or set(before) != set(after)
                           or any(update['baseline'].get(k) != content.get(k) for k in ('numbering', 'page_target')))
    return plan


def preserved_guide_rows(tid):
    from . import writing_plan
    update = build_state.read(tid).get('directory_update')
    if not update or not update.get('guide'):
        return {}
    try:
        rows = writing_plan.parse(update['guide'])
    except ValueError:
        return {}
    grouped = {}
    for item in snapshot(tid)['retained']:
        selected = [dict(row, 章节路径=item['path']) for row in rows if row['章节路径'] == item['baseline_path']]
        if selected:
            grouped[item['path']] = selected
    return grouped


def render_guide(previous, rows):
    """Replace the single plan table's data; keep the user's surrounding prose."""
    from . import writing_plan, guide_plan
    parsed = writing_plan.parse(previous)
    lines = previous.splitlines(keepends=True)
    replacement = [guide_plan.ROW.format(**{c: guide_plan._cell(row[c]) for c in writing_plan.COLUMNS}) + '\n' for row in rows]
    start, end = min(row['line'] for row in parsed), max(row['line'] for row in parsed)
    lines[start - 1:end] = replacement
    return ''.join(lines)


def promises_basis(tid, path):
    file = artifact_store.work_dir(tid) / 'body/关键事实与承诺.md'
    if not file.is_file():
        return None
    scope = build_state.read(tid).get('promise_prefixes', {}).get(path)
    return hashlib.sha256(file.read_text()[:scope].encode()).hexdigest() if scope is not None else page_flow.file_hash(file)


def _assert_context(tid, update, plan):
    current = _context(tid)
    # Directory changes may retire paths, but cannot adopt changed source, bidder or library inputs.
    for key in ('source', 'bidder'):
        if current[key] != update['context'][key]:
            raise BusinessError(409, '来源、解读或投标主体已变化，请先核对制作依据')
    from . import asset_usage, source_usage
    for key, inspect in (('assets', asset_usage.current_assets), ('references', lambda names: source_usage.current(tid, names))):
        expected = {name: version for dependencies in update['context'][key].values() for name, version in dependencies.items()}
        if inspect(expected) != expected:
            raise BusinessError(409, '已采用资料或参考来源已变化，请先核对制作依据')
    guide = artifact_store.work_dir(tid) / 'body/写作指引.md'
    guide_text = guide.read_text() if guide.is_file() else None
    expected_guide = update.get('prepared_guide_hash', page_flow.digest(update['guide']))
    if page_flow.digest(guide_text) != expected_guide:
        raise BusinessError(409, '写作指引已由其他操作修改，请先核对变更范围')
    file = artifact_store.work_dir(tid) / 'body/关键事实与承诺.md'
    text = file.read_text() if file.is_file() else None
    if page_flow.digest(text) != update.get('prepared_promises_hash', page_flow.digest(update['promises'])):
        raise BusinessError(409, '关键事实与承诺已变化，请先核对变更范围')


def prepare(tid, version):
    from . import writing_plan
    with artifact_store.write_lock():
        plan = snapshot(tid)
        if not version or plan['version'] != version:
            raise BusinessError(409, '目录更新计划已变化，请读取最新版本')
        value = build_state.read(tid)
        update = value['directory_update']
        _assert_context(tid, update, plan)
        root = artifact_store.work_dir(tid)
        for item in plan['retained']:
            baseline = update['bodies'].get(item['baseline_path'], {})
            file = root / item['path']
            if not file.is_file() and item['path'] in update.get('retired_files', {}):
                file = root / update['retired_files'][item['path']]
            if baseline.get('hash') and (not file.is_file() or page_flow.file_hash(file) != baseline['hash']):
                raise BusinessError(409, '保留章节已由其他操作修改，请重新核对：' + item['title'])
        if version in update['prepared_versions']:
            return plan
        original_state = (root / 'body/.build-state.json').read_bytes()
        guide = root / 'body/写作指引.md'
        original_guide = guide.read_bytes() if guide.is_file() else None
        moved = []
        try:
            for item in plan['retained']:
                file = root / item['path']
                history = update.get('retired_files', {}).get(item['path'])
                if not file.is_file() and history:
                    source = root / history
                    file.parent.mkdir(parents=True, exist_ok=True)
                    source.rename(file)
                    moved.append((source, file))
                    update['retired_files'].pop(item['path'])
            _archive_removed(root, plan, update, value, moved)
            for item in plan['rewritten']:
                value.get('sections', {}).pop(item['path'], None)
                value.get('section_validations', {}).pop(item['path'], None)
                value.get('promise_prefixes', {}).pop(item['path'], None)
            for item in plan['retained']:
                if update['promises'] is not None:
                    value.setdefault('promise_prefixes', {}).setdefault(item['path'], len(update['promises']))
            update['prepared_versions'].append(version)
            build_state.save(tid, value)
            preserved = preserved_guide_rows(tid)
            if original_guide is not None:
                rows = [row for selected in preserved.values() for row in selected]
                if rows:
                    content = render_guide(original_guide.decode(), rows)
                    artifact_store._atomic_write(guide, content)
                    issues = build_state.guide_reference_issues(tid, content)
                    if not issues:
                        value = build_state.read(tid)
                        value['guide_evidence'] = {'hash': page_flow.file_hash(guide)}
                        value['guide'] = build_state.preparation_stamp(tid, 'guide', stored=value)
                        build_state.save(tid, value)
                        if update['promises']:
                            try:
                                build_state.validate_preparation(tid, 'promises', update['promises'])
                            except ValueError:
                                pass  # New required inputs remain visible to the ordinary preparation step.
                            else:
                                value['promises'] = build_state.preparation_stamp(tid, 'promises', stored=value)
                                build_state.save(tid, value)
            value = build_state.read(tid)
            value['directory_update']['prepared_guide_hash'] = page_flow.digest(guide.read_text() if guide.is_file() else None)
            facts_file = root / 'body/关键事实与承诺.md'
            value['directory_update']['prepared_promises_hash'] = page_flow.digest(facts_file.read_text() if facts_file.is_file() else None)
            build_state.save(tid, value)
            rebase_retained(tid)
        except BaseException:
            for source, target in reversed(moved):
                target.rename(source)
            if original_guide is None:
                guide.unlink(missing_ok=True)
            else:
                artifact_store._atomic_write(guide, original_guide.decode())
            artifact_store._atomic_write(root / 'body/.build-state.json', original_state.decode())
            raise
        return snapshot(tid)


def _archive_removed(root, plan, update, value, moved):
    for item in plan['removed']:
        source, target = root / item['path'], root / item['history_path']
        if source.is_file():
            if target.exists():
                raise BusinessError(409, '历史正文路径已存在，未覆盖：' + item['title'])
            target.parent.mkdir(parents=True, exist_ok=True)
            source.rename(target)
            moved.append((source, target))
            update.setdefault('retired_files', {})[item['path']] = item['history_path']
        for key in ('sections', 'pending_sections', 'section_validations', 'asset_dependencies', 'source_dependencies', 'section_titles', 'promise_prefixes', 'returned_materials', 'reselect_sections'):
            value.get(key, {}).pop(item['path'], None)


def rebase_retained(tid):
    """Carry forward proved unchanged bodies after the matching guide rows are ready."""
    value = build_state.read(tid)
    update = value.get('directory_update')
    if not update or not update['prepared_versions']:
        return
    plan = snapshot(tid)
    preserved = preserved_guide_rows(tid)
    sections = {s['path']: s for s in build_state.sections(tid)}
    from . import writing_plan
    for item in plan['retained']:
        baseline = update['bodies'].get(item['baseline_path'], {})
        file = artifact_store.work_dir(tid) / item['path']
        if not baseline.get('ready') or not file.is_file() or page_flow.file_hash(file) != baseline['hash']:
            continue
        try:
            actual = writing_plan.for_section(tid, item['path'])
        except (ValueError, FileNotFoundError):
            continue
        signature = lambda rows: [{c: row[c] for c in writing_plan.COLUMNS} for row in rows]
        if signature(actual) != signature(preserved.get(item['path'], [])):
            raise BusinessError(409, '保留章节的写作安排发生变化：' + item['title'])
        basis = build_state.section_basis(tid, sections[item['path']])
        value.setdefault('sections', {})[item['path']] = basis
        value.setdefault('section_validations', {})[item['path']] = {'basis': basis, 'hash': baseline['hash'], 'action_ids': []}
    build_state.save(tid, value)


def discard(tid, version=None):
    """Leave bounded mode; the ordinary flow then judges every chapter. Archived bodies stay in history."""
    value = build_state.read(tid)
    if not value.get('directory_update'):
        return False
    if version is not None and snapshot(tid)['version'] != version:
        raise BusinessError(409, '目录更新计划已变化，请读取最新版本')
    value.pop('directory_update')
    build_state.save(tid, value)
    return True


def complete(tid):
    value = build_state.read(tid)
    if not value.get('directory_update'):
        return False
    states = build_state.volume_states(tid, value)
    # 本轮增量在全部整册合出（草稿也算）后结束；剩余缺口已加批注，只影响正式发布。
    if not states or not all(v['assembled'] for v in states):
        return False
    value.pop('directory_update')
    build_state.save(tid, value)
    return True


def record_promises(tid, value, session):
    """Only the active bounded build may add facts scoped to its changed chapters."""
    update = value.get('directory_update')
    if not update or not session:
        return False
    from . import source_evidence
    try:
        record = source_evidence.active(tid, session, kinds=('build',))
    except BusinessError:
        return False
    if not record.get('directory_update_version'):
        return False
    if record['directory_update_version'] != snapshot(tid)['version']:
        raise BusinessError(409, '目录更新计划已变化，未接纳新增事实')
    text = (artifact_store.work_dir(tid) / 'body/关键事实与承诺.md').read_text()
    if update['promises'] is not None and not text.startswith(update['promises']):
        raise BusinessError(409, '已有事实与承诺已变化，不能作为局部新增事项接纳')
    update['prepared_promises_hash'] = page_flow.digest(text)
    return True
