import {setStageToolNames} from './tool-scope.mjs';
import {mkdir,readFile,writeFile,rename,unlink,readdir,symlink,readlink,lstat,access} from 'node:fs/promises';
import {resolve,join,relative} from 'node:path';
import {randomUUID,createHash} from 'node:crypto';
import {createUserMessage} from '@deepseek-ai/dsh-llm';
import {business,dataRoot,root,BusinessError,taskPathContext} from './business.mjs';
import {transcribe,subagentFailure,startSubtask} from './tools.mjs';
import {analysisCategories,analysisProgress} from '../../shared/analysis-progress.js';
import {orderAnalysisFiles} from './analysis-order.mjs';
import {analysisDocuments,currentAnalysisDocument,analysisTopicPrompt} from './analysis-topics.mjs';
import {actionSatisfied,manualDirectoryCurrent,buildSectionPaths} from '../../shared/delivery-status.js';
import {installExecutionGuard} from './execution-guard.mjs';
import {recordEvidenceReads,evidenceSourceNames,evidenceSources,sourceReadGaps} from './analysis-evidence.mjs';
import {jsonResponse} from './markdown.mjs';
import {Workflows} from './workflow.mjs';
import {chatToolNames} from '../agent.mjs';
import {subtaskProviderNames,writingReadTools,preparationPolicy} from './preset.mjs';
import {validationActions} from './section-dispatch.mjs';
import {missingChapterReviews} from './chapter-review.mjs';
import {requestSectionRevision,checkRevisionInputs} from './chapter-revisions.mjs';
import {apply as applySpawnProvider} from '@deepseek-ai/dsh-subagent-spawn-in-process';
import {conversationTasks,taskForAgent,pendingForAction} from './conversations.mjs';
const actions=join(dataRoot,'actions'),locks=join(dataRoot,'locks'),knowledgeJobs=join(dataRoot,'knowledge-jobs');
const stageChatNames=chatToolNames.filter(name=>!['ooo_bidpliot_run','ooo_bidpliot_project','ooo_bidpliot_answer'].includes(name));
const requiredAnalysis=analysisDocuments.map(name=>name+'.md');
const nativeToolDiscipline='工具必须实际执行并取得回执，不能把工具调用标签当作聊天正文。若当前模型使用XML工具协议，<tool_call>后必须换行，<function=工具名>及各参数标签按协议独立成行。成果必须通过本阶段写入工具保存，不能只输出到聊天。';
// A directory update that leaves nothing to write only needs the volume reassembled.
const directoryBasis=state=>state.directory?createHash('sha256').update(JSON.stringify(state.directory.content)).digest('hex'):null;
const assembleOnly=record=>record?.kind==='build'&&!record.read_only&&Boolean(record.directory_update_version)&&!(record.section_paths??[]).length;
const readOnlyInstruction='本轮为明确只读任务。按原始要求派发所选现稿的读取、核验及逐节validate_body；主线程和写手均不修改任何正文、共享准备或目录。不因现有规划、主体快照或待办默认转为业务实质审查或追加取证；原始要求未点名的业务问题仅记录。回收所有任务后按工具真实结果汇报并结束，不重启阶段、不合册。';
const instructions={discover:'只识别采购包及原文依据，不生成结构解读。',review:'报价相关内容排除实质和填写完整性审查，不将保留的报价空白及批注判为遗漏、扣分或否决风险，不要求补充报价；仅核对原文保护。调用 prepare_review_documents 解析并读取本轮招标与投标文件，结合当前有效解读、目录和正文逐项审查，依据原文件回查。调用save_review_report提交完整content_md。每表最后两列为招标依据、投标依据，填写来源编号与行号，如d1L12或d1L12-L15，多处用中文分号分隔。程序绑定解析稿并生成完整文件名和行号；路径由程序绑定，不使用write/edit，不选择历史报告路径，报告只写一个标题后立刻放汇总表格，所有文字说明、审查范围、日期及其他信息都放在全部表格之后。注明文件名及实际行号、未覆盖范围和待确认事项；不编造事实，不修改原件。写完报告后结束本轮。',analyse:'按document-parse和tender-analysis技能解析页面指定的全部来源，完成八份解读文件。结束后停轮。',outline:'按tender-outline技能生成并发布单册或多册目录，结束后停轮。',guide:'按tender-body技能调用run_preparation_writer(stage=guide)，仅生成body/写作指引.md，结束后停轮。',promises:'按tender-body技能调用run_preparation_writer(stage=promises)，仅生成body/关键事实与承诺.md；承诺写手返回后主线程复核事实及逐章批注待办，人员、承诺、偏离按默认响应与Word批注处理，不单独询问；只有精读原件后仍无法解决、既有授权未覆盖的真实冲突或互斥选择才集中提问，真实答复自动记入清单。多包承诺登记仍由主线程用lot_input_context / plan_lot_inputs完成。结束后停轮。',body:'按tender-body技能生成页面所选章节。先读取build_preparation，复用ready规划，只补齐缺失准备；写作指引缺失或过时时调用run_preparation_writer(stage=guide)，承诺准备缺失或过时时调用run_preparation_writer(stage=promises)。承诺写手返回后主线程复核事实及逐章批注待办，人员、承诺、偏离按默认响应与Word批注处理，不单独询问；只有精读原件后仍无法解决、既有授权未覆盖的真实冲突或互斥选择才集中提问，真实答复自动记入清单，页面答复后同会话继续。多包承诺登记仍由主线程用lot_input_context / plan_lot_inputs完成。真实用户确认值保留；漏读或错误机器缺口通过准备写手correction定向更正，不能擅改真实用户决定。两份准备ready后只写sections指定章节并逐章校验，不扩展范围，不合册。页面instruction明确要求撰写所选章节、且其指引行为缺口时，写作或派发前由主线程对这些章节用return_guide_material退回（material填 —），guide_candidates取候选，plan_guide选择「按重写指令撰写」。',revise:'主线程先核对本轮要求和共享台账，再调用run_body_writers派发子Agent完成所选现稿片段修改。主线程不直接写正文；子Agent读取真实原稿定位、定向修改后回读并逐节validate_body；不因规划、缺口或已有主体快照而自行补写、插图或加批注。页面instruction明确要求补充或替换资料原件时，由主线程先用return_guide_material退回本节（缺口的material填 —，reason必填），用guide_candidates取候选，plan_guide只提交本节，准备完成后调用run_body_writers，由子Agent采用原件；明确模板替换先plan_template_replacement登记，再派发子Agent用docx_source_replace并回读核实；保留现稿，不用docx_section_create创建或重建本节。页面instruction明确要求撰写本章正文、且本节指引行为缺口时，同样先用return_guide_material退回本节（material填 —），guide_candidates取候选，plan_guide只为本节选择「按重写指令撰写」，再在现稿上定向写入并validate_body；只改措辞或只补原件的修改不改指引行。未被点名内容及其他章节全部保留。',build:'按tender-body技能执行完整制作：用build_preparation读取当前规划状态，写作指引缺失或过时时调用run_preparation_writer(stage=guide)；承诺准备缺失或过时时调用run_preparation_writer(stage=promises)。承诺写手返回后主线程复核事实及逐章批注待办，人员、承诺、偏离按默认响应与Word批注处理，不单独询问；只有精读原件后仍无法解决、既有授权未覆盖的真实冲突或互斥选择才集中提问，真实答复自动记入清单，页面作答后在同一会话继续。多包承诺登记仍由主线程用lot_input_context / plan_lot_inputs完成。两份规划就绪后调用run_body_writers，由程序补写尚无正文和标为draft的未完成章节；不覆盖已有章节，不因当前选中章节缩小整本范围。逐节校验、全局检查，全部所需章节存在后合册；缺口章节已按指引加批注的照常合册并发布，缺口作为待处理提示列出，不阻止发布。自动流程的过时指引先按当前契约重新规划；预检无法通过时保留原件和范围并反馈具体阻断，不将注入失败改成缺料。承诺过时但内容未变时直接重新登记，不另写覆盖。已存在但依据变化的正文保留并点名待核对，不擅自改写。'};
for(const kind of ['promises','body','build'])instructions[kind]+='\n'+preparationPolicy;
async function jsonFile(p){try{return JSON.parse(await readFile(p,'utf8'))}catch(e){if(e.code==='ENOENT')return null;throw e}}
async function atomic(p,data){await mkdir(resolve(p,'..'),{recursive:true});await writeFile(p+'.tmp',JSON.stringify(data));await rename(p+'.tmp',p)}
function eventsView(events,questions,live){
 const end=events.findLast(e=>e.type==='turn/end');const reason=end?.data.reason;
 const pending=(questions.active??[]).filter(q=>q.state==='continued');
 const state=pending.length?'needs_input':live?.status==='running'?'running':reason?.kind==='error'?'failed':reason?.kind==='aborted'?(reason.reason?.kind==='hook'?'failed':'stopped'):reason?.kind==='completed'?'completed':'failed';
 return {state,error:reason?.kind==='error'?reason.error?.message:reason?.kind==='aborted'&&reason.reason?.kind==='hook'?reason.reason.reason:state==='failed'?(reason?.kind==='max-tokens'?'模型单次输出达到上限，成果已保留，可继续当前阶段。':'执行中断，成果已保留，请读取成果后重新发起所需阶段。'):undefined,questions:pending};
}
export class BusinessRuntime{
 constructor(ctx){this.ctx=ctx;this.sessions=ctx.sessions;this.settling=new Map();this.executionOwners=new Map();this.handles=new Map();this.admissions=new Set();this.pendingHandles=new Map();this.knowledge=new Map();this.closed=false;this.stageTools=new Map();this.workflows=new Workflows(this)}
 assertOpen(){if(this.closed)throw new BusinessError(503,'ooo-bidpliot 正在关闭，请重新启用后继续')}
 admit(tid,message){this.assertOpen();if(this.admissions.has(tid))throw new BusinessError(409,message);this.admissions.add(tid)}
 release(tid){this.admissions.delete(tid);if(!this.admissions.size)this.admissionDrain?.resolve()}
 async init(){
  await mkdir(actions,{recursive:true});await mkdir(locks,{recursive:true});
  for(const name of await readdir(locks)){const pid=Number(await readFile(join(locks,name),'utf8'));try{process.kill(pid,0)}catch{await unlink(join(locks,name))}}
  await mkdir(knowledgeJobs,{recursive:true});
  for(const name of await readdir(knowledgeJobs)){
   const path=join(knowledgeJobs,name),job=await jsonFile(path);
   try{process.kill(job.pid,0)}catch(e){if(e.code!=='ESRCH')throw e;await business(this.ctx,'kb_recover',{id:job.id});await unlink(path)}
  }
  this.toolNames=(await business(this.ctx,'schemas')).map(s=>s.name);
  for(const providerName of subtaskProviderNames)applySpawnProvider(this.ctx,{providerName});
  await mkdir(join(dataRoot,'conversations'),{recursive:true});
  for(const name of await readdir(join(dataRoot,'conversations'))){const value=await jsonFile(join(dataRoot,'conversations',name));conversationTasks.set(value.session_id,value.task_id)}
  this.continuationOff=this.ctx.on('agent/pre-step',async({agent,messages,signal},next)=>{
   const tid=taskForAgent(agent);
   if(tid){
    const owner=this.executionOwners.get(tid);
    if(owner?.agent===agent&&!owner.waitingForIdle)await this.settling.get(tid);
    const record=await jsonFile(join(actions,tid,'latest.json'));
    if(record?.session_id===agent.id&&(record.end_seq!=null||record.stopped_at)){
     await this.applyStageTools(agent,undefined);
    }else if(record?.session_id===agent.id){
     await this.syncStageTools(agent,record,signal);await this.enterStage(agent,record,signal);
     const previous=record.outcome??this.executionView(record,agent);
     if(previous.state==='needs_input'){
      const calls=new Set(previous.questions.map(q=>q.callId));
      const replies=new Set(messages.filter(m=>m.source.kind==='user-question-reply'&&calls.has(m.source.callId)).map(m=>m.source.callId));
      const questions=this.ctx.sessionProjections.snapshot(agent.session,['userQuestions']).values.userQuestions?.active??[];
      if(replies.size||!questions.some(q=>calls.has(q.callId)&&q.state==='continued')){
       await this.updateRecord(record,{outcome:null,end_seq:null,start_seq:agent.session.snapshotEvents().findLast(e=>e.type==='turn/start').seq});
       this.track(await this.handle(record),tid,record.action_id);
       const workflow=await this.workflows.snapshot(tid);
       if(workflow?.action_id===record.action_id&&['running','needs_input'].includes(workflow.state))this.workflows.resumeAfter(tid,agent);
      }
     }
    }
   }
   return next();
  },{global:true});
  this.resumeToolsOff=this.ctx.on('agent/created',async({agent})=>{
   const tid=taskForAgent(agent);
   if(!tid)return;
   const record=await jsonFile(join(actions,tid,'latest.json'));
   if(record?.session_id===agent.id)await this.syncStageTools(agent,record);
  },{global:true});
  // Recompute the allowlist after evidence and input changes, before DSH admits the next step.
  this.refreshToolsOff=this.ctx.on('tools/post-execute',async(exec,result,next)=>{
   const agent=exec.agent;
   if(agent&&!result.isError&&['read','read_source','parse_document','plan_lot_inputs'].includes(exec.name)){
    const tid=taskForAgent(agent);
    const record=tid&&await jsonFile(join(actions,tid,'latest.json'));
    if(record?.session_id===agent.id)await this.syncStageTools(agent,record,exec.signal);
   }
   return next();
  },{global:true});
  this.turnStopOff=this.ctx.on('agent/turn-stopping',async({agent})=>{await this.analysisTurnStopping(agent);await this.outlineTurnStopping(agent);await this.buildTurnStopping(agent);await this.reviewTurnStopping(agent)},{global:true});
  this.requestOff=this.ctx.on('agent/request',async({agent},next)=>{const config=await next(),tid=taskForAgent(agent);if(!tid)return config;const record=await jsonFile(join(actions,tid,'latest.json'));if(record?.session_id!==agent.id||record.end_seq!=null||record.stopped_at)return config;if(record.outline_correction||record.section_revision)throw new Error('本轮已请求定向回修，结束后由程序继续');if(record.parallel_analysis_error)throw new Error('并行解读未完成：'+record.parallel_analysis_error);const model=await this.select(record.kind,config);if(JSON.stringify(model)!==JSON.stringify(record.model))await this.updateRecord(record,{model});return record.kind==='review'?{...config,maxTokens:model.maxTokens}:config},{global:true});
  this.guardOff=installExecutionGuard(this.ctx,{preparationFailed:(tid,session,message)=>this.preparationProblem(tid,session,message),structureWritten:agent=>this.applyStageTools(agent,'analyse'),analysisWritten:async agent=>{const tid=taskForAgent(agent),record=await jsonFile(join(actions,tid,'latest.json'));if(record?.kind==='analyse')await this.updateRecord(record,{analysis_document_saved:true});}});

 }
 async enterStage(agent,record,signal){
  if(record.history_before_seq==null||record.stage_context||record.end_seq!=null||record.stopped_at)return;
  const engine=this.ctx.agentPresets.serviceFor(agent,'compaction');
  let retireModelText=['review','analyse','discover','outline'].includes(record.kind);try{await access(join(dataRoot,'workspace',record.task_id,'_meta/lot.json'));retireModelText=true}catch(error){if(error.code!=='ENOENT')throw error}
  const preserveSourceReads=record.kind==='analyse'&&record.analysis_document_index>0?{fromSeq:record.start_seq,paths:(await evidenceSourceNames(record.task_id)??[]).flatMap(name=>{const file='work/parse/'+name+'/'+name+'.md';return [file,join(dataRoot,'workspace',record.task_id,file)]})}:undefined;
  const context=await engine.enterStage(agent,{preserveSourceReads,beforeSeq:record.history_before_seq,directory:join(dataRoot,'workspace',record.task_id,'work/context',record.action_id),signal,retireModelText});
  await this.updateRecord(record,{stage_context:context});
 }
 async syncStageTools(agent,record,signal){
  if(record.end_seq!=null||record.stopped_at)return this.applyStageTools(agent,undefined);
  let kind=record.kind;
  if(!record.read_only&&['build','body','promises'].includes(kind)){
   const metadata=join(dataRoot,'workspace',record.task_id,'_meta');
   if(await jsonFile(join(metadata,'lot-inputs.json'))){
    const inputs=await business(this.ctx,'lot_inputs_status',{task_id:record.task_id},{signal});
    if(!inputs.ok)kind=inputs.pending.length?'lot-confirm':'lot-plan';
   }else if(await jsonFile(join(metadata,'lot.json')))kind='lot-plan';
  }
  if(assembleOnly(record))kind='build-assemble';
  return this.applyStageTools(agent,kind,record.read_only);
 }
 async applyStageTools(agent,kind,readOnly=false){
  let topic=null,parallelAnalysis=false;
  let mode=['lot-plan','lot-confirm','build-assemble'].includes(kind)?kind:readOnly?'writing-readonly':kind==='revise'?'writing-revise':['body','build'].includes(kind)?'writing-generate':kind==='review'?'review':kind==='outline'?'outline':['discover','analyse'].includes(kind)?'analyse-pending':'default';
  if(mode==='analyse-pending'){
   const tid=taskForAgent(agent);
   if(tid){try{await access(join(dataRoot,'workspace',tid,'work/analysis/structure.md'));mode='analyse-ready'}catch(error){if(error.code!=='ENOENT')throw error}try{await access(join(dataRoot,'workspace',tid,'_meta/lot.json'));mode='analyse-lot'}catch(error){if(error.code!=='ENOENT')throw error}}
  }
  if(mode.startsWith('analyse-')){
   const tid=taskForAgent(agent),record=tid?await jsonFile(join(actions,tid,'latest.json')):null;
   if(record?.kind==='discover'){mode='analyse-ready';}
   else if(record?.parallel_analysis){parallelAnalysis=true;}
   else if(record){topic=currentAnalysisDocument(record);if(!await evidenceSources(tid)||(await sourceReadGaps(tid,record.action_id)).length)mode='analyse-reading';}
  }
  if(parallelAnalysis)mode='analyse-parallel';
  const current=this.stageTools.get(agent.id);if(current?.mode===mode&&current?.topic===topic&&current.agent===agent)return current.ready;
  if(current?.fiber){await current.fiber.dispose();while(current.fiber.inertia)await current.fiber.inertia}
  const allow=parallelAnalysis?['run_parallel_analysis']:mode==='build-assemble'?[]:mode==='writing-generate'?[...stageChatNames,...writingReadTools,'run_preparation_writer','run_body_writers','review_body_results','guide_candidates','plan_guide','return_guide_material','lot_input_context','plan_lot_inputs','docx_format_rule','docx_section_repartition','docx_assemble_volume','request_section_revision','ask_user_question']:mode==='lot-plan'?['run_preparation_writer',...writingReadTools,'read_artifact','skill','write','edit','validate_body','build_preparation','guide_candidates','plan_guide','return_guide_material','lot_input_context','plan_lot_inputs']:mode==='lot-confirm'?[...writingReadTools,'lot_input_context','ask_user_question']:mode==='writing-revise'?[...stageChatNames,...writingReadTools,'run_body_writers','review_body_results','plan_template_replacement','guide_candidates','return_guide_material','plan_guide']:mode==='writing-readonly'?[...stageChatNames,'run_body_writers','review_body_results',...writingReadTools]:mode==='analyse-reading'?['read_source','read','read_image','skill','parse_document','check_pipeline_state','lot_analysis_context']:mode==='review'?[...stageChatNames,'read_source','read','read_image','save_review_report','glob','grep','skill','ask_user_question','prepare_review_documents','read_artifact']:mode==='outline'?[...stageChatNames,'read_source','read','read_image','glob','grep','skill','check_outline','write_source_deliverables','compose_outline','assemble_tender','read_artifact']:mode.startsWith('analyse-')?[...stageChatNames,'read_source','read','read_image','write','edit','glob','grep','skill','ask_user_question','parse_document','write_analysis','check_pipeline_state','validate_analysis','update_task_progress',...(mode==='analyse-lot'?['lot_analysis_context','write_lot_analysis']:mode==='analyse-ready'&&kind==='discover'?['identify_lots']:[])]:null;
  const ready=Promise.withResolvers();
  if(kind==='analyse'&&allow&&!parallelAnalysis)allow.push('run_parallel_analysis');
  const stageToolNames=mode.startsWith('analyse-')?allow.filter(name=>!['write','edit',...(mode==='analyse-lot'?['write_analysis']:[])].includes(name)):allow;
  setStageToolNames(agent,stageToolNames);
  const fiber=allow?agent.ctx.inject(['tools','systemPrompt'],ctx=>{try{
   ctx.tools.restrict({allow:stageToolNames});
   if(parallelAnalysis){
    ctx.systemPrompt.section({name:'business:analysis-scope',order:ctx.systemPrompt.getSectionOrder('DEPLOYMENT_PERSONA_PREFIX')+1,text:context=>context.agent===agent?'本轮主线程仅调用run_parallel_analysis。该工具负责全部解读主题，返回后立即结束本轮，由程序进入下一阶段。主线程不执行structure或标项识别，不读取、写入或重做子任务成果。':''});
   }else if(topic){
    ctx.systemPrompt.section({name:'business:analysis-scope',order:ctx.systemPrompt.getSectionOrder('DEPLOYMENT_PERSONA_PREFIX')+1,text:context=>context.agent===agent?`本轮主线程唯一解读交付是work/analysis/${topic}.md。技能中的全量、七节路由由页面控制器负责；按当前主题规范完整保留实际条款、条件、材料与后果，栏目判断遵循技能说明。完整重跑不读取旧机器稿作为输入，只在真实人工修订或本轮明确修改任务时读取现稿保留改动。原文用read_source读取，依据列填写来源编号和实际行号。每条内容须由对应实际原文支持，不从惯例补写。原文冲突同时列明并引用各处，不自行裁决；未明确的否决后果不得推断。未明确事项、页面主补文件角色仅按本轮实际范围写表后说明，不因未上传就推断项目不存在其他文件。`:''});
   }
   ready.resolve();
  }catch(error){ready.reject(error);throw error}}):null;
  if(!allow)ready.resolve();
  this.stageTools.set(agent.id,{agent,mode,topic,fiber,ready:ready.promise});
  await ready.promise;
 }
 async analysisTurnStopping(agent){
  const tid=taskForAgent(agent);if(!tid)return;
  const record=await jsonFile(join(actions,tid,'latest.json'));
  if(!['discover','analyse'].includes(record?.kind)||record.session_id!==agent.id||record.end_seq!=null||record.stopped_at||this.executionOwners.get(tid)?.actionId!==record.action_id)return;
  const questions=this.ctx.sessionProjections.snapshot(agent.session,['userQuestions']).values.userQuestions??{};
  if(pendingForAction(agent,record,questions).length)return;
  const state=await business(this.ctx,'state',{task_id:tid});
  if(record.kind==='discover'&&!state.lot_candidates&&(record.lot_reminders??0)<2){
   await this.updateRecord(record,{lot_reminders:(record.lot_reminders??0)+1});
   agent.steer(createUserMessage({source:{kind:'ooo-bidpliot-lots'},content:[{type:'text',text:'本轮尚未登记标项识别结果。请根据已读取的招标原文调用 identify_lots；无独立标项传 {"kind":"none","lots":[]}，不能确定传 uncertain。完成后继续检查本轮解读文件。'}]}));return;
  }
  if(record.kind!=='analyse'||record.parallel_analysis)return;
  const document=currentAnalysisDocument(record);
  const fresh=state.files.some(file=>file.path==='analysis/'+document+'.md'&&file.content?.trim()&&(file.modified_at>=record.created_at||record.analysis_before&&file.hash!==record.analysis_before[file.path]));
  if(!record.analysis_document_saved||!fresh){
   if((record.analysis_file_reminders??0)<2){
    await this.updateRecord(record,{analysis_file_reminders:(record.analysis_file_reminders??0)+1});
    agent.steer(createUserMessage({source:{kind:'ooo-bidpliot-stage',stage:'analyse',actionId:record.action_id},content:[{type:'text',text:'本主题尚未在当前动作成功保存，不能沿用旧稿或进入下一主题。'+await analysisTopicPrompt(record,state)}]}));
   }
   return;
  }
  if(record.analysis_document_index===analysisDocuments.length-1)return;
  const nextRecord={...record,analysis_document_index:record.analysis_document_index+1,analysis_document_saved:false,analysis_file_reminders:0,history_before_seq:agent.session.seq,stage_context:null};
  const prompt=await analysisTopicPrompt(nextRecord,state);
  await this.updateRecord(record,{analysis_document_index:nextRecord.analysis_document_index,analysis_document_saved:false,analysis_file_reminders:0,history_before_seq:nextRecord.history_before_seq,stage_context:null,prompt});
  agent.steer(createUserMessage({source:{kind:'ooo-bidpliot-stage',stage:'analyse',actionId:record.action_id},content:[{type:'text',text:prompt}]}));
 }
 async outlineTurnStopping(agent){
  const tid=taskForAgent(agent);if(!tid)return;
  const record=await jsonFile(join(actions,tid,'latest.json'));
  if(record?.kind!=='outline'||record.session_id!==agent.id||record.end_seq!=null||record.stopped_at||this.executionOwners.get(tid)?.actionId!==record.action_id||(record.outline_reminders??0)>=2)return;
  const questions=this.ctx.sessionProjections.snapshot(agent.session,['userQuestions']).values.userQuestions??{};
  if(pendingForAction(agent,record,questions).length)return;
  const state=await business(this.ctx,'state',{task_id:tid});if(manualDirectoryCurrent(state,record))return;
  const status=await business(this.ctx,'outline_status',{task_id:tid,action_id:record.action_id});if(status.ok)return;
  await this.updateRecord(record,{outline_reminders:(record.outline_reminders??0)+1});
  agent.steer(createUserMessage({source:{kind:'ooo-bidpliot-outline-finish'},content:[{type:'text',text:nativeToolDiscipline+'\n本轮目录尚未完成发布。'+(status.error??'请调用 compose_outline 编排目录')+'。复用刚才已核对的原文与解读，按工具反馈修正，再调用 assemble_tender。直接发出工具调用，不在聊天中展示编排 JSON。'}]}));
 }
 async buildTurnStopping(agent){
  const tid=taskForAgent(agent);if(!tid)return;
  const record=await jsonFile(join(actions,tid,'latest.json'));
  if(record?.kind!=='build'||record.session_id!==agent.id||record.end_seq!=null||record.stopped_at||this.executionOwners.get(tid)?.actionId!==record.action_id||record.outline_correction||record.section_revision||(record.build_reminders??0)>=2)return;
  const questions=this.ctx.sessionProjections.snapshot(agent.session,['userQuestions']).values.userQuestions??{};
  if(pendingForAction(agent,record,questions).length)return;
  const workflow=await this.workflows.snapshot(tid);
  if(workflow?.state!=='running'||workflow.stage!=='build'||workflow.action_id!==record.action_id)return;
  const state=await business(this.ctx,'state',{task_id:tid}),missing=[];
  for(const key of ['guide','promises'])if(state.build_preparation[key]!=='ready')missing.push(key==='guide'?'写作指引':'关键事实与承诺');
  for(const section of state.body_sections.filter(item=>(record.section_paths??[]).includes(item.path)))if(section.status!=='ready'||!validationActions(record).some(id=>section.validated_action_ids?.includes(id)))missing.push(section.path);
  missing.push(...(await missingChapterReviews(record,state)).map(path=>path+'尚未回读核对本轮处理结果'));
  if(!state.volume_states.length||state.volume_states.some(volume=>!volume.assembled))missing.push('分册合成');
  if(!missing.length)return;
  await this.updateRecord(record,{build_reminders:(record.build_reminders??0)+1});
  agent.steer(createUserMessage({source:{kind:'ooo-bidpliot-build-finish'},content:[{type:'text',text:'本轮自动制作尚未完成：'+missing.join('、')+'。请按 tender-body 技能只处理本轮未完成部分，使用原生工具调用而非输出工具调用标签；保留已有内容，不编造事实。人员未匹配、原件和格式件缺料、未知服务参数等依准备政策留空批注继续；技术章节缺料推理撰写并批注；只有已核对来源且既有授权未覆盖的真实冲突或互斥选择才提问并停轮。'}]}));
 }
 async reviewTurnStopping(agent){
  const tid=taskForAgent(agent);if(!tid)return;
  const record=await jsonFile(join(actions,tid,'latest.json'));
  if(record?.kind!=='review'||record.session_id!==agent.id||record.end_seq!=null||record.stopped_at||this.executionOwners.get(tid)?.actionId!==record.action_id)return;
  const questions=this.ctx.sessionProjections.snapshot(agent.session,['userQuestions']).values.userQuestions??{};
  if(pendingForAction(agent,record,questions).length)return;
  const path=join(dataRoot,'workspace',tid,'work/review/runs',record.action_id.slice(0,16)+'.md');
  let markdown='';try{markdown=await readFile(path,'utf8')}catch(error){if(error.code!=='ENOENT')throw error}
  if(markdown.trim()||(record.review_save_reminders??0)>=2)return;
  await this.updateRecord(record,{review_save_reminders:(record.review_save_reminders??0)+1});
  agent.steer(createUserMessage({source:{kind:'ooo-bidpliot-review'},content:[{type:'text',text:'本轮报告文件尚未保存。请调用save_review_report提交完整content_md；每表最后两列为招标依据、投标依据，填写来源编号和行号，如d1L12或d1L12-L15，多个以中文分号分隔。保留全部业务表与表后说明，不传文件路径，不使用write/edit，成功后再结束；不要只在对话中输出。'}]}));
 }
 async skillsLink(cwd){
  await mkdir(cwd,{recursive:true});const path=join(cwd,'skills'),target=join(root,'business/python/app/skills');
  try{const info=await lstat(path);if(!info.isSymbolicLink())throw new BusinessError(409,'项目 skills 入口被实体目录占用，请先保留并检查');if(resolve(cwd,await readlink(path))===resolve(target))return;await unlink(path)}catch(e){if(e.code!=='ENOENT')throw e}
  await symlink(target,path,process.platform==='win32'?'junction':'dir');
 }
 modelSelection(agent){
  return agent.model.current();
 }
 async select(kind,source=this.ctx.agentDefaultModel.currentSelection()){
  const selection={provider:source.provider,model:source.model,...(source.reasoningEffort===undefined?{}:{reasoningEffort:source.reasoningEffort})};
  if(!selection.provider||!selection.model)throw new BusinessError(422,'请先在dsh选择已配置的模型');
  if(kind==='review'){const info=await this.ctx.llm.resolveModelInfo(selection.provider,selection.model);if(!info.context?.contextWindow)throw new BusinessError(422,'所选模型未声明上下文容量，请在已有模型设置中补充');return {...selection,maxTokens:Math.min(info.defaultMaxTokens??32768,32768,Math.floor(info.context.contextWindow/4))}}
  return selection;
 }
 async handle(record){
  if(this.handles.has(record.session_id)&&this.ctx.agents.get(record.session_id)===this.handles.get(record.session_id).agent)return this.handles.get(record.session_id);this.handles.delete(record.session_id);
  const live=this.ctx.agents.get(record.session_id);if(live){const borrowed={agent:live,dispose:async()=>{}};this.handles.set(record.session_id,borrowed);return borrowed}
  if(!this.pendingHandles.has(record.session_id))this.assertOpen();
  const setup=async c=>{await this.ctx.agentPresets.mount(c,'ooo-bidpliot')};
  if(!this.pendingHandles.has(record.session_id))this.pendingHandles.set(record.session_id,this.ctx.agents.resume({resumeSessionId:record.session_id,agentOptions:record.model,setup}).then(handle=>{this.handles.set(record.session_id,handle);return handle}).finally(()=>this.pendingHandles.delete(record.session_id)));return this.pendingHandles.get(record.session_id);
 }
 async bindConversation(tid,agent){
  const path=join(dataRoot,'conversations',tid+'.json'),bound=await jsonFile(path);
  if(bound&&bound.session_id!==agent.id)throw new BusinessError(409,'项目已关联其他会话，请打开项目原会话继续');
  const existing=taskForAgent(agent);if(existing&&existing!==tid)throw new BusinessError(409,'本会话已关联项目，请在新会话创建其他项目');
  if(!bound){await mkdir(join(dataRoot,'conversations'),{recursive:true});try{await writeFile(path,JSON.stringify({task_id:tid,session_id:agent.id}),{flag:'wx'})}catch(e){if(e.code!=='EEXIST')throw e;const actual=await jsonFile(path);if(actual.session_id!==agent.id)throw new BusinessError(409,'项目已关联其他会话，请打开项目原会话继续')}}conversationTasks.set(agent.id,tid);
  this.ctx.get('permissionPresets')?.set(agent.session,'danger-full-access');
 }
 async conversation(tid,model,agent){
  if(agent){await this.bindConversation(tid,agent);return this.handle({session_id:agent.id,model})}
  const bound=await jsonFile(join(dataRoot,'conversations',tid+'.json'));if(bound)return this.handle({...bound,model});
  model=await this.select(undefined,model);
  const sessionId='bid-'+randomUUID(),cwd=join(dataRoot,'workspace',tid);await this.skillsLink(cwd);
  const handle=await this.ctx.agents.create({sessionId,meta:{cwd,agentPreset:'ooo-bidpliot'},agentOptions:model,setup:async c=>{await this.ctx.agentPresets.mount(c,'ooo-bidpliot')}});
  this.handles.set(sessionId,handle);await this.bindConversation(tid,handle.agent);return handle;
 }
 async updateRecord(record,patch){
  const dir=join(actions,record.task_id);for(const name of (await readdir(dir)).filter(n=>n.endsWith('.json'))){const path=join(dir,name),stored=await jsonFile(path);if(stored.action_id===record.action_id)await atomic(path,{...stored,...patch})}
 }
 async resumeAnalysis(tid,actionId,state){
  // A user resume keeps completed topics and evidence in their original action.
  const record=await jsonFile(join(actions,tid,'latest.json'));
  if(record?.action_id!==actionId||record.kind!=='analyse'||record.outcome?.state!=='failed'||record.stopped_at||record.input_version!==state.input_versions.analyse)return false;
  const handle=await this.handle(record);
  if(handle.agent.status==='running'||handle.agent.session.snapshotEvents().findLast(e=>e.type==='turn/end')?.data.reason.kind!=='max-tokens')return false;
  const prompt='继续原动作的当前解读主题。此前已保存的主题保留，不重复生成。当前主题若已保存，只核对完成状态后结束，由页面推进下一主题；尚未保存则使用当前来源编号与实际行号，完成本主题。'+await analysisTopicPrompt(record,state);
  await this.settling.get(tid);
  await writeFile(join(locks,tid),String(process.pid),{flag:'wx'});
  try{
   await this.updateRecord(record,{outcome:null,end_seq:null,analysis_progress:null,analysis_file_reminders:0});
   await this.applyStageTools(handle.agent,'analyse');
   handle.agent.followup(createUserMessage({source:{kind:'ooo-bidpliot-stage',stage:'analyse',actionId},content:[{type:'text',text:prompt}]}));
   this.track(handle,tid,actionId);return true;
  }catch(error){await this.updateRecord(record,{outcome:record.outcome,end_seq:record.end_seq,analysis_progress:record.analysis_progress??null,analysis_file_reminders:record.analysis_file_reminders??0});await unlink(join(locks,tid)).catch(()=>{});throw error}
 }
 executionView(record,agent){
  const owner=this.executionOwners.get(record.task_id),owned=owner?.actionId===record.action_id&&owner.agent===agent;
  const tail=agent.session.snapshotEvents().filter(e=>e.seq>=record.start_seq);
  // An unowned unfinished record cannot claim later turns in the same conversation.
  const endSeq=record.end_seq??(owned?owner.endSeq:tail.find(e=>e.type==='turn/end')?.seq);
  const events=tail.filter(e=>endSeq==null||e.seq<=endSeq);
  const calls=new Set(events.filter(e=>e.type==='tool/call').map(e=>e.data.callId));
  const questions=owned&&!owner.waitingForIdle?owner.questions:this.ctx.sessionProjections.snapshot(agent.session,['userQuestions']).values.userQuestions??{};
  const active=(questions.active??[]).filter(q=>calls.has(q.callId));
  if(record.end_seq==null&&!owned)return {state:active.some(q=>q.state==='continued')?'needs_input':'failed',error:active.some(q=>q.state==='continued')?undefined:'执行中断，成果已保留，请读取成果后重新发起所需阶段。',questions:active.filter(q=>q.state==='continued')};
  return eventsView(events,{...questions,active},record.end_seq==null&&owned&&owner.waitingForIdle?agent:undefined);
 }
 async projection(record,state){
  state??=await business(this.ctx,'state',{task_id:record.task_id});
  const outcome=record.outcome??this.executionView(record,(await this.handle(record)).agent);
  const view={session_id:record.session_id,action_id:record.action_id,created_at:record.created_at,kind:record.kind,read_only:record.read_only===true,continued_action_ids:record.continued_action_ids??[],model:record.model,sections:record.sections??[],...outcome};
  if(state.lot&&!state.lot.current&&view.state==='completed'){view.state='failed';view.error='共享招标原文或解读已变化，本标项成果需要重新核对'}
  if(record.repair_of)view.repair_of=record.repair_of;
  if(record.stopped_at){view.state='stopped';view.questions=[];delete view.error}
  if(record.preparation_error&&!record.stopped_at&&view.state!=='running'){view.state='failed';view.questions=[];view.error=record.preparation_error}
  if(record.kind==='review'&&record.finished_state==='failed'){view.state='failed';if(record.review_error)view.error=record.review_error}
  if(view.state==='completed'&&record.kind==='review'&&(state.review.report?.session_id!==record.session_id||state.review.report?.action_id!==record.action_id)){view.state='failed';view.error=record.review_error??'本轮未生成有效审查报告'}
  const savedAfterCompletion=record.verified_completed_at&&['outline','guide','promises','body','revise','build'].includes(record.kind)&&manualDirectoryCurrent(state,{created_at:record.verified_completed_at});
  let validationMissing=false;
  if(view.state==='completed'&&!savedAfterCompletion&&!record.section_revision&&!record.outline_correction){
   const names=new Set(state.files.map(f=>f.path));
   const structureWritten=state.files.some(file=>file.path==='analysis/structure.md'&&file.content?.trim()&&(file.modified_at>=record.created_at||record.analysis_before&&file.hash!==record.analysis_before[file.path]));
   if(record.kind==='discover'&&!state.lot_candidates)validationMissing=true;
   const missing=record.kind==='discover'?(!state.lot_candidates?['采购包识别结果']:[]):record.kind==='analyse'?requiredAnalysis.map(n=>'analysis/'+n).filter(n=>!names.has(n)):record.kind==='outline'?!state.directory?['投标目录']:[]:record.kind==='guide'?!names.has('body/写作指引.md')?['写作指引']:[]:record.kind==='promises'?!names.has('body/关键事实与承诺.md')?['关键事实与承诺']:[]:['build','body','revise'].includes(record.kind)?(record.sections?.length?record.sections.filter(s=>{const item=state.body_sections.find(b=>b.volume===s.volume&&b.title===s.title);return !item||!state.body_files.includes(item.path)||item.status!=='ready'}).map(s=>s.title):state.body_sections.filter(s=>!state.body_files.includes(s.path)||s.status!=='ready').map(s=>s.title)):[];
   if(record.kind==='analyse'){
    const presentation=await business(this.ctx,'analysis_markdown_status',{task_id:record.task_id});
    if(!presentation.ok){validationMissing=true;missing.push(...presentation.issues)}
    const progress=record.analysis_progress??analysisProgress(state.files,record.analysis_before,record.created_at);
    if(state.lot){const bound=await business(this.ctx,'lot_analysis_status',{task_id:record.task_id});if(!bound.ok){validationMissing=true;missing.push(...bound.issues)}}
    const incomplete=progress.filter(p=>p.done!==p.total);
    validationMissing=validationMissing||incomplete.length>0;
    missing.push(...incomplete.map(p=>analysisCategories.find(c=>c.key===p.key).name+'未完成本轮写入'));
   }
   if(['build','body','revise'].includes(record.kind)){
    const selected=record.kind==='build'?state.body_sections.filter(s=>(record.section_paths??[]).includes(s.path)):record.section_paths?.length?state.body_sections.filter(s=>record.section_paths.includes(s.path)):state.body_sections;
    const unverified=selected.filter(s=>s.status==='ready'&&!validationActions(record).some(id=>s.validated_action_ids?.includes(id)));
    validationMissing=unverified.length>0;
    missing.push(...unverified.map(s=>s.title+'未通过本轮校验'));
    const unreviewed=await missingChapterReviews(record,state);
    if(unreviewed.length){validationMissing=true;missing.push(...unreviewed.map(path=>path+'：'+(record.section_reviews?.[path]?.explanation??record.writer_results?.find(item=>item.path===path&&!item.ok)?.error??'尚未回读确认本次事项是否完成')))}
   }
   if(record.kind==='outline'&&!manualDirectoryCurrent(state,record)){const verification=await business(this.ctx,'outline_status',{task_id:record.task_id,action_id:record.action_id});if(!verification.ok)missing.push(verification.error)}
   if(['body','revise','guide','promises'].includes(record.kind)){
    const stages=record.kind==='guide'?['guide']:['guide','promises'];
    for(const kind of stages)if(state.build_preparation[kind]!=='ready')missing.push(kind==='guide'?'写作指引未就绪':'关键事实与承诺未就绪');
   }
   let volumeNote='';
   if(record.kind==='build'){
    for(const kind of ['guide','promises'])if(state.build_preparation[kind]!=='ready')missing.push(kind==='guide'?'写作指引未完成':'承诺清单未完成');
    if(!state.volume_states.length)missing.push('整册标书');
    else{const unassembled=state.volume_states.filter(v=>!v.assembled);missing.push(...unassembled.map(v=>v.name+'整册草稿未生成（本轮未完成合册，请重新发起）'));
     // 未合册的阻断单列；指引缺口只提示，不当作合册失败原因。
     const pendingItems=unassembled.flatMap(v=>v.blockers??[]);if(pendingItems.length)volumeNote='整册另有待处理事项：'+pendingItems.join('；');}
   }
   if(missing.length){view.state='failed';view.error=record.preparation_error??'本轮未产出所需文件：'+missing.join('、')+'。已有成果保留，请重新发起该阶段。'+(volumeNote?'\n'+volumeNote:'')}
  }
  if(['build','body','revise'].includes(record.kind)){
   const selected=state.body_sections.filter(s=>!record.section_paths?.length||record.section_paths.includes(s.path));
   view.warnings=selected.flatMap(s=>(s.pending_items??[]).map(item=>s.title+'：'+item.message));
   if(!record.read_only)for(const section of state.body_sections){
    if(section.status==='stale'&&section.dependency_paths?.some(path=>record.section_paths?.includes(path)))view.warnings.push(section.title+'：关联正文依据待更新；单章任务未自动扩大修改范围，整本也尚未同步该项');
   }
  }
  if((record.section_revision||record.outline_correction)&&!record.preparation_error&&['completed','failed'].includes(view.state)){
   view.state=this.settling.has(record.task_id)?'running':'failed';
   if(view.state==='failed')view.error='已登记定向回修但执行中断，请继续原动作；未将原任务标为完成';
  }
  if(view.state==='failed')view.resolved=!record.section_revision&&!record.outline_correction&&!validationMissing&&!(await missingChapterReviews(record,state)).length&&actionSatisfied(state,record);
  return view;
 }
 async tasks(){const result=await business(this.ctx,'tasks');let recovered=false;for(const task of result.tasks)if(task.review_status==='running'){const record=(await this.latestRecord(task.id,'review'))?.record;if(record)recovered=await this.recoverReview(record)||recovered}return recovered?business(this.ctx,'tasks'):result}
 async artifacts(tid){return business(this.ctx,'route',{method:'GET',path:'/artifacts',query:{task_id:tid}})}
 async latestRecord(tid,kind){
  const dir=join(actions,tid);let names;try{names=await readdir(dir)}catch(e){if(e.code==='ENOENT')return null;throw e}
  const records=[];for(const name of names.filter(n=>n.endsWith('.json')&&n!=='latest.json')){const path=join(dir,name),record=await jsonFile(path);if(record.kind===kind)records.push({record,path})}return records.sort((a,b)=>b.record.created_at-a.record.created_at)[0]??null;
 }
 async state(tid){
  let record=await jsonFile(join(actions,tid,'latest.json'));
  if(record&&this.ctx.agents.get(record.session_id)?.status!=='running'){
   await this.settling.get(tid);record=await jsonFile(join(actions,tid,'latest.json'));
  }
  if(record?.kind==='review')await this.recoverReview(record);
  record=await jsonFile(join(actions,tid,'latest.json'));
  const base=await business(this.ctx,'state',{task_id:tid});
  const execution=record?await this.projection(record,base):null;
  const analysis=(await this.latestRecord(tid,'analyse'))?.record;
  let progress=analysis?.analysis_progress??analysisProgress(base.files,analysis?.analysis_before,analysis?.created_at);
  // A stopped rerun that did not touch any analysis file should not hide the
  // previous completed result for the same source version.
  if(analysis?.stopped_at&&analysis.input_version===base.input_versions.analyse&&analysis.analysis_before&&progress.every(item=>item.done===0)){
   const files=base.files.filter(file=>file.path.startsWith('analysis/')&&file.content?.trim());
   if(files.length&&files.every(file=>analysis.analysis_before[file.path]===file.hash)){
    const dir=join(actions,tid),names=await readdir(dir),history=[];
    for(const name of names.filter(name=>name.endsWith('.json')&&name!=='latest.json')){
     const previous=await jsonFile(join(dir,name));
     if(previous.kind==='analyse'&&previous.created_at<analysis.created_at&&previous.input_version===analysis.input_version&&previous.outcome?.state==='completed'&&previous.analysis_progress)history.push(previous);
    }
    history.sort((a,b)=>b.created_at-a.created_at);
    if(history[0])progress=history[0].analysis_progress.map(item=>{const category=analysisCategories.find(value=>value.key===item.key);return {...item,done:Math.min(item.done,category?.paths.filter(path=>files.some(file=>file.path==='analysis/'+path)).length??0)}});
   }
  }
  const conversation=await jsonFile(join(dataRoot,'conversations',tid+'.json'));
  if(conversation){
   const observation=await this.ctx.sessionQuery.observeSession(conversation.session_id,{projectionMode:'none'});
   try{base.files=await orderAnalysisFiles(base.files,observation.events,join(dataRoot,'workspace',tid))}
   finally{observation[Symbol.dispose]()}
  }
  return {...base,analysis_current:!!analysis&&analysis.input_version===base.input_versions.analyse&&(await this.projection(analysis,base)).state==='completed',session_id:conversation?.session_id??null,workflow:await this.workflows.snapshot(tid),batch_workflow:base.lot?await this.workflows.snapshot(base.lot.parent_id):null,analysis_progress:progress,execution};
 }
 async assertIdle(tid){if(this.admissions.has(tid))throw new BusinessError(409,'当前项目正在提交');return this.idleState(tid)}
 async sourceFile(method,path,query,upload,signal){
  const tid=query.task_id;this.admit(tid,'当前项目正在提交');let result;
  try{
   const state=await this.idleState(tid);if(query.input_version&&query.input_version!==state.input_versions.analyse)throw new BusinessError(409,'项目文件已变化，请刷新后重试');
   result=await business(this.ctx,'route',{method,path,query,upload},{signal});
   if(method==='POST'&&path==='/files'&&query.purpose!=='bid'){
    try{const prepared=await business(this.ctx,'prepare',{task_id:tid,file_name:result.name},{signal});result.parse={status:prepared.needs_ocr?'needs_ocr':'ready'};}
    catch(error){if(signal?.aborted)throw error;result.parse={status:'failed',detail:error.message};}
   }
  }finally{this.release(tid)}
  if(method==='POST'&&path==='/files'&&query.purpose!=='bid'&&result.parse?.status==='ready'){
   try{
    const state=await this.state(tid);
    if(!state.lot&&state.source_selection.main&&await evidenceSources(tid)){
     const action=await this.action(tid,{kind:'discover',request_id:randomUUID(),input_version:state.input_versions.discover,main_file:state.source_selection.main,supplements:state.source_selection.supplements.map(item=>item.file)});
     result.discovery={status:'started',action_id:action.action_id};
    }
   }catch(error){result.discovery={status:'failed',detail:error.message}}
  }
  return result;
 }
 async selectLots(tid,body){
  const previous=await this.state(tid);
  if(previous.lot_selection?.request_id===body.request_id?.replaceAll('-','')&&previous.workflow){
   if(body.version!==previous.lot_selection.version||JSON.stringify(body.labels)!==JSON.stringify(previous.lot_selection.labels))throw new BusinessError(409,'同一请求的选包内容已变化');
   return previous.lot_selection;
  }
  this.admit(tid,'当前项目正在提交');let value;
  try{
   const state=await this.idleState(tid);
   if(state.workflow&&!['completed','stopped'].includes(state.workflow.state))this.workflows.validateInputs(state,state.workflow.options?.analysis_only);
   const children=await business(this.ctx,'lots_list',{task_id:tid});
   for(const child of children.lots)await this.idleState(child.task.id);
   value=await business(this.ctx,'lots_select',{task_id:tid,...body,options:state.workflow?.options??null});
  }finally{this.release(tid)}
  const workflow=await this.workflows.snapshot(tid);
  if(workflow&&!['completed','stopped'].includes(workflow.state))await this.workflows.start(tid,{resume:true,input_versions:(await this.state(tid)).input_versions});
  else await this.workflows.start(tid,{analysis_only:true,input_versions:(await this.state(tid)).input_versions});
  return value;
 }

