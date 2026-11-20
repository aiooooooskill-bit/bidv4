import {analysisDocuments,currentAnalysisDocument} from './analysis-topics.mjs';
import {readFile} from 'node:fs/promises';
import {createUserMessage} from '@deepseek-ai/dsh-llm';
import {basename,join,resolve} from 'node:path';
import {business,dataRoot,root,BusinessError} from './business.mjs';
import {taskForAgent,pendingForAction} from './conversations.mjs';
import {normalizeWorkPath} from './work-paths.mjs';
import {bodyAssignment} from './body-assignments.mjs';
import {missingChapterReviews} from './chapter-review.mjs';
import {analysisAssignment} from './analysis-scheduler.mjs';
import {preparationAssignment,parentSessionOf} from './preparation-workers.mjs';
import {subtaskTools} from './preset.mjs';
import {analysisHash,evidenceSources,evidenceSourceNames,evidenceSource,evidenceVersion,recordEvidenceVersion,evidenceReads,recordEvidenceReads,sourceLines,sourceReadGaps} from './analysis-evidence.mjs';

const planningFiles={'body/写作指引.md':'guide','body/关键事实与承诺.md':'promises'};
export const chapterTools=new Set(['docx_section_create','edit_docx','docx_material_inject','docx_source_inject','docx_source_replace','docx_image_insert','docx_comment_add','docx_diagram_insert','docx_html_figure']);
const lotTools=new Set(['lot_analysis_context','write_lot_analysis','lot_input_context','plan_lot_inputs']);
const outlineWrites=new Set(['write_source_deliverables','compose_outline','assemble_tender']);
const mutations=new Set([...chapterTools,...outlineWrites,'request_section_revision','run_body_writers','run_preparation_writer','plan_guide','return_guide_material','write_lot_analysis','write_analysis','plan_lot_inputs','save_review_report','docx_section_repartition','docx_format_rule','write','edit','build_preparation','validate_body','docx_assemble_volume','publish_artifact']);
const pricing=/报价|价格|单价|总价|税率|税额|发票|纳税人|折扣率/;

