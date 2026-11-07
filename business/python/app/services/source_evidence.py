"""Version-bound, literal text selections shared by saved MD and its popup."""
import hashlib
import json
import re
from pathlib import Path

from .. import artifact_store
from ..markdown import parse_markdown, iter_tables, markdown_text
from ..source_lines import split_source_lines
from .errors import BusinessError

REFERENCE_ID = r'd[1-9]\d*L[1-9]\d*(?:p[1-9]\d*)?'
REFERENCE_TOKEN = r'(?<![A-Za-z0-9_])'+REFERENCE_ID+r'(?![A-Za-z0-9_])'


def _store(tid):
    return artifact_store.meta_dir(tid) / 'source-evidence.json'


def _records(tid):
    path = _store(tid)
    return json.loads(path.read_text()) if path.exists() else {}


def active(tid, session=None):
    from ..config import data_dir
    path = data_dir() / 'actions' / tid / 'latest.json'
    record = json.loads(path.read_text()) if path.exists() else {}
    if record.get('kind') not in ('discover','analyse','review') or record.get('stopped_at') or record.get('end_seq') is not None or session is not None and record.get('session_id') != session:
        raise BusinessError(409, '请先进入当前解读或审查阶段再选择原文')
    return record


def documents(tid, mode):
    if mode == 'review':
        from .review import evidence_documents
        return list(evidence_documents(tid).values())
    from .lot_analysis import sources
    return [dict(id=name,name=name,kind='tender',sha256=value['source_hash'],
                 path=str(artifact_store.work_dir(tid)/'parse'/name/(name+'.md')),lines=len(value['lines']))
            for name,value in sources(tid).items()]


def selected_documents(tid, session):
    record=active(tid,session)
    mode='review' if record['kind']=='review' else 'analysis'
    return [dict(doc,source=i) for i,doc in enumerate(documents(tid,mode),1)]


def _text(doc):
    raw = Path(doc['path']).read_bytes()
    return '\n'.join(split_source_lines(raw.decode('utf-8'))), hashlib.sha256(raw).hexdigest()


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
        records = _records(tid)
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


def _clause(quote):
    lines=split_source_lines(quote)
    if any(re.match(r'^\s{0,3}#{1,6}\s+',line) for line in lines[1:]):
        raise BusinessError(422,'依据跨越多个原文章节，不能用整章或整份文件作单条依据。请按实际条款分别选择；多个相关条款在业务行中绑定多个已发放id。')
    if re.search(r'[■☑☒]',quote) and re.search(r'[□☐]',quote):
        raise BusinessError(422,'所选依据混有已选和未选分支。请用逐字quote仅选择实际已勾选的分支及其附属条件；共同限制另选原文。未勾选的选项不能作为已生效要求。')