 async archiveIdle(tid){
  await this.settling.get(tid);
  if(this.workflows.active(tid)||['running','needs_input'].includes((await this.workflows.snapshot(tid))?.state)||this.executionOwners.has(tid))throw new BusinessError(409,'项目正在执行或等待答复，请先停止');
  try{await access(join(locks,tid));throw new BusinessError(409,'项目正在执行，请先停止')}catch(error){if(error.code!=='ENOENT')throw error}
  const record=await jsonFile(join(actions,tid,'latest.json'));
  if(!record?.stopped_at&&record?.outcome?.state==='needs_input')throw new BusinessError(409,'项目正在等待答复，请先停止');
 }
 async idleState(tid){if(this.workflows.active(tid))throw new BusinessError(409,'项目自动流程正在执行，请先停止');const state=await this.state(tid);if(state.lot&&['running','needs_input'].includes((await this.workflows.snapshot(state.lot.parent_id))?.state))throw new BusinessError(409,'采购包由项目自动流程处理，请先停止整个流程再修改');if(state.workflow?.state==='needs_input'&&state.workflow.current_lot_id)throw new BusinessError(409,'所选包正在等待答复，请先完成或停止自动流程');if(state.execution?.kind==='discover'&&state.execution.state==='running')throw new BusinessError(409,'多包分析还在进行中，请等待识别完成后再开始解读。');if(['running','needs_input'].includes(state.execution?.state))throw new BusinessError(409,'当前项目正在执行，请先停止或填写具体选项');await this.settling.get(tid);await this.freezeAnalysis(tid);return state}
 async saveSources(tid,payload){
  this.admit(tid,'当前项目正在提交');
  try{
   const state=await this.idleState(tid);
   if(payload.input_version!==state.input_versions.analyse)throw new BusinessError(409,'来源选择已变化，请刷新页面后继续');
   await business(this.ctx,'sources',{task_id:tid,main_file:payload.main_file,supplements:payload.supplements});
   return await this.state(tid);
  }finally{this.release(tid)}
 }
 async saveReviewInput(tid,payload){this.admit(tid,'当前项目正在提交');try{const state=await this.idleState(tid);if(payload.input_version!==state.input_versions.review)throw new BusinessError(409,'审查文件已变化');await business(this.ctx,'review_input',{task_id:tid,bids:payload.bids});return await this.state(tid)}finally{this.release(tid)}}
 async saveBidder(tid,payload){
  this.admit(tid,'当前项目正在提交');
  try{await this.idleState(tid);return await business(this.ctx,'route',{method:'PUT',path:'/projects/'+tid+'/bidder',body:payload})}
  finally{this.release(tid)}
 }
 async requireCurrent(tid,kind,state){
  if(state.lot&&!state.lot.current)throw new BusinessError(409,'共享招标原文或解读已变化，请重新创建标项工作空间');
  if(kind==='discover'&&(state.lot?.current||state.lot_candidates))return;
  if(kind==='outline'&&manualDirectoryCurrent(state))return;
  const record=(await this.latestRecord(tid,kind))?.record;
  if((['guide','promises'].includes(kind)&&state.build_preparation[kind]!=='ready')||(!['guide','promises'].includes(kind)&&(!record||record.input_version!==state.input_versions[kind]||(await this.projection(record)).state!=='completed')))throw new BusinessError(409,{analyse:'解读依据已变化，请重新解读',outline:'目录依据已变化，请重新生成目录',guide:'写作指引依据已变化，请重新生成写作指引',promises:'承诺清单依据已变化，请重新生成关键事实与承诺'}[kind]);
 }
 async currentAction(tid){return jsonFile(join(actions,tid,'latest.json'))}
 async requestSectionRevision(tid,session,items,signal){return requestSectionRevision(this,tid,session,items,signal)}
 async action(tid,payload,options={}){
  if(this.workflows.active(tid)&&this.workflows.records.get(tid)?.id!==options.workflowId)throw new BusinessError(409,'项目自动流程正在执行，请先停止');
  this.admit(tid,'操作正在提交，请读取最新状态');
  try{
   if(!instructions[payload.kind]||typeof payload.request_id!=='string'||payload.request_id.length<8)throw new BusinessError(422,'操作参数无效');
   if(payload.read_only!==undefined&&(typeof payload.read_only!=='boolean'||payload.read_only&&payload.kind!=='revise'))throw new BusinessError(422,'read_only只接受布尔值，且只读核验使用revise阶段');
   const dir=join(actions,tid);await mkdir(dir,{recursive:true});const key=createHash('sha256').update(payload.request_id).digest('hex');const path=join(dir,key+'.json');const hash=createHash('sha256').update(JSON.stringify(payload)).digest('hex');const old=await jsonFile(path);
   if(old){if(old.payload_hash!==hash)throw new BusinessError(409,'同一请求的操作内容已变化');return {session_id:old.session_id,action_id:old.action_id,replayed:true}}
   const active=await jsonFile(join(dir,'latest.json'));
   if(active&&active.end_seq==null&&!active.stopped_at&&this.executionOwners.get(tid)?.actionId===active.action_id&&this.executionOwners.get(tid)?.waitingForIdle&&this.ctx.agents.get(active.session_id)?.status==='running')throw new BusinessError(409,'当前项目阶段正在执行，请直接按已收到的阶段指令完成所选范围，不要再次调用run启动阶段');
   await this.settling.get(tid);let state=await this.state(tid);if(['running','needs_input'].includes(state.execution?.state))throw new BusinessError(409,'当前执行尚未结束');
   if(state.lot&&!state.lot.current)throw new BusinessError(409,'共享招标原文或解读已变化，请重新创建标项工作空间');
   if(state.lot){const parent=await this.workflows.snapshot(state.lot.parent_id);if(['running','needs_input'].includes(parent?.state)&&(!options.workflowId||parent.current_lot_id!==tid))throw new BusinessError(409,'请等待当前包完成，或先停止项目自动流程');}
   if(state.lot&&payload.kind==='discover')throw new BusinessError(409,'包内不再重复分包');
   if(!state.lot&&!['discover','analyse'].includes(payload.kind)&&(!state.lot_candidates||['multiple','uncertain'].includes(state.lot_candidates.kind))&&!(payload.kind==='review'&&state.review.mode==='external'&&!state.lot_candidates))throw new BusinessError(409,'请先确认标项并进入对应标项工作空间');
   if(payload.kind==='analyse'&&!state.lot&&(!state.lot_candidates||['multiple','uncertain'].includes(state.lot_candidates.kind)))throw new BusinessError(409,'请先选择参与包，再进入包内解读');
   if(payload.resume!==undefined&&typeof payload.resume!=='boolean'||Boolean(payload.resume)!==Boolean(payload.resume_action_id))throw new BusinessError(422,'继续任务须同时提供resume=true和原resume_action_id');
   if(payload.resume){
    if(!['body','build','revise'].includes(payload.kind)||!/^([a-f0-9]{64})$/.test(payload.resume_action_id))throw new BusinessError(422,'请选择需要继续的原制作或修订动作');
    let original=await jsonFile(join(dir,payload.resume_action_id+'.json'));
    if(!original||original.task_id!==tid||original.kind!==payload.kind)throw new BusinessError(409,'原动作不属于当前项目/包或操作类型');
    if(payload.input_version!==state.input_versions[payload.kind])throw new BusinessError(409,'操作依据已变化，请读取当前状态后继续');
    if(payload.sections?.length&&JSON.stringify(payload.sections)!==JSON.stringify(original.sections)||payload.instruction!==undefined&&payload.instruction!==original.instruction||payload.read_only!==undefined&&payload.read_only!==original.read_only)throw new BusinessError(409,'继续任务不能更换原范围、要求或只读权限，请另行明确新操作');
    // A root request can already be inside revise. Follow its actual durable chain,
    // rather than copying the old root's unspent repair budget or replaying it.
    const latest=await this.currentAction(tid),rootId=original.repair_of??original.action_id;
    if(latest?.repair_of===rootId&&latest.task_id===tid)original=latest;
    if(original.source_version!==state.input_versions.outline||original.directory_basis!==directoryBasis(state))throw new BusinessError(409,'原任务来源已变化，请核对当前依据后明确新操作');
    payload={...payload,kind:original.kind,input_version:state.input_versions[original.kind],resume_action_id:original.action_id,sections:original.sections,instruction:original.instruction,read_only:original.read_only,...(original.kind==='outline'?{page_target:state.directory?.content.page_target??null,numbering:state.directory?.content.numbering??'decimal'}:{})};
    options={...options,resumeOf:original.action_id,continuedActionIds:validationActions(original),repairOf:original.repair_of,outlineRepairCount:original.repair_count,chapterRepairCount:original.chapter_repair_count,repairNext:original.repair_next,revisionItems:original.revision_items,sectionRevision:original.section_revision,pendingOutlineCorrection:original.outline_correction,outlineCorrection:original.correction};
   }
   if(options.revisionItems){
    if(payload.resume)options.revisionItems=options.revisionItems.map(item=>{
     const section=state.body_sections.find(s=>s.path===item.path);
     return section?.status==='ready'&&section.input_basis===item.input_basis&&section.validated_action_ids?.includes(payload.resume_action_id)?{...item,content_hash:section.content_hash}:item;
    });
    checkRevisionInputs(options.revisionItems,state);
   }
   await this.freezeAnalysis(tid);
   if(payload.input_version!==state.input_versions[payload.kind])throw new BusinessError(409,'操作依据已变化，请刷新页面后继续');
   let bidderSnapshot;
   if(['guide','promises','body','revise','build'].includes(payload.kind))bidderSnapshot=await business(this.ctx,'bidder_snapshot',{task_id:tid});
   if(payload.kind==='review'){const selection=state.source_selection;if(!selection.main)throw new BusinessError(422,'请选择招标文件');if(state.review.mode==='external'&&!state.review.bids.length||state.review.mode==='platform'&&!state.body_sections.some(s=>state.body_files.includes(s.path)))throw new BusinessError(422,'尚无待审核投标文件或正文')}
   const files=new Set(state.files.map(f=>f.path));
   if(payload.kind==='outline'&&!requiredAnalysis.every(n=>files.has('analysis/'+n)))throw new BusinessError(409,'八份招标解读尚未全部生成');
   if(['guide','promises','body','revise','build'].includes(payload.kind)&&!state.directory)throw new BusinessError(409,'尚未生成投标目录');
   if(['promises','revise'].includes(payload.kind)&&!files.has('body/写作指引.md'))throw new BusinessError(409,'尚未生成写作指引');
   if(payload.kind==='revise'&&!files.has('body/关键事实与承诺.md'))throw new BusinessError(409,'尚未生成关键事实与承诺');
   if(['body','build'].includes(payload.kind)){
    const stale=Object.entries(state.build_preparation).filter(([,status])=>status==='stale').map(([stage])=>stage==='guide'?'写作指引':'关键事实与承诺');
    if(stale.length&&!options.repairOf&&!(payload.kind==='build'&&(options.workflowId||state.directory_update?.pending)))throw new BusinessError(409,stale.join('、')+'的依据已变化，请在对应页签核对、编辑并保存后继续；已有正文保留');
   }
   const dependencies={outline:'analyse',guide:'outline',promises:'guide',body:'outline',revise:'promises',build:'outline'};if(dependencies[payload.kind])await this.requireCurrent(tid,dependencies[payload.kind],state);
   let directoryUpdateVersion;
   if(payload.kind==='build'&&state.directory_update?.pending){
    directoryUpdateVersion=payload.directory_update_version??(options.workflowId?state.directory_update.version:undefined);
    if(directoryUpdateVersion!==state.directory_update.version)throw new BusinessError(409,'目录变更计划已变化，请刷新后按当前目录重新制作');
    state=await business(this.ctx,'prepare_directory_update',{task_id:tid,version:directoryUpdateVersion});
   }else if(payload.directory_update_version!==undefined)throw new BusinessError(409,'目录变更计划已变化，请刷新后继续');
   if(payload.kind==='outline'){if(!Object.hasOwn(payload,'page_target'))throw new BusinessError(422,'请选择目标篇幅或不限篇幅');await business(this.ctx,'outline_options',{task_id:tid,page_target:payload.page_target,numbering:payload.numbering})}
   const sections=payload.sections??[];
   if(sections.length&&(!['body','revise'].includes(payload.kind)||sections.some(s=>!state.body_sections.some(b=>!b.generated_checklist&&b.volume===s.volume&&b.title===s.title))||new Set(sections.map(s=>JSON.stringify(s))).size!==sections.length))throw new BusinessError(422,'所选章节不属于当前目录');
   if(payload.kind==='body'&&!sections.length)throw new BusinessError(422,'请选择需要生成的章节');
   if(payload.kind==='revise'&&(!sections.length||!payload.instruction?.trim()))throw new BusinessError(422,'请选择修改章节并填写修改要求');
   if(['discover','analyse'].includes(payload.kind)&&!state.lot){
    await business(this.ctx,'sources',{task_id:tid,main_file:payload.main_file,supplements:payload.supplements??[]});
   }
   const cwd=join(dataRoot,'workspace',tid);await this.skillsLink(cwd);
   await writeFile(join(locks,tid),String(process.pid),{flag:'wx'});
   let handle;const previous=await jsonFile(join(dir,'latest.json'));
   try{
    handle=await this.conversation(tid,this.ctx.agentDefaultModel.currentSelection(),options.agent);if(!options.agent&&handle.agent.status==='running')throw new BusinessError(409,'项目会话正在执行，请等待或停止当前对话');const sessionId=handle.agent.id;
    if(this.ctx.workingDirectory.get(handle.agent.session)!==cwd)await this.ctx.workingDirectory.set(handle.agent,cwd);
    const model=await this.select(payload.kind,this.modelSelection(handle.agent));
    const {maxTokens,...selection}=model;
    handle.agent.model.select(selection);handle.agent.options.maxTokens=maxTokens;
    this.ctx.get('permissionPresets')?.set(handle.agent.session,'danger-full-access');
    if(this.ctx.get('sessionTitle'))await this.ctx.sessionTitle.rename(handle.agent.session,state.task.title);
    const section_paths=payload.kind==='build'?buildSectionPaths(state):state.body_sections.filter(s=>!s.generated_checklist&&sections.some(p=>p.volume===s.volume&&p.title===s.title)).map(s=>s.path);
    const history_before_seq=options.agent?(handle.agent.session.snapshotEvents().findLast(e=>e.type==='turn/start')?.seq??0):handle.agent.session.seq;
    const record={...(options.workflowId?{workflow_id:options.workflowId}:{}),...(options.repairOf?{repair_of:options.repairOf}:{}),repair_count:options.outlineRepairCount??0,chapter_repair_count:options.chapterRepairCount??0,...(options.resumeOf?{resume_of:options.resumeOf}:{}),continued_action_ids:options.continuedActionIds??[],...(options.revisionItems?{revision_items:options.revisionItems}:{}),...(options.sectionRevision?{section_revision:options.sectionRevision}:{}),source_version:state.input_versions.outline,directory_basis:directoryBasis(state),authorized_section_paths:payload.kind==='build'&&!directoryUpdateVersion?state.body_sections.filter(s=>!s.generated_checklist).map(s=>s.path):section_paths,...(options.repairNext?{repair_next:options.repairNext}:{}),...(options.outlineCorrection?{correction:options.outlineCorrection}:{}),...(options.pendingOutlineCorrection?{outline_correction:options.pendingOutlineCorrection}:{}),history_before_seq,action_id:key,start_seq:handle.agent.session.snapshotEvents().length,session_id:sessionId,task_id:tid,kind:payload.kind,read_only:payload.read_only===true,instruction:payload.instruction??'',model,payload_hash:hash,input_version:(await business(this.ctx,'state',{task_id:tid})).input_versions[payload.kind],created_at:Date.now(),sections,section_paths,...(directoryUpdateVersion?{directory_update_version:directoryUpdateVersion}:{}),...(['discover','analyse'].includes(payload.kind)?{analysis_sources:await business(this.ctx,'analysis_source_version',{task_id:tid})}:{}),...(payload.kind==='analyse'?{analysis_document_index:0,analysis_document_saved:false,parallel_analysis:true}:{}),...(['discover','analyse'].includes(payload.kind)?{analysis_before:Object.fromEntries(state.files.map(f=>[f.path,f.hash]))}:{})};
    if(['body','revise','build'].includes(record.kind)){
     const previousReview=options.resumeOf?await jsonFile(join(dir,options.resumeOf+'.json')):null;
     // 目录回修可能删除章节或将其改为目录容器；只延续当前目录仍有的章节。
     const inherited=(previousReview?.writer_required_paths??[]).filter(path=>state.body_sections.some(s=>!s.generated_checklist&&s.path===path));
     record.writer_required_paths=[...new Set([...section_paths,...inherited])];
    }
    await atomic(path,record);await atomic(join(dir,'latest.json'),record);
    if(['discover','analyse'].includes(payload.kind))await recordEvidenceReads(tid,key,{sources:{},coverage:{},invalid:false});
    // 目录调整后没有要写的章节：由程序直接合册，模型只汇报回执。
    let assemblyReceipt;
    if(assembleOnly(record)){try{const value=await business(this.ctx,'tool',{name:'docx_assemble_volume',parameters:{}},{taskId:tid,sessionId,callId:'program-assemble-'+key});assemblyReceipt=typeof value==='string'?value:JSON.stringify(value)}catch(error){assemblyReceipt='[合册失败] '+error.message}}
    const prompt=nativeToolDiscipline+(['body','build','revise'].includes(record.kind)?'\n章节操作统一由run_body_writers派发子Agent。完成后主线程必须实际docx_section_read回读各章，再用review_body_results逐章登记modified/satisfied/incomplete及真实位置。不能把采用记录重绑或校验通过当作业务修复完成；无需改动要说明原已满足的证据。所有本轮事项完成后才继续合册；未完成如实报告。':'' )+'\n当前唯一阶段：'+payload.kind+'。只执行本次页面动作；已有其他阶段成果不改变本轮目标。\n'+(record.read_only?readOnlyInstruction:instructions[payload.kind])+(directoryUpdateVersion?'\n本轮按已保存目录增量重新制作。程序已同步未变章节的有效写作准备，只生成本轮允许路径中的新增与重写章节。删空全部子标题的父章必须独立重写，即使已有父正文也须重写。本轮章节全部校验通过后必须调用 docx_assemble_volume 合册：缺口章节已带批注，缺口只作为待处理提示，不阻止发布，也不是跳过合册的理由。节点带「整合要求」或「重写要求」时，先按其同步本章写作指引选材、补登所需事实与承诺，再由写手逐项响应并入要求、落实重写要求。改名、调序、移动及其他未列入范围的章节保留，不执行正文归集或扩大改写范围。新增事实和待补按preparation.md处理，已有确认承诺保留；两份准备就绪后继续本轮写手和合册。':'')+(payload.instruction?'\n本次用户具体要求：'+payload.instruction:'')+(payload.kind==='review'?'\n审核中的招标条款歧义、来源冲突、外部事实或证明不足，直接在报告“需确认”中列出原文依据、影响及尚待确认的范围，继续完整审核，不调用ask_user_question让用户逐项裁决。只有缺少开始审核所必需的文件或无法识别受审对象才提问；修改业务规则或替用户作新的承诺须询问。':'')+'\n页面输入：'+JSON.stringify(payload)+'\n制作状态：'+JSON.stringify(state.build_preparation)+'；目录篇幅：'+JSON.stringify(state.directory?.content.page_target??null)+(bidderSnapshot?'\n已确认投标主体信息（唯一身份依据，仅供本轮明确任务使用，不构成新增填写授权）：'+JSON.stringify(bidderSnapshot)+'。仅在本轮明确要求涉及这些字段时使用已有值，不再次提问；不因快照、缺口或通用技能而扩大任务范围。公司资质与业绩只检索本主体；写作素材全库共用，使用方式遵守当前阶段。':'')+'\n'+(payload.kind==='outline'?'当前工作目录是本项目；只使用 work/、sources/ 或 skills/ 开头的相对路径，禁止拼接项目编号或绝对路径。':taskPathContext(tid))+'\n来源集合以当前任务 work/parse/sources.json 为准。';
    if(payload.kind==='review'){await mkdir(join(cwd,'work/review/runs'),{recursive:true});try{await lstat(join(cwd,'work/review/runs',key.slice(0,16)+'.md'));throw new BusinessError(409,'本轮报告路径已存在，请重新发起审核')}catch(error){if(error.code!=='ENOENT')throw error}}
    const outlineContext=payload.kind==='outline'?await business(this.ctx,'outline_begin',{task_id:tid,action_id:key}):null;

    const currentDirectory=state.directory&&!['outline','discover','analyse'].includes(payload.kind)?'\n当前有效投标目录：'+JSON.stringify({contract:'tender.directory/tender-response-docs@1',artifact_id:state.directory.artifact_id,content_seq:state.directory.content_seq})+'。当前上下文已有本版本所需内容则复用；缺失时先用read_artifact的index查看范围，再按section读取当前章节及其依据，必须传索引返回的content_seq、完整册名volume和section_path；不传空册名。只有确需完整全局JSON才用full。人工调整是当前目录依据，不沿用旧标题、顺序、层级。':'';
   const stageSkill={discover:'document-parse 和 tender-analysis',analyse:'document-parse 和 tender-analysis',outline:'tender-outline',review:'tender-review',guide:'tender-body',promises:'tender-body',body:'tender-body',build:'tender-body',revise:'tender-body'}[payload.kind];const stageHelp=payload.kind==='discover'?'\n无需生成解读，使用检索和原文读取定位包件。':'\n本轮先用 skill 加载 '+stageSkill+'；仅在该技能列出资料时读取 skills/<技能名>/ 下的实际路径，不猜测 references 文件，共享资料位于 skills/_shared/。文件读取使用 read 的 file_path 参数并填写项目相对路径，不传空对象，不拼接绝对路径；write 必须同时传 file_path 和 content。'+(options.workflowId?'本次属于自动流程，阶段完成后由程序进入下一阶段，不提示用户手动启动下一步。':'');const sectionHelp=['build','body','revise'].includes(payload.kind)?'\n读取当前目录时必须使用 read_artifact，contract 必填且固定为 tender.directory/tender-response-docs@1；先调用 {"contract":"tender.directory/tender-response-docs@1","view":"index"}，如需章节再传 contract、view=section、volume 和 section_path。不能把目录成果猜成 work/outline 下的文件。需要提问时 ask_user_question仅用于授权范围外的具体决策，不能询问用户来替代原文解读；questions必须是原生对象数组。\n本轮允许处理的 DOCX 完整路径（逐字复制，必须包含 body/；文件是否存在以状态为准）：'+JSON.stringify(state.body_sections.filter(item=>section_paths.includes(item.path)).map(item=>({path:item.path,title:item.display_title??item.title,volume:item.volume,status:item.status})))+'。不得省略 body/ 或猜测路径。':'';const preparationHelp=['build','body','guide','promises'].includes(payload.kind)?'\n制作准备：生成指引前读取 skills/tender-body/references/guide-format.md。写作指引的准确路径是 work/body/写作指引.md，关键事实与承诺的准确路径是 work/body/关键事实与承诺.md；普通文件工具使用当前项目下的 work/ 相对路径。严格按顺序执行：主线程调用 run_preparation_writer(stage="guide")完成缺失或过时指引，再调用 run_preparation_writer(stage="promises")完成缺失或过时承诺。已有ready准备直接复用。guide单独动作产出指引即结束，不提问；指引缺口按原技能由plan_guide程序登记。本轮用户原话和原始要求由程序直接下发，不让模型转述或冒充新增确认。准备子任务按tender-body技能第1步执行本阶段原有细则。工具报告预检阻断时保留所选原件和范围，按回执结束本轮；承诺写手返回后主线程复核事实及逐章批注待办，人员、承诺、偏离按默认响应与Word批注处理，不单独询问；只有精读原件后仍无法解决、既有授权未覆盖的真实冲突或互斥选择才集中提问，真实答复自动记入清单。多包承诺仍由主线程用lot_input_context / plan_lot_inputs登记。不要对关键事实与承诺调用 validate_body。每章完成后对其实际正文路径调用 validate_body；只有完整build在全部所需事项处理后调用docx_assemble_volume，单独body或revise不合册。该工具不会替你创建文件。正文修改唯一使用 edit_docx；先用 docx_section_read 获取实际段落序号和原文，edits 必须传原生数组而非 JSON 字符串；替换示例 {"para":1,"action":"replace","find":"实际原文","text":"新文本"}，插入示例 {"para":1,"action":"insert_after","text":"新段落"}。正文生成（含单节）与整本制作统一调用run_body_writers；若发现实际错选，先用return_guide_material按节退回、重选，再派发本节；资料清单由合册按实际并入内容生成，程序按独立章节派发并在空位补派，主线程不预先建节；单节也由同一正文写手处理；主线程不绕过本章准备直接写正文，局部修订沿revise原范围执行。报价相关内容统一不填写、不改写，只注入完整原文并用docx_comment_add请用户后续补充，不发起补充提问；报价空位不列入待答事实，也不作为已确认报价。原文已有的 Word 格式件先省略 markdown 调用 docx_section_create 建空节，再用 docx_source_inject 按目录依据的真实文件名及格式区段行号注入；docx_section_read 后用 edit_docx 只填已确认的必要空位，保留原文条款、表头、列数、合并格和签章栏，缺值保留原空白并加批注。独立格式附件才整文件注入；证明材料插入实际原件。技术整章无适用素材或注入章节未覆盖要求时，按 section-writing.md 推理撰写：缺料整节用 docx_section_create 传完整 Markdown 正文，补写用 edit_docx；用户授权撰写同理；目录容器不创建独立正文文件。其他 DOCX 工具的 text 是纯文本。写作指引子任务用guide_candidates列候选并用plan_guide保存，选材按guide-format.md；按材料需求分行，年份逐年对账，技术章至少源二级完整复制。原件和格式件缺料只批注；技术章节缺料推理撰写并批注。承诺写手先精读匹配资料，记录已知事实、默认响应和逐章Word批注待办；仅授权范围外的具体决策交回主线程，人员、服务承诺、偏离和缺料不交回问卷。不得把交接格式、子任务身份、流程或交接说明写进关键事实与承诺.md，清单文件的内容和组织沿用原技能规则。承诺清单按实际内容组织Markdown；真实用户值保留，机器错误缺口追加带出处的更正并明确旧项失效。答复为待确认时保留缺口，不要将其当成具体承诺；若准备状态为 ready 且无新事实或具体纠错线索则直接复用；发现漏读或错误缺口时，用run_preparation_writer(stage="promises",correction="具体问题及出处")定向追加更正，保留既有确认值；未就绪的已有清单先读取并保留原文，仅在本轮允许时补充。':'';const lotHelp=state.lot?(['build','body','promises'].includes(payload.kind)?'\n多包专用输入契约优先于通用承诺写法：指引ready后调用lot_input_context，依据本包真实目录、模板空位和原文，按实际章节逐批调用plan_lot_inputs追加未登记事项；工具返回remaining时继续登记。最终覆盖全部slots及每章section_decisions，完整前不能提问或写正文。模板外正文所需的缺失事实也登记。相同事实或生成规则合并多个slot；序号、成稿定位和基于真实事实生成的响应说明使用derived，填写rule和depends_on（本清单事实id或实际body路径），这是生成规则而非已确认事实，不向用户追问页码；条件性填写按真实来源登记；人员匹配和服务承诺、偏离采用默认响应或批注待补，不编造企业能力；报价空位原位保留，仅加Word批注，不提问、不阻断制作。section_decisions包含所有章节（含无slot章节）。按当前实际已确认bidder快照路径预填主体，原文已有客观事实用source逐字片段；采购限价、评分门槛不是我方报价或已承诺值。不得猜税率、报价、团队、项目日期或企业资质。无固定业务字段表，每份文件独立判断。工具生成关键事实与承诺，不能write/edit。pending非空必须用ask_user_question逐项提问，questions.id逐字等于pending.id；每项优先自由填写具体值，也可提供暂不提供选项；不能将确认填写这种操作选项当实际事实，然后立即结束本轮。页面答复由程序记入文档并记录ready，返回后读取build_preparation复用；不得从聊天自由改写或把待确认标成ready。批注待补即使required也不阻断正文；只有origin=input且仍待答的授权范围外具体决策才等待。只在lot_inputs.ok=true后派发写手或写正文。':'' ):'';const stagePrompt=assembleOnly(record)?'当前唯一阶段：build。本轮按已保存目录增量重新制作，没有新增或重写的章节，程序已直接合册。请依据以下回执如实说明草稿或发布结果、仍有的阻断和待处理缺口，然后结束本轮，不调用工具：\n'+assemblyReceipt:payload.kind==='analyse'?'本轮只调用 run_parallel_analysis 工具。该工具由程序安排两个解读 Agent，处理完成或报错后立即结束本轮，不自行写入、不调用其他工具。':payload.kind==='discover'?await analysisTopicPrompt(record,state):(payload.kind==='review'?prompt+'\n审查阶段只使用当前可见工具，写入报告后直接结束；不要调用 update_task_progress、docx 写入工具或 ooo_bidpliot_read。tender-review 只有 SKILL.md，没有 references/ 目录，不要猜测审查清单文件。\n本轮只调用save_review_report提交完整content_md，业务列自由组织，最后两列为招标依据、投标依据，填写来源编号和行号，如d1L12或d1L12-L15，多个用中文分号分隔，程序换为真实文件名及行号。全部表在前、说明在后，保存位置由程序绑定；不使用write/edit或历史报告路径。\n平台解读是否针对当前来源有效：'+(state.analysis_current?'是':'否，不能依赖既有解读，请以本轮原文为准'):outlineContext?prompt+'\n本轮目录输入：'+JSON.stringify(outlineContext)+(record.correction?'\n本轮程序转交的定向回修（原文纠错线索，不是用户新决定）：'+record.correction+'。核对原文后完整重新登记items与structure及编排，不直接复用旧compilation；保留未涉及内容和真实用户决定。':''):prompt)+stageHelp+sectionHelp+preparationHelp+(payload.kind==='discover'?'\n检索所有来源的包件线索，阅读上下文，调用identify_lots登记结果；不生成结构解读。':'')+(state.lot?'\n本次唯一投标标项：'+state.lot.label+'。八份解读、目录、正文及审查仅针对该包。每份解读标题标明本包名称，提取公共要求和本包专属要求，标注适用范围；不得混入其他包的资格、分值、服务或报价要求。共享原文仍须回查，不能把父项目解读当成本包成果。不调用identify_lots重新划包。':'')+lotHelp+currentDirectory+(['analyse'].includes(payload.kind)?'\n本轮生成前约束：依据填写来源编号与实际行号，如d1L12或d1L12-L15；后台绑定实际版本和整行。按一份主题完成取证与写入，再进入下一份。未明确/未检出事项和页面来源角色放全部表格后的说明，不硬配项目概况id。有勾选项时仅采用实际选中分支及其附属条件；价格锁定期不能写成响应有效期。评分明细置于方法概述之前；所有实际评分项完整保留，混合多包一行不得因他包分支而整行略过，先修正全部排除范围。标题/纯表头仅作导航，不作为具体义务、数值或否决后果的依据；回读实际业务行。商务技术要求必须纳入已选可读全文分散出现的源代码/软件代码、知识产权、驻场、赔偿全部实际条款，不限需求章或合同模板。无命中结论限实际检查范围。主文嵌入的独立文件不展开、不解读、不自动追问，用户另行上传并选为补充来源后才纳入；直接可读的附件章节仍包含。合同模板及正文相关要求按实际文件完整处理。':'')+'\n阶段交接：页面回答已自动送达时直接使用，不要再调用 ooo_bidpliot_answer 提交相同答复，也不要重复启动当前阶段。用户原始消息和问答保留；旧阶段工具执行记录按路径归档，不能把旧结论当作当前证据。八份解读及用户裁决以work/analysis/下的现行文件（含clarifications.md）为准；主体、目录和制作承诺使用当前版本，完整引用须回查work/parse/原文。正文、准备文件及现有质量校验按本阶段技能读取执行。';
    const operationHelp=payload.kind==='body'?(record.resume_of?'\n本轮继续原生成任务，仅补尚未完成项；本链已完成章节复用，不重新生成。':'\n本轮是明确的所选章节生成任务；没有附加文字也执行，已有章按本轮要求重新制作，不能仅校验旧稿就声称已重新生成。内容无需变化时如实汇报核验复用，不为制造修改时间改字。'):'';
    const correctionHelp=record.revision_items?'\n本轮为系统交回的定向修订，逐章映射如下（不是用户新增事实）。仅将各章自身事项通过run_body_writers交给子Agent，主线程回读核对，保持原任务范围，不直接写入或合册：'+JSON.stringify(record.revision_items):'';
    record.prompt=stagePrompt+operationHelp+correctionHelp;
await this.updateRecord(record,{prompt:record.prompt});await this.syncStageTools(handle.agent,record);
    if(options.workflowId&&this.workflows.records.get(tid)?.state!=='running')throw new BusinessError(409,'自动流程已停止，未启动本阶段');
    if(!options.agent)handle.agent.followup(createUserMessage({content:[{type:'text',text:record.prompt}],source:{kind:'ooo-bidpliot-stage',stage:payload.kind,actionId:key,userInstruction:payload.instruction??''}}));
    this.track(handle,tid,key);return {session_id:sessionId,action_id:key,instructions:record.prompt,replayed:false};
   }catch(e){await unlink(join(locks,tid)).catch(()=>{});await unlink(path).catch(()=>{});if(previous)await atomic(join(dir,'latest.json'),previous);else await unlink(join(dir,'latest.json')).catch(()=>{});throw e}
  }finally{this.release(tid)}
 }
 async freezeAnalysis(tid,sessionId){const entry=await this.latestRecord(tid,'analyse');if(!entry||(sessionId&&entry.record.session_id!==sessionId)||entry.record.analysis_progress)return;const view=await this.projection(entry.record);if(['running','needs_input'].includes(view.state))return;const state=await business(this.ctx,'state',{task_id:tid});await this.updateRecord(entry.record,{analysis_progress:analysisProgress(state.files,entry.record.analysis_before,entry.record.created_at)})}
 async preparationProblem(tid,sessionId,message){const record=await jsonFile(join(actions,tid,'latest.json'));if(record?.session_id===sessionId)await this.updateRecord(record,{preparation_error:message})}
 async writeReviewState(record,finished_state,review_error){await this.updateRecord(record,{finished_state,review_error})}
 async verifyCompleted(tid){
  const record=await jsonFile(join(actions,tid,'latest.json'));
  if(!record?.section_revision&&!record?.outline_correction&&record?.outcome?.state==='completed'&&['outline','guide','promises','body','revise','build'].includes(record.kind)&&(await this.projection(record)).state==='completed')await this.updateRecord(record,{verified_completed_at:Date.now()});
 }
 async finishReview(record,handle){let finished=this.executionView(record,handle.agent).state;let review_error;if(finished==='completed'&&!record.stopped_at){try{await business(this.ctx,'review_finish',{task_id:record.task_id,session_id:record.session_id})}catch(error){finished='failed';review_error=error.message}}await this.writeReviewState(record,finished,review_error)}
 async recoverReview(record){if(record.finished_state||this.settling.has(record.task_id))return false;const handle=await this.handle(record);if(handle.agent.status==='running')return false;await this.finishReview(record,handle);return true}
 track(handle,tid,actionId){
  const owner={actionId,agent:handle.agent,waitingForIdle:true};this.executionOwners.set(tid,owner);
  const done=handle.agent.whenIdle().then(async()=>{
   owner.waitingForIdle=false;owner.endSeq=handle.agent.session.snapshotEvents().at(-1)?.seq;
   owner.questions=structuredClone(this.ctx.sessionProjections.snapshot(handle.agent.session,['userQuestions']).values.userQuestions??{});
   await this.ctx.sessions.flush(handle.agent.session);
   let record=await jsonFile(join(actions,tid,'latest.json'));if(record?.action_id!==actionId)return;
   let view=this.executionView(record,handle.agent);
   if(view.state==='completed'&&!record.stopped_at&&!record.input_reminded&&['build','body','promises'].includes(record.kind)){
    const state=await business(this.ctx,'state',{task_id:tid});
    if(state.lot){const inputs=await business(this.ctx,'lot_inputs_status',{task_id:tid});if(inputs.pending.length){
     await this.updateRecord(record,{input_reminded:true,outcome:null,end_seq:null});
     await this.applyStageTools(handle.agent,'lot-confirm');
     owner.waitingForIdle=true;delete owner.endSeq;
     handle.agent.followup(createUserMessage({source:{kind:'ooo-bidpliot-input-confirmation'},content:[{type:'text',text:'本包编制输入尚未确认，正文未放行。本次仅补一次原生提问：使用下列真实id一次ask_user_question，然后立刻停轮。不能写入、派发或重建清单。待确认项：'+JSON.stringify(inputs.pending)}]}));
     await handle.agent.whenIdle();owner.waitingForIdle=false;owner.endSeq=handle.agent.session.snapshotEvents().at(-1)?.seq;owner.questions=structuredClone(this.ctx.sessionProjections.snapshot(handle.agent.session,['userQuestions']).values.userQuestions??{});await this.ctx.sessions.flush(handle.agent.session);
     record=await jsonFile(join(actions,tid,'latest.json'));view=this.executionView(record,handle.agent);
    }}
   }
   await this.updateRecord(record,{outcome:{state:view.state,error:view.error,questions:view.questions},...(view.state==='needs_input'?{}:{end_seq:owner.endSeq})});
   record=await jsonFile(join(actions,tid,'latest.json'));
   if(record.kind==='review')await this.finishReview(record,handle);
   if(record.kind==='analyse')await this.freezeAnalysis(tid,record.session_id);
   if(!record.outline_correction&&['guide','promises'].includes(record.kind)&&this.executionView(record,handle.agent).state==='completed'){
    try{await business(this.ctx,'record_preparation',{task_id:tid,stage:record.kind,session_id:record.session_id})}catch(error){await this.preparationProblem(tid,record.session_id,error.message)}
   }
   record=await jsonFile(join(actions,tid,'latest.json'));
   if(record?.action_id===actionId){await this.verifyCompleted(tid);const projected=await this.projection(record);if(projected.state!=='needs_input')await this.applyStageTools(handle.agent,undefined);return projected}
  }).catch(e=>{console.error('ooo-bidpliot execution persistence:',e.message)}).finally(async()=>{
   await unlink(join(locks,tid)).catch(()=>{});
   if(this.settling.get(tid)===settlement){this.settling.delete(tid);this.executionOwners.delete(tid)}
  });
  const settlement=done.then(async view=>{
   const record=await jsonFile(join(actions,tid,'latest.json'));
   if(record?.action_id!==actionId)return view;
   return this.continuePreparationRepair(record,view);
  });
  this.settling.set(tid,settlement);
 }

