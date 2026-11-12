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
                        'lines': split_source_lines(parsed.read_bytes().decode('utf-8'))}
    return result


def source_basis(data):
    return {name: {k: row[k] for k in ('source_hash', 'parse_hash')} for name, row in data.items()}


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
            'instructions': '根据本包和共同条款生成业务表，在依据列填写来源编号和实际行号，例如d1L12或d1L12-L15；程序自动绑定解析文本。复合行引用整行，并按上下文区分不同包。'}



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
