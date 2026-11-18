"""The saved interpretation/review Markdown shares one presentation contract."""
import re
from pathlib import Path

from ..markdown import parse_markdown, iter_tables, markdown_text
from ..source_lines import split_source_lines
from .errors import BusinessError


def model_markdown(content,mode='analysis',documents=None):
    """Accept ordinary model-authored tables, replacing only their ID columns.

    IDs are an input protocol, never persisted Markdown. Business values and
    existing notes still pass through the shared presentation contract.
    """
    if not isinstance(content,str) or not content.strip():raise BusinessError(422,'content_md须为完整Markdown文本')
    from .source_evidence import LINE_REFERENCE_TOKEN
    docs=documents or []
    names=sorted({doc['name'] for doc in docs},key=len,reverse=True)
    filename_pattern='|'.join(re.escape(name).replace('_',r'\\?_') for name in names)
    pattern=re.compile((r'(?P<filename>'+filename_pattern+r')\s*[（(]\s*[lL](?P<start>[1-9]\d*)(?:\s*(?:[-–—~～]|至|到)\s*[lL]?(?P<end>[1-9]\d*))?\s*[）)]|') if names else '' )
    reference_pattern=re.compile((pattern.pattern if names else '')+LINE_REFERENCE_TOKEN)
    def normalize_reference(match, role=None):
        if not names or not match.groupdict().get('filename'):return match.group()
        candidates=[i for i,doc in enumerate(docs,1) if doc['name']==markdown_text(match['filename']) and (role is None or doc['kind']==role)]
        if len(candidates)!=1:raise BusinessError(422,'依据文件名无法唯一对应当前来源及角色：'+match['filename'])
        return f'd{candidates[0]}L{match["start"]}'+(f'-L{match["end"]}' if match['end'] else '')
    lines=content.splitlines(keepends=True);tokens=parse_markdown(content)
    closing_tags=re.compile(r'(?:\s*</(?:content_md|function|tool_call)>)+\s*',re.I)
    if mode == 'analysis':
        # Markdown may join unindented closing tags to the preceding list item.
        # Match physical lines so the rest of the paragraph stays intact.
        suffix_lines=set()
        for token in tokens:
            if not token.map:
                continue
            if token.type == 'inline' or token.type == 'html_block' and closing_tags.fullmatch(token.content):
                suffix_lines.update(line for line in range(*token.map)
                                    if closing_tags.fullmatch(lines[line])
                                    and (token.level <= 1 or lines[line].startswith('<')))
        end=len(lines)
        while end and (not lines[end-1].strip() or end-1 in suffix_lines):
            end-=1
        if any(line >= end for line in suffix_lines):
            lines=lines[:end]
            content=''.join(lines)
            tokens=parse_markdown(content)
    if any(token.type in ('html_block','inline') and closing_tags.fullmatch(token.content) for token in tokens):
        raise BusinessError(422,'content_md含独立的工具协议结束标签，不属于业务MD；只移除这些标签，完整保留业务表格、文字说明及依据，不重写已正确内容')
    headings=[];title=None;consumed=set();tables=[];errors=[]
    for i,token in enumerate(tokens):
        if token.type!='heading_open' or not token.map:continue
        text=markdown_text(tokens[i+1].content)
        if token.tag=='h1' and title is None:
            title=text;consumed.update(range(*token.map))
        else:headings.append((token.map,text))
    if not title:raise BusinessError(422,'content_md须以一个一级标题说明本节主题')
    table_tokens=[t for t in tokens if t.type=='table_open']
    refs=['招标依据','投标依据'] if mode=='review' else ['依据']
    def evidence_column(header):
        # Match combinations of generic citation terms, not project-specific wording.
        value=re.sub(r'\s+|[（(][^（）()]*[）)]','',header)
        if not re.fullmatch(r'(?:(?:招标|投标|文件|原文|来源|依据|出处|行号))+',value):return None
        if not re.search(r'依据|出处',value):return None
        if mode=='analysis':return '依据' if not re.search(r'招标|投标',value) else None
        if ('招标' in value)==('投标' in value):return None
        return '招标依据' if '招标' in value else '投标依据'
    for (start,headers,rows),token in zip(iter_tables(content),table_tokens):
        heading=''
        for span,text in reversed(headings):
            if span[1]<=token.map[0] and not ''.join(lines[span[1]:token.map[0]]).strip():
                heading=text;consumed.update(range(*span));break
        # A single data row followed by a reference-only row is unambiguous.
        if mode=='analysis' and not any(evidence_column(header)=='依据' for header in headers) and len(rows)==2:
            first_line,first_cells=rows[0];ref_line,_=rows[1]
            from markdown_it.rules_block.table import escapedSplit
            def physical_cells(line):
                parts=escapedSplit(lines[line-1].rstrip('\r\n'))
                if parts and not parts[0].strip():parts=parts[1:]
                if parts and not parts[-1].strip():parts=parts[:-1]
                return parts
            first_raw=physical_cells(first_line);ref_raw=physical_cells(ref_line)
            if len(first_raw)==len(headers) and len(ref_raw)==1:
                citation=ref_raw[0].strip();matches=list(reference_pattern.finditer(citation))
                if matches and not reference_pattern.sub('',citation).strip(' \t；;,，、/（）()［］[]【】`*'):
                    tables.append(dict(heading=heading,columns=headers,rows=[dict(cells=[cell.strip().replace('|','\\|') for cell in first_raw],evidence_ids=[normalize_reference(match,'tender') for match in matches])]))
                    consumed.update(range(*token.map));continue
        indexes={name:[i for i,header in enumerate(headers) if evidence_column(header)==name] for name in refs}
        if len(headers)<=len(refs) or any(len(indexes[name])!=1 for name in refs):
            errors.append('第'+str(start)+'行表「'+(heading or '、'.join(headers))+'」须各有一列'+('、'.join(refs))+'，用于明确来源及行号；实际表头为'+ '、'.join(headers)+'。')
            continue
        columns={name:indexes[name][0] for name in refs}
        result=[]
        for line,cells in rows:
            from markdown_it.rules_block.table import escapedSplit
            raw_cells=escapedSplit(lines[line-1].rstrip('\r\n'))
            if not raw_cells[0].strip():raw_cells=raw_cells[1:]
            if raw_cells and not raw_cells[-1].strip():raw_cells=raw_cells[:-1]
            # Some writers emit extra terminal delimiters. An empty cell past
            # the declared columns carries no value and does not shift a column.
            while mode == 'analysis' and len(raw_cells) > len(headers) and not raw_cells[-1].strip():
                raw_cells.pop()
            if len(raw_cells)!=len(headers):
                errors.append(f'第{line}行「{cells[0]}」实际{len(raw_cells)}列，所在表头{len(headers)}列（'+ '、'.join(headers)+f'），请补齐对应单元格或将条款移到列结构匹配的业务表，保留条款内容')
                continue
            business_cells=[cell.strip().replace('|','\\|') for i,cell in enumerate(raw_cells) if i not in columns.values()]
            inline_ids=[]
            if mode=='analysis':
                for i,cell in enumerate(business_cells):
                    inline_ids.extend(normalize_reference(match,'tender') for match in reference_pattern.finditer(cell))
                    cell=re.sub(r'[（(]\s*(?:'+reference_pattern.pattern+r')\s*[）)]', '', cell)
                    business_cells[i]=reference_pattern.sub('',cell).strip()
            row={'cells':business_cells}
            for name in refs:
                raw=cells[columns[name]].strip()
                role={'依据':'tender','招标依据':'tender','投标依据':'bid'}[name]
                ids=[normalize_reference(match,role) for match in reference_pattern.finditer(raw)]
                remainder=reference_pattern.sub('',raw)
                if not ids and not raw and not (inline_ids and name=='依据') and name!='投标依据':
                    errors.append(f'第{line}行「{row["cells"][0]}」{name}为空：如有原文依据，填写对应文件编号及实际行号（多文件分别填写）；如该内容来自页面选择、用户提供或仅为阅读范围，请保留内容并移到所有表格后的说明，不要编造行号')
                if remainder.strip(' \t\r\n；;,，、/（）()［］[]【】`*'):
                    errors.append(f'第{line}行「{row["cells"][0]}」{name}包含非行号内容：依据列只填实际来源编号和行号，如 d1L12 或 d1L12-L15，多文件分别填写并以分号分隔；如果该行仅说明页面选择、用户提供的信息或阅读范围，请保留内容并移到所有表格后的说明，不要编造原文行号；已有有效依据请保留')
                row[{'依据':'evidence_ids','招标依据':'tender_evidence_ids','投标依据':'bid_evidence_ids'}[name]]=list(dict.fromkeys(ids+(inline_ids if name=='依据' else [])))
            result.append(row)
        tables.append(dict(heading=heading,columns=[header for i,header in enumerate(headers) if i not in columns.values()],rows=result));consumed.update(range(*token.map))
    if errors:raise BusinessError(422,'本次依据单元格问题如下，请一次修正这些位置并保留全部业务表：\n'+'\n'.join(errors))
    if not tables:raise BusinessError(422,'content_md须包含业务表；无实际条目保留表头和空表，不用无要求补成事实行')
    notes=''.join(line for i,line in enumerate(lines) if i not in consumed).strip()
    notes=reference_pattern.sub(lambda match:normalize_reference(match),notes)
    return dict(title=title,tables=tables,notes=notes)


