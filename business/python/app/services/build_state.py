"""制作依据与实际文件对账；保存正文，不通过删除文件处理目录变化。"""
import json
from .. import artifact_store, db
from ..read_scope import cached
from . import page_flow
from . import bidder
from ..tools.body_contract import body_nodes_for_task, multi_volume, volume_key, sanitize_name, document_name, section_identity


def read(tid):
    path = artifact_store.work_dir(tid) / 'body/.build-state.json'
    return json.loads(path.read_text()) if path.is_file() else {}


def save(tid, value):
    artifact_store._atomic_write(artifact_store.work_dir(tid) / 'body/.build-state.json', json.dumps(value, ensure_ascii=False))


def guide_reference_issues(tid, content, evidence_hash=None, *, preflight=True):
    """Check readable rows and ledger identity, never decide business suitability."""
    from .writing_plan import parse
    try:
        rows = parse(content)
        from . import source_insertions
        for path in dict.fromkeys(row['章节路径'] for row in rows):
            source_insertions._plan(tid, path, [row for row in rows if row['章节路径'] == path])
    except ValueError as error:
        return [str(error)]
    return []


def sections(tid):
    return cached(_sections, tid, copy_result=True)


def _sections(tid):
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
        node, requirements = details[vol][title]
        merged = node.get('整合要求') or []
        if title != '目录' and (delivery != '目录容器' or merged or (artifact_store.work_dir(tid) / path).is_file() or path in owned):
            # 删除章节时用户选择“并入上级重写”：被删章节的要求随节点保存，由本章逐项响应。
            evidence = str(node.get('依据') or '').strip() or '—'
            if merged:
                refs = [ref for ref in str(node.get('依据') or '').split('；') if ref.strip()]
                refs += [ref for item in merged for ref in str(item.get('依据') or '').split('；') if ref.strip() and ref not in refs]
                evidence = '；'.join(refs) or '—'
            result.append({'volume': vol, 'title': title, 'display_title': node['目录名称'], 'path': path,
                           'evidence': evidence, 'requirement_ids': requirements, 'accounting_year': node.get('会计年度'),
                           'merged_requirement_ids': tuple(dict.fromkeys(key for item in merged for key in item.get('要求编号') or [])),
                           'merged_requirements': merged, 'rewrite_request': str(node.get('重写要求') or '').strip(),
                           'delivery': delivery})
    from .outline_reconciliation import is_response_checklist
    from .outline_contract import published_ledger
    if result and published_ledger(tid):
        ledger = section_deliverables(tid, result)
        for section in result:
            section['generated_checklist'] = any(not entry.get('inherited') and is_response_checklist(entry['title']) and not entry['template'] for entry in ledger[section['path']].values())
    return result


def word_content_hash(path):
    """Track document content/format and comments, excluding adoption metadata."""
    import hashlib
    from zipfile import ZipFile, BadZipFile
    try:
        digest = hashlib.sha256()
        with ZipFile(path) as package:
            for name in sorted(package.namelist()):
                if name.startswith('word/') and name not in ('word/settings.xml',):
                    digest.update(name.encode())
                    digest.update(package.read(name))
        return digest.hexdigest()
    except (OSError, BadZipFile):
        return None


def section_deliverables(tid, items=None):
    from . import outline_contract, outline_requirements
    from .outline_reconciliation import row_ids
    from ..tools.validate_analysis import citation_ranges
    import re

    published = outline_contract.published_ledger(tid)
    if published is None:
        raise ValueError('原文交付台账未随当前目录发布，请重新编排并发布目录')
    ledger = published['deliverables']
    rows = outline_requirements.placements(outline_requirements.compilation_rows(tid, published['compilation']))
    from .lot_analysis import sources
    source_data = sources(tid)
    evaluation = (artifact_store.work_dir(tid) / 'analysis/evaluation.md').read_text()
    scores = {row['评分编号']: row for row in outline_requirements._scores(evaluation)}
    details = {match[1]: match[2] for match in re.finditer(
        r'^#{2,6}\s+(S[1-9]\d*)\b[^\n]*\n(.*?)(?=^#{1,6}\s|\Z)', evaluation, re.M | re.S)}

    result = {}
    for section in (items if items is not None else sections(tid)):
        ids = section['requirement_ids']
        placements = [rows.get(key, {}) for key in dict.fromkeys((*ids, *section.get('merged_requirement_ids', ())))]
        direct = {key for placement in [rows.get(ids[-1], {}) if ids else {},
                                       *(rows.get(key, {}) for key in section.get('merged_requirement_ids', ()))]
                  for key in row_ids(placement)}
        entries = {}
        for placement in placements:
            for key in row_ids(placement):
                item = ledger[key]
                inherited = key not in direct
                entries[key] = {**item, 'inherited': inherited}
            if placement.get('类型') == '证明':
                for key in re.split(outline_requirements.SCORE_SEPARATOR, placement['关联评分']):
                    score = scores.get(key)
                    if not score or score['落实方式'] != '佐证':
                        continue
                    refs = list(citation_ranges(score['依据'], source_data, {'file': None}))
                    entries[key] = {'title': score['评分项'], 'kind': '证明', 'state': '评分',
                                    'evidence': refs, 'template': [], 'note': details.get(key, '') + ' ' + placement['说明']}
        result[section['path']] = entries
    return result


