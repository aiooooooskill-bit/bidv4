"""Deterministic mandatory keyword reverse-check for the current analysis run."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from .. import artifact_store
from ..parse import write_atomic
from ..source_lines import split_source_lines
from . import page_flow

TERMS = ('无效', '否决', '拒收', '不予受理', '不合格', '取消', '废标', '作废', '放弃', '撤回',
         '拒绝', '不予接受', '不被接收', '失效', '罚金', '违约金', '没收', '无权参加', '列入', '实质性响应',
         '代码', '源码', '知识产权', '著作权', '专利', '侵权', '成果', '归属', '使用权', '许可', '驻场', '驻点', '常驻', '现场', '场地办公', '赔偿', '赔付', '损失', '损害', 'source code', 'intellectual property', 'on-site', 'indemn')
TOPICS = {
    '源代码/软件代码': r'代码|源码|source[ -]?code',
    '知识产权': r'知识产权|著作权|专利|侵权|成果|归属|使用权|许可|intellectual[ -]?property',
    '驻场': r'驻场|驻点|常驻|现场|场地办公|on[ -]?site',
    '赔偿': r'赔偿|赔付|损失|损害|追偿|indemn',
}
_PATTERN = re.compile('|'.join(map(re.escape, TERMS)),re.I)


def _paths(tid: str, action_id: str):
    if not isinstance(action_id, str) or len(action_id) > 128 or not re.fullmatch(r'[A-Za-z0-9_-]+', action_id):
        raise ValueError('解读执行标识无效')
    root = artifact_store.work_dir(tid).resolve()
    folder = root / 'context' / 'mandatory-scan'
    if folder.resolve() != folder:
        raise ValueError('固定反查目录不属于当前项目')
    return folder / (action_id + '.md'), folder / (action_id + '.json')


def _selection(tid: str):
    selection = page_flow.source_selection(tid)
    if not isinstance(selection, dict):
        raise ValueError('来源选择格式无效')
    main = selection.get('main')
    supplements = selection.get('supplements', [])
    if not isinstance(supplements, list) or any(not isinstance(item, dict) for item in supplements):
        raise ValueError('补充来源选择格式无效')
    names = [main, *(item.get('file') for item in supplements)]
    if not main or any(not isinstance(n, str) or not n or Path(n).name != n or n.startswith('.')
                       or '\\' in n or '\x00' in n for n in names):
        raise ValueError('选定来源不完整或文件名无效')
    if len(set(names)) != len(names):
        raise ValueError('选定来源包含重复文件')
    return selection, names


def _sources(tid: str, names: list[str]):
    root = artifact_store.work_dir(tid) / 'parse'
    sources = artifact_store.sources_dir(tid)
    result, missing = {}, []
    for name in names:
        source = sources / name
        folder = root / name
        parsed = folder / (name + '.md')
        meta = folder / (name + '.meta.json')
        outline = folder / (name + '.outline.json')
        if (source.resolve().parent != sources.resolve() or folder.resolve() != root.resolve() / name
                or parsed.resolve().parent != folder.resolve() or meta.resolve().parent != folder.resolve()
                or outline.resolve().parent != folder.resolve()):
            missing.append(name + '：来源或解析路径不属于当前项目')
            continue
        if not source.is_file() or not parsed.is_file() or not meta.is_file() or not outline.is_file():
            missing.append(name + '：原件或解析稿尚未就绪')
            continue
        try:
            source_sha = page_flow.file_hash(source)
            info = json.loads(meta.read_text(encoding='utf-8'))
            if not isinstance(info, dict) or info.get('sha256') != source_sha:
                missing.append(name + '：解析结果与当前原件不一致')
                continue
            result[name] = {'source_sha256': source_sha,
                            'parsed_sha256': page_flow.file_hash(parsed),
                            'meta_sha256': page_flow.file_hash(meta),
                            'outline_sha256': page_flow.file_hash(outline)}
        except (OSError, ValueError, TypeError) as error:
            missing.append(name + '：无法核对解析结果（' + str(error) + '）')
    return result, missing


def status(tid: str, action_id: str):
    """Verify the actual run receipt and current bytes, without generating a scan."""
    try:
        report_path, receipt_path = _paths(tid, action_id)
        receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
        if not isinstance(receipt, dict):
            return {'ok': False, 'error': '固定词表反查回执格式无效，请重新执行解读'}
        selection, names = _selection(tid)
        sources, missing = _sources(tid, names)
        if missing:
            return {'ok': False, 'error': '固定词表反查未完成：' + '；'.join(missing)}
        if (receipt.get('action_id') != action_id or receipt.get('terms') != list(TERMS)
                or receipt.get('selection') != selection or receipt.get('sources') != sources
                or not report_path.is_file() or receipt.get('report_sha256') != page_flow.file_hash(report_path)):
            return {'ok': False, 'error': '固定词表反查回执或来源版本已变化，请重新执行解读'}
        return {'ok': True, 'scan_path': str(report_path), 'source_count': len(names),
                'match_lines': receipt['match_lines']}
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as error:
        return {'ok': False, 'error': '固定词表反查未完成：' + str(error)}


def scan(tid: str, action_id: str):
    """Scan all selected parsed sources; save every matching line without a hit cap."""
    report_path, receipt_path = _paths(tid, action_id)
    try:
        selection, names = _selection(tid)
        sources, missing = _sources(tid, names)
    except (OSError, ValueError, TypeError, KeyError) as error:
        return {'ready': False, 'missing': [str(error)]}
    if missing:
        return {'ready': False, 'missing': missing}
    old = status(tid, action_id)
    if old['ok']:
        return {'ready': True, 'missing': [], **{k: old[k] for k in ('scan_path', 'source_count', 'match_lines')}}

    parts = ['# 固定词表反查结果', '程序在本轮对所有选定来源逐行扫描固定词表；以下是全部命中行，非语义判定。',
             '完整词表：' + '、'.join(TERMS), '代码、知识产权、驻场、赔偿四类须全文及附件核对；下列仅为词面候选，按上下文排除信用代码等无关内容并扩展同义表达。合同模板只分析四类，其余正文要求仍完整处理。', '对命中行回读上下文并按实际原文判断；全文阅读和新增词反查仍由模型完成。']
    match_lines = 0
    topical = ['# 四类专项全文检索导航', '仅覆盖已选可读正文及用户另行选定的补充文件；内嵌独立文件不展开。以下是词面候选，须结合条款上下文判定、扩展同义表达；无命中不等于语义不存在。合同模板只分析这四类。']
    for name in names:
        path = artifact_store.work_dir(tid) / 'parse' / name / (name + '.md')
        try:
            raw = path.read_bytes()
            text = raw.decode('utf-8')
        except (OSError, UnicodeDecodeError) as error:
            return {'ready': False, 'missing': [name + '：无法读取解析稿（' + str(error) + '）']}
        if not text.strip():
            return {'ready': False, 'missing': [name + '：解析稿为空']}
        if hashlib.sha256(raw).hexdigest() != sources[name]['parsed_sha256']:
            return {'ready': False, 'missing': [name + '：扫描时解析稿发生变化']}
        source_lines=split_source_lines(text)
        topical.append('\n## '+name)
        for topic,pattern in TOPICS.items():
            numbers=[str(i) for i,line in enumerate(source_lines,1) if re.search(pattern,line,re.I)]
            topical.append(topic+'候选原文行：'+('、'.join(numbers) if numbers else '词面未命中，仍需按全文语义判断'))
        hits = [(number, line) for number, line in enumerate(split_source_lines(text), 1) if _PATTERN.search(line)]
        match_lines += len(hits)
        parts.append('\n## ' + name + '\n命中行数：' + str(len(hits)))
        for number, line in hits:
            # Native read caps a single line at 2000 UTF-16 code units. Break
            # long source lines into labeled pieces so no hit text is lost.
            pieces = [line[i:i + 700] for i in range(0, len(line), 700)] or ['']
            parts.extend(f'L{number} 分片 {i}/{len(pieces)}：{piece}' for i, piece in enumerate(pieces, 1))

    # Check all selections and inputs again before publishing the receipt.
    try:
        selection_after, names_after = _selection(tid)
        sources_after, missing_after = _sources(tid, names_after)
    except (OSError, ValueError, TypeError, KeyError) as error:
        return {'ready': False, 'missing': ['扫描期间来源发生变化：' + str(error)]}
    if missing_after or selection_after != selection or sources_after != sources:
        return {'ready': False, 'missing': missing_after or ['扫描期间来源或解析结果发生变化']}
    text = '\n'.join([*topical, '', *parts]) + '\n'
    write_atomic(report_path, text)
    receipt = {'action_id': action_id, 'terms': list(TERMS), 'selection': selection, 'sources': sources,
               'match_lines': match_lines, 'report_sha256': page_flow.file_hash(report_path)}
    write_atomic(receipt_path, json.dumps(receipt, ensure_ascii=False, sort_keys=True))
    checked = status(tid, action_id)
    if not checked['ok']:
        return {'ready': False, 'missing': [checked['error']]}
    return {'ready': True, 'missing': [], **{k: checked[k] for k in ('scan_path', 'source_count', 'match_lines')}}
