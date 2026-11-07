import {analysisDocuments,currentAnalysisDocument} from './analysis-topics.mjs';
import {readFile} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import {createUserMessage} from '@deepseek-ai/dsh-llm';
import {basename,join,resolve} from 'node:path';
import {business,dataRoot,root,BusinessError} from './business.mjs';
import {taskForAgent,pendingForAction} from './conversations.mjs';
import {normalizeWorkPath} from './work-paths.mjs';
import {bodyAssignment} from './body-assignments.mjs';
import {analysisHash,evidenceSources,evidenceSourceNames,evidenceSource,evidenceVersion,recordEvidenceVersion,evidenceReads,recordEvidenceReads,sourceLines,sourceReadGaps} from './analysis-evidence.mjs';

const planningFiles={'body/写作指引.md':'guide','body/关键事实与承诺.md':'promises'};
export const chapterTools=new Set(['docx_section_create','edit_docx','docx_material_inject','docx_source_inject','docx_image_insert','docx_comment_add','docx_diagram_insert','docx_html_figure']);
const lotTools=new Set(['lot_analysis_context','write_lot_analysis','lot_input_context','plan_lot_inputs']);
const mutations=new Set([...chapterTools,'write_lot_analysis','write_analysis','plan_lot_inputs','save_review_report','docx_section_repartition','docx_format_rule','write','edit','build_preparation','validate_body','docx_assemble_volume','publish_artifact','assemble_tender']);

