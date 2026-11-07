"""Source-selected analysis for independent lots; single-lot projects never enter here."""
from __future__ import annotations

import json
import re
from pathlib import Path

from .. import artifact_store
from ..markdown import markdown_text, iter_tables
from ..source_lines import split_source_lines
from . import lots, page_flow
from .errors import BusinessError

DOCUMENTS = ('structure', 'requirements-qualification', 'requirements-submission',
             'requirements-business', 'requirements-format', 'evaluation',
             'disqualification', 'clarifications')
CONTRACT = 'business-md-evidence-v1'
TITLES = dict(zip(DOCUMENTS, ('结构事实', '资格要求', '递交要求', '商务技术要求',
                              '格式要求', '评分标准', '废标条款', '待澄清清单')))


def scope(tid):
    lot = lots.info(tid)
    if not lot or not lot['current']:
        raise BusinessError(409, '此入口只用于已确认且来源有效的多包/多标段子项目')
    selected = lots.candidates(lot['parent_id'])
    if not selected or selected['kind'] not in ('multiple', 'uncertain'):
        raise BusinessError(409, '多包原文结构未确认，请返回项目重新识别')
    return lot, [item['name'] for item in selected['lots']]


def markers(name):
    """Only use literal identifiers present in the actual identified name."""
    prefix = re.split(r'[：:]', name, maxsplit=1)[0].strip()
    return list(dict.fromkeys([name, prefix]))


def sources(tid):
    selected = page_flow.source_selection(tid)
    names = [selected['main'], *(s['file'] for s in selected['supplements'])]
    result = {}
    for name in names:
        if not name or Path(name).name != name:
            raise BusinessError(409, '当前来源集合无效')
        root = artifact_store.work_dir(tid) / 'parse' / name
        parsed, meta = root / (name + '.md'), root / (name + '.meta.json')
        if not parsed.is_file() or not meta.is_file():
            raise BusinessError(409, '请先解析当前来源：' + name)
        source_hash = page_flow.file_hash(artifact_store.sources_dir(tid) / name)
        if json.loads(meta.read_text())['sha256'] != source_hash:
            raise BusinessError(409, '原件与解析稿版本不一致：' + name)
        result[name] = {'source_hash': source_hash, 'parse_hash': page_flow.file_hash(parsed),
                        'lines': split_source_lines(parsed.read_text(encoding='utf-8'))}
    return result


def source_basis(data):
    return {name: {k: row[k] for k in ('source_hash', 'parse_hash')} for name, row in data.items()}


def normalized(text):
    return re.sub(r'\s+', '', markdown_text(text))


def projected(tid, ref, data, current, foreign):
    """Keep the entire compound clause except explicitly located foreign branches."""
    full, citation = select(tid, {**ref, 'quote': ''}, data)
    exclusions = ref.get('exclude', [])
    if ref.get('quote') and any(normalized(m) in normalized(full) for m in foreign):
        raise BusinessError(422, citation + ' 是复合多包行，不能仅抽取关键词而遗漏共用计分、日期、上限或证明义务。quote留空，使用exclude逐字排除他包分支，程序保留其余全文')
    if exclusions and ref.get('quote'):
        raise BusinessError(422, 'exclude与quote互斥；复合条款应保留整行，仅排除他包分支')
    spans = []
    for text in exclusions:
        if not text or full.count(text) != 1 or '\n' in text or not any(text.startswith(m) for m in foreign) or any(normalized(m) in normalized(text) for m in markers(current)):
            raise BusinessError(422, citation + ' 排除片段必须逐字唯一、从实际他包标识开始，且不含本包；只选他包分支，不改写也不删除共用限制')
        if any(normalized(text).rstrip('：:')==normalized(m).rstrip('：:') for m in foreign):
            raise BusinessError(422,citation+' 不能只删除他包名称并留下其金额或条件；请逐字选择完整他包分支，同时保留分支外的共同限制')
        depth = 0
        for ch in text:
            if ch in '（([': depth += 1
            if ch in '）)]': depth -= 1
            if depth < 0:
                raise BusinessError(422, citation + ' 排除片段越过了分支外层括号，请保留闭括号及后续共用限制')
        if depth:
            raise BusinessError(422, citation + ' 排除片段括号不完整，请仅选完整他包分支')
        start = full.index(text)
        if any(start < end and start + len(text) > lo for lo, end in spans):
            raise BusinessError(422, '排除片段不能重叠')
        spans.append((start, start + len(text)))
    raw, _ = select(tid, ref, data)
    offset = full.index(raw)
    for start, end in sorted(spans, reverse=True):
        raw = raw[:start] + raw[end:]
    if not re.search(r'\w', raw):
        raise BusinessError(422, '排除后没有本包或共用事实，不能成文')
    binding = {k: ref[k] for k in ('source', 'start_line', 'end_line', 'scope')}
    binding.update(start_offset=offset, end_offset=offset + (len(full) if spans else len(raw)), excluded_ranges=sorted(spans))
    return raw, citation, binding


