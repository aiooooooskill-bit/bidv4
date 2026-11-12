"""制作依据与实际文件对账；保存正文，不通过删除文件处理目录变化。"""
import json
from .. import artifact_store, db
from . import page_flow
from . import bidder
from ..tools.body_contract import body_nodes_for_task, multi_volume, volume_key, sanitize_name, document_name, section_identity


def read(tid):
    path = artifact_store.work_dir(tid) / 'body/.build-state.json'
    return json.loads(path.read_text()) if path.is_file() else {}


def save(tid, value):
    artifact_store._atomic_write(artifact_store.work_dir(tid) / 'body/.build-state.json', json.dumps(value, ensure_ascii=False))


def guide_reference_issues(tid, content, evidence_hash=None, *, preflight=True):
    """逐章选材契约的统一校验入口，不把素材范围当成招标文件行号。"""
    from .writing_plan import issues
    return issues(tid, content, preflight=preflight)


def sections(tid):
    directory = page_flow.directory(tid)
    if not directory:
        return []
    content = directory['content']
    result = []
    state = read(tid)
    owned = set(state.get('sections', {})) | set(state.get('pending_sections', {}))
    def node_details(nodes, groups=()):
        for node in nodes:
            requirements = tuple(dict.fromkeys((*groups, *(node.get('要求编号') or []))))
            yield section_identity(node), (node, requirements)
            parents = requirements if node.get('交付形态') == '目录容器' else groups
            yield from node_details(node.get('children') or [], parents)

    details = {document_name(doc): dict(node_details(doc.get('directory') or [])) for doc in content['response_documents']}
    for vol, title, delivery in body_nodes_for_task(tid, content):
        path = 'body/' + (volume_key(vol) + '/' if multi_volume(content) else '') + sanitize_name(title) + '.docx'
        if title != '目录' and (delivery != '目录容器' or (artifact_store.work_dir(tid) / path).is_file() or path in owned):
            node, requirements = details[vol][title]
            result.append({'volume': vol, 'title': title, 'display_title': node['目录名称'], 'path': path,
                           'evidence': str(node.get('依据') or '').strip() or '—', 'requirement_ids': requirements, 'accounting_year': node.get('会计年度'),
                           'delivery': delivery})
    return result


def section_basis(tid, section):
    from . import writing_plan
    try:
        selected = [{key: row[key] for key in writing_plan.COLUMNS}
                    for row in writing_plan.for_section(tid, section['path'])]
    except (ValueError, FileNotFoundError):
        return None  # 无有效逐章指引就没有当前依据；不解释旧格式。
    content = page_flow.directory(tid)['content']
    def find(nodes, ancestors=()):
        for node in nodes:
            if section_identity(node) == section['title']:
                return {'ancestors': ancestors, 'node': {k: v for k, v in node.items() if k not in ('level', '_id', 'children')}}
            if node.get('children'):
                found = find(node['children'], (*ancestors, node['目录名称']))
                if found:
                    return found
    doc = next(d for d in content['response_documents'] if document_name(d) == section['volume'])
    # 编号和树序只影响合册；正文依据按章节内容及共享规划比对。
    root = artifact_store.work_dir(tid)
    shared = {'plan': selected, 'materials': writing_plan.material_basis(selected),
              'promises': page_flow.file_hash(root / 'body/关键事实与承诺.md')
              if (root / 'body/关键事实与承诺.md').is_file() else None}
    from .asset_usage import basis as asset_basis
    from .source_usage import basis as reference_basis
    assets = asset_basis(tid,['guide','promises',section['path']])
    selected_assets = {row['材料'] for row in selected if row['材料'].startswith('kb_')}
    for stage in ('guide', 'promises'):
        if stage in assets:
            assets[stage] = {kid: value for kid, value in assets[stage].items() if kid in selected_assets}
            if not assets[stage]:
                assets.pop(stage)
    return page_flow.digest({'references':reference_basis(tid,['guide','promises',section['path']]), 'assets':assets, 'source_analysis': page_flow.outline_input_version(tid), 'planning': shared, 'bidder':bidder.basis(tid),
                             'page_target': content.get('page_target'), 'volume': section['volume'],
                             'scope': doc.get('scope'), 'node': find(doc.get('directory', []))})


