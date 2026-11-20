"""Preserve model-authored analysis and bind whatever source text is locatable."""
import re

from ..markdown import iter_tables
from . import source_evidence
from .errors import BusinessError


def render_report(tid, report, action_id):
    """Render program-generated rows through the same non-blocking binding path."""
    def cell(value):
        return str(value).replace('|', r'\|').replace('\n', ' ')
    chunks = ['# ' + report['title'], '']
    for table in report['tables']:
        if table.get('heading'):
            chunks.extend(['## ' + table['heading'], ''])
        columns = [*table['columns'], '依据']
        chunks.extend(['| ' + ' | '.join(map(cell, columns)) + ' |', '| ' + ' | '.join(['---'] * len(columns)) + ' |'])
        for row in table['rows']:
            values = [*row['cells'], '；'.join(row['evidence_ids'])]
            chunks.append('| ' + ' | '.join(map(cell, values)) + ' |')
        chunks.append('')
    if report.get('notes'):
        chunks.extend(['## 说明', '', report['notes']])
    return bind(tid, '\n'.join(chunks), action_id)


def bind(tid, content, action_id):
    if not isinstance(content, str) or not content.strip():
        raise BusinessError(422, '请提供解读文本')
    docs = source_evidence.documents(tid, 'analysis')
    names = [doc['name'] for doc in docs]
    cells = []
    pending = []

    def locate(text, line, column, paragraph=False):
        from ..tools.validate_analysis import citation_ranges
        references, unresolved = [], []
        matches = list(re.finditer(source_evidence.LINE_REFERENCE_TOKEN, text))
        ranges = []
        if matches:
            for match in matches:
                try:
                    key = source_evidence.bind_line_reference(tid, 'analysis', match[0], action_id)
                    value, _ = source_evidence.resolve(tid, key, 'analysis')
                    references.append(dict(id=key, citation=source_evidence.citation(value), start=value['start'], end=value['end']))
                except BusinessError as error:
                    unresolved.append(match[0] + '：' + error.detail)
        elif re.search(r'L\d+|第\s*\d+.*行', text):
            try:
                ranges = citation_ranges(text, names, {'file': names[0] if len(names) == 1 else None})
            except ValueError:
                unresolved.append(text)
            for name, lo, hi in ranges:
                if name not in names:
                    unresolved.append(text)
                    continue
                reference = f'd{names.index(name)+1}L{lo}' + (f'-L{hi}' if hi != lo else '')
                try:
                    key = source_evidence.bind_line_reference(tid, 'analysis', reference, action_id)
                    value, _ = source_evidence.resolve(tid, key, 'analysis')
                    references.append(dict(id=key, citation=source_evidence.citation(value), start=value['start'], end=value['end']))
                except BusinessError as error:
                    unresolved.append(text + '：' + error.detail)
        if not references and not paragraph and not unresolved:
            unresolved.append(text or '未提供引用')
        if not references and not unresolved:
            return
        item = dict(line=line, column=column, references=list({r['id']: r for r in references}.values()), unresolved=unresolved)
        if paragraph:
            item['paragraph_hash'] = source_evidence.digest(text)
        cells.append(item)
        pending.extend(dict(line=line, text=value) for value in unresolved)

    for _, headers, rows in iter_tables(content):
        columns = [i for i, title in enumerate(headers) if title in ('依据', '原文依据', '来源', '招标依据', '投标依据')]
        for line, row in rows:
            for column, value in enumerate(row):
                if column in columns or re.search(source_evidence.LINE_REFERENCE_TOKEN, value):
                    locate(value, line, column)
    for line, text in source_evidence.paragraphs(content):
        locate(text, line, 0, paragraph=True)
    return content, dict(hash=source_evidence.digest(content), mode='analysis', action_id=action_id, cells=cells, pending=pending)
