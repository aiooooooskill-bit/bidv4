"""Version-bound, literal text selections shared by saved MD and its popup."""
import copy
import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path

from .. import artifact_store
from ..read_scope import cached
from ..markdown import parse_markdown, iter_tables, markdown_text
from ..source_lines import split_source_lines
from .errors import BusinessError

REFERENCE_ID = r'd[1-9]\d*L[1-9]\d*(?:p[1-9]\d*)?'
REFERENCE_TOKEN = r'(?<![A-Za-z0-9_])'+REFERENCE_ID+r'(?![A-Za-z0-9_])'
LINE_REFERENCE = r'[dD][1-9]\d*[lL][1-9]\d*(?:\s*(?:[-–—~～]|至|到)\s*(?:[dD][1-9]\d*)?[lL]?[1-9]\d*)?'
LINE_REFERENCE_TOKEN = r'(?<![A-Za-z0-9_])'+LINE_REFERENCE+r'(?![A-Za-z0-9_])'


def _store(tid):
    return artifact_store.meta_dir(tid) / 'source-evidence.json'


def _records(tid):
    # Shared inside a read scope; callers there only read it (resolve copies its value).
    return cached(_read_records, tid)


def _read_records(tid):
    path = _store(tid)
    return json.loads(path.read_text()) if path.exists() else {}


def active(tid, session=None, *, kinds=('discover','analyse','review')):
    from ..config import data_dir
    path = data_dir() / 'actions' / tid / 'latest.json'
    record = json.loads(path.read_text()) if path.exists() else {}
    if record.get('kind') not in kinds or record.get('stopped_at') or record.get('end_seq') is not None or session is not None and record.get('session_id') != session:
        raise BusinessError(409, '请在当前任务的对应阶段使用此工具')
    return record


def documents(tid, mode):
    return [dict(doc) for doc in cached(_documents, tid, mode)]


def _documents(tid, mode):
    if mode == 'review':
        from .review import evidence_documents
        return list(evidence_documents(tid).values())
    from .lot_analysis import sources
    return [dict(id=name,name=name,kind='tender',sha256=value['source_hash'],
                 path=str(artifact_store.work_dir(tid)/'parse'/name/(name+'.md')),lines=len(value['lines']))
            for name,value in sources(tid).items()]


def selected_documents(tid, session):
    record=active(tid,session,kinds=('discover','analyse','review','outline','guide','promises','body','build','revise'))
    mode='review' if record['kind']=='review' else 'analysis'
    return [dict(doc,source=i) for i,doc in enumerate(documents(tid,mode),1)]


def _text(doc):
    return cached(_read_text, doc['path'])


def _read_text(path):
    raw = Path(path).read_bytes()
    text = '\n'.join(split_source_lines(raw.decode('utf-8')))
    if raw.endswith(b'\n'):
        text += '\n'
    return text, hashlib.sha256(raw).hexdigest()


def register(tid, mode, doc, start, end, ranges, action_id, applicability=None):
    text, parse_hash = _text(doc)
    lines = split_source_lines(text)
    offsets = [0]
    for line in lines: offsets.append(offsets[-1]+len(line)+1)
    if type(start) is not int or type(end) is not int or not 1<=start<=end<=len(lines):
        raise BusinessError(422, '原文行号超出当前实际解析范围')
    origin = offsets[start-1]
    selection = '\n'.join(lines[start-1:end])
    if not ranges or any(type(a) is not int or type(b) is not int or not 0<=a<b<=len(selection) for a,b in ranges):
        raise BusinessError(422, '原文选区无效')
    positions = [[origin+a,origin+b] for a,b in ranges]
    selected = ''.join(text[a:b] for a,b in positions)
    if not selected.strip(): raise BusinessError(422, '不能选择空白作为依据')
    lo = text.count('\n',0,positions[0][0])+1
    hi = text.count('\n',0,positions[-1][1]-1)+1
    from .lots import info
    lot=info(tid)
    value = dict(lot=lot['label'] if lot else None,applicability=applicability,mode=mode,source_id=doc['id'],document_ordinal=doc['ordinal'],name=doc['name'],kind=doc['kind'],
                 source_sha256=doc['sha256'],parse_sha256=parse_hash,start=lo,end=hi,
                 positions=positions,quote_sha256=hashlib.sha256(selected.encode()).hexdigest())
    with artifact_store.write_lock():
        records = _read_records(tid)
        key=next((k for k,row in records.items() if re.fullmatch(REFERENCE_ID,k) and {name:item for name,item in row.items() if name!='issuers'}==value),None)
        if key is None:
            base=f'd{doc["ordinal"]}L{lo}'
            existing=[re.fullmatch(re.escape(base)+r'(?:p([1-9]\d*))?',k) for k in records]
            selection=1+max((int(match[1] or 1) for match in existing if match),default=0)
            key=base if selection==1 else base+'p'+str(selection)
        records[key] = {**value,'issuers':list(dict.fromkeys([*records.get(key,{}).get('issuers',[]),action_id]))}
        artifact_store._atomic_write(_store(tid),json.dumps(records,ensure_ascii=False))
    return {'id':key,'citation':citation(value),'quote':selected,'name':doc['name'],'start':lo,'end':hi,'kind':doc['kind']}