def _select(tid, session, selections):
    record = active(tid,session)
    mode = 'review' if record['kind']=='review' else 'analysis'
    docs = {d['id']:{**d,'ordinal':i} for i,d in enumerate(documents(tid,mode),1)}
    result = []
    for choice in selections:
        doc = docs.get(choice.get('source_id'))
        lo,hi,quote = choice.get('start'),choice.get('end'),choice.get('quote')
        whole=choice.get('whole_lines') is True
        if whole and quote is not None:raise BusinessError(422,'whole_lines与quote二选一，不能同时传入')
        if not doc or type(lo) is not int or type(hi) is not int or not 1<=lo<=hi<=doc['lines'] or not whole and (not isinstance(quote,str) or not quote.strip()):
            raise BusinessError(422, '请选择当前文件的真实行号，使用whole_lines=true或逐字原文quote二选一')
        text,_ = _text(doc);raw='\n'.join(split_source_lines(text)[lo-1:hi])
        if re.fullmatch(r'!\[[^\]]*\]\([^\n]*\)\s*',raw.strip()) or not re.search(r'\w',raw):
            raise BusinessError(422,'图片/嵌入文件图标占位或Markdown分隔符不是可读条款，不能作为业务事实依据；未读取的嵌入文件只记未纳入范围，不推断内容')
        if whole:quote=raw
        if not quote.strip():raise BusinessError(422,'不能选择空白行作为依据')
        if raw.count(quote)!=1:
            raise BusinessError(422, f'{doc["name"]} L{lo}-L{hi}中引文不存在或不唯一；先读取准确条款再选择，不模糊匹配')
        at=raw.index(quote)
        # One citation covers a clause, not several source sections. Multiple
        # clauses remain separate selections so every business row stays local.
        _clause(quote)
        ranges=[[at,at+len(quote)]]
        from . import lots, lot_analysis
        lot=lots.info(tid)
        shared=False
        if lot and doc['kind']=='tender':
            _,names=lot_analysis.scope(tid)
            foreign=[m for name in names if name!=lot['label'] for m in lot_analysis.markers(name) if m not in lot['label']]
            current_markers=lot_analysis.markers(lot['label'])
            shared=choice.get('scope')=='common' and any(m in quote for m in current_markers) and any(m in quote for m in foreign) and not any(re.search(re.escape(m)+r'\s*[：:]',raw) for m in [*current_markers,*foreign])
            if not shared and any(lot_analysis.normalized(m) in lot_analysis.normalized(raw) for m in foreign):
                if quote!=raw:raise BusinessError(422,'复合多包条款请用whole_lines=true并省略quote，程序读取真实整行；exclude只填逐字的完整他包分支，保留本包及全部共用限制')
                projected,_,binding=lot_analysis.projected(tid,dict(source=doc['name'],start_line=lo,end_line=hi,quote='',exclude=choice.get('exclude',[]),scope='current'),{doc['name']:{'lines':split_source_lines(text)}},lot['label'],foreign)
                if any(lot_analysis.normalized(m) in lot_analysis.normalized(projected) for m in foreign):
                    hint='本行同时出现当前包标识，不能因此整行丢弃；请排除全部他包分支并保留本包及全部共用限制。' if any(m in raw for m in current_markers) else '请回读上下文确认适用范围。'
                    raise BusinessError(422,'依据仍包含他包分支。'+hint+'原文：'+raw)
                cuts=sorted({0,len(raw),*(x for pair in binding['excluded_ranges'] for x in pair)})
                ranges=[[x,y] for x,y in zip(cuts,cuts[1:]) if not any(a<=x and y<=b for a,b in binding['excluded_ranges'])]
        chosen=register(tid,mode,doc,lo,hi,ranges,record['action_id'],choice.get('scope'))
        if lot and doc['kind']=='tender':
            _,names=lot_analysis.scope(tid)
            foreign=[m for name in names if name!=lot['label'] for m in lot_analysis.markers(name) if m not in lot['label']]
            if not shared and any(lot_analysis.normalized(m) in lot_analysis.normalized(chosen['quote']) for m in foreign):
                raise BusinessError(422,'所选依据只适用于其他包，请选择共用或本包完整条款')
        result.append(chosen)
    return {'selections':result}


def select(tid,session,selections):
    if not isinstance(selections,list) or not selections or any(not isinstance(c,dict) for c in selections):
        raise BusinessError(422,'selections须为非空原生JSON对象数组，不把数组或其成员转成字符串。每项须有实际来源及真实行号，成功取得id后再写业务表。')
    record=active(tid,session);mode='review' if record['kind']=='review' else 'analysis'
    docs={d['id']:d for d in documents(tid,mode)}
    first=not any(record['action_id'] in row.get('issuers',[]) for row in _records(tid).values())
    successful=[];failed=[]
    for index,choice in enumerate(selections):
        try:successful.extend(_select(tid,session,[choice])['selections'])
        except BusinessError as error:
            if len(selections)==1:raise
            failed.append(dict(index=index,source_id=choice.get('source_id'),start=choice.get('start'),end=choice.get('end'),error=error.detail))
    result=dict(ok=not failed,selections=successful,failed=failed,instructions='成功项id已生效，逐字复用完整id；id为本项目发放的简短引用编号，具体文件、行号及逐字原文均在该项返回；文件版本与选区由后台绑定。同一版本、角色、包和选区的编号稳定复用；既有有效编号不必重新登记，但来源或范围变化必须重选。完整跨行条款或表单按所选起止范围发放一个id，不自行将首尾编号拼成范围。不同独立事项分别选择，不以整章或整份文件代替具体条款。每个业务行只关联直接支持其主体、条件、材料和后果的那些id，不把整批id复用于所有字段。只补failed项，明确他包专属的行不作为本包依据。不编造或缩写id。完整行用whole_lines=true且省略quote，行内片段才逐字传quote；复合包行只排除完整他包分支，保留共同限制。')
    if first and mode=='analysis':
        result['source_navigation']=[dict(source=i,headings=[dict(line=i,text=line) for i,line in enumerate(split_source_lines(_text(d)[0]),1) if re.match(r'^#{1,6}\s+',line)]) for i,d in enumerate(docs.values(),1)]
        result['instructions']+=' source_navigation为本次实际原文标题与真实行号，方便定位章节；不是已发放的依据。章节结构、具体评分等须选择相应真实条款再绑定，不能用项目概况或语言文字代替。'
    return result