def select(tid, ref, data=None):
    """Validate before writing; the output is copied from the real parsed bytes."""
    data = sources(tid) if data is None else data
    name, lo, hi = ref['source'], ref['start_line'], ref['end_line']
    if name not in data or type(lo) is not int or type(hi) is not int or not 1 <= lo <= hi <= len(data[name]['lines']):
        raise BusinessError(422, '请选择当前来源中真实、完整的行号区间')
    raw = '\n'.join(data[name]['lines'][lo - 1:hi])
    quote = ref.get('quote', '')
    if quote:
        # No fuzzy match or first-match fallback: an ambiguous fragment needs context.
        if raw.count(quote) != 1:
            raise BusinessError(422, '原文片段不存在或不唯一，请扩大所选原文片段：' + name + f' L{lo}-L{hi}')
        raw = raw[raw.index(quote):raw.index(quote) + len(quote)]
    if not raw.strip():
        raise BusinessError(422, f'{name} L{lo}-L{hi} 是空行，不能作为事实；请read该区段并采用实际非空条款行号')
    return raw, f'{name} L{lo}-L{hi}'


def context(tid):
    lot, names = scope(tid)
    data = sources(tid)
    first = next(iter(data))
    first_line = next(i for i, line in enumerate(data[first]['lines'], 1) if line.strip())
    return {'package': lot['label'], 'package_names_from_source': names,
            'sources': [{'source': i, 'name': n, 'lines': len(v['lines'])} for i, (n, v) in enumerate(data.items(),1)],
            'documents': list(DOCUMENTS),
            'instructions': '先select_evidence选择共用及本包完整逐字条款，再write_lot_analysis提交动态业务表格和表后说明。不是原文摘录表，遵守各节全部规范。复合行quote选整行，exclude逐字只排除他包分支，保留全部共同限制；每个业务行在依据列填select_evidence已发放的完整id，由程序换为完整真实文件名及行号。'}



def status(tid):
    lot, _ = scope(tid)
    basis = source_basis(sources(tid))
    missing = []
    for name in DOCUMENTS:
        path = artifact_store.work_dir(tid) / 'analysis' / (name + '.md')
        receipt = artifact_store.meta_dir(tid) / 'lot-analysis' / (name + '.json')
        if not path.is_file() or not receipt.is_file():
            missing.append(name + '尚未通过本包受控成文')
            continue
        row = json.loads(receipt.read_text())
        if row.get('contract') != CONTRACT:
            missing.append(name + '尚未使用当前受控成文规则，请按真实原文重新选择；复合多包行使用exclude保留公共限制')
        elif row['scope'] != lot['label'] or row['sources'] != basis or row['file_hash'] != page_flow.file_hash(path):
            missing.append(name + '内容、来源或包身份已变化')
        else:
            from .report_markdown import prepare
            from .source_evidence import validate_markdown
            try:
                validate_markdown(tid,path.read_text(),'analysis',path='analysis/'+name+'.md')
                if prepare(path.read_text(), {n:len(v['lines']) for n,v in sources(tid).items()}) != path.read_text():
                    missing.append(name + '最终MD未遵守表格优先标准')
            except BusinessError as error:
                missing.append(name + '：' + error.detail)
    return {'ok': not missing, 'issues': missing}