def snapshot(tid, versions=None):
    stored = read(tid)
    root = artifact_store.work_dir(tid)
    versions = page_flow.input_versions(tid) if versions is None else versions
    stamps = {kind: preparation_stamp(tid, kind, versions) for kind in ('guide', 'promises')}
    planning = {kind: 'missing' if not (root / path).is_file() else 'ready' if stored.get(kind) == stamps[kind] else 'stale' if stored.get(kind) else 'missing'
                for kind, path in [('guide', 'body/写作指引.md'), ('promises', 'body/关键事实与承诺.md')]}
    guide_path = root / 'body/写作指引.md'
    reference_issues = guide_reference_issues(tid, guide_path.read_text(), preflight=False) if guide_path.is_file() else []
    if reference_issues and planning['guide'] == 'ready':
        planning['guide'] = 'stale'
    from . import lots
    if lots.metadata(tid):
        from . import lot_inputs
        if not lot_inputs.status(tid)['ok']:
            planning['promises'] = 'missing'
    changes = {}
    labels = {'sources': '招标来源', 'analysis': '招标解读', 'directory': '目录内容或目标篇幅', 'guide': '写作指引', 'bidder':'投标主体或代表', 'assets':'已采用公司资料', 'references':'已采用参考来源'}
    for kind in ('guide', 'promises'):
        previous = stored.get(kind)
        current = stamps[kind]
        changes[kind] = []
        if planning[kind] == 'stale':
            old_inputs = previous.get('inputs', {}) if isinstance(previous, dict) else {}
            changes[kind] = [label + '已变化' for key, label in labels.items() if key in current['inputs'] and old_inputs.get(key) != current['inputs'][key]]
            if isinstance(previous, dict) and previous.get('hash') != current['hash']:
                changes[kind].append('准备文件已修改，尚未通过校验')
            if kind == 'guide' and reference_issues:
                changes[kind].append('指引依据引用尚未核对')
            if not changes[kind]:
                changes[kind] = ['当前准备尚未校验并记录']
    items = []
    for section in sections(tid):
        exists = (root / section['path']).is_file()
        basis = stored.get('sections', {}).get(section['path'])
        pending = stored.get('pending_sections', {}).get(section['path'])
        proof = stored.get('section_validations', {}).get(section['path'])
        proof_current = exists and _section_proof_current(root, section['path'], basis, proof)
        status = ('missing' if not exists else 'draft' if pending else 'unverified' if not proof_current
                  else 'ready' if basis == section_basis(tid, section) else 'stale')
        validated_actions = proof['action_ids'] if status == 'ready' else []
        items.append({**section, 'status': status, 'validated_action_ids': validated_actions,
                      'modified_at': (root / section['path']).stat().st_mtime_ns / 1_000_000 if exists else None})
    body_files = [p.relative_to(root).as_posix() for p in (root / 'body').rglob('*.docx') if not p.name.startswith('整本-')]
    expected = {s['path'] for s in items}
    return {'build_preparation': planning, 'build_preparation_changes': changes, 'body_sections': items,
            'orphan_body_files': sorted(set(body_files) - expected),
            'volume_states': volume_states(tid, stored)}


def preparation_stamp(tid, stage, versions=None, stored=None):
    root = artifact_store.work_dir(tid)
    path = root / ('body/写作指引.md' if stage == 'guide' else 'body/关键事实与承诺.md')
    directory = page_flow.directory(tid)
    content = directory['content'] if directory else {}
    from .bidder import basis
    from .asset_usage import basis as asset_basis
    from .source_usage import basis as reference_basis
    inputs = {
        'references':reference_basis(tid,['guide'] if stage=='guide' else ['guide','promises'],stored),
        'assets':asset_basis(tid,['guide'] if stage=='guide' else ['guide','promises'],stored),
        'bidder':page_flow.digest(basis(tid)),
        'sources': page_flow.analysis_source_version(tid),
        'analysis': page_flow.digest({f['path']: f['hash'] for f in page_flow.files(tid) if f['path'].startswith('analysis/')}),
        'directory': page_flow.digest({k: v for k, v in content.items() if k != 'numbering'}),
    }
    from . import writing_plan
    try:
        inputs['materials'] = writing_plan.material_basis(writing_plan.read(tid))
    except (ValueError, FileNotFoundError):
        inputs['materials'] = {}
    if stage == 'promises':
        guide = root / 'body/写作指引.md'
        inputs['guide'] = page_flow.file_hash(guide) if guide.is_file() else None
    versions = page_flow.input_versions(tid, stored=stored) if versions is None else versions
    return {'basis': versions[stage], 'hash': page_flow.file_hash(path) if path.is_file() else None, 'inputs': inputs}