// Use the official around-dispatch hook so parent, child and plain file tools
// share one policy. Serialize mutations through their completion per project.
export function installExecutionGuard(ctx,{structureWritten,analysisWritten}={}){
 const pending=new Map();
 const reviewReads=new Map();
 const seed=ctx.on('agent/pre-step',async({agent,signal,step},next)=>{
  const {parentSession,origin}=agent.session.header,cwd=ctx.workingDirectory.get(agent.session);
  if(step===1&&origin==='subagent'&&parentSession){
   const tid=taskForAgent(agent)??basename(cwd??'');
   if(taskForAgent(agent)||resolve(cwd??'')===resolve(join(dataRoot,'workspace',tid))){
      let record;try{record=JSON.parse(await readFile(join(dataRoot,'actions',tid,'latest.json'),'utf8'))}catch(error){if(error.code!=='ENOENT')throw error}
    if(['body','revise','build','guide','promises'].includes(record?.kind))await business(ctx,'inherit_asset_reads',{task_id:tid,session_id:agent.session.id,from_session_id:parentSession,seed:true},{signal});
   }
  }
  return next();
 },{global:true});
 const guard=ctx.on('tools/execute',async(exec,next)=>{
  // Workflow questions must return a pending result so the project page can
  // own the answer and resume the same stage. A model may otherwise request
  // an indefinite native-dialog wait, leaving the page unable to answer.
  if(exec.agent&&exec.name==='ask_user_question'&&taskForAgent(exec.agent)){
   if(!Array.isArray(exec.arguments.questions))throw new BusinessError(422,'questions必须是原生对象数组，不能是JSON字符串；例如 {"questions":[{"id":"实际待答id","question":"具体问题"}]}。保留实际问题与id，仅修正参数类型。');
   const tid=taskForAgent(exec.agent);let scoped=false;
   try{await readFile(join(dataRoot,'workspace',tid,'_meta/lot.json'));scoped=true}catch(error){if(error.code!=='ENOENT')throw error}
   let record;try{record=JSON.parse(await readFile(join(dataRoot,'actions',tid,'latest.json'),'utf8'))}catch(error){if(error.code!=='ENOENT')throw error}
   if(record?.end_seq==null&&!record?.stopped_at&&record?.session_id===exec.agent.session.id&&pendingForAction(exec.agent,record,ctx.sessionProjections.snapshot(exec.agent.session,['userQuestions']).values.userQuestions??{}).length)throw new BusinessError(409,'本轮已经存在待答问题，请立即结束本轮等待页面答复，不重复提问');
   if(scoped&&['build','body','promises'].includes(record?.kind)){
    const inputs=await business(ctx,'lot_inputs_status',{task_id:tid},{signal:exec.signal});
    if(!inputs.ok&&!inputs.pending.length)throw new BusinessError(409,inputs.error+'；输入清单尚未成功登记，不能绕过plan_lot_inputs直接提问');
    if(inputs.pending.length){const ids=exec.arguments.questions.map(q=>q?.id);if(ids.length!==inputs.pending.length||new Set(ids).size!==ids.length||inputs.pending.some(f=>!ids.includes(f.id)))throw new BusinessError(409,'请使用本包输入清单pending中的真实id一次提问全部待确认事项；页面答复将按id落盘')}
   }
   exec.arguments={...exec.arguments,timeout:1};
   const result=await next();
   return {...result,additionalContexts:[...(result.additionalContexts??[]),createUserMessage({source:{kind:'ooo-bidpliot-question-wait'},content:[{type:'text',text:'本业务的当前问题已交由页面收集答复。本轮没有可以继续的独立写作工作：请立即结束本轮等待答复，不重复提问、不写入、不派发；页面会在原会话恢复。'}]})]};
  }
  if(!exec.agent||(!mutations.has(exec.name)&&!lotTools.has(exec.name)&&!['select_evidence','write_analysis','task','skill','read','read_image','glob','grep'].includes(exec.name))||(exec.name==='docx_format_rule'&&(!exec.arguments.target||exec.arguments.target==='read'))||(exec.name==='build_preparation'&&(!exec.arguments.stage||exec.arguments.stage==='read')))return next();
  const actualCwd=ctx.workingDirectory.get(exec.agent.session),tid=taskForAgent(exec.agent)??basename(actualCwd),cwd=join(dataRoot,'workspace',tid);
  if(!taskForAgent(exec.agent)&&resolve(actualCwd)!==resolve(cwd))return next();
  let scoped=false;try{await readFile(join(cwd,'_meta/lot.json'));scoped=true}catch(error){if(error.code!=='ENOENT')throw error}
  const needsWritingStage=chapterTools.has(exec.name)||['docx_section_repartition','docx_assemble_volume'].includes(exec.name)||(exec.name==='validate_body'&&(exec.arguments.section==='body'||exec.arguments.section?.endsWith('.docx')));
  const stageRequired='正文写入和本轮校验须先用ooo_bidpliot_run启动对应阶段；只读核验使用revise并显式read_only=true，不能用零散工具代替本轮权限与完成记账';
  const directoryPublish=exec.name==='assemble_tender'||(exec.name==='publish_artifact'&&exec.arguments.contract==='tender.directory/tender-response-docs@1');
  if(['read','read_image','glob','grep'].includes(exec.name)){
   const raw=exec.arguments.file_path??exec.arguments.path??cwd;
   const target=await ctx.fs.resolve(raw,{cwd:actualCwd});
   const within=(path,folder)=>path===folder||path.startsWith(folder+'/');
   const allowed=await Promise.all([cwd,join(root,'business/python/app/skills'),join(dataRoot,'workspace/knowledge'),join(dataRoot,'workspace/materials'),join(dataRoot,'templates')].map(async folder=>(await ctx.fs.resolve(folder,{cwd:actualCwd})).targetKey));
   const pattern=exec.arguments.pattern;
   if(!allowed.some(folder=>within(target.targetKey,folder))||typeof pattern==='string'&&pattern.split(/[\\/]/).includes('..'))throw new BusinessError(409,'当前项目不可读取其他项目文件；请使用本轮上下文提供的路径');
  }
  let record;try{record=JSON.parse(await readFile(join(dataRoot,'actions',tid,'latest.json'),'utf8'))}catch(e){if(e.code==='ENOENT'){if(lotTools.has(exec.name))throw new BusinessError(409,'请先启动本包对应阶段');if(directoryPublish)throw new BusinessError(409,'请先启动目录阶段并完成本轮分类与结构检查');if(needsWritingStage)throw new BusinessError(409,stageRequired);return next()}throw e}
  if(exec.name==='skill'&&['discover','analyse'].includes(record.kind)&&!['document-parse','tender-analysis'].includes(exec.arguments.name))throw new BusinessError(409,'当前唯一动作是解读，不能因已有成果转入制作或审核；请加载tender-analysis并完成本轮指定解读文件');
  if(mutations.has(exec.name)||exec.name==='task'){
   const owner=ctx.agents.get(record.session_id);
   const pending=owner?pendingForAction(owner,record,ctx.sessionProjections.snapshot(owner.session,['userQuestions']).values.userQuestions??{}):[];
   if(pending.length)throw new BusinessError(409,'已有待答问题，请结束本轮并等待用户答复，不要继续写入或派发');
  }
  if(mutations.has(exec.name)){
   if(scoped){const state=await business(ctx,'state',{task_id:tid},{signal:exec.signal});if(!state.lot?.current)throw new BusinessError(409,'共享招标原文或解读已变化，本标项停止写入')}
  }
  if(lotTools.has(exec.name)&&(!scoped||record.session_id!==exec.agent.session.id||record.end_seq!=null||record.stopped_at||record.read_only))throw new BusinessError(409,'本包受控工具仅供当前对应阶段的主线程使用');
  if(['lot_input_context','plan_lot_inputs'].includes(exec.name)&&!['build','body','promises'].includes(record.kind))throw new BusinessError(409,'本包输入登记只允许在制作阶段使用');
  if(exec.name==='select_evidence'){
   if(['discover','analyse'].includes(record.kind)){
    const gaps=await sourceReadGaps(tid,record.action_id);
    if(gaps.length)throw new BusinessError(409,'取证尚未开放；请先read_source补齐本轮实际未读范围，再选择依据：'+JSON.stringify(gaps));
   }
   return next();
  }
  if(['lot_analysis_context','write_lot_analysis','write_analysis'].includes(exec.name)){
   if(!['discover','analyse'].includes(record.kind)||exec.name!=='write_analysis'&&record.kind!=='analyse')throw new BusinessError(409,'本包原文成文只允许在解读阶段使用');
   if(exec.name==='lot_analysis_context')return next();
   if(exec.name==='write_analysis'&&scoped)throw new BusinessError(409,'多包子项目请使用write_lot_analysis');
   if(record.kind==='analyse'&&exec.arguments.document!==currentAnalysisDocument(record))throw new BusinessError(409,'本轮当前只允许保存'+currentAnalysisDocument(record)+'；其他主题由程序逐份调度');
   const previous=pending.get(tid)??Promise.resolve(),done=Promise.withResolvers();pending.set(tid,done.promise);await previous;
   try{
    const sources=await evidenceSources(tid),seen=await evidenceReads(tid,record.action_id);
    if(!sources||seen.invalid||!Object.keys(sources).every(n=>JSON.stringify(sources[n])===JSON.stringify(seen.sources[n])))throw new BusinessError(409,'请先读取本轮全部解析稿和反查上下文，再选择原文成文');
    const gaps=await sourceReadGaps(tid,record.action_id);
    if(gaps.length)throw new BusinessError(409,'本动作尚未读完当前已选解析全文，不能用局部概况替代完整解读。请按下列实际缺口连续分段read；后续主题复用本轮原文，不重复全文读取：'+JSON.stringify(gaps));
    const result=await next();
    if(!result?.isError){const name=exec.arguments.document+'.md',path=join(cwd,'work/analysis',name),after=await evidenceSources(tid);await recordEvidenceVersion(tid,name,JSON.stringify(sources)===JSON.stringify(after)?{analysis_hash:await analysisHash(path),sources}:null);if(name==='structure.md'&&structureWritten)await structureWritten(exec.agent);if(record.kind==='analyse'&&analysisWritten&&JSON.stringify(sources)===JSON.stringify(after))await analysisWritten(exec.agent);}
    return result;
   }finally{done.resolve();if(pending.get(tid)===done.promise)pending.delete(tid)}
  }
  if(exec.name==='task'){if(record.read_only&&exec.arguments.subagent_type!=='tender-body-writer')throw new BusinessError(409,'只读核验只能派发正文读取校验，不能启动其他写作角色');if(scoped&&exec.arguments.subagent_type==='tender-body-writer'&&!record.read_only)await business(ctx,'lot_inputs_require',{task_id:tid},{signal:exec.signal});return next()}
  if(directoryPublish&&record.kind!=='outline')throw new BusinessError(409,'目录发布只允许在本轮目录阶段完成检查后执行');
  if(['discover','analyse'].includes(record.kind)&&record.session_id===exec.agent.session.id&&record.end_seq==null&&!record.stopped_at&&['read','read_image','grep'].includes(exec.name)){
   const names=await evidenceSourceNames(tid);
   if(names){
    const work=await ctx.fs.resolve(join(cwd,'work'),{cwd});
    const taskRoot=await ctx.fs.resolve(cwd,{cwd});
    const raw=exec.arguments.file_path??exec.arguments.path??cwd;
    const target=(await ctx.fs.resolve(raw,{cwd})).targetKey;
    if(exec.name==='read'&&!record.instruction?.trim()&&analysisDocuments.some(name=>target===join(work.targetKey,'analysis',name+'.md'))){
     const text=await readFile(target,'utf8');
     if(!/^\s*<!--[^\n]*修订=用户/.test(text)){
      let binding;try{binding=JSON.parse(await readFile(join(cwd,'_meta/evidence-bindings.json'),'utf8'))['analysis/'+basename(target)]}catch(error){if(error.code!=='ENOENT')throw error}
      if(binding?.action_id!==record.action_id||binding.hash!==await analysisHash(target))throw new BusinessError(409,'本轮为完整解读，旧机器解读稿不作为生成输入。请按当前主题规范和read_source原文生成；真实人工修订及本轮已保存的现行文件可以读取。');
     }
    }
    const within=(path,folder)=>path===folder||path.startsWith(folder+'/');
    const scans=join(work.targetKey,'context','mandatory-scan');
    const searchScans=exec.name==='grep'&&(within(scans,target)||within(target,scans));
    const readScan=exec.name==='read'&&within(target,scans);
    if(searchScans||readScan&&target!==join(scans,record.action_id+'.md'))throw new BusinessError(409,'不能检索反查历史目录或读取其他轮次反查文件。请直接read本轮准确路径：work/context/mandatory-scan/'+record.action_id+'.md；offset从1开始，按返回的实际行数分段读取。此前轮次的路径不是本轮依据。');
    const relevant=names.filter(name=>{
     const folder=join(work.targetKey,'parse',name),source=join(taskRoot.targetKey,'sources',name);
     return readScan||within(target,folder)||target===source||(exec.name==='grep'&&(within(folder,target)||within(source,target)));
    });
    if(relevant.length){
     const previous=pending.get(tid)??Promise.resolve(),done=Promise.withResolvers();pending.set(tid,done.promise);await previous;
     try{
      exec.signal.throwIfAborted();
      const before=Object.fromEntries(await Promise.all(relevant.map(async name=>[name,await evidenceSource(tid,name)])));
     const scanBefore=readScan?await business(ctx,'analysis_scan_status',{task_id:tid,action_id:record.action_id},{signal:exec.signal}):null;
      const result=await next();
      if(!result?.isError){
       const after=Object.fromEntries(await Promise.all(relevant.map(async name=>[name,await evidenceSource(tid,name)])));
       const scanAfter=readScan?await business(ctx,'analysis_scan_status',{task_id:tid,action_id:record.action_id},{signal:exec.signal}):null;
       const seen=await evidenceReads(tid,record.action_id);
       if(readScan&&(!scanBefore?.ok||!scanAfter?.ok||target!==join(scans,record.action_id+'.md')||(await ctx.fs.resolve(scanBefore.scan_path,{cwd})).targetKey!==target||(await ctx.fs.resolve(scanAfter.scan_path,{cwd})).targetKey!==target))seen.invalid=true;
       for(const name of relevant){
        if(!before[name]||JSON.stringify(before[name])!==JSON.stringify(after[name])||(seen.sources[name]&&JSON.stringify(seen.sources[name])!==JSON.stringify(before[name])))seen.invalid=true;
        else seen.sources[name]=before[name];
        const parsed=join(cwd,'work/parse',name,name+'.md');
        if(exec.name==='read'&&result.meta?.path&&(await ctx.fs.resolve(parsed,{cwd})).targetKey===target&&(await ctx.fs.resolve(result.meta.path,{cwd})).targetKey===target){
         const lines=sourceLines(await readFile(parsed,'utf8')),numbers=new Set(seen.coverage?.[name]??[]);
         for(const line of result.meta.lines??[])if(Number.isInteger(line.number)&&line.number>0&&line.text===lines[line.number-1])numbers.add(line.number);
         (seen.coverage??={})[name]=[...numbers].sort((a,b)=>a-b);
        }
       }
       await recordEvidenceReads(tid,record.action_id,seen);
       if(exec.name==='read'&&Object.keys(seen.coverage??{}).length&&await evidenceSources(tid)){
        const missing=await sourceReadGaps(tid,record.action_id);
        return {...result,content:[...result.content,{type:'text',text:missing.length?'本轮读取进度：取证与成文工具将在以下实际未读区段补齐后开放。按source、offset和limit连续分段read_source，不重复已读部分：'+JSON.stringify(missing):'本轮读取进度：全部已选解析稿已完整返回。本主题可开始选择依据并成文；后续主题直接复用本动作原文。'}]};
       }
      }
      return result;
     }finally{done.resolve();if(pending.get(tid)===done.promise)pending.delete(tid)}
    }
   }
  }
  if(['discover','analyse'].includes(record.kind)&&record.session_id===exec.agent.session.id&&record.end_seq==null&&!record.stopped_at&&['write','edit'].includes(exec.name)){
   const target=await ctx.fs.resolve(exec.arguments.file_path,{cwd});
   const work=await ctx.fs.resolve(join(cwd,'work'),{cwd});
   const taskRoot=await ctx.fs.resolve(cwd,{cwd}),data=await ctx.fs.resolve(dataRoot,{cwd});
   const protectedPaths=[join(taskRoot.targetKey,'sources'),join(work.targetKey,'parse'),join(work.targetKey,'context','mandatory-scan'),join(data.targetKey,'evidence-versions'),join(data.targetKey,'evidence-read-versions'),join(data.targetKey,'actions'),join(taskRoot.targetKey,'_meta')];
   if(protectedPaths.some(path=>target.targetKey===path||target.targetKey.startsWith(path+'/')))throw new BusinessError(409,'原件、解析稿与程序生成的依据或反查记录不可由普通文件工具修改');
   if(scoped)throw new BusinessError(409,'本包解读只允许通过write_lot_analysis选择原文成文，不能使用普通文件工具写入事实或内部记录');
   const name=basename(target.targetKey);
   if(record.kind==='discover'&&target.targetKey!==join(work.targetKey,'analysis/structure.md'))throw new BusinessError(409,'选包前只允许写项目结构识别，等待用户确认后再解读');
   if(target.targetKey===join(work.targetKey,'analysis',name)&&['structure.md','requirements-submission.md','requirements-business.md','requirements-qualification.md','evaluation.md','requirements-format.md','disqualification.md','clarifications.md'].includes(name)){
    throw new BusinessError(409,'解读请先select_evidence选择完整条款，再用write_analysis保存业务表格与精确依据，不能用普通write/edit');
   }
  }
  if(record.kind==='outline'){
   if(record.stopped_at||record.session_id!==exec.agent.session.id)throw new BusinessError(409,'当前目录执行已变化或停止');
   if(['write','edit'].includes(exec.name)){
    const target=await ctx.fs.resolve(exec.arguments.file_path,{cwd:actualCwd});
    if(target.targetKey!==join(cwd,'work/outline/tender-response-docs.md'))throw new BusinessError(409,'目录阶段只允许写入本轮目录工作稿');
   }else if(mutations.has(exec.name)&&!['assemble_tender','publish_artifact','update_task_progress'].includes(exec.name))throw new BusinessError(409,'目录阶段不能修改正文或制作准备');
   return next();
  }
  if(exec.name==='save_review_report'&&record.kind!=='review')throw new BusinessError(409,'请先启动本轮审查');
  if(record.kind==='review'){
   let owner=exec.agent;
   while(owner.session.id!==record.session_id&&owner.session.header.origin==='subagent'&&owner.session.header.parentSession){owner=ctx.agents.get(owner.session.header.parentSession);if(!owner)break}
   if(record.stopped_at||owner?.session.id!==record.session_id)throw new BusinessError(409,'当前审查已变化或停止');
   if(exec.name==='save_review_report'){
    if(exec.agent.session.id!==record.session_id)throw new BusinessError(409,'本轮审查要点由主执行维护');
    const docs=await business(ctx,'review_evidence_index',{task_id:tid},{signal:exec.signal});
    const read=reviewReads.get(record.action_id)??new Set();
    const missing=docs.filter(d=>!d.evidence_type&&!read.has(d.path));
    if(missing.length)throw new BusinessError(409,'本轮审查尚未读取当前文件，请先调用prepare_review_documents并按返回路径读取实际内容，不能用历史结论代替：'+missing.map(d=>d.name).join('、'));
   }else if(['write','edit'].includes(exec.name))throw new BusinessError(409,'本轮审查仅使用save_review_report提交内容，报告路径由程序绑定，不能使用write/edit');
   else if(!['read','read_image','glob','grep'].includes(exec.name))throw new BusinessError(409,'审查不能修改制作成果');
   const result=await next();
   if(exec.name==='read'&&!result?.isError){
    const target=await ctx.fs.resolve(exec.arguments.file_path,{cwd:actualCwd});
    const docs=await business(ctx,'review_evidence_index',{task_id:tid},{signal:exec.signal});
    const doc=docs.find(d=>resolve(d.path)===resolve(target.displayPath));
    if(doc){const seen=reviewReads.get(record.action_id)??new Set();seen.add(doc.path);reviewReads.set(record.action_id,seen);if(reviewReads.size>64)reviewReads.delete(reviewReads.keys().next().value)}
   }
   return result;
  }
  if(!['body','revise','build','guide','promises'].includes(record.kind)){if(needsWritingStage)throw new BusinessError(409,stageRequired);return next()}
  let agent=exec.agent;
  while(agent.session.id!==record.session_id&&agent.session.header.origin==='subagent'&&agent.session.header.parentSession){agent=ctx.agents.get(agent.session.header.parentSession);if(!agent)break}
  if(['read','read_image','glob','grep'].includes(exec.name)){
   const raw=exec.arguments.file_path??exec.arguments.path??cwd;
   const target=await ctx.fs.resolve(raw,{cwd:actualCwd});
   const access=await business(ctx,'asset_access',{task_id:tid,path:target.targetKey},{signal:exec.signal});
   const result=await next();
   if(access.asset&&!result?.isError)await business(ctx,'record_asset_read',{task_id:tid,session_id:exec.agent.session.id,asset:access.asset},{signal:exec.signal});
   if(['read','read_image'].includes(exec.name)&&access.source&&!result?.isError)await business(ctx,'record_source_read',{task_id:tid,session_id:exec.agent.session.id,source:access.source},{signal:exec.signal});
   return result;
  }
  if(!agent||agent.session.id!==record.session_id||record.stopped_at)throw new BusinessError(409,'当前制作执行已变化或停止，未写入文件');
  if(record.preparation_error)throw new BusinessError(409,record.preparation_error);
  const child=exec.agent.session.id!==record.session_id;
  const assigned=child?await bodyAssignment(tid,exec.agent.session.id):null;
  if(child&&(!assigned||assigned.status!=='active'||assigned.action_id!==record.action_id||assigned.parent_id!==record.session_id))throw new BusinessError(409,'写手没有本轮有效章节分配，未写入文件；请由主线程重新明确派发');
  if(child&&!chapterTools.has(exec.name)&&!(exec.name==='validate_body'&&exec.arguments.section?.endsWith('.docx')))throw new BusinessError(409,'正文写手只处理已分配章节，不能修改共享准备、全局校验或合册');
  const previous=pending.get(tid)??Promise.resolve(),done=Promise.withResolvers();pending.set(tid,done.promise);
  await previous;
  try{
   exec.signal.throwIfAborted();
   const latest=JSON.parse(await readFile(join(dataRoot,'actions',tid,'latest.json'),'utf8'));
   if(latest.action_id!==record.action_id||latest.session_id!==record.session_id||latest.stopped_at)throw new BusinessError(409,'等待写入期间制作执行已变化或停止，未写入文件');
   if(latest.read_only&&exec.name!=='validate_body')throw new BusinessError(409,'本轮为只读核验，不能写入正文、共享准备或合册；原稿保留');
   const state=await business(ctx,'state',{task_id:tid},{signal:exec.signal});
   if(!state.bidder?.confirmed||state.bidder.stale)throw new BusinessError(409,'投标主体信息尚未确认或已变化，请停止后重新核对制作信息');
   const prepared=state.build_preparation.guide==='ready'&&state.build_preparation.promises==='ready';
   if(scoped&&(chapterTools.has(exec.name)||['docx_section_repartition','docx_assemble_volume'].includes(exec.name)||(exec.name==='validate_body'&&exec.arguments.section==='body'))&&!latest.read_only)await business(ctx,'lot_inputs_require',{task_id:tid},{signal:exec.signal});
   let preparationStage,guideBefore;
   if(['lot_input_context','plan_lot_inputs'].includes(exec.name)){
    if(child||!['build','body','promises'].includes(record.kind)||state.build_preparation.guide!=='ready')throw new BusinessError(409,'请由当前制作主线程先完成写作指引，再按实际模板登记本包输入');
   }else if(exec.name==='docx_format_rule'){
    if(exec.agent!==agent||!['guide','build'].includes(record.kind))throw new BusinessError(409,'项目格式规则仅由写作指引或完整制作的主线程核对招标依据后设置');
   }else if(exec.name==='docx_section_repartition'){
    if(record.kind!=='build'||exec.agent!==agent||!prepared)throw new BusinessError(409,'既有正文归集仅由完整制作的主线程在准备就绪后执行');
    const path=normalizeWorkPath(exec.arguments.path);
    if(!path.startsWith('body/')||!path.endsWith('.docx'))throw new BusinessError(422,'章节路径须为 body/ 开头、.docx 结尾的完整路径');
    if(!state.body_sections.some(s=>s.path===path&&state.body_files.includes(path)))throw new BusinessError(409,'归集来源须为本任务当前目录的已有正文');
   }else if(chapterTools.has(exec.name)||(exec.name==='validate_body'&&exec.arguments.section?.endsWith('.docx'))){
    if(!['body','revise','build'].includes(record.kind)||!prepared)throw new BusinessError(409,'请先完成并校验写作指引和关键事实与承诺，尚未写入章节');
    if(record.kind==='revise'&&exec.name==='docx_section_create')throw new BusinessError(409,'局部修订阶段不能创建或重建正文；现稿保留，请读取现稿定向修订。重新生成应另行使用正文生成阶段，不能为清理批注重建文件');
    const field=exec.name==='validate_body'?'section':['docx_section_create','edit_docx','docx_comment_add'].includes(exec.name)?'path':'dest';
    const raw=exec.arguments[field];
    if(typeof raw!=='string'||!raw.trim())throw new BusinessError(422,exec.name+' 缺少 '+field+'；请逐字使用本次待写清单中的完整 body/*.docx 章节路径');
    const relative=normalizeWorkPath(raw),path=relative;
    if(!path.startsWith('body/')||!path.endsWith('.docx'))throw new BusinessError(422,'章节路径须为 body/ 开头、.docx 结尾的完整路径');
    if(relative.startsWith('work/'))throw new BusinessError(422,(exec.name==='validate_body'?'validate_body.section':'DOCX 工具路径')+' 应使用相对 work/ 的路径，如 body/章节.docx，不要添加 work/ 前缀');
    const validationOnly=exec.name==='validate_body'&&record.kind==='build'&&state.body_sections.some(s=>s.path===path);
    if(!record.section_paths.includes(path)&&!validationOnly)throw new BusinessError(409,'路径不属于本次指定章节，请逐字使用清单中的完整路径（包含 body/）：'+record.section_paths.join('、')+'；其他章节未改动');
    if(child&&!assigned.section_paths.includes(path))throw new BusinessError(409,'仅允许操作该写手已分配章节，其他写手章节未改动');
    const target=await ctx.fs.resolve(join(cwd,'work',path),{cwd});
    const work=await ctx.fs.resolve(join(cwd,'work'),{cwd});
    if(target.targetKey!==join(work.targetKey,path))throw new BusinessError(409,'章节路径指向其他文件，未写入');
   }else if(exec.name==='write'||exec.name==='edit'){
    const target=await ctx.fs.resolve(exec.arguments.file_path,{cwd:actualCwd});
    const work=await ctx.fs.resolve(join(cwd,'work'),{cwd});
    const entry=Object.entries(planningFiles).map(([path,stage])=>({stage,key:join(work.targetKey,path)})).find(e=>e.key===target.targetKey);
    if(!entry)throw new BusinessError(409,'普通文件只能写 work/body/写作指引.md 或 work/body/关键事实与承诺.md（使用项目相对路径）；正文章节请使用 DOCX 工具');
    const {stage}=entry;
    if(scoped&&stage==='promises')throw new BusinessError(409,'本包承诺通过plan_lot_inputs登记，页面原生答复自动落盘；不能自由写入覆盖');
    preparationStage=stage;
    if(exec.agent!==agent||record.kind==='revise'||(record.kind==='guide'&&stage!=='guide')||(record.kind==='promises'&&stage!=='promises'))throw new BusinessError(409,'共享写作准备由主线程的对应准备步骤维护');
    if(['body','build'].includes(record.kind)&&state.build_preparation[stage]==='ready')throw new BusinessError(409,'当前写作准备已就绪，请直接复用，未重写文件');
    if(stage==='guide'){
     try{guideBefore=createHash('sha256').update(await readFile(target.displayPath)).digest('hex')}
     catch(error){if(error.code!=='ENOENT')throw error}
    }
    if(stage==='promises'&&state.build_preparation.guide!=='ready')throw new BusinessError(409,'请先校验并记录当前写作指引');
    if(stage==='promises'){
     let content=exec.arguments.content;
     if(exec.name==='edit'){
      const current=await readFile(target.displayPath,'utf8'),{old_string:old,new_string:replacement,replace_all:all}=exec.arguments;
      if(!old||!current.includes(old)||(!all&&current.split(old).length!==2))throw new BusinessError(422,'编辑内容与当前承诺清单不匹配，请先读取最新文件');
      content=all?current.split(old).join(replacement):current.replace(old,()=>replacement);
     }
     await business(ctx,'check_preparation_write',{task_id:tid,stage,content},{signal:exec.signal});
    }
   }else if(exec.name==='build_preparation'){
    if(exec.agent!==agent||record.kind==='revise'||exec.arguments.stage!=='promises'||record.kind==='guide')throw new BusinessError(409,'当前操作不允许记录其他准备阶段');
   }else if(exec.name==='validate_body'){
    const section=normalizeWorkPath(exec.arguments.section);
    if(section!=='body/写作指引.md'&&section!=='body')throw new BusinessError(422,'请校验当前写作指引、指定章节或正文目录');
   }else if(exec.name!=='docx_assemble_volume'||record.kind!=='build'||!prepared){
    throw new BusinessError(409,'当前操作不允许发布目录或扩展合册范围');
   }
   const result=await next();
   if(preparationStage==='guide'&&!result?.isError){
    await business(ctx,'record_guide_write',{task_id:tid,previous_hash:guideBefore??null,replace:exec.name==='write'},{signal:exec.signal});
    try{
     const validation=await business(ctx,'tool',{name:'validate_body',parameters:{section:'body/写作指引.md'}},{taskId:tid,sessionId:exec.agent.session.id,callId:exec.callId,signal:exec.signal});
     return {...result,additionalContexts:[...(result.additionalContexts??[]),createUserMessage({source:{kind:'ooo-bidpliot-guide-validation'},content:[{type:'text',text:'写作指引写入后的自动校验结果：'+String(validation)}]})]};
    }catch(error){
     if(exec.signal.aborted)throw error;
     return {...result,additionalContexts:[...(result.additionalContexts??[]),createUserMessage({source:{kind:'ooo-bidpliot-guide-validation'},content:[{type:'text',text:'写作指引已保存，但校验或依据记录未完成：'+error.message+'。请修复后调用 validate_body。'}]})]};
    }
   }
   return result;
  }finally{done.resolve();if(pending.get(tid)===done.promise)pending.delete(tid)}
 },{global:true});
 return ()=>{guard();seed()};
}