 async continuePreparationRepair(record,view){
  const rootAction=record.repair_of??record.action_id;
  const result=value=>({...value,...(record.repair_of?{repair_of:rootAction}:{})});
  if(!view||this.closed||record.stopped_at||['stopped','needs_input'].includes(view.state))return result(view);
  if(record.preparation_error)return result({...view,state:'failed',error:record.preparation_error});
  const workflow=record.workflow_id?await this.workflows.snapshot(record.task_id):null;
  if(workflow?.state==='stopped')return result({...view,state:'stopped'});
  let next=record.repair_next,outlineCount=record.repair_count??0,chapterCount=record.chapter_repair_count??0;
  const resume=()=>({kind:record.kind,sections:record.sections??[],instruction:record.instruction,resumeOf:record.action_id,completedActions:validationActions(record),...(record.revision_items?{items:record.revision_items}:{})});
  if(record.outline_correction){
   if(outlineCount)return this.repairFailed(record,view,'本轮定向目录回修后仍有未解决事项：'+record.outline_correction);
   outlineCount++;
   const original=resume();
   next={kind:'outline',correction:record.outline_correction,next:record.kind==='revise'?{kind:'guide',next:{kind:'promises',next:original}}:['body','promises'].includes(record.kind)?{kind:'guide',next:original}:original};
  }else if(record.section_revision){
   if(chapterCount)return this.repairFailed(record,view,'本轮集中正文修订后仍有问题，未自动循环');
   chapterCount++;
   const state=await this.state(record.task_id);
   try{checkRevisionInputs(record.section_revision.items,state)}catch(error){return this.repairFailed(record,view,error.message)}
   next={kind:'revise',items:record.section_revision.items,
    sections:record.section_revision.items.map(item=>{const section=state.body_sections.find(s=>s.path===item.path);return {volume:section.volume,title:section.title}}),
    instruction:'按逐章修订请求处理指定现稿，修改后回读并逐章校验，保留其他内容；不重新生成或合册。',next:resume()};
  }else if(view.state!=='completed'||!next)return result(view);
  const state=await this.state(record.task_id);
  const payload={kind:next.kind,request_id:rootAction+':repair:'+outlineCount+':'+chapterCount+':'+next.kind,input_version:state.input_versions[next.kind],
   ...(next.kind==='outline'?{page_target:state.directory?.content.page_target??null,numbering:state.directory?.content.numbering??'decimal'}:{}),
   ...(next.sections?{sections:next.sections}:{}),...(next.instruction?{instruction:next.instruction}:{})};
  try{
   const latest=await this.currentAction(record.task_id);
   if(latest?.action_id!==record.action_id||latest.stopped_at)return result({...view,state:'stopped'});
   if(next.kind==='revise'&&next.items)next.items=next.items.map(item=>{
    const section=state.body_sections.find(s=>s.path===item.path);
    if(!section?.content_hash||section.content_hash!==item.content_hash)throw new BusinessError(409,'上游回修期间原稿已变化，请核对所选章节：'+item.path);
    return {...item,input_basis:section.input_basis};
   });
   await this.action(record.task_id,payload,{workflowId:record.workflow_id,repairOf:rootAction,repairNext:next.next,outlineCorrection:next.correction,
    outlineRepairCount:outlineCount,chapterRepairCount:chapterCount,revisionItems:next.items,resumeOf:next.resumeOf,
    continuedActionIds:next.resumeOf?[...new Set([...(next.completedActions??[]),...validationActions(record)])]:[]});
   return {...await this.settling.get(record.task_id),repair_of:rootAction};
  }catch(error){return this.repairFailed(record,view,'定向回修继续失败：'+error.message)}
 }
 async repairFailed(record,view,error){
  await this.updateRecord(record,{preparation_error:error});
  return {...view,state:'failed',error,repair_of:record.repair_of??record.action_id};
 }