def citation(value):
    return value['name']+f'（L{value["start"]}'+(f'-L{value["end"]}' if value['end']!=value['start'] else '')+'）'


class StructuralEvidenceError(BusinessError):
    pass


@lru_cache(maxsize=16)
def _source_structure_lines(text):
    tokens=parse_markdown(text)
    structure=frozenset(t.map[0]+2 for t in tokens if t.type=='table_open' and t.map)
    fenced=frozenset(i for t in tokens if t.type in ('fence','code_block') and t.map for i in range(t.map[0]+1,t.map[1]+1))
    return structure,fenced

def bind_line_reference(tid, mode, reference, action_id):
    match = re.fullmatch(r'[dD]([1-9]\d*)[lL]([1-9]\d*)(?:\s*(?:[-–—~～]|至|到)\s*(?:[dD]([1-9]\d*))?[lL]?([1-9]\d*))?', reference)
    if not match:
        raise BusinessError(422, '依据请填写来源编号和行号，例如 d1L12 或 d1L12-L15')
    ordinal, start, end = int(match[1]), int(match[2]), int(match[4] or match[2])
    if match[3] and int(match[3]) != ordinal:
        raise BusinessError(422, f'依据 {reference} 的起止行属于不同来源，请分别填写')
    docs = documents(tid, mode)
    if ordinal > len(docs):
        raise BusinessError(422, f'依据 {reference} 的来源编号不存在')
    doc = {**docs[ordinal - 1], 'ordinal': ordinal}
    text, _ = _text(doc)
    lines = split_source_lines(text)
    if mode == 'analysis' and start <= end and start <= len(lines):
        end = min(end, len(lines))
    if start > end or end > len(lines):
        raise BusinessError(422, f'依据 {reference} 的行号超出解析文本范围（共 {len(lines)} 行）')
    selection = '\n'.join(lines[start - 1:end])
    from ..document import TABLE_BOUNDARY
    # Use the actual Markdown parse so separator-looking text in code remains content.
    structure, fenced = _source_structure_lines(text)
    if mode != 'analysis' and all(not lines[i-1].strip() or i not in fenced and (i in structure or lines[i-1].strip() == TABLE_BOUNDARY) for i in range(start,end+1)):
        raise StructuralEvidenceError(422, f'依据 {reference} 是空行或表格分隔标记，请回读实际条款行号')
    return register(tid, mode, doc, start, end, [[0, len(selection)]], action_id)['id']


def resolve(tid, key, mode):
    if not isinstance(key,str) or not re.fullmatch(REFERENCE_ID,key):raise BusinessError(409,'依据绑定编号无效，请重新生成报告')
    value = _records(tid).get(key)
    if not value or value['mode']!=mode:
        raise BusinessError(409, f'依据 {key} 不是当前项目的有效原文绑定，请重新生成报告')
    from .lots import info
    lot=info(tid)
    if (lot['label'] if lot else None)!=value['lot'] or lot and not lot['current']:raise BusinessError(409,'包身份或来源已变化，请重新选择原文')
    doc = next(({**d,'ordinal':i} for i,d in enumerate(documents(tid,mode),1) if d['id']==value['source_id']),None)
    if not doc or doc['ordinal']!=value['document_ordinal'] or doc['name']!=value['name'] or doc['sha256']!=value['source_sha256']:
        raise BusinessError(409, '依据文件或版本已变化，请重新选择原文')
    text,version=_text(doc)
    if version!=value['parse_sha256'] or hashlib.sha256(''.join(text[a:b] for a,b in value['positions']).encode()).hexdigest()!=value['quote_sha256']:
        raise BusinessError(409, '依据解析版本或选区已变化，请重新选择原文')
    return copy.deepcopy(value), text


def _bindings_path(tid):
    return artifact_store.meta_dir(tid) / 'evidence-bindings.json'


def _bindings(tid):
    path=_bindings_path(tid)
    return json.loads(path.read_text()) if path.exists() else {}


