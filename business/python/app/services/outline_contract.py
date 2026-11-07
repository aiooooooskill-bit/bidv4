"""Directory execution: current inputs, direct evidence and publication checks."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .. import artifact_store
from ..config import data_dir


def path(tid):
    return data_dir() / 'outline-runs' / (tid + '.json')


def context_path(tid):
    return artifact_store.work_dir(tid) / 'outline/context.json'


def _inputs(tid):
    root = artifact_store.task_dir(tid)
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for folder in ('sources', 'work/analysis', 'work/parse')
            for p in sorted((root / folder).rglob('*')) if p.is_file()}


def _load(tid):
    p = path(tid)
    if not p.is_file():
        raise ValueError('请从目录阶段开始生成')
    return json.loads(p.read_text())


def begin(tid, action_id):
    from .page_flow import directory, source_selection
    work = artifact_store.work_dir(tid)
    selection = source_selection(tid)
    sources = [x for x in [selection['main'], *(s['file'] for s in selection['supplements'])] if x]
    current = directory(tid)
    baseline = current['content'] if current else None
    # Existing manually edited content must not be replaced without a reliable
    # representation of its node evidence and template locations.
    if baseline and baseline.get('registry'):
        raise ValueError('已有目录使用旧来源登记，自动生成不能覆盖；请先核对并另行处理现有目录')
    inputs = _inputs(tid)
    task = artifact_store.task_dir(tid)
    analysis = [str(p.relative_to(task)) for p in sorted((work/'analysis').glob('*.md'))]
    if len(analysis) < 8:
        raise ValueError('八份招标解读尚未全部生成')
    value = {'action_id': action_id, 'inputs': inputs, 'sources': sources, 'baseline': baseline}
    artifact_store._atomic_write(path(tid), json.dumps(value, ensure_ascii=False, indent=2))
    context = {'analysis_files': analysis, 'sources': sources,
               'source_markdown': [str((work/'parse'/name/(name + '.md')).relative_to(task)) for name in sources], 'baseline': baseline,
               'directory_path': 'work/outline/tender-response-docs.md',
               'draft_exists': (work/'outline/tender-response-docs.md').is_file()}
    artifact_store._atomic_write(context_path(tid), json.dumps(context, ensure_ascii=False, indent=2))
    return context | {'instruction': '读取完整解读与必要原文，直接生成目录；工作路径相对当前项目，不要拼接项目 ID。'}


def _paths(nodes, parent=()):
    counts = {}
    for node in nodes:
        name = node['目录名称']
        counts[name] = counts.get(name, 0) + 1
        item = (*parent, (name, counts[name]))
        yield item, node
        yield from _paths(node.get('children', []), item)


def _validated(tid, value):
    from ..tools.directory_direct import attach_direct_evidence, parse_direct_documents
    if value['inputs'] != _inputs(tid):
        raise ValueError('来源或解读已变化，本轮目录依据失效')
    draft = artifact_store.work_dir(tid)/'outline/tender-response-docs.md'
    if not draft.is_file():
        raise ValueError('目录工作稿尚未生成')
    docs = parse_direct_documents(draft.read_text(encoding='utf-8'))
    old = value.get('baseline')
    if old:
        before = old.get('response_documents', [])
        if [d['name'] for d in before] != [d['name'] for d in docs]:
            raise ValueError('已有目录的分册名称或顺序发生变化')
        for prior, fresh in zip(before, docs):
            actual = [p for p, _ in _paths(fresh.get('directory', []))]
            old_paths = [p for p, _ in _paths(prior.get('directory', []))]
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
                if node_path in old_nodes:
                    # Existing edited metadata belongs to the user. Retain it
                    # even if the newly generated draft omits or rewrites it.
                    node.update({k: v for k, v in old_nodes[node_path].items()
                                 if k not in ('目录名称', 'children', 'level')})
                    # Keep the previous content identity when a later sibling or
                    # another branch introduces a duplicate display title.
                    node['章节标识'] = old_nodes[node_path].get('章节标识') or old_nodes[node_path]['目录名称']
    attach_direct_evidence(docs, value['sources'], artifact_store.work_dir(tid))
    return docs


def check(tid):
    value = _load(tid)
    docs = _validated(tid, value)
    return {'ok': True, 'action_id': value['action_id'], 'volumes': [d['name'] for d in docs]}


def require_publish(tid, content):
    value = _load(tid)
    docs = _validated(tid, value)
    if content.get('response_documents') != docs:
        raise ValueError('发布目录与当前工作稿不一致')


def status(tid, action_id):
    try:
        value = _load(tid)
        if value['action_id'] != action_id:
            raise ValueError('当前目录执行已变化')
        from .page_flow import directory
        current = directory(tid)
        if not current:
            raise ValueError('目录尚未发布')
        require_publish(tid, current['content'])
        return {'ok': True}
    except (ValueError, OSError, KeyError) as error:
        return {'ok': False, 'error': str(error)}
