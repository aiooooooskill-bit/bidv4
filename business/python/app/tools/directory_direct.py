"""Parse a directory draft and attach its directly cited tender evidence."""
from __future__ import annotations

import re
from pathlib import Path

from ..markdown import list_items, sections
from ..source_lines import split_source_lines
from .validate_analysis import citation_ranges

_FIELD = re.compile(r'^\s*(交付形态|依据|概述|要求|年度)\s*=\s*(.*?)\s*$')
_MODES = {'正文编写', '模板或附件填充', '目录容器', '混合', '待核验'}
_PREFIX = re.compile(r'^\s*(?:(?:第[一二三四五六七八九十百千万零〇两\d]+(?:章|节|篇|部分|部|卷))\s*[、.．:：]?\s*|[（(][一二三四五六七八九十百零〇两\d]+[）)]\s*|[一二三四五六七八九十百零〇两]+[、.．]\s*|(?:\d{1,3}(?:[.．]\d{1,3})+(?:[、.．)）\s]+|(?=[^\d.．]))|\d{1,3}[、.．)）\s]+))')

def strip_title_number(title):
    return _PREFIX.sub('', title, count=1).strip()


def parse_direct_documents(markdown):
    from .assemble_tender import _before_section, _extract_section, _assign_levels, _tree_skipped_lines

    documents = []
    for heading, body in sections(markdown, 1, source=markdown):
        if not re.match(r'^响应文件[：:]', heading.title):
            continue
        label = re.sub(r'^响应文件[：:]\s*', '', heading.title).strip()
        name, sep, file_id = label.partition(' :: 文件=')
        if not sep or not re.fullmatch(r'F[1-9]\d*', file_id):
            raise ValueError('响应文件一级标题须保留编排表的文件编号，如「# 响应文件：响应文件 :: 文件=F1」')
        if not name or any(d['name'] == name for d in documents):
            raise ValueError('响应文件名称为空或重复：' + name)
        parts = list(sections(body, 2, source=markdown))
        after_directory = False
        for subheading, content in parts:
            if subheading.title == '目录':
                if after_directory:
                    raise ValueError(name + '：存在多个目录段，须分别放入各响应文件')
                after_directory = True
            elif after_directory and list_items(content, source=markdown):
                raise ValueError(name + '：目录段之后存在未解析的列表，请将章节放入目录；各册须分别使用响应文件一级标题')
        section = _extract_section(body, '目录')
        skipped = _tree_skipped_lines(section)
        if skipped:
            raise ValueError('目录存在无法解析的行：' + '；'.join(skipped))
        nodes = []
        stack = [(-1, nodes)]
        for item in list_items(section, source=markdown):
            title, separator, details = item.text.partition(' :: ')
            title = strip_title_number(title)
            if not title.strip():
                raise ValueError('目录标题不能为空')
            fields = {}
            if separator:
                for part in details.split('|'):
                    match = _FIELD.fullmatch(part)
                    if not match or match[1] in fields:
                        raise ValueError('目录附加信息无法识别：' + part)
                    fields[match[1]] = match[2]
            mode = fields.get('交付形态', '待核验')
            if mode not in _MODES:
                raise ValueError('未知交付形态：' + mode)
            node = {'目录名称': title.strip(), '交付形态': mode,
                    '依据': fields.get('依据', ''), '节点概述': fields.get('概述', ''), 'children': []}
            if '要求' in fields:
                ids = re.split(r'[、,，\s]+', fields['要求'])
                if any(not re.fullmatch(r'(?:P[1-9]\d*|R[1-9]\d*[a-z]?)', value) for value in ids) or len(set(ids)) != len(ids):
                    raise ValueError(title + '：要求须填写编排表的 P 或 R 编号，多个编号用顿号分隔')
                node['要求编号'] = ids
            if '年度' in fields:
                if not re.fullmatch(r'(?:19|20)\d{2}', fields['年度']):
                    raise ValueError(title + '：财报节点年度须为一个四位会计年度')
                node['会计年度'] = fields['年度']
            while stack[-1][0] >= item.depth:
                stack.pop()
            stack[-1][1].append(node)
            stack.append((item.depth, node['children']))
        _assign_levels(nodes, 1)
        if not nodes:
            raise ValueError(name + '：目录为空')
        # A title is presentation, not identity: equal or filesystem-colliding
        # names get stable, distinct identities derived from their tree positions.
        from .body_contract import assign_section_identities
        assign_section_identities(nodes)
        scope = _before_section(body, '目录').strip()
        documents.append({'name': name, 'file_id': file_id, 'scope': scope, 'directory': nodes})
    if not documents:
        raise ValueError('未找到响应文件目录')
    return documents


def attach_direct_evidence(docs, source_names, work):
    """Validate source names and parsed line ranges; do not judge semantic relevance."""
    lines = {}
    for name in source_names:
        path = Path(work) / 'parse' / name / (name + '.md')
        if path.is_file():
            lines[name] = len(split_source_lines(path.read_bytes().decode('utf-8')))
    issues = []
    for doc in docs:
        for node in _walk(doc['directory']):
            raw = node.get('依据', '').strip()
            if raw in ('', '无', '—', '-'):
                if node.get('交付形态') == '模板或附件填充' and node.get('目录名称') != '目录':
                    issues.append(f"{node['目录名称']}：模板或附件须提供可定位的真实来源")
                node['依据'] = ''
                continue
            try:
                refs = citation_ranges(raw, source_names, {'file': None})
            except ValueError as error:
                issues.append(f"{doc['name']} / {node['目录名称']}：{error}；当前依据={raw}")
                continue
            if not refs:
                issues.append(f"{node['目录名称']}：依据须包含实际来源文件和行号；当前依据={raw}")
            for name, start, end in refs:
                if name not in lines or start < 1 or end > lines[name]:
                    issues.append(f"{node['目录名称']}：依据文件或行号无效：{name} L{start}-L{end}")
    if issues:
        raise ValueError('；'.join(issues) + '。请逐项使用当前真实来源文件名：' + '、'.join(source_names))
    return docs


def _walk(nodes):
    for node in nodes:
        yield node
        yield from _walk(node.get('children', []))