def check_preparation_write(tid, stage, content):
    if stage == 'promises':
        path = artifact_store.work_dir(tid) / 'body/关键事实与承诺.md'
        if path.is_file():
            previous = path.read_text(encoding='utf-8')
            if previous.strip() and previous.strip() not in content:
                raise ValueError('已有关键事实与承诺须保留；如需修改，请在页面编辑并保存。')
    validate_preparation(tid, stage, content)


def validate_preparation(tid, stage, content, *, evidence_hash=None):
    if not content.strip():
        raise ValueError('制作准备文档不能为空')
    if stage == 'promises':
        from . import lot_inputs
        if evidence_hash:
            lot_inputs.user_content(tid, content, evidence_hash)
        else:
            lot_inputs.require(tid)
    if stage == 'guide':
        issues = guide_reference_issues(tid, content, evidence_hash)
        if issues:
            raise ValueError('写作指引引用校验未通过：' + '；'.join(issues))


def begin_guide_candidate(tid, action):
    """Pin the official guide and its inputs before editing the candidate."""
    with artifact_store.write_lock():
        value = read(tid)
        if value.get('guide_candidate', {}).get('action') != action:
            value['guide_candidate'] = {'action': action, 'baseline': preparation_stamp(tid, 'guide'), 'rejections': []}
            save(tid, value)


def submit_guide_candidate(tid, session, action):
    root = artifact_store.work_dir(tid)
    target = root / 'body/写作指引.md'
    candidate = root / 'body/.guide-drafts' / (action + '.md')
    if not candidate.is_file():
        return '[校验未通过] 请先用 write 提交完整写作指引候选，再调用 validate_body。'
    content = candidate.read_text(encoding='utf-8')
    signature = page_flow.digest(content)
    with artifact_store.write_lock():
        value = read(tid)
        current = value.get('guide_candidate', {})
        if (current.get('action') != action or current['baseline'] != preparation_stamp(tid, 'guide')
                or candidate.read_text(encoding='utf-8') != content):
            return '[指引依据已变化] 请重新核对当前解读、目录、主体及已保存指引；正式指引保留。'
        attempts = current['rejections']
        if current.get('stopped'):
            return current['stopped']
        issues = guide_reference_issues(tid, content)
        if issues:
            repeated = any(item == signature for item in attempts)
            stopped = repeated or len(attempts) >= 1
            message = ('[指引准备终止] ' if stopped else '[校验未通过] ') + '\n'.join(
                ['正式指引保留。' + ('重复提交同一候选或集中修正仍有问题。' if stopped else '请集中修正以下各项后重交一次。'),
                 *issues])
            attempts.append(signature)
            if stopped:
                current['stopped'] = message
            save(tid, value)
            return message
        _commit_guide(tid, target, content, value, session)
        return '[校验通过] 写作指引候选及依据已同时保存，可以继续整理承诺清单。'


def _commit_guide(tid, target, content, value, session):
    from .asset_usage import attach_reads
    from .source_usage import record_use
    before = target.read_text(encoding='utf-8') if target.is_file() else None
    record_use(tid, value, 'guide', [], replace=True)
    attach_reads(tid, value, 'guide', session, replace=True, guide_content=content)
    try:
        artifact_store._atomic_write(target, content)
        value.pop('guide_candidate', None)
        value['guide_evidence'] = {'hash': page_flow.file_hash(target)}
        value['guide'] = preparation_stamp(tid, 'guide', stored=value)
        save(tid, value)
    except Exception:
        if before is None:
            target.unlink(missing_ok=True)
        else:
            artifact_store._atomic_write(target, before)
        raise


def save_user_guide(tid, target, previous, content):
    from .errors import BusinessError
    with artifact_store.write_lock():
        if target.read_text(encoding='utf-8') != previous:
            raise BusinessError(409, '写作指引已变化，请读取最新版本后再保存')
        validate_preparation(tid, 'guide', content)
        _commit_guide(tid, target, content, read(tid), None)


