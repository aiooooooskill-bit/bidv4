"""One business operation per process; no server, model client or Agent loop."""
import asyncio,base64,importlib,inspect,json,os,re,sys,typing
from pathlib import Path
from pydantic import BaseModel,TypeAdapter,create_model,ConfigDict,Field
request=json.load(sys.stdin);os.environ['DATA_DIR']=request['data_root']
from app import db,artifact_store,runctx,task_stage
from app.file_lock import file_lock
from app.read_scope import read_scope
from app.services.errors import BusinessError,FileDownload,IncomingFile,Response
from app.services import page_flow, build_state, review
from app.tools import TOOLS
from app import document
from app.work_paths import normalize_work_path
ROUTES=json.loads((Path(__file__).parent/'app/services/routes.json').read_text())
TOOL_MAP={f.__name__:f for f in TOOLS}
SECTION_WRITES={'docx_section_create','edit_docx','docx_material_inject','docx_source_inject','docx_source_replace','docx_image_insert','docx_comment_add','docx_diagram_insert','docx_html_figure'}

def tool_model(name):
    f=TOOL_MAP[name];signature=inspect.signature(f);hints=typing.get_type_hints(f, include_extras=True)
    fields={k:(hints.get(k,str),... if p.default is inspect.Parameter.empty else p.default) for k,p in signature.parameters.items()}
    if name in SECTION_WRITES:
        fields['source_files']=(list[str],Field(default_factory=list,description='本次文本、表格或图示实际采用的来源原文件名（sources/内，不带路径）。仅浏览未采用的文件不填；公司库kb_资料、素材blk_文件和证据引用键禁止填写，按本节指引及注入自动登记；项目文件注入来源自动登记。'))
    return create_model(name,__config__=ConfigDict(extra='forbid'),**fields)

def schemas():
    result=[]
    for name,f in TOOL_MAP.items():
        schema=tool_model(name).model_json_schema()
        result.append({'name':name,'description':inspect.getdoc(f) or name,'parameters':schema})
    return result

def state(tid):
    task=page_flow.require_task(tid);d=page_flow.directory(tid);work=artifact_store.work_dir(tid)
    versions=page_flow.input_versions(tid)
    from app.services import lots, directory_update
    build=build_state.snapshot(tid,versions)
    return {'directory_update':directory_update.snapshot(tid,{s['path'] for s in build['body_sections']}), 'task':task_stage.enrich([task])[0],'lot':lots.info(tid),'lot_kind':lots.package_kind(tid),'lot_candidates':lots.candidates(tid),'lot_selection':lots.selection(tid),'files':page_flow.files(tid),'directory':d,'source_selection':page_flow.source_selection(tid),'body_files':[p.relative_to(work).as_posix() for p in work.joinpath('body').rglob('*.docx')], **build, 'bidder':__import__('app.services.bidder',fromlist=['status']).status(tid), 'review':review.snapshot(tid), 'input_versions':versions}

def tool_context():
    runctx.set_run(request.get('session_id',''),request.get('call_id',''),request.get('task_id'),request.get('read_id'))