def render(report, *, task_id, action_id, mode):
    """Generate business Markdown and its separate precise evidence bindings."""
    from . import source_evidence
    from ..tools.analysis_report import AnalysisReport, ReviewReport
    schema=ReviewReport if mode=='review' else AnalysisReport
    report=schema.model_validate(report).model_dump()
    docs=source_evidence.documents(task_id,mode)
    reference_fields=['tender_evidence_ids','bid_evidence_ids'] if mode=='review' else ['evidence_ids']
    line_refs = {}
    def bind_line(reference):
        if reference not in line_refs:
            line_refs[reference] = source_evidence.bind_line_reference(task_id,mode,reference,action_id)
        return line_refs[reference]
    line_errors=[]
    source_lines = {}
    volume_candidates = {}
    for table in report['tables']:
        for row_number,row in enumerate(table['rows'],1):
            outline = (mode == 'analysis' and len(row['cells']) == len(table['columns'])
                       and {'层级', '标题'} <= set(table['columns']))
            if outline:
                title = row['cells'][table['columns'].index('标题')]
                if row['cells'][table['columns'].index('层级')] == '文件':
                    from .outline_reconciliation import volume_directory
                    volume_candidates = {}
                    by_source = {}
                    for ref in row['evidence_ids']:
                        found = re.fullmatch(r'd(\d+)L(\d+)(?:-L(\d+))?', ref)
                        if found and 0 < int(found[1]) <= len(docs):
                            by_source.setdefault(int(found[1]), []).append((int(found[2]), int(found[3] or found[2])))
                    for ordinal, refs in by_source.items():
                        if ordinal not in source_lines:
                            source_lines[ordinal] = split_source_lines(source_evidence._text(docs[ordinal-1])[0])
                        lines = source_lines[ordinal]
                        safe_refs = [(lo, hi) for lo, hi in refs if 0 < lo <= hi <= len(lines)]
                        for line, name in volume_directory(lines, safe_refs, title).items():
                            volume_candidates[f'd{ordinal}L{line}'] = name
            for field in reference_fields:
                bound=[]; failures=[]
                for reference in row[field]:
                    try:bound.append(bind_line(reference))
                    except BusinessError as error:failures.append((reference,error))
                # Drop a structural-only reference only if a valid reference in
                # this same cell already includes it, in the same source.
                for reference,error in failures:
                    m=re.fullmatch(r'[dD]([1-9]\d*)[lL]([1-9]\d*)(?:\s*(?:[-–—~～]|至|到)\s*(?:[dD]([1-9]\d*))?[lL]?([1-9]\d*))?',reference)
                    covered=False
                    if m and isinstance(error,source_evidence.StructuralEvidenceError) and (not m[3] or m[3]==m[1]):
                        for key in bound:
                            value=source_evidence.resolve(task_id,key,mode)[0]
                            if value['document_ordinal']==int(m[1]) and value['start']<=int(m[2]) and value['end']>=int(m[4] or m[2]):
                                covered=True;break
                    if not covered:
                        label = row['cells'][0]
                        detail = error.detail
                        if outline:
                            label = row['cells'][table['columns'].index('标题')]
                            from .format_compilation import _matches_heading
                            hints = [f'{key} {name}' for key, name in volume_candidates.items() if _matches_heading(label, name)]
                            if hints:
                                detail += '。本册目录候选：' + '、'.join(hints)
                                if m and int(m[1]) in source_lines:
                                    lines = source_lines[int(m[1])]
                                    near = [f'd{m[1]}L{i+1} {lines[i][:80]}' for i in range(
                                        max(0, int(m[2])-4), min(len(lines), int(m[2])+2))
                                        if _matches_heading(label, lines[i]) and f'd{m[1]}L{i+1}' not in volume_candidates]
                                    if near:
                                        detail += '；所引位置附近的同名标题（核对表样用）：' + '、'.join(near)
                            detail += '。此格填写所属分册目录中列出该标题的单行；后附表样在交付项填写表样标题。'
                        line_errors.append(f'{table["heading"]}第{row_number}行「{label}」：{detail}')
                row[field]=bound
    def bind_note(match):
        try:return bind_line(match[0])
        except BusinessError as error:
            line_errors.append('说明：'+error.detail)
            return match[0]
    report['notes'] = re.sub(source_evidence.LINE_REFERENCE_TOKEN, bind_note, report['notes'])
    if line_errors:raise BusinessError(422,'以下依据的来源或行号需要核对，请保留已有内容并一次修正：\n'+'\n'.join(line_errors))
    reference_keys={key for table in report['tables'] for row in table['rows'] for field in reference_fields for key in row[field]}
    resolved={};reference_errors=[]
    for table in report['tables']:
        for row_number,row in enumerate(table['rows'],1):
            for role,field in ([('tender','tender_evidence_ids'),('bid','bid_evidence_ids')] if mode=='review' else [('tender','evidence_ids')]):
                for key in dict.fromkeys(row[field]):
                    try:
                        if key not in resolved:resolved[key]=source_evidence.resolve(task_id,key,mode)[0]
                        if resolved[key]['kind']!=role:raise BusinessError(422,'招标与投标的依据角色不符')
                    except BusinessError as error:reference_errors.append(f'{table["heading"]}第{row_number}行「{row["cells"][0]}」：{error.detail}')
    if reference_errors:raise BusinessError(422,'本次依据问题如下，请一次补齐失败项，保留全部业务内容并核对来源及行号：\n'+'\n'.join(reference_errors))
    def checked(value,where="文字"):
        if re.search(source_evidence.REFERENCE_TOKEN,value) or any(key in value for key in reference_keys):raise BusinessError(422,f'{where}含内部依据id；id只放依据列，保留业务内容并移除重复id')
        if re.search(r'(?<![A-Za-z0-9_])ref-\d+(?![A-Za-z0-9_])|(?<!\w)L\d+(?![\w.])|(?:原文|依据|出处|来源)\s*L\d+|(?:tender|bid)-\d+|#source:',value):
            raise BusinessError(422,f'{where}含来源编号或行号：{value[:120]}。业务单元格只写事实；依据由受控引用列生成。请只去掉该业务单元格中的重复行号，保留事实与依据列的实际id；阅读范围放全部表格之后。')
        return ' '.join(value.splitlines()).strip()
    def plain(value,where="文字"):
        return re.sub(r'([\\`*_{}\[\]<>#|])',r'\\\1',checked(value,where))
    chunks=['# '+plain(report['title']),''];groups=[]
    for table in report['tables']:
        columns=table['columns']
        if any(c in ('依据','招标依据','投标依据') for c in columns):raise BusinessError(422,'业务列不能重复使用保留的引用列名；请保留业务内容，最后的依据列由程序绑定')
        citation_headers=['招标依据','投标依据'] if mode=='review' else ['依据']
        if table['heading']:chunks.extend(['## '+plain(table['heading']),''])
        chunks.extend(['| '+' | '.join([*(plain(c) for c in columns),*citation_headers])+' |','| '+' | '.join(['---']*(len(columns)+len(citation_headers)))+' |'])
        for row_number,row in enumerate(table['rows'],1):
            if len(row['cells'])!=len(columns):raise BusinessError(422,'业务单元格与表头须一一对应')
            fields=[('tender','tender_evidence_ids'),('bid','bid_evidence_ids')] if mode=='review' else [('tender','evidence_ids')]
            evidence=[]
            for role,field in fields:
                keys=list(dict.fromkeys(row[field]));refs=[resolved[key] for key in keys]
                evidence.append('；'.join(re.sub(r'([\\`*_{}\[\]<>#|&])',r'\\\1',source_evidence.citation(ref)) for ref in refs))
                if keys:groups.append(keys)
            chunks.append('| '+' | '.join([*(checked(c,f'{table["heading"]}第{row_number}行「{columns[i]}」') for i,c in enumerate(row['cells'])),*evidence])+' |')
        chunks.append('')
    paragraph_groups=[]
    if report['notes']:
        notes_without_names=report['notes']
        for name in sorted((d['name'] for d in docs),key=len,reverse=True):notes_without_names=notes_without_names.replace(name,'')
        if re.search(r'(?<![A-Za-z0-9_])(?:ref-\d+|d\d+L\d+r\d+)(?![A-Za-z0-9_])',notes_without_names):raise BusinessError(422,'表后说明含旧内部依据id，请使用本轮发放的完整编号')
        if re.search(r'#source:|(?:tender|bid)-\d+',notes_without_names):raise BusinessError(422,'表后说明不写内部来源ID或定位链接')
        if any(t.type=='table_open' for t in parse_markdown(report['notes'])):raise BusinessError(422,'notes只保留表后说明，业务条目请放tables')
        note_lines=report['notes'].splitlines(keepends=True)
        for token in parse_markdown(report['notes']):
            if token.type!='paragraph_open' or not token.map:continue
            start,end=token.map;paragraph=''.join(note_lines[start:end]);keys=[]
            def substitute(match):
                key=match[0]
                if any(name in paragraph and any(a<=match.start()<b for a,b in [m.span() for m in re.finditer(re.escape(name),paragraph)]) for name in (d['name'] for d in docs)):return key
                ref=source_evidence.resolve(task_id,key,mode)[0];keys.append(key)
                separator=' ' if match.start() and re.match(r'[\w.-]',paragraph[match.start()-1]) else ''
                return separator+re.sub(r'([\\`*_{}\[\]<>#|&])',r'\\\1',source_evidence.citation(ref))
            paragraph=re.sub(source_evidence.REFERENCE_TOKEN,substitute,paragraph)
            if keys:
                paragraph_groups.append(dict(hash=source_evidence.digest(markdown_text(paragraph).strip()),ids=keys))
                note_lines[start:end]=[paragraph]+['']*(end-start-1)
        notes=''.join(note_lines)
        outside_names=notes
        for name in (d['name'] for d in docs):outside_names=outside_names.replace(name,'')
        if re.search(source_evidence.REFERENCE_TOKEN,outside_names):raise BusinessError(422,'依据编号只放业务依据列或说明段落，不放标题、代码块')
        chunks.extend(['## 说明','',notes])
    result=prepare('\n'.join(chunks),{d['name']:d['lines'] for d in docs},source_roles={d['name']:d['kind'] for d in docs} if mode=='review' else None)
    return result,source_evidence.bind(task_id,result,mode,groups,action_id,paragraph_groups)