// Use the official around-dispatch hook so parent, child and plain file tools
// share one policy. Shared writes are serialized per project; assigned writers
// can build different section drafts while Python serializes shared commits.
export function installExecutionGuard(ctx,{structureWritten,analysisWritten,preparationFailed}={}){
 const pending=new Map();
 const reviewReads=new Map();
 const seed=ctx.on('agent/pre-step',async({agent,signal,step},next)=>{
  const {parentSession,origin}=agent.session.header,cwd=ctx.workingDirectory.get(agent.session);
  const ownerTask=taskForAgent(agent);
  if(ownerTask){
   let current;try{current=JSON.parse(await readFile(join(dataRoot,'actions',ownerTask,'latest.json'),'utf8'))}catch(error){if(error.code!=='ENOENT')throw error}
   if(current?.session_id===agent.session.id&&current.end_seq==null&&!current.stopped_at){
    if(current.preparation_error||current.outline_correction||current.section_revision)return {kind:'reject'};
    const questions=ctx.sessionProjections.snapshot(agent.session,['userQuestions']).values.userQuestions??{};
    if(pendingForAction(agent,current,questions).length)return {kind:'reject'};
   }
  }
  if(step===1&&origin==='subagent'&&parentSession){
   const tid=taskForAgent(agent)??basename(cwd??'');
   if(taskForAgent(agent)||resolve(cwd??'')===resolve(join(dataRoot,'workspace',tid))){
      let record;try{record=JSON.parse(await readFile(join(dataRoot,'actions',tid,'latest.json'),'utf8'))}catch(error){if(error.code!=='ENOENT')throw error}
    if(['body','revise','build','guide','promises'].includes(record?.kind))await business(ctx,'inherit_asset_reads',{task_id:tid,session_id:agent.session.id,from_session_id:parentSession,section_paths:(await bodyAssignment(tid,agent.session.id))?.section_paths??[],seed:true},{signal});
   }
  }
  return next();
 },{global:true});
 const guard=ctx.on('tools/execute',async(exec,next)=>{
  const preparation=preparationAssignment(exec.agent);
  if(preparation){
   let current;try{current=JSON.parse(await readFile(join(dataRoot,'actions',preparation.taskId,'latest.json'),'utf8'))}catch(error){if(error.code!=='ENOENT')throw error}
   if(!current||current.action_id!==preparation.actionId||current.session_id!==preparation.parentId||!['guide','promises','body','build'].includes(current.kind)||current.stopped_at||current.end_seq!=null||current.read_only||(preparation.stage==='guide'&&current.kind==='promises')||(preparation.stage==='promises'&&current.kind==='guide')||taskForAgent(exec.agent)!==preparation.taskId)throw new BusinessError(409,'准备子任务已停止或失效');
   const guide=preparation.stage==='guide',stage=exec.arguments.stage;
   if(!subtaskTools['tender-'+preparation.stage+'-writer'].includes(exec.name)||(exec.name==='build_preparation'&&stage&&stage!=='read'&&(stage!=='outline_correction'&&(guide||stage!=='promises')))||(exec.name==='validate_body'&&normalizeWorkPath(exec.arguments.section)!=='body/写作指引.md'))throw new BusinessError(409,'准备写手只能调用本阶段工具，不能提问、派发或写正文');
  }
  const worker=analysisAssignment(exec.agent);
  if(worker){
   let current;try{current=JSON.parse(await readFile(join(dataRoot,'actions',worker.taskId,'latest.json'),'utf8'))}catch(error){if(error.code!=='ENOENT')throw error}
   if(!current||current.action_id!==worker.actionId||current.session_id!==worker.parentId||current.kind!=='analyse'||current.stopped_at||current.end_seq!=null||taskForAgent(exec.agent)!==worker.taskId)throw new BusinessError(409,'解读子任务已停止或失效');
  }

  // Workflow questions must return a pending result so the project page can
  // own the answer and resume the same stage. A model may otherwise request
  // an indefinite native-dialog wait, leaving the page unable to answer.
  if(exec.agent&&exec.name==='ask_user_question'&&taskForAgent(exec.agent)){
   if(!Array.isArray(exec.arguments.questions))throw new BusinessError(422,'questions必须是原生对象数组，不能是JSON字符串；例如 {"questions":[{"id":"实际待答id","question":"具体问题"}]}。保留实际问题与id，仅修正参数类型。');
   const tid=taskForAgent(exec.agent);let scoped=false;
   try{await readFile(join(dataRoot,'workspace',tid,'_meta/lot.json'));scoped=true}catch(error){if(error.code!=='ENOENT')throw error}
   let record;try{record=JSON.parse(await readFile(join(dataRoot,'actions',tid,'latest.json'),'utf8'))}catch(error){if(error.code!=='ENOENT')throw error}
   if(['build','body','guide','promises','revise'].includes(record?.kind)&&exec.arguments.questions.some(q=>pricing.test(q.question??'')))throw new BusinessError(409,'报价内容不收集、不补充提问，也不作为制作完成条件。保留报价原文，仅用docx_comment_add请用户后续补充；其他章节继续。');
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
  if(!exec.agent||(!mutations.has(exec.name)&&!lotTools.has(exec.name)&&!['guide_candidates','write_analysis','task','skill','read','read_image','glob','grep'].includes(exec.name))||(exec.name==='docx_format_rule'&&(!exec.arguments.target||exec.arguments.target==='read'))||(exec.name==='build_preparation'&&(!exec.arguments.stage||exec.arguments.stage==='read')))return next();
  const actualCwd=ctx.workingDirectory.get(exec.agent.session),tid=taskForAgent(exec.agent)??basename(actualCwd),cwd=join(dataRoot,'workspace',tid);
  if(!taskForAgent(exec.agent)&&resolve(actualCwd)!==resolve(cwd))return next();
  let scoped=false;try{await readFile(join(cwd,'_meta/lot.json'));scoped=true}catch(error){if(error.code!=='ENOENT')throw error}
  const needsWritingStage=chapterTools.has(exec.name)||['run_body_writers','plan_guide','return_guide_material','docx_section_repartition','docx_assemble_volume'].includes(exec.name)||(exec.name==='validate_body'&&(exec.arguments.section==='body'||exec.arguments.section?.endsWith('.docx')));
  const stageRequired='正文写入和本轮校验须先用ooo_bidpliot_run启动对应阶段；只读核验使用revise并显式read_only=true，不能用零散工具代替本轮权限与完成记账';
  const directoryWrite=outlineWrites.has(exec.name)||(exec.name==='publish_artifact'&&exec.arguments.contract==='tender.directory/tender-response-docs@1');
  if(['read','read_image','glob','grep'].includes(exec.name)){
   const raw=exec.arguments.file_path??exec.arguments.path??cwd;
   const target=await ctx.fs.resolve(raw,{cwd:actualCwd});
   const within=(path,folder)=>path===folder||path.startsWith(folder+'/');
   const allowed=await Promise.all([cwd,join(root,'business/python/app/skills'),join(dataRoot,'workspace/knowledge'),join(dataRoot,'workspace/materials'),join(dataRoot,'templates')].map(async folder=>(await ctx.fs.resolve(folder,{cwd:actualCwd})).targetKey));
   const pattern=exec.arguments.pattern;
   if(!allowed.some(folder=>within(target.targetKey,folder))||typeof pattern==='string'&&pattern.split(/[\\/]/).includes('..'))throw new BusinessError(409,'当前项目不可读取其他项目文件；请使用本轮上下文提供的路径');
  }
  let record;try{record=JSON.parse(await readFile(join(dataRoot,'actions',tid,'latest.json'),'utf8'))}catch(e){if(e.code==='ENOENT'){if(lotTools.has(exec.name))throw new BusinessError(409,'请先启动本包对应阶段');if(directoryWrite)throw new BusinessError(409,'请先启动目录生成');if(needsWritingStage)throw new BusinessError(409,stageRequired);return next()}throw e}
  if(exec.name==='skill'){
   if(['discover','analyse'].includes(record.kind)&&!['document-parse','tender-analysis'].includes(exec.arguments.name))throw new BusinessError(409,'当前唯一动作是解读，不能因已有成果转入制作或审核；请加载tender-analysis并完成本轮指定解读文件');
   return next();
  }
  if(exec.name==='run_preparation_writer'&&record.session_id===exec.agent.session.id){
   const state=await business(ctx,'state',{task_id:tid},{signal:exec.signal});
   if(state.build_preparation[exec.arguments.stage]==='ready'&&!(exec.arguments.stage==='promises'&&exec.arguments.correction?.trim()))return next();
  }
  if(mutations.has(exec.name)||exec.name==='task'){
   const owner=ctx.agents.get(record.session_id);
   const pending=owner?pendingForAction(owner,record,ctx.sessionProjections.snapshot(owner.session,['userQuestions']).values.userQuestions??{}):[];
   if(pending.length)throw new BusinessError(409,'已有待答问题，请结束本轮并等待用户答复，不要继续写入或派发');
  }
  if(mutations.has(exec.name)){
   if(scoped){const state=await business(ctx,'state',{task_id:tid},{signal:exec.signal});if(!state.lot?.current)throw new BusinessError(409,'共享招标原文或解读已变化，本标项停止写入')}
  }
  if(lotTools.has(exec.name)&&(!scoped||(record.session_id!==exec.agent.session.id&&!(worker&&['lot_analysis_context','write_lot_analysis'].includes(exec.name)))||record.end_seq!=null||record.stopped_at||record.read_only))throw new BusinessError(409,'本包受控工具仅供当前对应阶段的主线程使用');
  if(['lot_input_context','plan_lot_inputs'].includes(exec.name)&&!['build','body','promises'].includes(record.kind))throw new BusinessError(409,'本包输入登记只允许在制作阶段使用');
  if(['lot_analysis_context','write_lot_analysis','write_analysis'].includes(exec.name)){
   if(!['discover','analyse'].includes(record.kind)||exec.name!=='write_analysis'&&record.kind!=='analyse')throw new BusinessError(409,'本包原文成文只允许在解读阶段使用');
   if(exec.name==='lot_analysis_context')return next();
   if(exec.name==='write_analysis'&&scoped)throw new BusinessError(409,'多包子项目请使用write_lot_analysis');
   if(record.kind==='analyse'&&(worker?!worker.documents.includes(exec.arguments.document):exec.arguments.document!==currentAnalysisDocument(record)))throw new BusinessError(409,'只能保存本轮分配的解读主题');
   const previous=pending.get(tid)??Promise.resolve(),done=Promise.withResolvers();pending.set(tid,done.promise);await previous;
   try{
    exec.signal.throwIfAborted();
    const latest=JSON.parse(await readFile(join(dataRoot,'actions',tid,'latest.json'),'utf8'));
    if(latest.action_id!==record.action_id||latest.stopped_at||latest.end_seq!=null)throw new BusinessError(409,'解读执行已停止或变化');
    const readId=worker?.readId??record.action_id;
    const sources=await evidenceSources(tid),seen=await evidenceReads(tid,readId);
    if(!sources||seen.invalid||!Object.keys(sources).every(n=>JSON.stringify(sources[n])===JSON.stringify(seen.sources[n])))throw new BusinessError(409,'请先读取本轮全部解析稿和反查上下文，再选择原文成文');
    const gaps=await sourceReadGaps(tid,readId);
    if(gaps.length)throw new BusinessError(409,'本动作尚未读完当前已选解析全文，不能用局部概况替代完整解读。请按下列实际缺口连续分段read；后续主题复用本轮原文，不重复全文读取：'+JSON.stringify(gaps));
    const result=await next();
    if(worker&&result?.isError){
     // Resubmitting content the validator already rejected cannot succeed; stop instead of spending the budget.
     const error=(result.content??[]).map(part=>part.text??'').join(''),attempt={document:exec.arguments.document,content:exec.arguments.content_md,error};
     if(JSON.stringify(worker.rejected)===JSON.stringify(attempt))worker.fail(new Error(`解读子任务停止：「${attempt.document}」以相同内容重复提交，校验结果不变，模型未能修正。最后一次校验结果：${error}`));
     worker.rejected=attempt;
    }
    if(!result?.isError){const name=exec.arguments.document+'.md',path=join(cwd,'work/analysis',name),after=await evidenceSources(tid);await recordEvidenceVersion(tid,name,JSON.stringify(sources)===JSON.stringify(after)?{analysis_hash:await analysisHash(path),sources}:null);if(worker)worker.queue.saved(worker,exec.arguments.document);else {if(name==='structure.md'&&structureWritten)await structureWritten(exec.agent);if(record.kind==='analyse'&&analysisWritten&&JSON.stringify(sources)===JSON.stringify(after))await analysisWritten(exec.agent);}}
    return result;
   }finally{done.resolve();if(pending.get(tid)===done.promise)pending.delete(tid)}
  }
  if(exec.name==='task'){if(record.read_only&&exec.arguments.subagent_type!=='tender-body-writer')throw new BusinessError(409,'只读核验只能派发正文读取校验，不能启动其他写作角色');if(exec.arguments.subagent_type==='tender-body-writer'&&['build','body','revise'].includes(record.kind))throw new BusinessError(409,'制作写手由 run_body_writers 统一派发');if(scoped&&exec.arguments.subagent_type==='tender-body-writer'&&!record.read_only)await business(ctx,'lot_inputs_require',{task_id:tid},{signal:exec.signal});return next()}
  if(record.section_revision&&record.session_id===exec.agent.session.id&&mutations.has(exec.name)&&exec.name!=='request_section_revision')throw new BusinessError(409,'本轮已交回章节修订，请结束本轮，由程序继续');
  if(exec.name==='request_section_revision'){
   if(!['body','build'].includes(record.kind)||record.read_only||record.session_id!==exec.agent.session.id||record.end_seq!=null||record.stopped_at||record.preparation_error)throw new BusinessError(409,'当前动作不能交回正文修订');
   return next();
  }
  if(exec.name==='run_preparation_writer'){
   const stage=exec.arguments.stage;
   if(!['guide','promises','body','build'].includes(record.kind)||(stage==='guide'&&record.kind==='promises')||(stage==='promises'&&record.kind==='guide')||record.read_only||record.session_id!==exec.agent.session.id||record.end_seq!=null||record.stopped_at)throw new BusinessError(409,'当前动作不能派发该准备写手');
   if(record.preparation_error)throw new BusinessError(409,record.preparation_error);
   if(stage==='promises'&&scoped)throw new BusinessError(409,'多包承诺登记仍由主线程通过lot_input_context / plan_lot_inputs完成');
   if(stage==='promises'&&(await business(ctx,'state',{task_id:tid},{signal:exec.signal})).build_preparation.guide!=='ready')throw new BusinessError(409,'请先完成写作指引，再派发承诺写手');
   return next();
  }
  if(exec.name==='build_preparation'&&exec.arguments.stage==='outline_correction'){
   if(!['guide','promises','body','build','revise'].includes(record.kind)||record.read_only||record.end_seq!=null||record.stopped_at||exec.agent.session.id!==record.session_id&&!preparationAssignment(exec.agent))throw new BusinessError(409,'目录回修仅由当前准备写手或制作主线程明确交回');
   return next();
  }
  if(['review_body_results','plan_template_replacement'].includes(exec.name))return next();
  if(exec.name==='run_body_writers'){
   if(!['body','build','revise'].includes(record.kind)||record.session_id!==exec.agent.session.id||record.end_seq!=null||record.stopped_at||record.preparation_error)throw new BusinessError(409,'当前动作不能派发正文写手');
   if(scoped&&['body','build'].includes(record.kind))await business(ctx,'lot_inputs_require',{task_id:tid},{signal:exec.signal});
   return next();
  }
  if(directoryWrite&&record.kind!=='outline')throw new BusinessError(409,'目录编排和发布只允许在目录阶段执行');
  if(['discover','analyse'].includes(record.kind)&&(record.session_id===exec.agent.session.id||worker)&&record.end_seq==null&&!record.stopped_at&&['read','read_image','grep'].includes(exec.name)){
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
    const relevant=names.filter(name=>{
     const folder=join(work.targetKey,'parse',name),source=join(taskRoot.targetKey,'sources',name);
     return within(target,folder)||target===source||(exec.name==='grep'&&(within(folder,target)||within(source,target)));
    });
    if(relevant.length){
     const previous=pending.get(tid)??Promise.resolve(),done=Promise.withResolvers();pending.set(tid,done.promise);await previous;
     try{
      exec.signal.throwIfAborted();
      const before=Object.fromEntries(await Promise.all(relevant.map(async name=>[name,await evidenceSource(tid,name)])));
      const result=await next();
      if(!result?.isError){
       const after=Object.fromEntries(await Promise.all(relevant.map(async name=>[name,await evidenceSource(tid,name)])));
       const seen=await evidenceReads(tid,worker?.readId??record.action_id);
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
       await recordEvidenceReads(tid,worker?.readId??record.action_id,seen);
       if(record.kind==='analyse'&&exec.name==='read'&&Object.keys(seen.coverage??{}).length&&await evidenceSources(tid)){
        const missing=await sourceReadGaps(tid,worker?.readId??record.action_id);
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
   const protectedPaths=[join(taskRoot.targetKey,'sources'),join(work.targetKey,'parse'),join(data.targetKey,'evidence-versions'),join(data.targetKey,'evidence-read-versions'),join(data.targetKey,'actions'),join(taskRoot.targetKey,'_meta')];
   if(protectedPaths.some(path=>target.targetKey===path||target.targetKey.startsWith(path+'/')))throw new BusinessError(409,'原件、解析稿与程序生成的依据或反查记录不可由普通文件工具修改');
   if(scoped)throw new BusinessError(409,'本包解读只允许通过write_lot_analysis选择原文成文，不能使用普通文件工具写入事实或内部记录');
   const name=basename(target.targetKey);
   if(record.kind==='discover'&&target.targetKey!==join(work.targetKey,'analysis/structure.md'))throw new BusinessError(409,'选包前只允许写项目结构识别，等待用户确认后再解读');
   if(target.targetKey===join(work.targetKey,'analysis',name)&&['structure.md','requirements-submission.md','requirements-business.md','requirements-qualification.md','evaluation.md','requirements-format.md','disqualification.md','clarifications.md'].includes(name)){
    throw new BusinessError(409,'解读请用write_analysis保存业务表格及来源行号，不能用普通write/edit');
   }
  }
  if(record.kind==='outline'){
   if(!mutations.has(exec.name))return next();
   if(!outlineWrites.has(exec.name))throw new BusinessError(409,'目录阶段仅通过专用工具编排和发布目录');
   if(record.stopped_at||record.end_seq!=null||record.read_only||record.session_id!==exec.agent.session.id)throw new BusinessError(409,'当前目录执行已变化或停止');
   const previous=pending.get(tid)??Promise.resolve(),done=Promise.withResolvers();pending.set(tid,done.promise);await previous;
   try{
    exec.signal.throwIfAborted();
    const latest=JSON.parse(await readFile(join(dataRoot,'actions',tid,'latest.json'),'utf8'));
    if(latest.action_id!==record.action_id||latest.stopped_at||latest.end_seq!=null)throw new BusinessError(409,'目录执行已停止或变化');
    return await next();
   }finally{done.resolve();if(pending.get(tid)===done.promise)pending.delete(tid)}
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
   if(access.asset&&!result?.isError)await business(ctx,'record_asset_read',{task_id:tid,session_id:parentSessionOf(exec.agent),asset:access.asset},{signal:exec.signal});
   return result;
  }
  if(!agent||agent.session.id!==record.session_id||record.stopped_at)throw new BusinessError(409,'当前制作执行已变化或停止，未写入文件');
  if(record.preparation_error)throw new BusinessError(409,record.preparation_error);
  const child=exec.agent.session.id!==record.session_id;
  const assigned=child&&!preparation?await bodyAssignment(tid,exec.agent.session.id):null;
  if(child&&!preparation&&(!assigned||assigned.status!=='active'||assigned.action_id!==record.action_id||assigned.parent_id!==record.session_id))throw new BusinessError(409,'写手没有本轮有效章节分配，未写入文件；请由主线程重新明确派发');
  if(assigned?.read_only&&chapterTools.has(exec.name))throw new BusinessError(409,'本次子任务只读，不能写入正文');
  if(child&&!preparation&&!chapterTools.has(exec.name)&&!(exec.name==='validate_body'&&exec.arguments.section?.endsWith('.docx')))throw new BusinessError(409,'正文写手只处理已分配章节，不能修改共享准备、全局校验或合册');
  const queueKey=child&&!preparation?tid+'\0'+exec.agent.session.id:tid;
  const previous=pending.get(queueKey)??Promise.resolve(),done=Promise.withResolvers();pending.set(queueKey,done.promise);
  await previous;
  try{
   exec.signal.throwIfAborted();
   const latest=JSON.parse(await readFile(join(dataRoot,'actions',tid,'latest.json'),'utf8'));
   if(latest.action_id!==record.action_id||latest.session_id!==record.session_id||latest.stopped_at||(preparation&&latest.end_seq!=null))throw new BusinessError(409,'等待写入期间制作执行已变化或停止，未写入文件');
   if(latest.preparation_error)throw new BusinessError(409,latest.preparation_error);
   if(latest.read_only&&exec.name!=='validate_body')throw new BusinessError(409,'本轮为只读核验，不能写入正文、共享准备或合册；原稿保留');
   const state=await business(ctx,'state',{task_id:tid},{signal:exec.signal});
   if(!state.bidder?.confirmed||state.bidder.stale)throw new BusinessError(409,'投标主体信息尚未确认或已变化，请停止后重新核对制作信息');
   const prepared=state.build_preparation.guide==='ready'&&state.build_preparation.promises==='ready';
   if(exec.name==='docx_assemble_volume'){
    const unreviewed=await missingChapterReviews(latest,state);
    if(unreviewed.length)throw new BusinessError(409,'合册前请实际回读并登记本轮章节处理结论：'+unreviewed.join('、'));
   }
   if(scoped&&(chapterTools.has(exec.name)||['docx_section_repartition','docx_assemble_volume'].includes(exec.name)||(exec.name==='validate_body'&&exec.arguments.section==='body'))&&!latest.read_only)await business(ctx,'lot_inputs_require',{task_id:tid},{signal:exec.signal});
   if(['lot_input_context','plan_lot_inputs'].includes(exec.name)){
    if(child||!['build','body','promises'].includes(record.kind)||state.build_preparation.guide!=='ready')throw new BusinessError(409,'请由当前制作主线程先完成写作指引，再按实际模板登记本包输入');
   }else if(exec.name==='docx_format_rule'){
    if(exec.agent!==agent||!['guide','build'].includes(record.kind))throw new BusinessError(409,'项目格式规则仅由写作指引或完整制作的主线程核对招标依据后设置');
   }else if(exec.name==='docx_section_repartition'){
    if(record.directory_update_version)throw new BusinessError(409,'目录增量制作只更新已列出的新增与重写章节，不能归集或改动保留正文');
    if(record.kind!=='build'||exec.agent!==agent||!prepared)throw new BusinessError(409,'既有正文归集仅由完整制作的主线程在准备就绪后执行');
    const path=normalizeWorkPath(exec.arguments.path);
    if(!path.startsWith('body/')||!path.endsWith('.docx'))throw new BusinessError(422,'章节路径须为 body/ 开头、.docx 结尾的完整路径');
    if(!state.body_sections.some(s=>s.path===path&&state.body_files.includes(path)))throw new BusinessError(409,'归集来源须为本任务当前目录的已有正文');
   }else if(chapterTools.has(exec.name)||(exec.name==='validate_body'&&exec.arguments.section?.endsWith('.docx'))){
    if(!['body','revise','build'].includes(record.kind)||!prepared)throw new BusinessError(409,'请先完成并校验写作指引和关键事实与承诺，尚未写入章节');
    if(!child&&chapterTools.has(exec.name))throw new BusinessError(409,'章节生成和修改统一调用run_body_writers派发子Agent；主线程负责规划、回读核对和合册，不能直接改写正文。');
    if(record.kind==='revise'&&exec.name==='docx_source_replace'){
     const plan=record.template_replacements?.[normalizeWorkPath(exec.arguments.dest)];
     if(!plan||plan.item_id!==exec.arguments.item_id||plan.original_key!==exec.arguments.original_key||JSON.stringify(plan.retain_paras??[])!==JSON.stringify(exec.arguments.retain_paras??[]))throw new BusinessError(409,'本次未明确安排该模板块替换，请主线程核对原始要求后登记');
    }
    if(record.kind==='revise'&&exec.name==='docx_section_create')throw new BusinessError(409,'局部修订阶段不能创建或重建正文；现稿保留，请读取现稿定向修订。重新生成应另行使用正文生成阶段，不能为清理批注重建文件');
    const field=exec.name==='validate_body'?'section':['docx_section_create','edit_docx','docx_comment_add'].includes(exec.name)?'path':'dest';
    const raw=exec.arguments[field];
    if(typeof raw!=='string'||!raw.trim())throw new BusinessError(422,exec.name+' 缺少 '+field+'；请逐字使用本次待写清单中的完整 body/*.docx 章节路径');
    const relative=normalizeWorkPath(raw),path=relative;
    const section=state.body_sections.find(s=>s.path===path);
    if(pricing.test(section?.display_title??section?.title??'')&&chapterTools.has(exec.name)&&!['docx_section_create','docx_source_inject','docx_source_replace','docx_image_insert','docx_comment_add'].includes(exec.name))throw new BusinessError(409,'报价章节只保留原文并添加Word批注，不填写、改写或插入其他内容，不进行报价内容验收。');
    if(!path.startsWith('body/')||!path.endsWith('.docx'))throw new BusinessError(422,'章节路径须为 body/ 开头、.docx 结尾的完整路径');
    if(relative.startsWith('work/'))throw new BusinessError(422,(exec.name==='validate_body'?'validate_body.section':'DOCX 工具路径')+' 应使用相对 work/ 的路径，如 body/章节.docx，不要添加 work/ 前缀');
    const validationOnly=exec.name==='validate_body'&&record.kind==='build'&&state.body_sections.some(s=>s.path===path);
    if(!record.section_paths.includes(path)&&!validationOnly&&!(record.kind==='build'&&!record.directory_update_version&&section?.reselect&&child&&assigned.section_paths.includes(path)))throw new BusinessError(409,'路径不属于本次指定章节，请逐字使用清单中的完整路径（包含 body/）：'+record.section_paths.join('、')+'；其他章节未改动');
    if(child&&!assigned.section_paths.includes(path))throw new BusinessError(409,'仅允许操作该写手已分配章节，其他写手章节未改动');
    const target=await ctx.fs.resolve(join(cwd,'work',path),{cwd});
    const work=await ctx.fs.resolve(join(cwd,'work'),{cwd});
    if(target.targetKey!==join(work.targetKey,path))throw new BusinessError(409,'章节路径指向其他文件，未写入');
   }else if(exec.name==='write'||exec.name==='edit'){
    const target=await ctx.fs.resolve(exec.arguments.file_path,{cwd:actualCwd});
    const work=await ctx.fs.resolve(join(cwd,'work'),{cwd});
    const entry=Object.entries(planningFiles).find(([path])=>join(work.targetKey,path)===target.targetKey);
    if(!entry)throw new BusinessError(409,'普通文件工具只写本轮关键事实与承诺；正文章节请使用 DOCX 工具');
    const [,stage]=entry;
    if(stage==='guide')throw new BusinessError(409,'写作指引由专用准备写手使用guide_candidates和plan_guide生成；请调用run_preparation_writer(stage="guide")，定向重选仍由主线程使用选材工具');
    if(scoped)throw new BusinessError(409,'本包承诺通过plan_lot_inputs登记，页面原生答复自动落盘；不能自由写入覆盖');
    if(preparation?.stage!=='promises'||!['build','body','promises'].includes(record.kind))throw new BusinessError(409,'请调用run_preparation_writer(stage="promises")整理关键事实与承诺');
    if(['body','build'].includes(record.kind)&&state.build_preparation.promises==='ready'&&!preparation.refresh)throw new BusinessError(409,'当前写作准备已就绪，请直接复用，未重写文件');
    if(state.build_preparation.guide!=='ready')throw new BusinessError(409,'请先校验并记录当前写作指引');
    let content=exec.arguments.content;
    if(exec.name==='edit'){
     const current=await readFile(target.displayPath,'utf8'),{old_string:old,new_string:replacement,replace_all:all}=exec.arguments;
     if(!old||!current.includes(old)||(!all&&current.split(old).length!==2))throw new BusinessError(422,'编辑内容与当前承诺清单不匹配，请先读取最新文件');
     content=all?current.split(old).join(replacement):current.replace(old,()=>replacement);
    }
    await business(ctx,'check_preparation_write',{task_id:tid,stage,content},{signal:exec.signal});
   }else if(['guide_candidates','return_guide_material','plan_guide'].includes(exec.name)){
    if((child&&preparation?.stage!=='guide')||!['guide','body','build','revise'].includes(record.kind)||latest.end_seq!=null)throw new BusinessError(409,'选材仅由当前制作或修改阶段的主线程操作');
    if(!child&&exec.name!=='return_guide_material'&&record.kind!=='revise'&&state.build_preparation.guide!=='ready')throw new BusinessError(409,'请调用run_preparation_writer(stage="guide")生成写作指引');
    const paths=exec.name==='return_guide_material'?[normalizeWorkPath(exec.arguments.section)]:exec.name==='plan_guide'?(exec.arguments.choices??[]).map(choice=>normalizeWorkPath(choice.section)):[];
    if(record.kind==='revise'&&paths.some(path=>!record.section_paths.includes(path)))throw new BusinessError(409,'修改阶段只能对本轮所选章节重新选材，其他章节只读');
    if(exec.name==='return_guide_material'&&record.directory_update_version&&!record.section_paths.includes(paths[0]))throw new BusinessError(409,'目录增量制作不能退回保留章节的既有选材');
    const result=await next();
    if(exec.name==='plan_guide'&&result?.value?.blocked)await preparationFailed?.(tid,agent.session.id,'写作指引未通过预检：'+result.value.issues.join('；'));
    return result;
   }else if(exec.name==='build_preparation'){
    if(!scoped&&exec.agent===agent&&exec.arguments.stage==='promises')throw new BusinessError(409,'请调用run_preparation_writer(stage="promises")记录关键事实与承诺');
    if((exec.agent!==agent&&preparation?.stage!=='promises')||record.kind==='revise'||exec.arguments.stage!=='promises'||record.kind==='guide')throw new BusinessError(409,'当前操作不允许记录其他准备阶段');
   }else if(exec.name==='validate_body'){
    const section=normalizeWorkPath(exec.arguments.section);
    if(section==='body/写作指引.md'&&!['guide','body','build'].includes(record.kind))throw new BusinessError(409,'当前阶段不能校验写作指引');
    if(section!=='body/写作指引.md'&&section!=='body')throw new BusinessError(422,'请校验当前写作指引、指定章节或正文目录');
   }else if(exec.name!=='docx_assemble_volume'||record.kind!=='build'||!prepared){
    throw new BusinessError(409,'当前操作不允许发布目录或扩展合册范围');
   }
   return await next();
  }finally{done.resolve();if(pending.get(queueKey)===done.promise)pending.delete(queueKey)}
 },{global:true});
 return ()=>{guard();seed()};
}