def section_basis(tid, section, *, deliverables=None):
    from . import writing_plan
    try:
        selected = [{key: row[key] for key in writing_plan.COLUMNS}
                    for row in writing_plan.for_section(tid, section['path'])]
        if deliverables is None:
            deliverables = section_deliverables(tid, [section])[section['path']]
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
    from . import directory_update
    shared = {'plan': selected, 'deliverables': deliverables, 'materials': writing_plan.material_basis(selected),
              'material_assessment': read(tid).get('guide_assessments', {}).get(section['path']),
              'promises': directory_update.promises_basis(tid, section['path']),
              'promise_materials': writing_plan.promise_material_basis(tid)}
    from .asset_usage import basis as asset_basis
    from .source_usage import basis as reference_basis
    assets = asset_basis(tid,['guide','promises',section['path']])
    selected_assets = {row['材料'] for row in selected if row['材料'].startswith('kb_')}
    # Shared commitment facts can come from originals not selected by this
    # chapter's guide. Keep those actual dependencies when deriving its basis.
    for stage in ('guide',):
        if stage in assets:
            assets[stage] = {kid: value for kid, value in assets[stage].items() if kid in selected_assets}
            if not assets[stage]:
                assets.pop(stage)
    from .lot_inputs import section_dependencies
    dependencies = {path: page_flow.file_hash(root / path) if (root / path).is_file() else None
                    for path in section_dependencies(tid).get(section['path'], [])}
    return page_flow.digest({**({'dependencies': dependencies} if dependencies else {}), 'references':reference_basis(tid,['guide','promises',section['path']]), 'assets':assets, 'source_analysis': page_flow.outline_input_version(tid), 'planning': shared, 'bidder':bidder.basis(tid),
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
    current_sections = sections(tid)
    from .outline_contract import published_ledger
    ledger = section_deliverables(tid, current_sections) if current_sections and published_ledger(tid) else {}
    from . import writing_plan
    if planning['guide'] == 'ready':
        covered = {row['章节路径'] for row in writing_plan.read(tid)}
        uncovered = [s['path'] for s in current_sections if s['path'] not in covered]
        if uncovered:
            planning['guide'] = 'stale'
            changes['guide'] = [path + '：写作指引缺少本章选材行' for path in uncovered]
    if planning['guide'] == 'ready':
        by_path = {}
        for row in writing_plan.read(tid):
            if row['用途'] in ('原件证明', '技术整章') and row['材料'].startswith(('kb_', 'blk_')):
                by_path.setdefault(row['章节路径'], set()).add(row['材料'])
        from .outline_reconciliation import source_context
        from .lot_analysis import sources
        source_data = sources(tid) if by_path else {}
        for path, materials in by_path.items():
            review = stored.get('guide_assessments', {}).get(path, {})
            accepted = {item['material'] for item in review.get('assessments', []) if item['conclusion'] in ('适用', '部分适用')}
            from .guide_plan import material_versions
            if (not materials <= accepted or materials != {value for value in review.get('materials', []) if value.startswith(('kb_', 'blk_'))}
                    or review.get('material_versions') != material_versions(materials)
                    or review.get('requirements_hash') != page_flow.digest(source_context(ledger.get(path, {}), source_data))):
                planning['guide'] = 'stale'
                changes.setdefault('guide', []).append(path + '：实际采用材料尚未记录本项目的适用结论与出处，请准备写手精读核实')
    items = []
    from . import source_insertions
    from .lot_inputs import section_dependencies
    dependencies = section_dependencies(tid)
    for section in current_sections:
        exists = (root / section['path']).is_file()
        basis = stored.get('sections', {}).get(section['path'])
        pending = stored.get('pending_sections', {}).get(section['path'])
        proof = stored.get('section_validations', {}).get(section['path'])
        proof_current = exists and _section_proof_current(root, section['path'], basis, proof)
        current_basis = section_basis(tid, section, deliverables=ledger[section['path']]) if section['path'] in ledger else None
        status = ('missing' if not exists else 'draft' if pending else 'unverified' if not proof_current
                  else 'ready' if current_basis and basis == current_basis else 'stale')
        validated_actions = proof['action_ids'] if status == 'ready' else []
        items.append({**section, 'status': status, 'validated_action_ids': validated_actions,
                      'content_hash': page_flow.file_hash(root / section['path']) if exists else None,
                      'word_hash': word_content_hash(root / section['path']) if exists else None,
                      'input_basis': current_basis,
                      'dependency_paths': dependencies.get(section['path'], []),
                      'pending_items': source_insertions.pending(tid, section['path'], stored),
                      'reselect': bool(stored.get('reselect_sections', {}).get(section['path'])),
                      'obligations': list(ledger.get(section['path'], {})),
                      'modified_at': (root / section['path']).stat().st_mtime_ns / 1_000_000 if exists else None})
    body_files = [p.relative_to(root).as_posix() for p in (root / 'body').rglob('*.docx') if not p.name.startswith('整本-')]
    expected = {s['path'] for s in items}
    return {'build_preparation': planning, 'build_preparation_changes': changes, 'body_sections': items,
            'returned_materials': stored.get('returned_materials', {}),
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
        inputs['promise_materials'] = writing_plan.promise_material_basis(tid)
    versions = page_flow.input_versions(tid, stored=stored) if versions is None else versions
    return {'basis': versions[stage], 'hash': page_flow.file_hash(path) if path.is_file() else None, 'inputs': inputs}


def check_preparation_write(tid, stage, content):
    if stage == 'promises':
        path = artifact_store.work_dir(tid) / 'body/关键事实与承诺.md'
        if path.is_file():
            previous = path.read_text(encoding='utf-8')
            if read(tid).get('directory_update') and not content.startswith(previous):
                raise ValueError('目录增量制作只能在已有事实与承诺末尾追加本轮事项，原文须完整保留。')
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


def save_planned_guide(tid, session, action, content, *, corrected=None, assessments=None):
    from . import source_evidence

    with artifact_store.write_lock():
        record = source_evidence.active(tid, session, kinds=('guide', 'body', 'build', 'revise'))
        if record['action_id'] != action:
            return ['制作动作已变化，请重新读取当前目录和候选']
        if record['kind'] == 'revise':
            from . import writing_plan
            if record.get('read_only') or not corrected or set(corrected) - set(record['section_paths']):
                return ['修改阶段只能重选已退回的本轮章节，且不能为只读核验']
            previous = writing_plan.read(tid)
            actual = writing_plan.parse(content)
            # 按章节比较：目录调序后整表重排不算改动其他章节。
            def retained(rows):
                grouped = {}
                for row in rows:
                    if row['章节路径'] not in corrected:
                        grouped.setdefault(row['章节路径'], []).append({c: row[c] for c in writing_plan.COLUMNS})
                return grouped
            if retained(actual) != retained(previous):
                return ['修改阶段不能改动未退回章节的写作安排']
        issues = guide_reference_issues(tid, content)
        if issues:
            return issues
        target = artifact_store.work_dir(tid) / 'body/写作指引.md'
        value = read(tid)
        if corrected and any(value.get('returned_materials', {}).get(path) != rejected
                             for path, rejected in corrected.items()):
            return ['退回记录已变化，请重新读取当前候选']
        for path in corrected or {}:
            value.setdefault('reselect_sections', {})[path] = True
            value['returned_materials'].pop(path, None)
        if record.get('directory_update_version'):
            from .directory_update import preserved_guide_rows, snapshot
            if record['directory_update_version'] != snapshot(tid)['version']:
                return ['目录更新计划已变化']
            from . import writing_plan
            actual = writing_plan.parse(content)
            for path, expected in preserved_guide_rows(tid).items():
                signature = lambda rows: [{c: row[c] for c in writing_plan.COLUMNS} for row in rows]
                if signature([r for r in actual if r['章节路径'] == path]) != signature(expected):
                    return ['增量制作不能修改保留章节的写作安排：' + path]
            value['directory_update']['prepared_guide_hash'] = page_flow.digest(content)
        value.setdefault('guide_assessments', {}).update(assessments or {})
        _commit_guide(tid, target, content, value, session)
        from .directory_update import rebase_retained
        rebase_retained(tid)
    return []


def _commit_guide(tid, target, content, value, session):
    from .asset_usage import attach_reads
    from .source_usage import record_use
    before = target.read_text(encoding='utf-8') if target.is_file() else None
    keep_promises = value.get('promises') == preparation_stamp(tid, 'promises', stored=value)
    record_use(tid, value, 'guide', [], replace=True)
    attach_reads(tid, value, 'guide', session, replace=True, guide_content=content)
    try:
        artifact_store._atomic_write(target, content)
        value['guide_evidence'] = {'hash': page_flow.file_hash(target)}
        value['guide'] = preparation_stamp(tid, 'guide', stored=value)
        if keep_promises:
            value['promises'] = preparation_stamp(tid, 'promises', stored=value)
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
        if stage == 'promises':
            from .directory_update import record_promises
            if not record_promises(tid, value, session_id):
                value.pop('promise_prefixes', None)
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
    basis = section_basis(tid, section)
    from .section_revalidation import _admission
    action_id = _admission(tid, session_id, path, inspecting=True)
    value.setdefault('sections', {})[path] = basis
    value.setdefault('section_validations', {})[path] = {
        'basis': basis, 'hash': page_flow.file_hash(artifact_store.work_dir(tid) / path),
        'action_ids': [action_id] if action_id else []}
    value.setdefault('pending_sections', {}).pop(path, None)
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
        value.get('reselect_sections', {}).pop(path, None)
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
    return page_flow.digest({'assembly_version': 2, 'references':reference_basis(tid,['guide','promises',*paths]), 'formatting':inspect_rules(tid), 'assets':asset_basis(tid,['guide','promises',*paths]), 'document': doc, 'numbering': content.get('numbering'),
                             'page_target': content.get('page_target'),
                             'source_analysis': page_flow.outline_input_version(tid), 'bidder':bidder.basis(tid),
                             'files': {p: page_flow.file_hash(root / p) if (root / p).is_file() else None for p in paths}})


GAP_GUIDANCE = '（可在“修改当前章”中明确要求按招标要求撰写本章，或补充素材后重新选材）'


def volume_review(tid, volume, stored=None):
    """阻断正式发布的问题，以及只需提示、不阻断发布的指引缺口。"""
    from . import writing_plan
    root = artifact_store.work_dir(tid)
    if not (root / 'body/写作指引.md').is_file():
        return ['写作指引尚未保存'], []
    if stored is None:
        stored = read(tid)
    pending = stored.get('pending_sections', {})
    try:
        rows = writing_plan.read(tid)
        requirements = writing_plan.publication_requirements(tid)
        result, warnings = [], []
        from . import source_insertions
        for section in sections(tid):
            if section['volume'] != volume:
                continue
            path = section['path']
            current = [r for r in rows if r['章节路径'] == path]
            title = section['display_title']
            if path in stored.get('returned_materials', {}):
                result.append(f'{title}：素材已退回待重选')
            if not current:
                result.append(f'{title}：缺少本节写作指引')
            if not (root / path).is_file():
                result.append(f'{title}：正文尚未保存')
            elif path in pending:
                result.append(f'{title}：正文待校验')
            elif (not _section_proof_current(root, path, stored.get('sections', {}).get(path), stored.get('section_validations', {}).get(path))
                  or stored['sections'][path] != section_basis(tid, section)):
                result.append(f'{title}：正文未按当前依据通过校验')
            warnings.extend(f'{title}：{gap}{GAP_GUIDANCE}' for gap in writing_plan.publication_gaps(requirements, current, section))
            warnings.extend(f'{title}：{item["message"]}' for item in source_insertions.pending(tid, path, stored))
        return result, warnings
    except (ValueError, OSError) as error:
        return [f'制作依据无法核对：{error}'], []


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
        blockers, warnings = volume_review(tid, name, stored)
        current = {'basis': volume_basis(tid, doc), 'hash': page_flow.file_hash(file)} if exists else None
        ready = intact and not blockers and stamp == {**current, 'content_seq': row['content_seq']}
        assembled = bool(ready or (current and not stored.get('returned_materials')
                                   and stored.get('assembled_volumes', {}).get(name) == current))
        from . import source_insertions
        pending_items = [dict(item, section=section['path']) for section in sections(tid) if section['volume'] == name
                         for item in source_insertions.pending(tid, section['path'], stored)]
        result.append({'name': name, 'path': path, 'artifact_id': row['artifact_id'] if row else None,
                       'status': 'missing' if not exists else 'ready' if ready else 'stale',
                       'assembled': assembled,
                       'pending_items': pending_items,
                       'blockers': blockers, 'warnings': warnings})
    return result


def record_assembly(tid, doc, path):
    with artifact_store.write_lock():
        value = read(tid)
        value.setdefault('assembled_volumes', {})[document_name(doc)] = {
            'basis': volume_basis(tid, doc), 'hash': page_flow.file_hash(path)}
        save(tid, value)
        from .directory_update import complete
        complete(tid)


def record_volume(tid, name, artifact_id):
    doc = next(d for d in page_flow.directory(tid)['content']['response_documents'] if document_name(d) == name)
    row = next(r for r in db.list_artifact_index(task_id=tid) if r['artifact_id'] == artifact_id)
    path = artifact_store.work_dir(tid) / ('body/整本-' + volume_key(name) + '.docx')
    with artifact_store.write_lock():
        value = read(tid)
        value.setdefault('volumes', {})[artifact_id] = {'basis': volume_basis(tid, doc), 'content_seq': row['content_seq'], 'hash': page_flow.file_hash(path)}
        save(tid, value)
        from .directory_update import complete
        complete(tid)