def save_analysis(tid,session,document,report):
    from . import source_evidence, lots, lot_analysis, outline_requirements
    from .. import artifact_store
    record=source_evidence.active(tid,session)
    if record['kind'] not in ('discover','analyse'):raise BusinessError(409,'请先启动解读')
    if document not in lot_analysis.DOCUMENTS or record['kind']=='discover' and document!='structure':raise BusinessError(422,'当前阶段不允许写入此解读文档')
    content,binding=render(report,task_id=tid,action_id=record['action_id'],mode='analysis')
    try:
        outline_requirements.check_analysis_table(document, content, tid)
    except ValueError as error:
        raise BusinessError(422, str(error)) from error
    from .. import runctx
    run=runctx.current_run()
    read_id=run.read_id if run else None
    coverage=source_evidence.reading_summary(tid,read_id,record['action_id']) if read_id else ''
    if coverage:
        content=content.rstrip()+'\n\n## 阅读范围\n\n'+coverage+'\n'
        binding['hash']=source_evidence.digest(content)
    lot=lots.info(tid)
    if lot:
        lot_analysis.scope(tid)
        if lot['label'] not in report['title']:raise BusinessError(422,'多包解读标题须包含当前包完整名称')
    source_evidence.publish(tid,'analysis/'+document+'.md',content,binding)
    if lot:
        import json
        receipt=dict(contract=lot_analysis.CONTRACT,scope=lot['label'],sources=lot_analysis.source_basis(lot_analysis.sources(tid)),file_hash=source_evidence.digest(content))
        target=artifact_store.meta_dir(tid)/'lot-analysis'/(document+'.json')
        target.parent.mkdir(parents=True,exist_ok=True)
        artifact_store._atomic_write(target,json.dumps(receipt,ensure_ascii=False))
    return {'saved':'analysis/'+document+'.md','source_bound':True}