def record_preparation(tid, stage, session_id=None, *, evidence_hash=None):
    if stage not in ('guide', 'promises'):
        raise ValueError('规划阶段无效')
    path = artifact_store.work_dir(tid) / ('body/写作指引.md' if stage == 'guide' else 'body/关键事实与承诺.md')
    if not path.is_file() or not path.read_text().strip():
        raise ValueError(f'规划文件尚未生成：{path}；请先写入此文件，再调用 build_preparation(stage={stage}) 进行校验记录')
    with artifact_store.write_lock():
        validate_preparation(tid, stage, path.read_text(), evidence_hash=evidence_hash)
        if stage == 'promises' and snapshot(tid)['build_preparation']['guide'] != 'ready':
            raise ValueError('请先完成并校验当前写作指引')
        value = read(tid)
        from .asset_usage import attach_reads
        from .source_usage import record_use
        record_use(tid, value, stage, [], replace=True)
        try:
            attach_reads(tid,value,stage,session_id,replace=True)
        finally:
            save(tid,value)
        stamp = preparation_stamp(tid, stage)
        if stage == 'guide' and evidence_hash:
            evidence = value.get('guide_evidence')
            # 页面编辑延续其所读取版本的引用语义，不能给未知旧文件补猜新来源。
            if evidence and evidence['hash'] == evidence_hash:
                evidence['hash'] = stamp['hash']
        value[stage] = stamp
        save(tid, value)


def record_section(tid, path):
    section = next((s for s in sections(tid) if s['path'] == path), None)
    if section and (artifact_store.work_dir(tid) / path).is_file():
        with artifact_store.write_lock():
            value = read(tid)
            basis = section_basis(tid, section)
            value.setdefault('sections', {})[path] = basis
            value.setdefault('section_validations', {})[path] = {
                'hash': page_flow.file_hash(artifact_store.work_dir(tid) / path), 'basis': basis, 'action_ids': []}
            value.setdefault('pending_sections', {}).pop(path, None)
            save(tid, value)


def record_write(tid, path, session_id=None, replace=False):
    section = next((s for s in sections(tid) if s['path'] == path), None)
    if section:
        with artifact_store.write_lock():
            _record_write_locked(tid, section, read(tid), session_id, replace)


def _record_write_locked(tid, section, value, session_id=None, replace=False):
    """调用方已持发布锁；供单节写入与多节保全事务共用同一记账逻辑。"""
    path = section['path']
    if replace:
        value.get('section_titles', {}).pop(path, None)
    from .asset_usage import attach_reads
    try:
        attach_reads(tid, value, path, session_id, replace)
    except ValueError:
        value.setdefault('pending_sections', {})[path] = {'basis': None, 'hash': page_flow.file_hash(artifact_store.work_dir(tid) / path)}
        save(tid, value)
        raise
    save(tid, value)
    value.setdefault('pending_sections', {})[path] = {'basis': section_basis(tid, section), 'hash': page_flow.file_hash(artifact_store.work_dir(tid) / path)}
    save(tid, value)


def record_validation(tid, path):
    # 单纯读取/检查旧正文不能把过期依据自动盖成当前依据。
    section = next((s for s in sections(tid) if s['path'] == path), None)
    with artifact_store.write_lock():
        _record_validation_locked(tid, path, section)


def _record_validation_locked(tid, path, section):
    value = read(tid)
    pending = value.get('pending_sections', {}).get(path)
    if section and pending and pending['basis'] == section_basis(tid, section) and pending['hash'] == page_flow.file_hash(artifact_store.work_dir(tid) / path):
        value.setdefault('sections', {})[path] = pending['basis']
        previous_proof = value.get('section_validations', {}).get(path, {})
        action_ids = (previous_proof.get('action_ids', []) if previous_proof.get('hash') == pending['hash']
                      and previous_proof.get('basis') == pending['basis'] else [])
        value.setdefault('section_validations', {})[path] = {
            'hash': pending['hash'], 'basis': pending['basis'], 'action_ids': action_ids}
        value['pending_sections'].pop(path)
        save(tid, value)


def _section_proof_current(root, path, basis, proof):
    return bool(basis and proof and proof['basis'] == basis and proof['hash'] == page_flow.file_hash(root / path))

