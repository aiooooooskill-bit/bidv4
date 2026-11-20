"""Compare independently recorded source deliverables with the compiled directory."""
from typing import Annotated, Literal
import re
import unicodedata

from pydantic import Field, StringConstraints

from ..tools.analysis_report import Strict
from ..tools.validate_analysis import citation_ranges
from . import lot_analysis

ID = Annotated[str, StringConstraints(pattern=r'^O[1-9]\d*$')]
LINE = r'd([1-9]\d*)L([1-9]\d*)'
RANGE = LINE + r'(?:-L([1-9]\d*))?'
REQUIRED = {'必交', '已触发'}
COLUMN = '原文交付项'
ANCHOR_COLUMN = '原文标题坐标'
_IN_BOOK_CHECKLIST = re.compile(r'(?:响应|投标|报价)文件(?:资料|材料)清单')


class Deliverable(Strict):
    id: str | None = Field(default=None, description='修改已登记项时填写真实O编号；新增留空。保留原ID，不通过重命名绕过变更核对。')
    change_reason: str = Field(default='', description='修改既有项时说明旧值、新值及回查原文的具体原因，其他项保持')
    template_review: str = Field(default='', description='有模板时说明已回读的实际表样起止、跨页、附注及签章栏；清单位置不是表样起点')
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)] = Field(
        description='组成清单中的交付项原称；后附表样标题另填 template_title，不用附件别名替换清单原称。无组成清单才按实际材料命名。')
    evidence: list[str] = Field(default_factory=list, description='只填写来源编号与行号引用的数组，如 ["d1L35", "d1L120-L138"]，不要填原文句子。覆盖本项分散条件、证明方式及附件要求，不只引用清单标题。')
    state: Literal['必交', '已触发', '有条件', '待确认', '可选', '不适用'] = '必交'
    note: str = Field(default='', description='本项的适用条件、证明要求、跨附件关系或待核对冲突。细则由 evidence 回读原文，不以概述替代。')
    kind: Literal['文件', '部分', '章节', '正文', '证明', '格式件', '递交'] = Field(
        description='章节：组织多份材料的分组（还须分别登记各份材料）；证明：一份实际证照/合同/截图，不是材料要求段；格式件：供填写的独立原表样；正文：自拟响应。')
    within: str | None = Field(
        default=None, description='原文明示归属时，只填上级标题的单行引用，例如 "d1L654"，不要填上级名称或正文句子；无指定归属填空。')
    template: list[str] = Field(default_factory=list, description='只填写完整原表样的来源行号引用数组，例如 ["d1L120-L138"]，不要填表名或正文句子。仅供填写的原格式提供，证照证明和材料要求段留空。实际读到完整结束，含表后说明、附注及签署日期栏；不同表样分别登记，不由程序按标题推断。')
    template_title: str = Field(default='', description='有表样时，照抄表样的附件标题行原文，如「附件一、投标函」；区段可从该标题行或其下一行开始；无表样填空。')


class SourceNode(Strict):
    path: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]] = Field(
        min_length=1, description='原文明示的成文文件或目录节点完整路径，按原文顺序登记；文件本身用 ["商务文件"]，其下条目用 ["商务文件", "资格证明文件"]。未规定的业务扩展不在此处编造。')
    evidence: list[str] = Field(default_factory=list, description='原文规定该文件/标题及顺序的行号引用数组，如 ["d1L35"]。电子介质副本、正副本份数不是另一本响应文件。')


def register(tid, items, previous, structure):
    data = lot_analysis.sources(tid)
    names = list(data)
    required = [dict(title=row['path'][0], kind='文件',state='必交',evidence=row['evidence'],template=[])
                for row in structure if len(row['path']) == 1]
    prepared = [*required, *(Deliverable.model_validate(entry).model_dump() for entry in items)]
    rows = {}
    known = {identity(row): key for key,row in previous.items()}
    number = max((int(key[1:]) for key in previous),default=0)+1
    for entry in prepared:
        row = {**entry, 'state':entry.get('state','必交'),'kind':entry.get('kind') or '正文',
               'note':entry.get('note',''),'template_title':entry.get('template_title','')}
        pending=[]
        for field in ('evidence','template'):
            located=[]
            for reference in entry.get(field,[]):
                refs=source_ranges(reference,names,data)
                if not refs:
                    pending.append(str(reference))
                located.extend(list(ref) for ref in refs)
            row[field]=located
        within=source_ranges(entry.get('within') or '',names,data)
        if entry.get('within') and not within:
            pending.append(entry['within'])
        row['within']=list(within[0]) if within else None
        row['pending_references']=pending
        signature=identity(row)
        key = entry.get('id') or known.get(signature)
        if entry.get('id') and entry['id'] not in previous:
            raise ValueError('待修改的交付项不存在：' + entry['id'])
        old = previous.get(key)
        if old and any(old.get(field) != row.get(field) for field in ('title', 'kind', 'evidence', 'template', 'template_title', 'within', 'state', 'note')):
            if not entry.get('change_reason', '').strip():
                raise ValueError('修改现有交付项须说明原文依据及变更原因：' + key)
        if row['template'] and not row.get('template_review', '').strip():
            raise ValueError('请回读实际表样、附注和签章栏并登记template_review：' + row['title'])
        if key is None:
            key=f'O{number}';number+=1
            known[signature]=key
        if key in rows and rows[key] != row:
            raise ValueError('同一交付项本轮重复提交了不同内容：' + key)
        rows[key]=row
    return rows