 async stop(tid,sessionId,actionId){const dir=join(actions,tid),record=await jsonFile(join(dir,'latest.json'));if(record?.session_id!==sessionId||(actionId&&record.action_id!==actionId))throw new BusinessError(409,'当前执行已变化');const handle=await this.handle(record);record.stopped_at=Date.now();await this.updateRecord(record,{stopped_at:record.stopped_at});handle.agent.cancel({kind:'user'});await handle.agent.whenIdle();await this.ctx.sessions.flush(handle.agent.session);await this.settling.get(tid);await this.freezeAnalysis(tid,sessionId);await unlink(join(locks,tid)).catch(()=>{});return {ok:true}}
 async answer(tid,sessionId,body){const record=await jsonFile(join(actions,tid,'latest.json'));if(record?.session_id!==sessionId)throw new BusinessError(409,'当前问题已变化');const handle=await this.handle(record);const view=await this.projection(record);const current=view.questions.map(q=>q.callId);if(view.state!=='needs_input'||JSON.stringify(current)!==JSON.stringify(body.call_ids))throw new BusinessError(409,'本次问题已变化，请读取最新问题');
  if(!Array.isArray(body.batches)||body.batches.length!==view.questions.length)throw new BusinessError(422,'请填写全部具体选项');
  const batches=view.questions.map(q=>{const matches=body.batches.filter(b=>b.call_id===q.callId);const answers=matches[0]?.answers;if(matches.length!==1||!Array.isArray(answers)||answers.length!==q.questions.length||new Set(answers.map(a=>a.id)).size!==answers.length||q.questions.some(item=>!answers.some(a=>a.id===item.id)))throw new BusinessError(422,'问题与回答不一致');for(const item of q.questions){const a=answers.find(a=>a.id===item.id);if(!Array.isArray(a.selected)||a.selected.some(v=>typeof v!=='string'||!item.options?.some(o=>o.label===v))||new Set(a.selected).size!==a.selected.length||(!item.multiSelect&&a.selected.length>1)||(a.custom!==undefined&&typeof a.custom!=='string')||(!a.selected.length&&!a.custom?.trim()))throw new BusinessError(422,'请填写有效的选择或说明')}return {callId:q.callId,answers}});
  const scoped=await business(this.ctx,'state',{task_id:tid});
  if(scoped.lot)await business(this.ctx,'lot_inputs_answer',{task_id:tid,action_id:record.action_id,batches});
  else if(['build','body','promises'].includes(record.kind)&&!record.read_only)await business(this.ctx,'single_preparation_answers',{task_id:tid,session_id:sessionId,questions:view.questions,batches});
  await this.syncStageTools(handle.agent,record);
  // A timed question can be pending while the same model turn is still live.
  // Steer its reply into that turn without waiting for the turn to become idle.
  if(handle.agent.status==='running'){for(const batch of batches)if(!this.ctx.userQuestions.answer(handle.agent,batch.callId,{answers:batch.answers}))throw new BusinessError(409,'问题已结束');void this.workflows.continueAfterLiveAnswer(tid,handle.agent,record.action_id).catch(error=>console.error('ooo-bidpliot workflow continuation:',error.message));return {ok:true}}
  await this.settling.get(tid);await writeFile(join(locks,tid),String(process.pid),{flag:'wx'});
  try{await this.updateRecord(record,{outcome:null,end_seq:null,start_seq:handle.agent.status==='running'?handle.agent.session.snapshotEvents().findLast(e=>e.type==='turn/start').seq:handle.agent.session.snapshotEvents().length});if(record.kind==='review')await this.writeReviewState(record,undefined);for(const batch of batches){if(!this.ctx.userQuestions.answer(handle.agent,batch.callId,{answers:batch.answers}))throw new BusinessError(409,'问题已结束')}this.track(handle,tid,record.action_id);return {ok:true}}catch(e){await unlink(join(locks,tid)).catch(()=>{});throw e}
 }