def volume_basis(tid, doc):
    content = page_flow.directory(tid)['content']
    root = artifact_store.work_dir(tid)
    prefix = volume_key(document_name(doc)) + '/' if multi_volume(content) else ''
    paths = ['body/' + prefix + sanitize_name(title) + '.docx'
             for vol, title, _ in body_nodes_for_task(tid, content) if vol == document_name(doc)]
    paths += ['body/写作指引.md', 'body/关键事实与承诺.md']
    from .asset_usage import basis as asset_basis
    from .source_usage import basis as reference_basis
    from .document_format import inspect_rules
    return page_flow.digest({'references':reference_basis(tid,['guide','promises',*paths]), 'formatting':inspect_rules(tid), 'assets':asset_basis(tid,['guide','promises',*paths]), 'document': doc, 'numbering': content.get('numbering'),
                             'page_target': content.get('page_target'),
                             'source_analysis': page_flow.outline_input_version(tid), 'bidder':bidder.basis(tid),
                             'files': {p: page_flow.file_hash(root / p) if (root / p).is_file() else None for p in paths}})


def volume_blockers(tid, volume, stored=None):
    from . import writing_plan
    root = artifact_store.work_dir(tid)
    if not (root / 'body/写作指引.md').is_file():
        return ['写作指引尚未保存']
    if stored is None:
        stored = read(tid)
    pending = stored.get('pending_sections', {})
    try:
        rows = writing_plan.read(tid)
        requirements = writing_plan.publication_requirements(tid)
        result = []
        for section in sections(tid):
            if section['volume'] != volume:
                continue
            path = section['path']
            current = [r for r in rows if r['章节路径'] == path]
            title = section['display_title']
            if not current:
                result.append(f'{title}：缺少本节写作指引')
            if not (root / path).is_file():
                result.append(f'{title}：正文尚未保存')
            elif path in pending:
                result.append(f'{title}：正文待校验')
            elif (not _section_proof_current(root, path, stored.get('sections', {}).get(path), stored.get('section_validations', {}).get(path))
                  or stored['sections'][path] != section_basis(tid, section)):
                result.append(f'{title}：正文未按当前依据通过校验')
            result.extend(f'{title}：{gap}' for gap in writing_plan.publication_gaps(requirements, current, section))
        return result
    except (ValueError, OSError) as error:
        return [f'制作依据无法核对：{error}']


def volume_states(tid, stored):
    directory = page_flow.directory(tid)
    rows = {r['display_name']: r for r in db.list_artifact_index(task_id=tid) if r['kind'] == 'tender.volume'}
    result = []
    for doc in directory['content']['response_documents'] if directory else []:
        if not doc.get('directory'):
            continue
        name = document_name(doc)
        path = 'body/整本-' + volume_key(name) + '.docx'
        file = artifact_store.work_dir(tid) / path
        row = rows.get(name)
        stamp = stored.get('volumes', {}).get(row['artifact_id']) if row else None
        try:
            metadata = json.loads(artifact_store.read_content_resolved(row['artifact_id'],row) or '{}') if row else {}
        except ValueError:
            metadata = {}
        packaged_word = next((p for p in artifact_store.package_files(row['artifact_id'],row) if p.name==metadata.get('filename')),None) if row else None
        exists = file.is_file()
        intact = exists and packaged_word is not None and page_flow.file_hash(packaged_word)==metadata.get('sha256')
        blockers = volume_blockers(tid, name, stored)
        ready = intact and not blockers and stamp == {'basis': volume_basis(tid, doc), 'content_seq': row['content_seq'], 'hash': page_flow.file_hash(file)}
        result.append({'name': name, 'path': path, 'artifact_id': row['artifact_id'] if row else None,
                       'status': 'missing' if not exists else 'ready' if ready else 'stale',
                       'blockers': blockers})
    return result


def record_volume(tid, name, artifact_id):
    doc = next(d for d in page_flow.directory(tid)['content']['response_documents'] if document_name(d) == name)
    row = next(r for r in db.list_artifact_index(task_id=tid) if r['artifact_id'] == artifact_id)
    path = artifact_store.work_dir(tid) / ('body/整本-' + volume_key(name) + '.docx')
    with artifact_store.write_lock():
        value = read(tid)
        value.setdefault('volumes', {})[artifact_id] = {'basis': volume_basis(tid, doc), 'content_seq': row['content_seq'], 'hash': page_flow.file_hash(path)}
        save(tid, value)
