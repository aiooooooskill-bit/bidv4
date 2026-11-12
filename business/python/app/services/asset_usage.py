"""Versions of company assets consumed by preparation files and chapters."""
import json
from .. import artifact_store, company_store as cs
from . import build_state


def current_assets(assets):
    result = {kid: {'revision': 0, 'company_id': None} for kid in assets}
    if result:
        rows = cs.read('SELECT item_id,revision,company_id FROM company_assets WHERE item_id IN (SELECT value FROM json_each(?))',
                       (json.dumps(list(result)),))
        for row in rows:
            result[row['item_id']] = {'revision': row['revision'], 'company_id': row['company_id']}
    return result


def record_read(tid, session_id, asset):
    if not session_id:
        return
    from .bidder import require_confirmed
    bidder = require_confirmed(tid)
    if asset['company_id'] != bidder['company_id']:
        raise ValueError('资料归属已变化，请重新读取')
    with artifact_store.write_lock():
        value = build_state.read(tid)
        reads = value.setdefault('asset_reads', {})
        entry = reads.get(session_id)
        if not entry or entry['bidder_revision'] != bidder['revision']:
            entry = {'bidder_revision': bidder['revision'], 'assets': {}}
        version = {'revision': asset['revision'], 'company_id': asset['company_id']}
        # 精读可刷新人工核对值；已经写入的旧版本仍由 attach_reads 拒绝局部混用。
        entry['assets'][asset['id']] = version
        reads[session_id] = entry
        build_state.save(tid, value)


def attach_reads(tid, value, path, session_id, replace=False, document_path=None, guide_content=None):
    from .source_usage import validate
    validate(tid, value, path)
    from .bidder import row
    bidder = row(tid)
    if not bidder:
        return
    from . import writing_plan
    selected = ({r['材料'] for r in writing_plan.parse(guide_content) if r['材料'].startswith('kb_')}
                if guide_content is not None else writing_plan.asset_ids(tid, path))
    reads = value.get('asset_reads', {}).get(session_id)
    if path not in ('guide', 'promises'):
        from docx import Document
        from ..tools.docx_ops import original_usage
        target = document_path or artifact_store.work_dir(tid) / path
        originals = original_usage(Document(str(target))) if target.is_file() else {}
        facts = {r['材料'] for r in writing_plan.for_section(tid, path) if r['用途'] == '事实填空'}
        selected &= set(originals) | (facts & set((reads or {}).get('assets', {})))
    dependencies = value.setdefault('asset_dependencies', {})
    if replace:
        dependencies.pop(path,None)
    old = dependencies.get(path, {})
    assets = dict(old.get('assets', {}))
    if reads and selected & reads['assets'].keys():
        if reads['bidder_revision'] != bidder['revision']:
            raise ValueError('本次制作读取的主体确认已变化，请停止后重新核对')
        for kid, version in reads['assets'].items():
            if kid not in selected:
                continue
            # A partial edit does not prove that every occurrence of an old fact was replaced.
            if kid in assets and assets[kid] != version:
                raise ValueError('局部修订仍保留旧资料版本，请完整重建本章后重新校验')
            assets[kid] = version
    current = current_assets(selected)
    for kid, version in current.items():
        if kid in assets and assets[kid] != version:
            raise ValueError('已采用资料版本已变化，请重新核对后完整重建本章')
        assets[kid] = version
    if not assets:
        return
    dependencies[path] = {'bidder_revision': bidder['revision'], 'assets': assets}
    # Reject publishing an output made from a version which changed during writing.
    if any(v['company_id'] != bidder['company_id'] for v in assets.values()) or current_assets(assets) != assets:
        raise ValueError('制作期间已采用资料发生变化，请重新核对后制作')


def inherit_reads(tid, session_id, from_session_id, paths, seed=False):
    """只继承实际派发章节的选用事实，不传播其他候选的读取记录。"""
    from .bidder import require_confirmed
    from .writing_plan import asset_ids
    selected = set().union(*(asset_ids(tid, path) for path in paths))
    with artifact_store.write_lock():
        value = build_state.read(tid)
        reads = value.setdefault('asset_reads', {})
        target = reads.get(session_id)
        if seed and target is not None:
            return
        source = reads.get(from_session_id)
        if source is None and not seed:
            return
        bidder = require_confirmed(tid)
        entries = [entry for entry in (target, source) if entry is not None and selected & entry['assets'].keys()]
        if any(entry['bidder_revision'] != bidder['revision'] for entry in entries):
            raise ValueError('派发上下文的主体确认已变化，请重新制作')
        assets = {kid: version for kid, version in (target['assets'] if target else {}).items() if kid in selected}
        for kid, version in (source['assets'] if source else {}).items():
            if kid not in selected:
                continue
            if kid in assets and assets[kid] != version:
                raise ValueError('派发上下文包含不同资料版本，请重新核对')
            assets[kid] = version
        if any(v['company_id'] != bidder['company_id'] for v in assets.values()) or current_assets(assets) != assets:
            raise ValueError('派发期间已采用资料发生变化，请重新核对后制作')
        reads[session_id] = {'bidder_revision': bidder['revision'], 'assets': assets}
        build_state.save(tid, value)


def basis(tid, paths, stored=None):
    dependencies = (build_state.read(tid) if stored is None else stored).get('asset_dependencies', {})
    selected = {path: dependencies[path]['assets'] for path in paths if path in dependencies}
    assets = current_assets({kid for items in selected.values() for kid in items})
    return {path: {kid: assets[kid] for kid in items} for path, items in selected.items()}


def stale(tid, bidder_revision):
    return any(entry['bidder_revision'] == bidder_revision and current_assets(entry['assets']) != entry['assets']
               for entry in build_state.read(tid).get('asset_dependencies', {}).values())