 ingestKnowledge(id){
  this.assertOpen();
  if(this.knowledge.has(id))return this.knowledge.get(id).done;
  const controller=new AbortController(),job={controller};this.knowledge.set(id,job);
  job.done=(async()=>{
   const path=join(knowledgeJobs,id+'.json');await writeFile(path,JSON.stringify({id,pid:process.pid}),{flag:'wx'});
   try{await this.runKnowledge(id,controller.signal)}finally{await unlink(path)}
  })().finally(()=>this.knowledge.delete(id));return job.done;
 }
 async runKnowledge(id,signal){
  let handle,stage='parse';
  try{
   const createAgent=async()=>{const cwd=join(dataRoot,'workspace','knowledge');await this.skillsLink(cwd);return this.ctx.agents.create({sessionId:'kb-'+randomUUID(),meta:{cwd,agentPreset:'ooo-bidpliot'},agentOptions:await this.select(),setup:async c=>{await this.ctx.agentPresets.mount(c,'ooo-bidpliot')}})};
   const prepared=await business(this.ctx,'kb_prepare',{id},{signal});
   if(prepared.needs_ocr){handle=await createAgent();await transcribe(this.ctx,prepared,{agent:handle.agent,signal})}
   await business(this.ctx,'kb_parsed',{id},{signal});stage='extract';
   await business(this.ctx,'kb_images',{id},{signal});
   handle??=await createAgent();
   const p=await business(this.ctx,'kb_prompt',{id},{signal});const run=await startSubtask(this.ctx,{parent:handle.agent,signal,role:'knowledge',label:'投标资料整理',prompt:[{type:'text',text:p.prompt}]});
   try{const result=await run.result;signal.throwIfAborted();if(result.stopReason!=='completed')throw await subagentFailure(this.ctx,run,result,'资料整理未完成');const text=result.output.filter(b=>b.type==='text').map(b=>b.text).join('');await business(this.ctx,'kb_finish',{id,metadata:jsonResponse(text)},{signal})}finally{await run.dispose()}
  }catch(e){await business(this.ctx,'kb_fail',{id,stage,error:signal.aborted?'资料处理已中断，请重试':e.message})}finally{await handle?.dispose()}
 }
 close(){
  if(this.closing)return this.closing;
  this.closed=true;
  return this.closing=(async()=>{
   for(const handle of this.handles.values())if(handle.agent.status==='running')handle.agent.cancel({kind:'user'});
   await this.workflows.close();
   if(this.admissions.size){this.admissionDrain=Promise.withResolvers();await this.admissionDrain.promise}
   for(const job of this.knowledge.values())job.controller.abort();
   await Promise.allSettled([...this.knowledge.values()].map(job=>job.done));
   await Promise.allSettled([...this.pendingHandles.values()]);
   const handles=[...this.handles.values()];
   for(const handle of handles)if(handle.agent.status==='running')handle.agent.cancel({kind:'user'});
   await Promise.allSettled(handles.map(handle=>handle.agent.whenIdle()));
   await Promise.allSettled([...this.settling.values()]);
   const results=await Promise.allSettled(handles.map(async handle=>{
    try{await this.sessions.flush(handle.agent.session)}finally{await handle.dispose()}
   }));
   this.handles.clear();this.guardOff?.();this.continuationOff?.();this.turnStopOff?.();this.requestOff?.();this.resumeToolsOff?.();this.refreshToolsOff?.();for(const entry of this.stageTools.values())await entry.fiber?.dispose();this.stageTools.clear();
   const failures=results.filter(result=>result.status==='rejected').map(result=>result.reason);
   if(failures.length)throw new AggregateError(failures,'ooo-bidpliot 会话关闭失败');
  })();
 }
}