def digest(content):
    return hashlib.sha256(content.encode()).hexdigest()


def citation_cells(content):
    result=[]
    for _,headers,rows in iter_tables(content):
        count=2 if headers[-2:]==['招标依据','投标依据'] else 1 if headers[-1:]==['依据'] else 0
        for line,cells in rows:
            for col in range(len(headers)-count,len(headers)):
                if cells[col].strip():result.append((line,col,cells[col]))
    return result


def paragraphs(content):
    lines=content.splitlines(keepends=True);tokens=parse_markdown(content);result=[]
    for token in tokens:
        if token.type!='paragraph_open' or not token.map:continue
        text=markdown_text(''.join(lines[token.map[0]:token.map[1]])).strip()
        result.append((token.map[0]+1,text))
    return result


def bind(tid,content,mode,groups,action_id,paragraph_groups=()):
    """Associate final cells with selections without embedding protocol in Markdown."""
    cells=citation_cells(content)
    groups=[list(dict.fromkeys(g)) for g in groups if g]
    if len(cells)!=len(groups):raise BusinessError(422,'依据单元格与原文选区数量不符')
    result=[]
    for (line,col,text),keys in zip(cells,groups):
        refs=[resolve(tid,key,mode)[0] for key in keys]
        if text!='；'.join(citation(ref) for ref in refs):
            raise BusinessError(422,'依据文字与所选原文不一致')
        result.append(dict(line=line,column=col,references=[dict(id=key,citation=citation(ref),start=ref['start'],end=ref['end']) for key,ref in zip(keys,refs)]))
    locations={}
    for line,text in paragraphs(content):locations.setdefault(digest(text),[]).append(line)
    for group in paragraph_groups:
        places=locations.get(group['hash'],[])
        if not places:raise BusinessError(422,'表后依据与最终说明段落不一致，未写入')
        keys=list(dict.fromkeys(group['ids']));refs=[resolve(tid,key,mode)[0] for key in keys]
        result.append(dict(line=places.pop(0),column=0,paragraph_hash=group['hash'],references=[dict(id=key,citation=citation(ref),start=ref['start'],end=ref['end']) for key,ref in zip(keys,refs)]))
    from ..tools.validate_analysis import citation_ranges, inline_citation_text, _L_RANGE
    names=[doc['name'] for doc in documents(tid,mode)]
    bound_lines={cell['line'] for cell in result if 'paragraph_hash' in cell}
    for line,text in paragraphs(content):
        if not _L_RANGE.search(text):continue
        try:references=citation_ranges(inline_citation_text(text,names),names,{'file':None})
        except ValueError as error:raise BusinessError(422,f'说明出处不完整（第{line}行）：{error}。该段需引用时填写来源编号及实际行号，例如 d1L12；保留业务内容。问题段落：{text[:700]}')
        if references and line not in bound_lines:raise BusinessError(422,f'说明段落的出处尚未取证绑定（第{line}行）；提交时使用来源编号及实际行号，由程序生成完整文件名及行号，不自行抄写位置。问题段落：{text[:700]}')
    return dict(hash=digest(content),mode=mode,action_id=action_id,cells=result)


def publish(tid,path,content,binding):
    with artifact_store.write_lock():
        for cell in binding['cells']:
            for ref in cell['references']:resolve(tid,ref['id'],binding['mode'])
        values=_bindings(tid);values[path]=binding
        artifact_store._atomic_write(artifact_store.work_dir(tid)/path,content)
        artifact_store._atomic_write(_bindings_path(tid),json.dumps(values,ensure_ascii=False))


def bound_document(tid,path,content):
    value=_bindings(tid).get(path)
    if not value or value['hash']!=digest(content):
        raise BusinessError(409,'当前MD缺少匹配的精确依据绑定，请重新解读或审核')
    return value