async def dispatch():
    op=request['operation'];args=request.get('args',{})
    db.init_db()
    if op=='inherit_asset_reads':
        from app.services.asset_usage import inherit_reads
        inherit_reads(args['task_id'],args['session_id'],args['from_session_id'],args['section_paths'],args.get('seed',False));return {'ok':True}
    if op=='record_asset_read':
        from app.services.asset_usage import record_read
        record_read(args['task_id'],args['session_id'],args['asset']);return {'ok':True}
    if op=='schemas':return schemas()
    if op=='discard_directory_update':
        from app.services.directory_update import discard
        from app.services.edit_guard import require_idle
        require_idle(args['task_id'])
        with artifact_store.write_lock():
            discard(args['task_id'], args['version'])
        return state(args['task_id'])
    if op=='prepare_directory_update':
        from app.services.directory_update import prepare
        prepare(args['task_id'], args['version'])
        return state(args['task_id'])
    if op in ('outline_begin','outline_status'):
        from app.services import outline_contract
        tid=args['task_id']
        if op=='outline_begin':
            with artifact_store.write_lock():
                return outline_contract.begin(tid,args['action_id'])
        return outline_contract.status(tid,args['action_id'])
    if op=='routes':return ROUTES
    if op=='asset_access':
        from app.company_store import require_asset_path
        asset=require_asset_path(args['task_id'],args['path']);return {'ok':True,'asset':asset}
    if op=='bidder_snapshot':
        from app.services.bidder import snapshot_for_task
        return snapshot_for_task(args['task_id'])
    if op=='review_deliverables':return review.deliverables(args['task_id'])
    if op=='review_prepare':return review.prepare(args['task_id'])
    if op=='review_documents':return review.prepared_documents(args['task_id'])
    if op=='review_evidence_index':return list(review.evidence_documents(args['task_id']).values())
    if op=='review_save':
        from app.services.report_markdown import review_markdown
        from app.services.source_evidence import documents
        return review.save(args['task_id'],args['session_id'],review_markdown(args['content_md'],documents(args['task_id'],'review')))
    if op=='source_documents':
        from app.services.source_evidence import selected_documents
        return selected_documents(args['task_id'],args['session_id'])
    if op=='review_finish':return review.finish(args['task_id'],args['session_id'])
    if op=='report_markdown':
        from app.services.report_markdown import for_task
        return {'content':for_task(args['task_id'],args['kind'],args['content'],args.get('action_id'))}
    if op=='analysis_markdown_status':
        from app.services.report_markdown import analysis_status
        with read_scope():
            return analysis_status(args['task_id'])
    if op=='review_input':return review.set_input(args['task_id'],args['bids'])
    if op=='analysis_source_version':return page_flow.analysis_source_version(args['task_id'])
    if op=='lot_analysis_status':
        from app.services import lot_analysis
        with read_scope():
            return lot_analysis.status(args['task_id'])
    if op=='single_preparation_answers':
        from app.services.preparation_answers import receive
        receive(args['task_id'],args['questions'],args['batches'],args['session_id'])
        return {'ok':True}
    if op in ('lot_inputs_status','lot_inputs_require','lot_inputs_answer'):
        from app.services import lot_inputs
        if op=='lot_inputs_status':return lot_inputs.status(args['task_id'])
        if op=='lot_inputs_require':lot_inputs.require(args['task_id'])
        else:lot_inputs.answer(args['task_id'],args['action_id'],args['batches'])
        return {'ok':True}
    if op=='state':
        with read_scope():
            return state(args['task_id'])
    if op=='tasks':
        from app.services import lots
        with read_scope():
            return {'tasks':task_stage.enrich([task for task in db.list_tasks() if not lots.metadata(task['id'])])}
    if op=='lots_list':
        from app.services import lots
        return {'lots': lots.list_lots(args['task_id']), 'version': lots.snapshot_version(args['task_id']), 'selection': lots.selection(args['task_id']), 'candidates': lots.candidates(args['task_id'])}
    if op=='lots_select':
        from app.services import lots
        return lots.select(args['task_id'], args['labels'], args['version'], args['request_id'], args.get('options'))
    if op=='lots_confirm_none':
        from app.services import lots
        return lots.confirm_none(args['task_id'], args['version'])
    if op=='lots_refresh':
        from app.services import lots
        return lots.refresh(args['task_id'], args['child_id'], args['version'])
    if op=='archive_project':
        from app.services import lots
        return lots.archive_project(args['task_id'])
    if op=='create_task':
        import uuid
        tid='t_'+uuid.UUID(args['request_id']).hex;title=args['title'].strip()
        if not title:raise BusinessError(422,'任务名不能为空')
        with file_lock(artifact_store.task_dir(tid)):
            if artifact_store.archive_task_dir(tid).exists():raise BusinessError(409,'原项目已归档，请重新上传创建新项目')
            task=db.get_task(tid)
            if task and task['title']!=title:raise BusinessError(409,'同一上传请求对应的项目名称已变化')
            task=task or db.create_task(title,task_id=tid);artifact_store.ensure_task_skeleton(tid)
            return {'task':task_stage.enrich([task])[0]}
    if op=='archive_task':
        tid=args['task_id']
        with file_lock(artifact_store.task_dir(tid)):
            page_flow.require_task(tid)
            if not artifact_store.archive_task(tid):raise BusinessError(409,'项目目录归档未完成')
            db.delete_task(tid);return {'ok':True}
    if op=='prepare':
        tid=args['task_id'];page_flow.require_task(tid);name=args['file_name']
        if Path(name).name!=name or name.startswith('.'):raise BusinessError(422,'来源文件名非法')
        return document.prepare(artifact_store.sources_dir(tid)/name,artifact_store.work_dir(tid)/'parse'/name)
    if op=='ocr_finish':return document.finish(args['plan'],args['outputs'])
    if op=='ocr_page':return document.render_ocr_page(args['plan'],args['page'])
    if op=='outline_options':
        target = args['page_target']
        numbering = args['numbering']
        if target is not None and (type(target) is not int or not 1 <= target <= 1000):
            raise BusinessError(422, '目标篇幅须为1–1000页或不限篇幅')
        if numbering not in ('chapter', 'decimal', 'gov', 'none'):
            raise BusinessError(422, '编号方式无效')
        artifact_store._atomic_write(artifact_store.work_dir(args['task_id']) / 'outline/.generation-options.json', json.dumps({'page_target': target, 'numbering': numbering}))
        return {'ok': True}
    if op=='accept_section':
        tid=args['task_id']
        from app.services.edit_guard import require_idle
        require_idle(tid)
        section=next((s for s in build_state.sections(tid) if s['volume']==args['volume'] and s['title']==args['title']), None)
        if not section or not (artifact_store.work_dir(tid)/section['path']).is_file():
            raise BusinessError(422, '当前章节没有正文文件')
        build_state.record_section(tid, section['path'])
        return {'ok': True}
    if op=='record_preparation':
        build_state.record_preparation(args['task_id'], args['stage'], args.get('session_id'))
        return {'ok': True}
    if op=='check_preparation_write':
        build_state.check_preparation_write(args['task_id'], args['stage'], args['content'])
        return {'ok': True}
    if op=='sources':
        return page_flow.set_sources(args['task_id'],args['main_file'],args['supplements'])
    if op=='tool':
        tool_context()
        supplied = args.get('parameters', {})
        if args['name'] == 'edit_docx' and isinstance(supplied, dict) and isinstance(supplied.get('edits'), list):
            for index, edit in enumerate(supplied['edits']):
                if not isinstance(edit, dict):
                    continue
                action = edit.get('action')
                if not action:
                    raise ValueError(f'edits[{index}] 缺少 action：段落使用 insert_after、replace 或 delete；表格使用 replace 或 fill')
                if action == 'replace' and not edit.get('find'):
                    raise ValueError(f'edits[{index}] 的 replace 缺少 find；请先读取对应段落或单元格，并填写其中实际存在的原文')
                if action != 'insert_after' and edit.get('style') is not None:
                    raise ValueError(f'edits[{index}] 的 {action} 不支持 style；如需修改段落样式，请读取原文后插入指定样式的新段并核对删除原段')
                if action in ('insert_after', 'fill') and edit.get('find') is not None:
                    raise ValueError(f'edits[{index}] 的 {action} 不接受 find；删除 find 后再提交')
                if action == 'fill' and not edit.get('text'):
                    raise ValueError(f'edits[{index}] 的 fill 只用于写入空单元格且 text 不能为空；替换现有文字请使用 replace 和真实 find')
        parameters = tool_model(args['name']).model_validate(args.get('parameters', {}), strict=True).model_dump()
        from app.services import source_usage
        consumed_sources = source_usage.capture(request['task_id'], parameters.pop('source_files')) if args['name'] in SECTION_WRITES else []
        if args['name'] in ('docx_source_inject', 'docx_source_replace', 'docx_image_insert'):
            if args['name'] in ('docx_source_inject', 'docx_source_replace'):
                from app.services import source_insertions
                item = next((item for item in source_insertions.items(request['task_id'], parameters['dest'])
                             if item['id'] == parameters['item_id']), None)
                if item is None:
                    raise ValueError('当前台账插入项不存在，请刷新指引')
                raw = item['source']
            else:
                raw = parameters.get('image', '')
            if raw and (args['name'] in ('docx_source_inject', 'docx_source_replace') or raw.startswith('sources/')):
                consumed_sources += source_usage.capture(request['task_id'], [raw.replace('\\', '/').rsplit('/', 1)[-1]])
        writes_section = args['name'] in SECTION_WRITES
        if writes_section:
            key = 'path' if 'path' in parameters else 'dest'
            parameters[key] = normalize_work_path(parameters.get(key, ''))
        elif args['name'] == 'validate_body':
            parameters['section'] = normalize_work_path(parameters.get('section', 'body'))
        section_path = parameters.get('path', parameters.get('dest', '')) if writes_section else ''
        revalidation = None
        if args['name'] == 'validate_body' and parameters['section'].endswith('.docx'):
            from app.services import section_revalidation
            revalidation = section_revalidation.capture(request['task_id'], request.get('session_id', ''), parameters['section'])
        if writes_section:
            from app.services.section_write import execute
            result = execute(request['task_id'], section_path, request.get('session_id'), consumed_sources,
                             args['name']=='docx_section_create', lambda: TOOL_MAP[args['name']](**parameters), args['name'])
        else:
            result = TOOL_MAP[args['name']](**parameters)
        if args['name'] == 'validate_body' and parameters['section'] == 'body/写作指引.md' and str(result).startswith('[校验通过]'):
            build_state.record_preparation(request['task_id'], 'guide', request.get('session_id'))
            result += '\n[写作指引已记录] 当前依据已保存，可以继续整理承诺清单。'
        if args['name'] == 'validate_body' and parameters['section'].endswith('.docx'):
            section = parameters['section']
            if str(result).startswith('[校验通过]'):
                if section_revalidation.accept(request['task_id'], request.get('session_id', ''), section, revalidation):
                    result += '\n[核验保留] 当前明确修订范围内已登记本次依据；原DOCX字节保持不变。'
                if revalidation:
                    obligations = build_state.section_deliverables(request['task_id']).get(section, {})
                    if obligations:
                        result += '\n[原文交付项] ' + '、'.join(f'{key}「{item["title"]}」' for key, item in obligations.items())
            elif str(result).startswith(('[校验未通过]', '[校验失败]')):
                if section_revalidation.reject(request['task_id'], request.get('session_id', ''), section, revalidation):
                    result += '\n[已退回待校验] 本轮复核未通过，原DOCX与旧合稿文件保留。'
        return result
    if op=='checks':
        tool_context();s=state(request['task_id']);return {'pipeline':TOOL_MAP['check_pipeline_state'](),'body':TOOL_MAP['validate_body'](section='body'),'has_body':bool(s['body_files']),'input_version':s['input_versions']['revise']}
    if op=='export':
        tool_context()
        current=build_state.snapshot(request['task_id'])
        blocked={section['volume'] for section in current['body_sections'] if not section.get('generated_checklist') and section['status'] in ('missing','draft')}
        if current['orphan_body_files']:blocked.update(v['name'] for v in current['volume_states'])
        if blocked:
            details = [v['name'] + '：' + '；'.join(v['blockers']) for v in current['volume_states'] if v['name'] in blocked and v['blockers']]
            raise BusinessError(422,'以下整册未完成生成或发布：'+'、'.join(sorted(blocked))+'；请先补齐、归集并校验已有正文，旧发布成果保留' + ('\n' + '\n'.join(details) if details else ''))
        result=TOOL_MAP['docx_assemble_volume']()
        if result.startswith(('[失败]','[错误]','[合册失败]')) or '未生成' in result:raise BusinessError(422,result)
        missing = [v['name'] + ('：' + '；'.join(v['blockers']) if v['blockers'] else '')
                   for v in build_state.snapshot(request['task_id'])['volume_states'] if v['status'] != 'ready']
        if missing:
            raise BusinessError(422, '以下整册未完成生成或发布：' + '、'.join(missing))
        return {'result':result}
    if op=='dispatch_context':
        from app import dispatch_enrich
        return dispatch_enrich.body_dispatch(args.get('description',''),request['task_id'],args.get('section_path'),args.get('operation'))
    if op=='template_replacement_inputs':
        from app.services import source_insertions
        from app.tools.docx_ops import original_usage
        from docx import Document
        path=args['path']
        target=artifact_store.work_dir(request['task_id'])/path
        return {'items':source_insertions.items(request['task_id'],path),
                'original_keys':list(original_usage(Document(str(target))))}
    if op=='body_writer_inputs':
        from app.services import lot_inputs, lots
        tid = args['task_id']
        versions = page_flow.input_versions(tid)
        snapshot = build_state.snapshot(tid, versions)
        dependencies = lot_inputs.section_dependencies(tid)
        return {'sections': snapshot['body_sections'], 'preparation': snapshot['build_preparation'],
                'basis': [versions['guide'], versions['promises']], 'dependencies': dependencies}
    if op=='render_pending':
        from app import render_queue
        return {'requests':render_queue.pending()}
    if op=='render_fulfill':
        from app import render_queue
        data=Path(args['file']).read_bytes() if args.get('file') else None
        if not render_queue.fulfill(args['request_id'],data):raise BusinessError(404,'插图请求已结束')
        return {'ok':True}
    if op=='kb_prepare':
        from app.knowledge import store
        item=db.kb_get_item(args['id'])
        if not item:raise BusinessError(404,'资料不存在')
        result=document.prepare(store.kb_files_dir()/item['file_name'],store.kb_parse_dir(item['file_name']))
        return {**result,'file_name':item['file_name']}
    if op=='kb_prompt':
        from app.knowledge import store,extract
        item=db.kb_get_item(args['id']);md=store.kb_parse_paths(item['file_name'])[0].read_text()
        return {'system':extract.EXTRACT_SYSTEM,'prompt':extract.build_extract_prompt(item['file_name'],md)}
    if op=='kb_parsed':
        from app.knowledge.ingest import parsed
        parsed(args['id']);return {'ok':True}
    if op=='kb_images':
        from app.knowledge.ingest import prepare_images
        return prepare_images(args['id'])
    if op=='kb_finish':
        from app.knowledge.ingest import finish
        return finish(args['id'],args['metadata'])
    if op=='kb_fail':
        from app.knowledge.ingest import fail
        fail(args['id'],args['stage'],args['error']);return {'ok':True}
    if op=='kb_recover':
        item=db.kb_get_item(args['id'])
        if item and (item['parse_status'] in ('pending','parsing') or item['extract_status']=='running'):
            from app.knowledge.ingest import fail
            fail(args['id'],'extract' if item['parse_status']=='ready' else 'parse','资料处理已中断，请重试')
        return {'ok':True}
    if op=='route':
        path=args['path'];method=args['method']
        for route in ROUTES:
            keys=re.findall(r'\{(\w+)\}',route['path']);match=re.fullmatch(re.sub(r'\{\w+\}',r'([^/]+)',route['path']),path)
            if route['method']!=method or not match:continue
            from urllib.parse import unquote
            params={**args.get('query',{}),**dict(zip(keys,map(unquote,match.groups())))}
            module=importlib.import_module('app.services.'+route['module']);f=getattr(module,route['function']);hints=typing.get_type_hints(f, include_extras=True);kw={}
            for name,param in inspect.signature(f).parameters.items():
                annotation=hints.get(name,str)
                if annotation is IncomingFile:
                    if not args.get('upload'):raise BusinessError(422,'未提供文件')
                    kw[name]=IncomingFile(**args['upload'])
                elif name=='body':kw[name]=TypeAdapter(annotation).validate_python(args.get('body',{}))
                elif name in params:kw[name]=TypeAdapter(annotation).validate_python(params[name])
                elif param.default is inspect.Parameter.empty:raise BusinessError(422,'缺少参数：'+name)
            try:
                value=f(**kw);return await value if inspect.isawaitable(value) else value
            finally:
                for value in kw.values():
                    if isinstance(value,IncomingFile):await value.close()
        raise BusinessError(404,'操作不存在')
    raise BusinessError(404,'操作不存在')

def encode(value):
    if isinstance(value,BaseModel):return value.model_dump()
    if isinstance(value,FileDownload):return {'file_path':value.path,'file_name':value.filename,'media_type':value.media_type}
    if isinstance(value,Response):return {'bytes':base64.b64encode(value.content).decode(),'media_type':value.media_type}
    if isinstance(value,Path):return str(value)
    raise TypeError(type(value).__name__)
try:
    value=asyncio.run(dispatch());print(json.dumps({'result':value},ensure_ascii=False,default=encode))
except Exception as error:
    from pydantic import ValidationError
    print(json.dumps({'error':str(error),'status':error.status_code if isinstance(error,BusinessError) else 422 if isinstance(error,(ValueError,ValidationError)) else 500},ensure_ascii=False));sys.exit(1)