def prepare(content, sources, *, source_roles=None):
    from ..tools.validate_analysis import citation_ranges, inline_citation_text, _L_RANGE
    revision = ''
    first, separator, rest = content.partition('\n')
    if first.lstrip().startswith('<!--') and first.rstrip().endswith('-->') and '修订=用户' in first:
        revision, content = first + '\n', rest
    # Expand only explicitly declared file anchors, never the sole available
    # source or a filename from an unrelated preceding citation.
    from markdown_it.rules_block.table import escapedSplit
    from ..tools.validate_analysis import _split_top, _known_file_spans, _FILENAME_END
    anchored_lines = content.splitlines(keepends=True)
    declarations = {}
    current_tokens = parse_markdown(content)
    table_by_line = {start: (headers,rows) for start,headers,rows in iter_tables(content)}
    for token in current_tokens:
        if token.level != 0 or not token.map:
            continue
        if token.type == 'paragraph_open':
            value = markdown_text(''.join(anchored_lines[token.map[0]:token.map[1]])).strip()
            match = re.fullmatch(r'(?:(招标|投标))?(?:依据文件|来源文件)[：:]\s*(.+)', value)
            if match:
                role, name = match[1] or '', match[2].strip()
                if name not in sources and name.startswith('《') and name.endswith('》') and name[1:-1] in sources:
                    name = name[1:-1]
                if name not in sources:
                    spans = _known_file_spans(name, list(sources))
                    remainder = name
                    for lo,hi,_ in reversed(spans):
                        remainder = remainder[:lo] + remainder[hi:]
                    names = [source for _,_,source in spans]
                    if len(names) > 1 and all(names) and not re.sub(r'[\s、,，;；《》（）()]+', '', remainder):
                        if role and source_roles and any(source_roles.get(n) != {'招标':'tender','投标':'bid'}[role] for n in names):
                            raise BusinessError(422, '来源清单混入其他角色文件：' + name)
                        # An explicit bibliography is valid prose, but cannot
                        # anchor a later bare line reference to any one file.
                        declarations.pop(role, None)
                        continue
                if name not in sources or (role and source_roles and source_roles.get(name) != {'招标':'tender','投标':'bid'}[role]):
                    raise BusinessError(422, '明确来源声明未对应本轮真实文件及角色：' + name + '；来源锚须指定一个完整实际文件名，多个文件的清单不能用于展开裸行号')
                declarations[role] = name
        if token.type != 'table_open':
            continue
        headers, rows = table_by_line[token.map[0]+1]
        for col, header in enumerate(headers):
            if not re.search(r'依据|出处|来源(?:文件)?(?:及?行号)?(?:\s*[（(].*[）)])?$', header.strip()):
                continue
            role = '招标' if header.startswith('招标') else '投标' if header.startswith('投标') else ''
            declared = declarations.get(role)
            if not declared:
                continue
            for line, cells in rows:
                cell = cells[col]
                parts = _split_top(cell, '；;', list(sources))
                expanded = [declared + ' ' + part.replace('同文件','').strip()
                            if _L_RANGE.search(part) and not _known_file_spans(part,list(sources)) and not _FILENAME_END.search(part)
                            else part for part in parts]
                if expanded == parts:
                    continue
                raw = escapedSplit(anchored_lines[line-1].rstrip('\r\n'))
                offset = 1 if not raw[0].strip() else 0
                raw[col+offset] = ' ' + '；'.join(expanded).replace('|','\\|') + ' '
                # escapedSplit decodes literal pipes; re-escape those in other cells.
                for index in range(len(raw)):
                    if index != col+offset:
                        raw[index] = raw[index].replace('|','\\|')
                anchored_lines[line-1] = '|'.join(raw) + '\n'
    content = ''.join(anchored_lines)
    tokens = parse_markdown(content)
    blocks = [t for t in tokens if t.level == 0 and t.map and t.type not in ('inline',)]
    # Opening tokens carry the complete source span; closing tokens have no map.
    lines = content.splitlines(keepends=True)
    if not any(t.type == 'table_open' for t in blocks) or not any(t.type == 'heading_open' and t.tag == 'h1' for t in blocks):
        raise BusinessError(422, '解读/审查MD须有一个文档标题和业务表格；无条目时保留空表，说明放在表格之后')
    if sum(t.type == 'heading_open' and t.tag == 'h1' for t in blocks) != 1:
        raise BusinessError(422, '解读/审查MD只保留一个文档标题')
    issues = []
    table_references = {}
    for start, headers, rows in iter_tables(content):
        row_references = {line:[] for line,_ in rows}
        evidence_columns = set()
        for col, header in enumerate(headers):
            citation_column = bool(re.search(r'依据|出处|来源(?:文件)?(?:及?行号)?(?:\s*[（(].*[）)])?$', header.strip()))
            anchor = {'file': None}
            for line, cells in rows:
                cell = cells[col]
                if not citation_column and not (_L_RANGE.search(cell) and (
                        _known_file_spans(cell,list(sources)) or _FILENAME_END.search(cell) or
                        re.search(r'原文\s*L|响应\s*L|依据|出处|来源|同文件|[（(]\s*L\d',cell) or
                        header.strip() in ('原文','招标原文','招标要求','投标响应','响应文件') and re.search(r'(?:^|[\s；;，,：:/])L\d+',cell))):
                    continue
                try:
                    if source_roles and re.search(r'(?:原文|招标)\s*L\d',cell) and re.search(r'(?:响应|投标)\s*L\d',cell):
                        raise ValueError('招标与投标混合引用必须分别写完整实际文件名，不能以原文/响应代替文件名')
                    refs = citation_ranges(cell if citation_column else inline_citation_text(cell, list(sources)), list(sources), anchor if citation_column else {'file':None})
                    for name, lo, hi in refs:
                        if name not in sources or hi > sources[name]:
                            raise ValueError(f'行号超出该来源的实际解析范围（{name}共{sources.get(name,0)}行）')
                        if source_roles and header.startswith(('招标依据','投标依据')) and source_roles[name] != ('tender' if header.startswith('招标') else 'bid'):
                            raise ValueError('招标依据与投标依据的文件角色不符')
                    row_references[line].extend(refs)
                    if refs and citation_column:
                        evidence_columns.add(col)
                except ValueError as error:
                    issues.append(f'L{line}「{header}」内容={cell[:120]}：{error}；请写完整实际文件名和行号，不猜来源')
        if source_roles:
            for line,cells in rows:
                if any(cell.strip() for cell in cells) and not row_references[line]:
                    issues.append(f'L{line}审查发现缺少当前文件依据；每条发现须列实际文件名和行号，未提供证明也须如实说明')
        table_references[start] = (headers,row_references,evidence_columns)
    if source_roles:
        cited_roles={source_roles[name] for _,refs,_ in table_references.values() for found in refs.values() for name,_,_ in found}
        if not {'tender','bid'}.issubset(cited_roles):
            issues.append('审查表格必须同时具备招标要求与实际受审文件的可定位依据，不能仅凭历史结论声明材料齐全')
    # A prose citation cannot borrow a filename from a different paragraph.
    for token in blocks:
        if token.type != 'paragraph_open':
            continue
        text = ''.join(lines[token.map[0]:token.map[1]])
        if not _L_RANGE.search(text) or not (re.search('依据|出处|来源|原文|同文件', text) or any(name in text for name in sources)):
            continue
        try:
            for name, lo, hi in citation_ranges(inline_citation_text(markdown_text(text), list(sources)), list(sources), {'file': None}):
                if name not in sources or hi > sources[name]:
                    raise ValueError(f'行号超出实际解析范围（{name}共{sources.get(name,0)}行）')
        except ValueError as error:
            issues.append(f'L{token.map[0]+1}说明内容={markdown_text(text)[:120]}：{error}；表外每条依据须写完整实际文件名和行号')
    if issues:
        help_text = '可在表格前明确声明“依据文件：完整实际文件名”，审查分别声明“招标依据文件：…”与“投标依据文件：…”；仅按显式声明展开来源，不猜来源。当前真实文件：' + '、'.join(sources)
        raise BusinessError(422, f'MD依据有{len(issues)}处未通过定位检查，未写入；以下列出前8处，同类简写须一并修正。目标文件不存在时须重新write，不能edit不存在的文件：\n' + '\n'.join(issues[:8]) + '\n' + help_text)
    # Business columns keep their text. When a table embeds explicit citations
    # but has no evidence column, expose those exact validated references in one.
    augmented = content.splitlines(keepends=True)
    for start,(headers,refs,evidence_columns) in table_references.items():
        if evidence_columns:
            cells = escapedSplit(augmented[start-1].rstrip('\r\n'))
            offset = 1 if not cells[0].strip() else 0
            for col in evidence_columns:
                role = '招标' if headers[col].startswith('招标') else '投标' if headers[col].startswith('投标') else ''
                cells[col+offset] = ' ' + role + '依据 '
            augmented[start-1] = '|'.join(c.replace('|','\\|') for c in cells) + '\n'
        if evidence_columns or not any(refs.values()):
            continue
        additions = {start:'依据',start+1:'---',**{line:'；'.join(dict.fromkeys(f'{n}（L{lo}-L{hi}）' for n,lo,hi in found)) for line,found in refs.items()}}
        for line,value in additions.items():
            cells = escapedSplit(augmented[line-1].rstrip('\r\n'))
            if not cells[0].strip():cells=cells[1:]
            if not cells[-1].strip():cells=cells[:-1]
            augmented[line-1] = '| ' + ' | '.join([*(c.replace('|','\\|').strip() for c in cells),value]) + ' |\n'
    content = ''.join(augmented)
    tokens = parse_markdown(content)
    blocks = [t for t in tokens if t.level == 0 and t.map and t.type != 'inline']
    lines = content.splitlines(keepends=True)
    # Rebuild the ordered blocks after the citation-only column addition.
    title,tables,remainder,heading=[],[],[],None
    for token in blocks:
        text=''.join(lines[token.map[0]:token.map[1]]).strip()
        if token.type=='heading_open' and token.tag=='h1':title.append(text)
        elif token.type=='heading_open':heading=text;remainder.append((text,True))
        elif token.type=='table_open':
            if heading:tables.append(heading)
            tables.append(text);remainder.append((None,False))
        else:remainder.append((text,False))
    # Keep headings with prose only when they still introduce prose. No factual
    # wording is generated, summarized or inferred by this ordering step.
    tail_items = [(text,is_heading) for i,(text,is_heading) in enumerate(remainder)
                  if text is not None and (not is_heading or
                     (i+1 < len(remainder) and remainder[i+1][0] is not None and not remainder[i+1][1]))]
    tail = [text for text,_ in tail_items]
    if tail_items and not tail_items[0][1]:
        tail.insert(0, '## 说明')
    return revision + '\n\n'.join([*title, *tables, *tail]).rstrip() + '\n'