def rebind_edit(tid,path,before,after):
    value=bound_document(tid,path,before)
    if value['mode'] == 'analysis':
        from .analysis_markdown import bind
        return bind(tid, after, value.get('action_id'))[1]
    old=citation_cells(before);new=citation_cells(after)
    if [(c,t) for _,c,t in old]!=[(c,t) for _,c,t in new]:
        raise BusinessError(422,'引用结构已改变，不能安全关联原文；请保留依据单元格并重新编辑业务内容')
    groups=[[ref['id'] for ref in cell['references']] for cell in value['cells'] if 'paragraph_hash' not in cell]
    protected=[cell for cell in value['cells'] if 'paragraph_hash' in cell]
    before_paragraphs=dict(paragraphs(before));after_paragraphs=paragraphs(after);paragraph_groups=[];used=set()
    for cell in protected:
        counts={ref['citation']:before_paragraphs[cell['line']].count(ref['citation']) for ref in cell['references']}
        matches=[(i,text) for i,(_,text) in enumerate(after_paragraphs) if i not in used and all(text.count(citation)==count for citation,count in counts.items())]
        exact=[item for item in matches if digest(item[1])==cell['paragraph_hash']]
        choices=exact if exact else matches
        if len(choices)!=1:raise BusinessError(422,'说明段落的引用结构已改变或无法唯一关联，请保留原有完整出处，不重排相同出处的不同选区')
        i,text=choices[0];used.add(i);paragraph_groups.append(dict(hash=digest(text),ids=[ref['id'] for ref in cell['references']]))
    return bind(tid,after,value['mode'],groups,None,paragraph_groups)


def validate_markdown(tid,content,mode,action_id=None,path=None):
    if path is None:raise BusinessError(422,'依据校验必须指定对应MD')
    value=bound_document(tid,path,content)
    if value['mode']!=mode:raise BusinessError(422,'依据角色与MD不符')
    if action_id is not None and value.get('action_id')!=action_id:raise BusinessError(409,'本轮尚未成功写入并绑定对应MD，不能以先前文档代替本轮完成')
    keys=[ref['id'] for cell in value['cells'] for ref in cell['references']]
    for key in keys:resolve(tid,key,mode)
    return list(dict.fromkeys(keys))


def excerpt(tid,key,mode):
    value,text=resolve(tid,key,mode)
    lines=split_source_lines(text);lo=max(1,value['start']-1);hi=min(len(lines),value['end']+1)
    for begin,headers,rows in iter_tables(text):
        last=rows[-1][0] if rows else begin+1
        if begin<=value['end'] and last>=value['start']:
            lo=min(lo,begin);hi=max(hi,last)
    offset=sum(len(x)+1 for x in lines[:lo-1]);result=[]
    for number in range(lo,hi+1):
        line=lines[number-1];points={0,len(line)}
        for a,b in value['positions']:
            if a<offset+len(line) and b>offset:points.update([max(0,a-offset),min(len(line),b-offset)])
        cuts=sorted(points)
        segments=[{'text':line[a:b],'selected':any(x<=offset+a and offset+b<=y for x,y in value['positions'])} for a,b in zip(cuts,cuts[1:])]
        result.append({'number':number,'segments':segments});offset+=len(line)+1
    from .evidence_ocr import evidence_ocr_notice
    doc=next(d for d in documents(tid,mode) if d['id']==value['source_id'])
    notice=evidence_ocr_notice(text,value['start'],value['end'],Path(doc['path']).with_suffix('.meta.json'),value['source_sha256'])
    return {'ocr_notice':notice,'source':value['name'],'name':value['name'],'start':value['start'],'end':value['end'],
            'lines':result,'content':'\n'.join(lines[lo-1:hi]),'reference_id':key}


def reading_summary(tid,read_id,action_id):
    """Render only the verified lines returned to this actual worker."""
    from ..config import data_dir
    if not isinstance(read_id,str) or not re.fullmatch(re.escape(action_id)+r'_[A-Za-z0-9-]+',read_id):raise BusinessError(409,'本轮阅读记录与解读动作不一致')
    path=data_dir()/'evidence-read-versions'/tid/(read_id+'.json')
    try: seen=json.loads(path.read_text())
    except (OSError,ValueError) as error:raise BusinessError(409,'本轮阅读记录不可用') from error
    if seen.get('invalid'):raise BusinessError(409,'本轮阅读来源已变化')
    result=[]
    for doc in documents(tid,'analysis'):
        _,parsed_hash=_text(doc)
        if seen.get('sources',{}).get(doc['name'])!={'source_sha256':doc['sha256'],'parse_sha256':parsed_hash}:raise BusinessError(409,'本轮阅读来源或解析版本已变化：'+doc['name'])
        numbers=sorted(set(n for n in seen.get('coverage',{}).get(doc['name'],[]) if type(n) is int and 1<=n<=doc['lines']))
        ranges=[]
        for n in numbers:
            if ranges and n==ranges[-1][1]+1:ranges[-1][1]=n
            else:ranges.append([n,n])
        if ranges:
            name=re.sub(r'([\\`*_{}\[\]<>#|])',r'\\\1',doc['name'])
            result.append('- '+name+'：行号 '+ '、'.join(str(a) if a==b else f'{a}–{b}' for a,b in ranges))
    return '\n'.join(result)
