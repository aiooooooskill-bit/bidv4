import {defineTool} from '@deepseek-ai/dsh-tools';
import {ToolExecutionPipeline} from '@deepseek-ai/dsh-tools/pipeline';
import {readFile,writeFile,mkdir,rename} from 'node:fs/promises';
import {resolve,basename,relative} from 'node:path';
import {createHash,randomUUID} from 'node:crypto';
import {business,dataRoot,root,taskPathContext,BusinessError} from './business.mjs';
import {startSubtask,subagentFailure,subtaskRole} from './subtasks.mjs';
import {subtaskTools,subtaskProfiles,writingReadTools,preparationPolicy} from './preset.mjs';
export {startSubtask,subagentFailure} from './subtasks.mjs';
const roles=JSON.parse(await readFile(new URL('./roles.json',import.meta.url),'utf8'));
export const name='bid-business-tools';
export const inject=['agents','tools','subprocess','subagents','llm','systemPrompt','sessionQuery','bidBusiness'];
import {taskForAgent} from './conversations.mjs';
import {chapterTools} from './execution-guard.mjs';
import {analysisAssignment,assignAnalysisWorker,runAnalysisLanes} from './analysis-scheduler.mjs';
const failedAnalyses=new Map();
import {assignPreparationWorker,parentSessionOf} from './preparation-workers.mjs';
import {analysisNotes,notePage,reviewNotes,reconcileNotes} from './analysis-notes.mjs';
import {analysisDocuments,analysisWorkerCommon,analysisWorkerTopic} from './analysis-topics.mjs';
import {recordEvidenceReads,analysisHash,evidenceVersion,evidenceSources} from './analysis-evidence.mjs';
import {setStageToolNames} from './tool-scope.mjs';
import {reserveBodyAssignment,BodyTaskSlots,bodyAssignment,unverifiedAssignments} from './body-assignments.mjs';
import {sectionOperation} from './section-dispatch.mjs';
import {reviewChapters,planTemplateReplacement} from './chapter-review.mjs';
const failurePrefixes={read_company_asset:'[资料读取失败]',search_company_assets:['[检索失败]','[公司资料检索未开始]'],search_references:'[检索失败]',docx_section_create:'[创建失败]',edit_docx:'[修订失败]',docx_section_read:'[读取失败]',docx_material_inject:'[注入失败]',docx_source_inject:'[注入失败]',docx_source_replace:'[替换失败]',docx_image_insert:'[插图失败]',docx_comment_add:'[批注失败]',docx_diagram_insert:['[图示失败]','[图示渲染失败]'],docx_html_figure:['[原型失败]','[原型渲染失败]'],docx_assemble_volume:'[合册失败]',assemble_tender:'[组装失败]',validate_body:'[校验失败]',publish_artifact:'[发布失败]',update_task_progress:'[更新失败]'};
const toolResult=(name,value)=>{if(typeof value==='string'&&failurePrefixes[name]&&[failurePrefixes[name]].flat().some(prefix=>value.startsWith(prefix)))throw new Error(value);return value};
const taskOf=agent=>taskForAgent(agent)??basename(agent.session.header.cwd);
function projectPaths(value,taskId){const cwd=resolve(dataRoot,'workspace',taskId);if(Array.isArray(value))return value.map(item=>projectPaths(item,taskId));if(value&&typeof value==='object')return Object.fromEntries(Object.entries(value).map(([key,item])=>[key,projectPaths(item,taskId)]));return typeof value==='string'&&value.startsWith(cwd+'/')?relative(cwd,value):value}
export async function transcribe(ctx,prepared,exec){
 if(!prepared.needs_ocr)return prepared;
 const {provider,model}=exec.agent.model.current();
 if(!provider||!model)throw new Error('请先选择已配置的模型，再识别图片');
 const info=await ctx.llm.resolveModelInfo(provider,model,exec.signal);
 if(!info.inputModalities?.includes('image'))throw new Error('dsh当前模型未声明图片输入能力，请在已有模型设置中启用图片输入后重试');
 const outputs=[];
 for(const page of prepared.pages){
  exec.signal.throwIfAborted();
  await business(ctx,'ocr_page',{plan:prepared.plan,page:page.page},{signal:exec.signal});
  const run=await startSubtask(ctx,{parent:exec.agent,signal:exec.signal,label:'第'+page.page+'页文字识别',role:'ocr',prompt:[{type:'text',text:prepared.prompt+'\n调用read_image读取图片：'+page.path+'。仅返回Markdown转写。'}]});
  try{const result=await run.result;exec.signal.throwIfAborted();if(result.stopReason!=='completed')throw await subagentFailure(ctx,run,result,'图片识别未完成');const text=result.output.filter(b=>b.type==='text').map(b=>b.text).join('\n');if(!text.trim())throw new Error('图片识别未返回文字');outputs.push({page:page.page,text})}finally{await run.dispose()}
 }
 return business(ctx,'ocr_finish',{plan:prepared.plan,outputs},{signal:exec.signal});
}
export async function apply(ctx){
 const sourceReadPipeline=new ToolExecutionPipeline(ctx);
 const bodySlots=new BodyTaskSlots(()=>ctx.subagents.config.maxActiveSubagents.get());
 const installed=new Map();
 const install=async agent=>{
  const role=subtaskRole(agent);if(!role||installed.has(agent))return;
  const assignment=role==='tender-body-writer'?await bodyAssignment(taskOf(agent),agent.id):null;
  const allow=assignment?.read_only?subtaskTools[role].filter(name=>writingReadTools.includes(name)):subtaskTools[role];
  setStageToolNames(agent,allow);
  const persona=assignment?.read_only?roles.find(value=>value.name===role).read_only_persona:assignment?.kind==='revise'?roles.find(value=>value.name===role).revision_persona:subtaskProfiles[role].persona;
  const fiber=agent.ctx.inject(['tools','systemPrompt'],c=>{
   c.tools.restrict({allow});
   c.systemPrompt.section({name:'deployment:persona-prefix',order:c.systemPrompt.getSectionOrder('DEPLOYMENT_PERSONA_PREFIX'),text:persona});
  });installed.set(agent,fiber);
 };
 ctx.on('agent/created',({agent})=>install(agent));
 ctx.on('agent/disposed',({agent})=>{const fiber=installed.get(agent);installed.delete(agent);return fiber?.dispose()});
 ctx.effect(()=>async()=>{await Promise.all([...installed.values()].map(fiber=>fiber.dispose()));installed.clear()},'ooo-bidpliot: internal role composition');
 // The official DSL leaves the root open. Its validator shares this schema object.
 const registerNative=options=>{const tool=defineTool(options);tool.parameters.additionalProperties=false;ctx.tools.register(tool)};
 const schemas=await business(ctx,'schemas');
 for(const definition of schemas){ctx.tools.register({...definition,output:{schema:{},render:(_args,value)=>[{type:'text',text:typeof value==='string'?value:JSON.stringify(value)}]},async execute(parameters,exec){
  const taskId=taskOf(exec.agent);const assignment=analysisAssignment(exec.agent);
  if(assignment?.current==='clarifications'&&['write_analysis','write_lot_analysis'].includes(definition.name)&&parameters.document==='clarifications'){
   const pending=assignment.noteDocuments.filter(name=>!assignment.noteReviews?.has(name));
   if(pending.length)throw new Error('请先逐份提交表后说明检查结果：'+pending.join('、'));
   if(typeof parameters.content_md!=='string'||!parameters.content_md.trim())throw new BusinessError(422,'待澄清清单须传完整的 content_md');
   parameters={...parameters,content_md:reconcileNotes(parameters.content_md,assignment.noteReviews)};
  }
  let active;try{active=JSON.parse(await readFile(resolve(dataRoot,'actions',taskId,'latest.json'),'utf8'))}catch(e){if(e.code!=='ENOENT')throw e}if(active?.kind==='review'&&active.end_seq==null&&!active.stopped_at&&definition.name!=='read_artifact')throw new Error('审查阶段不允许调用此业务写入工具');
  if(!['publish_artifact','assemble_tender','update_task_progress','docx_section_create','docx_material_inject','docx_source_inject','docx_source_replace','docx_image_insert','docx_comment_add','docx_diagram_insert','docx_html_figure','edit_docx','docx_section_repartition','docx_assemble_volume'].includes(definition.name)){
   const value=await business(ctx,'tool',{name:definition.name,parameters},{signal:exec.signal,taskId,sessionId:parentSessionOf(exec.agent),callId:exec.callId,readId:assignment?.readId});
   return toolResult(definition.name,value);
  }
  const key=createHash('sha256').update(exec.agent.session.id+':'+exec.callId).digest('hex');const dir=resolve(dataRoot,'tool-receipts',taskId);await mkdir(dir,{recursive:true});const path=resolve(dir,key+'.json');
  let receipt;try{receipt=JSON.parse(await readFile(path,'utf8'))}catch(e){if(e.code!=='ENOENT')throw e}
  if(receipt?.result!==undefined)return toolResult(definition.name,receipt.result);
  if(receipt)throw new Error('该工具的上次结果不确定，请先读取实际成果再决定下一步，不能直接重复写入');
  await writeFile(path,JSON.stringify({name:definition.name,parameters}),{flag:'wx'});
  let result;
  try{result=await business(ctx,'tool',{name:definition.name,parameters},{signal:exec.signal,taskId,sessionId:parentSessionOf(exec.agent),callId:exec.callId})}
  catch(error){
   // Transactional section writes reject without publication; other failures stay uncertain.
   if(!chapterTools.has(definition.name)||error.status!==422)throw error;
   result=[failurePrefixes[definition.name]].flat()[0]+' '+error.message;
  }
  await writeFile(path+'.tmp',JSON.stringify({name:definition.name,parameters,result}));await rename(path+'.tmp',path);return toolResult(definition.name,result);
 }})}
 const sourceDocuments=exec=>business(ctx,'source_documents',{task_id:taskOf(exec.agent),session_id:parentSessionOf(exec.agent)},{signal:exec.signal});
 const sourceIndex=docs=>docs.map(({source,name,kind,lines})=>({source,name,kind,lines}));
 ctx.tools.register({name:'read_source',description:'按本轮来源编号读取真实解析原文，复用原生read及其截断、行号和权限。source为阶段清单或prepare_review_documents返回的正整数；不抄写长文件名和路径。offset从1开始，limit为行数，按实际返回的下一行续读。返回真实文件名及来源清单，编号只用于本轮工具调用。',parameters:{type:'object',properties:{source:{type:'integer',minimum:1},offset:{type:'integer',minimum:1},limit:{type:'integer',minimum:1}},required:['source','offset','limit'],additionalProperties:false},output:{schema:{type:'object'},render:(_args,value)=>[{type:'text',text:JSON.stringify({source:value.source,name:value.name,sources:value.sources})},...value.content],presentationMeta:(_args,value)=>value.meta},async execute({source,offset,limit},exec){
  const docs=await sourceDocuments(exec),doc=docs.find(d=>d.source===source);
  if(!doc)throw new BusinessError(422,'请选择本轮实际来源编号：'+JSON.stringify(sourceIndex(docs)));
  const prepared=await sourceReadPipeline.prepare({name:'read',callId:exec.callId+':source',rootCallId:exec.rootCallId,parent:exec.token,agent:exec.agent,signal:exec.signal,arguments:{file_path:doc.path,offset,limit}});
  const outcome=prepared.kind==='dispatch'?await sourceReadPipeline.dispatch(prepared.exec):prepared;
  const result=await sourceReadPipeline.complete(prepared.exec,outcome);
  if(result.isError)throw new Error(result.error.message);
  if(!result.meta)throw new Error('原生read没有返回实际行号元信息，未记录读取完成');
  for(const context of result.additionalContexts??[])exec.deferContext(context);
  return {source,name:doc.name,sources:sourceIndex(docs),content:result.content,meta:result.meta};
 }});
 ctx.tools.register({name:'prepare_review_documents',description:'解析本次招标和投标文件，复用现有解析器与同模型OCR。返回 sources 来源清单和本次必须逐项核验的 deliverables。source是本轮来源编号，kind区分招标/投标，name是真实完整文件名；用read_source读取并记录来源编号和行号。不改写投标文件。',parameters:{type:'object',properties:{},additionalProperties:false},output:{schema:{type:'object'},render:(_args,value)=>[{type:'text',text:JSON.stringify(value)}]},async execute(_args,exec){const task_id=taskOf(exec.agent);for(const item of await business(ctx,'review_prepare',{task_id},{signal:exec.signal}))await transcribe(ctx,item.prepared,exec);return {sources:sourceIndex(await sourceDocuments(exec)),deliverables:await business(ctx,'review_deliverables',{task_id},{signal:exec.signal})}}});
 ctx.tools.register({name:'save_review_report',description:'保存本轮完整审查。content_md是一份Markdown文本，一个一级标题后先列完整业务表，全部说明在表后。每表最后两列为招标依据、投标依据，填写来源和行号，如d1L12或d1L12-L15，多个以中文分号分隔。招标依据必填，实际缺失投标材料可空投标依据并如实说明。prepare_review_documents 返回交付项时，报告须逐项填写「交付项编号」与「核验结论」（符合、不符合、待核对、缺失）；每项一行，符合须引用对应成稿。其余业务列按需组织。程序绑定解析稿版本并生成完整文件名及行号；保存路径由程序绑定，不普通write/edit。',parameters:{type:'object',properties:{content_md:{type:'string',description:'完整Markdown；依据列填写来源编号和行号，如d1L12或d1L12-L15，其余列与表后说明保持既有规范和完整内容。'}},required:['content_md'],additionalProperties:false},output:{schema:{type:'object'},render:(_a,value)=>[{type:'text',text:JSON.stringify(value)}]},async execute({content_md},exec){return business(ctx,'review_save',{task_id:taskOf(exec.agent),session_id:exec.agent.session.id,content_md},{signal:exec.signal})}});

 registerNative({name:'parse_document',description:'解析已上传来源；file_name 只传含扩展名的原文件名，不传目录。扫描页与图片使用同一dsh模型，返回Markdown、大纲及元信息的项目相对路径。',parameters:{file_name:{type:'string',required:true}},output:{schema:{type:'object',properties:{},additionalProperties:true},render:(_args,value)=>[{type:'text',text:JSON.stringify(value)}]},async execute({file_name},exec){
  const task_id=taskOf(exec.agent),prepared=await transcribe(ctx,await business(ctx,'prepare',{task_id,file_name},{signal:exec.signal}),exec);
  return projectPaths(prepared,task_id);
 }});
 ctx.tools.register({name:'next_analysis_topic',description:'当前主题保存成功后领取程序分配的下一个解读主题；返回done时结束。',parameters:{type:'object',properties:{},additionalProperties:false},output:{schema:{type:'object'},render:(_args,value)=>[{type:'text',text:JSON.stringify(value)}]},async execute(_args,exec){
  const assignment=analysisAssignment(exec.agent);
  if(!assignment)throw new Error('仅本轮解读子任务可领取主题');
  exec.signal.throwIfAborted();
  const record=JSON.parse(await readFile(resolve(dataRoot,'actions',assignment.taskId,'latest.json'),'utf8'));
  if(record.action_id!==assignment.actionId||record.stopped_at||record.end_seq!=null)throw new Error('当前解读已停止或变化');
  const document=assignment.queue.take(assignment);
  if(!document)return {done:true};
  const instructions=await analysisWorkerTopic(record,assignment.state,document);
  if(document!=='clarifications')return {document,instructions};
  // The final worker may have produced only some themes itself. Supply the
  // other completed current-action outputs rather than rereading raw sources.
  const root=resolve(dataRoot,'workspace',assignment.taskId),sources=await evidenceSources(assignment.taskId);
  const bindings=JSON.parse(await readFile(resolve(root,'_meta/evidence-bindings.json'),'utf8'));
  const completed=[];
  for(const topic of analysisDocuments.slice(0,-1)){
   exec.signal.throwIfAborted();
   const relative='analysis/'+topic+'.md',path=resolve(root,'work',relative),version=await evidenceVersion(assignment.taskId,topic+'.md'),hash=await analysisHash(path),binding=bindings[relative];
   if(!sources||!version||version.analysis_hash!==hash||JSON.stringify(version.sources)!==JSON.stringify(sources)||binding?.action_id!==assignment.actionId||binding.hash!==hash)throw new Error('本轮解读成果或来源已变化：'+topic);
   const notes=analysisNotes(await readFile(path,'utf8'));
   completed.push({document:topic,paragraphs:notes.length});
  }
  assignment.noteDocuments=completed.map(item=>item.document);
  return {document,instructions,completed,guide:'依次调用read_analysis_notes读取每份表后说明（有next_cursor则继续），逐段识别问题并保留来源，汇总后回查有疑问的原文。'};
 }});
 ctx.tools.register({name:'read_analysis_notes',description:'读取指定本轮主题表后说明，返回next_cursor时继续读取；按文档分份交接，不返回业务表格。',parameters:{type:'object',properties:{document:{type:'string'},cursor:{type:'integer'}},required:['document'],additionalProperties:false},output:{schema:{type:'object'},render:(_args,value)=>[{type:'text',text:JSON.stringify(value)}]},async execute({document,cursor=0},exec){
  const assignment=analysisAssignment(exec.agent);
  if(!assignment||assignment.current!=='clarifications'||!assignment.noteDocuments?.includes(document))throw new Error('只能读取本轮已完成主题的表后说明');
  exec.signal.throwIfAborted();
  const record=JSON.parse(await readFile(resolve(dataRoot,'actions',assignment.taskId,'latest.json'),'utf8'));
  if(record.action_id!==assignment.actionId||record.stopped_at||record.end_seq!=null)throw new Error('当前解读已停止或变化');
  const path=resolve(dataRoot,'workspace',assignment.taskId,'work','analysis',document+'.md');
  const sources=await evidenceSources(assignment.taskId),version=await evidenceVersion(assignment.taskId,document+'.md'),hash=await analysisHash(path);
  if(!sources||!version||version.analysis_hash!==hash||JSON.stringify(version.sources)!==JSON.stringify(sources))throw new Error('本轮解读成果或来源已变化：'+document);
  return {document,...notePage(analysisNotes(await readFile(path,'utf8')),cursor)};
 }});
 ctx.tools.register({name:'submit_analysis_note_review',description:'逐段提交当前产出物表后说明的疑问清单。每段均须提交，未发现疑问时issues为空数组。',parameters:{type:'object',properties:{document:{type:'string'},items:{type:'array',items:{type:'object',properties:{line:{type:'integer'},issues:{type:'array',items:{type:'string'}}},required:['line','issues'],additionalProperties:false}}},required:['document','items'],additionalProperties:false},output:{schema:{type:'object'},render:(_args,value)=>[{type:'text',text:JSON.stringify(value)}]},async execute({document,items},exec){
  const assignment=analysisAssignment(exec.agent);
  if(!assignment||assignment.current!=='clarifications'||!assignment.noteDocuments?.includes(document))throw new Error('只能检查本轮已完成主题的表后说明');
  exec.signal.throwIfAborted();
  const record=JSON.parse(await readFile(resolve(dataRoot,'actions',assignment.taskId,'latest.json'),'utf8'));
  if(record.action_id!==assignment.actionId||record.stopped_at||record.end_seq!=null)throw new Error('当前解读已停止或变化');
  const path=resolve(dataRoot,'workspace',assignment.taskId,'work','analysis',document+'.md');
  const sources=await evidenceSources(assignment.taskId),version=await evidenceVersion(assignment.taskId,document+'.md'),hash=await analysisHash(path);
  if(!sources||!version||version.analysis_hash!==hash||JSON.stringify(version.sources)!==JSON.stringify(sources))throw new Error('本轮解读成果或来源已变化：'+document);
  const notes=analysisNotes(await readFile(path,'utf8'));const issues=reviewNotes(document,notes,items);
  assignment.noteReviews??=new Map();assignment.noteReviews.set(document,issues);
  return {document,issues:issues.map(({id,text})=>({id,text})),remaining:assignment.noteDocuments.filter(name=>!assignment.noteReviews.has(name))};
 }});
 ctx.tools.register({name:'run_parallel_analysis',description:'由程序用两个子任务并发完成本轮解读。无需参数。',parameters:{type:'object',properties:{},additionalProperties:false},output:{schema:{type:'object'},render:(_args,value)=>[{type:'text',text:JSON.stringify(value)}]},async execute(_args,exec){
  const tid=taskOf(exec.agent),path=resolve(dataRoot,'actions',tid,'latest.json');
  const record=JSON.parse(await readFile(path,'utf8'));
  if(record.kind!=='analyse'||record.session_id!==exec.agent.session.id||record.stopped_at||record.end_seq!=null)throw new BusinessError(409,'当前解读已停止或变化');
  // One failed parallel round ends this action; rerunning every topic would repeat the same blocker.
  if(failedAnalyses.has(record.action_id))throw new BusinessError(409,'本轮并行解读已失败，不能自动重跑：'+failedAnalyses.get(record.action_id)+'。主线程立即结束本轮，由用户在页面查看原因后重新发起');
  const state=await business(ctx,'state',{task_id:tid},{signal:exec.signal});
  try{await runAnalysisLanes(async(queue,signal,fail)=>{
   const childId=randomUUID(),readId=record.action_id+'_'+childId;
   const assignment={taskId:tid,actionId:record.action_id,parentId:record.session_id,documents:[],current:null,readId,saved:new Set(),queue,state,fail};
   const release=assignAnalysisWorker(childId,assignment);let run;
   try{
    await recordEvidenceReads(tid,readId,{sources:{},coverage:{},invalid:false});
    const document=queue.take(assignment);if(!document)return;
    const prompt=await analysisWorkerCommon(record,state)+'\n'+await analysisWorkerTopic(record,state,document);
    run=await startSubtask(ctx,{parent:exec.agent,signal,childId,role:'tender-analysis-writer',label:'解读任务',prompt:[{type:'text',text:prompt}]});
    const result=await run.result;signal.throwIfAborted();
    if(result.stopReason!=='completed')throw await subagentFailure(ctx,run,result,'解读子任务未完成');
    if(assignment.current&&!assignment.saved.has(assignment.current))throw new Error('解读子任务未保存：'+assignment.current);
   }finally{try{await run?.dispose()}finally{release()}}
  },{signal:exec.signal})}catch(error){
   if(!exec.signal.aborted){
    failedAnalyses.set(record.action_id,error.message);
    const path=resolve(dataRoot,'actions',tid,'latest.json');
    const latest=JSON.parse(await readFile(path,'utf8'));
    if(latest.action_id===record.action_id){await writeFile(path+'.tmp',JSON.stringify({...latest,parallel_analysis_error:error.message}));await rename(path+'.tmp',path)}
   }
   throw error;
  }
  return {completed:analysisDocuments,instruction:'本轮并行解读已完成，主线程立即结束本轮，由程序推进下一阶段；不再识别标项、读取或重写解读文件。'};
 }});
 registerNative({name:'run_preparation_writer',description:'由程序派发专用写手完成写作指引或单包关键事实与承诺。用户原话与本轮原始要求由程序直接下发，不由模型转述。承诺写手先核对事实和匹配资料，人员、承诺及偏离按默认响应与Word批注处理；只交回授权范围外的具体决策。已有ready承诺有新增事实或具体correction时可定向补充。',
  parameters:{stage:{type:'string',required:true,enum:['guide','promises']},correction:{type:'string',description:'仅承诺阶段：已发现的漏读要求或错误缺口及出处，用于定向补充已就绪清单；不是已确认企业事实。'}},output:{schema:{type:'string'},render:(_args,value)=>[{type:'text',text:value}]},async execute({stage,correction},exec){
   // 派发条件由执行守卫统一检查；这里只派发并核验实际结果。
   const taskId=taskOf(exec.agent),path=resolve(dataRoot,'actions',taskId,'latest.json');
   const current=()=>readFile(path,'utf8').then(JSON.parse);
   const record=await current();
   const observation=await ctx.sessionQuery.observeSession(record.session_id,{projectionMode:'none'});
   let userMessages;
   try{userMessages=observation.events.filter(event=>event.type==='user/message'&&event.seq>=(record.history_before_seq??record.start_seq??0)).flatMap(event=>{
    const message=event.data.message??event.data;
    if(message.source?.kind?.startsWith('ooo-bidpliot-'))return [];
    return (message.content??[]).filter(block=>block.type==='text').map(block=>block.text);
   });}finally{observation[Symbol.dispose]()}
   const active=record.end_seq==null&&!record.stopped_at&&!record.read_only&&record.session_id===exec.agent.session.id;
   const refresh=active&&stage==='promises'&&Boolean(correction?.trim());
   if(!refresh&&(await business(ctx,'state',{task_id:taskId},{signal:exec.signal})).build_preparation[stage]==='ready')return '该准备已就绪，直接复用，不需要再次派发';
   const childId=randomUUID(),label=stage==='guide'?'写作指引':'关键事实与承诺';
   const release=assignPreparationWorker(childId,{taskId,actionId:record.action_id,parentId:record.session_id,stage,refresh});let run;
   try{
    const context=JSON.parse(await business(ctx,'tool',{name:'build_preparation',parameters:{stage:'read'}},{signal:exec.signal,taskId,sessionId:record.session_id}));
    const scope=stage==='guide'?'只完成写作指引：读取候选、精读所需资料、取舍并用plan_guide保存，不写承诺或正文。':'只完成关键事实与承诺：核对下发的主体、账本与既有事实，精读匹配公司资料及适用素材，写清出处和逐章Word批注待办；保存后用build_preparation(stage="promises")登记。'+preparationPolicy;
    const method=await readFile(resolve(root,'business/python/app/skills/tender-body/references',stage==='guide'?'guide-format.md':'preparation.md'),'utf8');
    const prompt='当前唯一子任务：'+scope+'不提问、不派发、不写正文。按已附方法处理，不能把候选当事实或以文件标题代替原文。若发现已发布账本/目录漏项，用build_preparation(stage="outline_correction",correction=具体条款出处、受影响章节及修正事项)交回，然后立即结束。\n准备方法：\n'+method+'\n本轮原始制作范围：'+JSON.stringify({kind:record.kind,sections:record.sections,instruction:record.instruction})+'\n当前真实准备输入（原件按需精读）：\n'+JSON.stringify({bidder:context.bidder,source_deliverables:context.source_deliverables,...context.preparation_context})+'\n本轮原生用户原话（仅真实用户消息，不含程序阶段提示或模型摘要）：'+JSON.stringify(userMessages)+(correction?.trim()?'\n定向更正线索（不是已确认事实）：\n'+correction:'')+(refresh?'\n保留既有真实用户值，追加更正并明确废止的机器缺口；不重新询问已知项。':'')+'\n'+taskPathContext(taskId);
    run=await startSubtask(ctx,{parent:exec.agent,signal:exec.signal,childId,role:'tender-'+stage+'-writer',label,prompt:[{type:'text',text:prompt}]});
    const result=await run.result;exec.signal.throwIfAborted();
    if(result.stopReason!=='completed')throw await subagentFailure(ctx,run,result,label+'子任务未完成');
    const summary=result.output.filter(block=>block.type==='text').map(block=>block.text).join('\n');
    const latest=await current();
    if(latest.action_id!==record.action_id||latest.stopped_at||latest.end_seq!=null)throw new BusinessError(409,'准备动作已变化或停止');
    await business(ctx,'inherit_asset_reads',{task_id:taskId,session_id:record.session_id,from_session_id:run.childId,section_paths:[]},{signal:exec.signal});
    const state=await business(ctx,'state',{task_id:taskId},{signal:exec.signal});
    if(latest.outline_correction)return '目录回修请求已登记：'+latest.outline_correction+'。本轮立即结束，由程序切换目录并继续原制作。';
    if(latest.preparation_error||state.build_preparation[stage]!=='ready')throw new Error((latest.preparation_error??label+'子任务尚未完成准备')+(summary.trim()?'\n写手说明：'+summary.slice(0,1400):''));
    return summary;
   }finally{try{await run?.dispose()}finally{release()}}
  }});
 async function runRole({subagent_type,description,section_path,operation},exec){
  const role=roles.find(r=>r.name===subagent_type);const taskId=taskOf(exec.agent);
  let body;
  if(role.name==='tender-body-writer'){
   body=await business(ctx,'dispatch_context',{description,section_path,operation},{signal:exec.signal,taskId});
   description=body.description;
   const bidder=await business(ctx,'bidder_snapshot',{task_id:taskId},{signal:exec.signal});
   description+='\n已确认投标主体与签字信息（生成时直接填写本章相关空位；局部修订只处理用户点名范围）：'+JSON.stringify(bidder.snapshot)+'\n仅在本轮要求范围内读取或使用资料：公司资料按本主体，人工核对值用 read_company_asset；写作素材全库共用，使用方法按当前阶段，不因提供事实快照而增加补写或注入。';
  }
  description+='\n'+taskPathContext(taskId);
  const childId=randomUUID();let run,releaseAssignment,releaseSlot;
  try{
   if(body){releaseAssignment=await reserveBodyAssignment(ctx,taskId,childId,exec.agent.session.id,body.section_paths,exec.signal,operation);if(!releaseAssignment)return '本轮章节已经完成，已复用实际成果';releaseSlot=await bodySlots.acquire(exec.signal)}
   run=await startSubtask(ctx,{parent:exec.agent,signal:exec.signal,childId,label:role.description,role:role.name,prompt:[{type:'text',text:description}]});
   const result=await run.result;exec.signal.throwIfAborted();if(result.stopReason!=='completed')throw await subagentFailure(ctx,run,result,'子Agent未完成');
   await business(ctx,'inherit_asset_reads',{task_id:taskId,session_id:exec.agent.session.id,from_session_id:run.childId,section_paths:body?.section_paths??[]},{signal:exec.signal});
   const summary=result.output.filter(b=>b.type==='text').map(b=>b.text).join('\n');
   if(body){
    const assignment=await bodyAssignment(taskId,childId);
    if(!assignment||assignment.status!=='active')throw new Error('正文写手的章节分配已变化，无法确认本轮成果');
    const state=await business(ctx,'state',{task_id:taskId},{signal:exec.signal});
    const missing=unverifiedAssignments(assignment.section_paths,state.body_sections,assignment.action_id);
    if(missing.length)throw new Error('正文子任务尚未完成实际文件写入：'+missing.join('、')+'；请仅补写这些章节，原件和格式件缺料须建空节并加Word批注，技术章节缺料推理撰写并批注'+(summary.trim()?'\n写手说明：'+summary.slice(0,1400):''));
   }
   return summary;
  }finally{try{await run?.dispose()}finally{releaseSlot?.();await releaseAssignment?.()}}
 }
 registerNative({name:'task',isConcurrencySafe:args=>args.subagent_type==='tender-body-writer',description:roles.map(r=>r.name+'：'+r.description).join('\n')+'。主子Agent使用同一模型。',parameters:{subagent_type:{type:'string',required:true,enum:roles.map(r=>r.name)},description:{type:'string',required:true}},output:{schema:{type:'string'},render:(_args,value)=>[{type:'text',text:value}]},execute:runRole});

 const writingRuns=new Set();
 registerNative({name:'request_section_revision',description:'制作主线程核对实际已完成正文发现具体错误后，逐章提交path、instruction、reason、evidence。登记后结束本轮，由原运行时定向revise并继续原任务，不直接重复生成或合册。每轮集中一次；缺料、未知参数及报价仍按原政策处理。',
  parameters:{items:{type:'array',required:true,items:{type:'object',additionalProperties:false,properties:{path:{type:'string',required:true},instruction:{type:'string',required:true},reason:{type:'string',required:true},evidence:{type:'string',required:true}}}}},output:{schema:{type:'json'},render:(_args,value)=>[{type:'text',text:JSON.stringify(value)}]},
  execute:({items},exec)=>ctx.bidBusiness.requestSectionRevision(taskOf(exec.agent),exec.agent.session.id,items,exec.signal)});
 registerNative({name:'plan_template_replacement',description:'主线程核对本轮明确模板替换要求、现稿采用回执及当前台账，安排所选块；不改台账、不写正文。之后用run_body_writers派发子Agent。',
  parameters:{items:{type:'array',required:true,items:{type:'object',additionalProperties:false,properties:{path:{type:'string',required:true},item_id:{type:'string',required:true},original_key:{type:'string',required:true},retain_paras:{type:'array',items:{type:'integer'},description:'仅当原文允许自拟正文时，明确保留旧块已填信息的实际P段号；不扩大到其他内容'},reason:{type:'string',required:true},evidence:{type:'string',required:true}}}}},output:{schema:{type:'json'},render:(_args,value)=>[{type:'text',text:JSON.stringify(value)}]},
  execute:({items},exec)=>planTemplateReplacement(ctx.bidBusiness,taskOf(exec.agent),exec.agent.session.id,items)});
 registerNative({name:'review_body_results',description:'主线程在子Agent结束后实际docx_section_read回读本轮各章，再逐项登记modified（实际修改）、satisfied（原已满足，说明依据）或incomplete（未完成）。技术校验或材料记录重绑不代表修复完成。',
  parameters:{items:{type:'array',required:true,items:{type:'object',properties:{path:{type:'string',required:true},outcome:{type:'string',required:true,enum:['modified','satisfied','incomplete']},explanation:{type:'string',required:true},evidence:{type:'array',required:true,items:{type:'string'}}},additionalProperties:false}}},
  output:{schema:{type:'json'},render:(_args,value)=>[{type:'text',text:JSON.stringify(value)}]},
  execute:async({items},exec)=>reviewChapters(ctx.bidBusiness,taskOf(exec.agent),exec.agent.session.id,items)});
 registerNative({name:'run_body_writers',description:'由程序按当前body/build/revise动作统一派发章节子Agent；revise按所选章明确事项定向修改，read_only只读核验。新的body动作生成所选章，不要求附加说明；同一动作及其继续链已完成章复用，build仅补未完成或明确变更章。未校验先校验，过期不自动覆盖。原件和格式件缺料留空并落实Word批注；技术章节缺料推理撰写并批注。',
  parameters:{},output:{schema:{type:'string'},render:(_args,value)=>[{type:'text',text:value}]},async execute(_args,exec){
   const tid=taskOf(exec.agent),signal=exec.signal,latest=resolve(dataRoot,'actions',tid,'latest.json');
   const record=JSON.parse(await readFile(latest,'utf8'));
   const initial=await business(ctx,'body_writer_inputs',{task_id:tid},{signal});
   const key=tid+':'+record.action_id+':'+JSON.stringify(initial.basis);
   if(initial.preparation.guide!=='ready'||initial.preparation.promises!=='ready')throw new BusinessError(409,'请先完成写作指引和共享事实');
   if(writingRuns.has(key))throw new BusinessError(409,'本轮写手仍在执行，请等待当前派发回执');
   writingRuns.add(key);
   try{
   const selected=initial.sections.filter(s=>!s.generated_checklist&&(record.section_paths.includes(s.path)||(record.kind==='build'&&!record.directory_update_version&&s.reselect)));
   const decisions=new Map(selected.map(s=>[s.path,sectionOperation(record,s)]));
   const pending=selected.filter(s=>['generate','validate','revise','inspect'].includes(decisions.get(s.path))).map(s=>s.path);
   record.writer_required_paths=[...new Set([...(record.writer_required_paths??[]),...pending])];
   const beforeDispatch=await ctx.bidBusiness.currentAction(tid);
   if(beforeDispatch.action_id!==record.action_id||beforeDispatch.stopped_at)throw new BusinessError(409,'派发前动作已变化');
   await ctx.bidBusiness.updateRecord(beforeDispatch,{writer_required_paths:record.writer_required_paths});
   const ready=new Set(initial.sections.filter(s=>s.status==='ready'&&!pending.includes(s.path)).map(s=>s.path));
   const active=new Map(), results=selected.filter(s=>!pending.includes(s.path)).map(s=>({path:s.path,ok:decisions.get(s.path)==='reuse',operation:decisions.get(s.path),...(decisions.get(s.path)==='blocked'?{error:'本章依据已变化，须明确核对或修订，未自动覆盖'}:{})}));
   const capacity=Math.max(1,ctx.subagents.config.maxActiveSubagents.get());
   async function launch(path){
    const current=JSON.parse(await readFile(latest,'utf8'));
    if(current.action_id!==record.action_id||current.session_id!==record.session_id||current.stopped_at)throw new BusinessError(409,'制作动作已变化或停止');
    const state=await business(ctx,'body_writer_inputs',{task_id:tid},{signal});
    if(JSON.stringify(state.basis)!==JSON.stringify(initial.basis)
       ||state.preparation.guide!=='ready'||state.preparation.promises!=='ready')throw new BusinessError(409,'共用制作依据已变化，请重新核对');
    const operation=sectionOperation(current,state.sections.find(s=>s.path===path));
    if(operation==='reuse')return 'reuse';
    if(!['generate','validate','revise','inspect'].includes(operation))throw new BusinessError(409,'章节当前状态不允许本轮操作，未覆盖原稿');
    const summary=await runRole({subagent_type:'tender-body-writer',section_path:path,operation},exec);
    return {operation,summary};
   }
   let halted;
   while(pending.length||active.size){
    signal.throwIfAborted();
    while(!halted&&active.size<capacity){
     const i=pending.findIndex(path=>(initial.dependencies[path]??[]).every(dependency=>ready.has(dependency)));
     if(i<0)break;
     const [path]=pending.splice(i,1);
     active.set(path,launch(path).then(
      value=>{ready.add(path);results.push({path,ok:true,...(typeof value==='string'?{operation:value}:value),review_required:true});},
      error=>{results.push({path,ok:false,error:error.message});if(error instanceof BusinessError&&error.status===409&&/共用制作依据|制作动作已变化/.test(error.message))halted=error.message;}
     ).finally(()=>active.delete(path)));
    }
    if(!active.size)break;
    await Promise.race(active.values());
   }
   signal.throwIfAborted();
   for(const path of pending)results.push({path,ok:false,error:halted??'前置章节尚未写入：'+(initial.dependencies[path]??[]).filter(p=>!ready.has(p)).join('、')});
   const ending=await ctx.bidBusiness.currentAction(tid);
   if(ending?.action_id===record.action_id&&!ending.stopped_at)await ctx.bidBusiness.updateRecord(ending,{writer_results:results});
   return JSON.stringify({ok:results.every(r=>r.ok),sections:results,next:'主线程实际docx_section_read回读，再用review_body_results登记本轮各项是否已完成；ok仅表示派发及技术状态。'});
   }finally{writingRuns.delete(key)}
  }});
}