def analysis_sources(tid):
    from .. import artifact_store
    from . import page_flow
    selected = page_flow.source_selection(tid)
    if not selected['main']:
        raise BusinessError(409, '请先确认招标来源')
    result = {}
    for name in [selected['main'], *(s['file'] for s in selected['supplements'])]:
        path = artifact_store.work_dir(tid) / 'parse' / name / (name + '.md')
        if not path.is_file():
            raise BusinessError(409, '请先完成当前来源解析：' + name)
        result[name] = len(split_source_lines(path.read_bytes().decode('utf-8')))
    return result


def for_task(tid, kind, content, action_id=None):
    if kind == 'review':
        from .review import evidence_documents
        docs = list(evidence_documents(tid).values())
        sources = {d['name']: d['lines'] for d in docs}
        return prepare(content, sources, source_roles={d['name']:d['kind'] for d in docs})
    else:
        sources = analysis_sources(tid)
    result = prepare(content, sources)
    return result


def analysis_status(tid):
    from .. import artifact_store
    from .lot_analysis import DOCUMENTS
    issues = []
    try:
        sources = analysis_sources(tid)
        for name in DOCUMENTS:
            path = artifact_store.work_dir(tid) / 'analysis' / (name + '.md')
            if not path.is_file():
                issues.append(name + '尚未生成')
                continue
            try:
                content = path.read_text()
                from .source_evidence import validate_markdown
                validate_markdown(tid,content,'analysis',path='analysis/'+name+'.md')
                if for_task(tid,'analysis',content) != content:
                    issues.append(name + '最终MD未遵守表格在前、说明在后的标准')
            except BusinessError as error:
                issues.append(name + '：' + error.detail)
    except BusinessError as error:
        issues.append(error.detail)
    return {'ok':not issues, 'issues':issues}