def identity(row):
    return (row['title'], tuple(sorted({tuple(ref) for ref in row['evidence']})),
            tuple(row['within'] or ()), tuple(row.get('pending_references', ())))


def covers(required, available):
    for name, lo, hi in required:
        cursor = lo
        for start, end in sorted((start, end) for source, start, end in available if source == name):
            if start > cursor:
                break
            cursor = max(cursor, end + 1)
            if cursor > hi:
                break
        if cursor <= hi:
            return False
    return True


def reference_ids(sources, ranges):
    return [f'd{sources.index(name) + 1}L{lo}' + (f'-L{hi}' if hi != lo else '')
            for name, lo, hi in ranges]


def row_ids(row):
    return tuple(key for key in row.get(COLUMN, '—').split('、') if key != '—')


def is_response_checklist(title):
    return bool(_IN_BOOK_CHECKLIST.fullmatch(title_key(title)))


def source_ranges(text, names, data=None):
    '''Read available locations without checking a title or semantic classification.'''
    try:
        refs=citation_ranges(str(text),names,{'file':names[0] if len(names)==1 else None})
    except ValueError:
        refs=[]
    return [(name,lo,min(hi,len(data[name]['lines'])) if data is not None else hi) for name,lo,hi in refs
            if lo>=1 and hi>=lo and (data is None or name in data and lo<=len(data[name]['lines']))]


def title_key(title):
    from ..tools.directory_direct import strip_title_number

    text = unicodedata.normalize('NFKC', title)
    text = strip_title_number(re.sub(r'^格式[一二三四五六七八九十百0-9]+\s*[、.：:]?\s*', '', text))
    text = re.sub(r'\(格式\)$|格式$', '', text).strip()
    text = re.sub(r'声明函$', '声明', text)
    return re.sub(r'[^\w\u3400-\u9fff]', '', text)


def project_requirements(tid):
    """Current interpretation as a derived input, including obligations not yet in the ledger."""
    from .. import artifact_store
    from .lot_analysis import DOCUMENTS
    root = artifact_store.work_dir(tid)
    return {
        'analysis_files': ['work/analysis/' + name + '.md' for name in DOCUMENTS],
        'requirements': [dict(path='work/analysis/' + name + '.md', content=path.read_text())
                         for name in ('structure', 'requirements-business', 'requirements-submission')
                         if (path := root / 'analysis' / (name + '.md')).is_file()],
    }


def source_context(items, sources):
    """Expand the ledger for readers without persisting another copy of tender requirements."""
    def excerpts(refs):
        return [{'source': name, 'start': lo, 'end': hi,
                 'text': '\n'.join(f'L{line} {text}' for line, text in
                                    enumerate(sources[name]['lines'][lo - 1:hi], lo))}
                for name, lo, hi in refs if name in sources]

    return {key: {**item, 'requirement_sources': excerpts(item['evidence'])}
            for key, item in items.items()}


def reconcile(deliverables, rows, docs, sources):
    '''Record placements without making content reconciliation a publication gate.'''
    mapped={}
    def walk(nodes,parent):
        for node in nodes:
            path=(*parent,node['目录名称'])
            for key in node.get('要求编号',[]):
                mapped.setdefault(key,[]).append(' / '.join(path))
            walk(node.get('children') or [],path)
    for doc in docs:
        mapped[doc['file_id']]=[doc['name']]
        walk(doc['directory'],(doc['name'],))
    placements={}
    for row in rows:
        for key in row_ids(row):
            placements[key]=list(dict.fromkeys([*placements.get(key,[]), *mapped.get(row['编号'],[])]))
    return [(key,item,placements.get(key,[])) for key,item in deliverables.items()]