def resolve(tid, key, mode):
    if not isinstance(key,str) or not re.fullmatch(REFERENCE_ID,key):raise BusinessError(409,'请逐字使用select_evidence发放的完整d来源序号L原文行号；同一行的不同选区带p后缀。不使用旧格式或自编标识')
    value = _records(tid).get(key)
    if not value or value['mode']!=mode:
        raise BusinessError(409, f'依据 {key} 不是当前项目的有效原文选择，请先select_evidence；逐字复制工具返回的编号，不编造或缩写')
    from .lots import info
    lot=info(tid)
    if (lot['label'] if lot else None)!=value['lot'] or lot and not lot['current']:raise BusinessError(409,'包身份或来源已变化，请重新选择原文')
    doc = next(({**d,'ordinal':i} for i,d in enumerate(documents(tid,mode),1) if d['id']==value['source_id']),None)
    if not doc or doc['ordinal']!=value['document_ordinal'] or doc['name']!=value['name'] or doc['sha256']!=value['source_sha256']:
        raise BusinessError(409, '依据文件或版本已变化，请重新选择原文')
    text,version=_text(doc)
    if version!=value['parse_sha256'] or hashlib.sha256(''.join(text[a:b] for a,b in value['positions']).encode()).hexdigest()!=value['quote_sha256']:
        raise BusinessError(409, '依据解析版本或选区已变化，请重新选择原文')
    _clause(''.join(text[a:b] for a,b in value['positions']))
    return value, text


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


def paragraphs(content,*,citations_only=False):
    lines=content.splitlines(keepends=True);tokens=parse_markdown(content);result=[];headings=[]
    reading=r'^(?:(?:[一二三四五六七八九十]+[、.]|\d+(?:\.\d+)*[、.]?)\s*)?(?:阅读范围|来源概况(?:与阅读范围)?|来源覆盖说明|来源说明|coverage声明)$'
    for i,token in enumerate(tokens):
        if token.type=='heading_open':
            while headings and headings[-1][0]>=token.tag:headings.pop()
            headings.append((token.tag,bool(re.match(reading,markdown_text(tokens[i+1].content).strip()))))
        if token.type!='paragraph_open' or not token.map:continue
        text=markdown_text(''.join(lines[token.map[0]:token.map[1]])).strip()
        if citations_only and (any(is_reading for _,is_reading in headings) or re.match(r'^(?:阅读范围|已检查范围|未检查范围|来源覆盖说明)[：:]',text)):continue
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
    from ..tools.validate_analysis import citation_ranges, _L_RANGE
    names=[doc['name'] for doc in documents(tid,mode)]
    bound_lines={cell['line'] for cell in result if 'paragraph_hash' in cell}
    for line,text in paragraphs(content,citations_only=True):
        if not _L_RANGE.search(text):continue
        try:references=citation_ranges(text,names,{'file':None})
        except ValueError as error:raise BusinessError(422,f'说明出处不完整（第{line}行）：{error}。该段需引用时逐字填已发放id，不自行抄行号；保留业务内容。问题段落：{text[:700]}')
        if references and line not in bound_lines:raise BusinessError(422,f'说明段落的出处尚未取证绑定（第{line}行）；提交时逐字使用select_evidence发放的完整编号，由程序生成完整文件名及行号，不自行抄写位置。问题段落：{text[:700]}')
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
