import {defineTool} from '@deepseek-ai/dsh-tools';
import {readFile,writeFile,mkdir,rename} from 'node:fs/promises';
import {resolve,basename,relative} from 'node:path';
import {createHash,randomUUID} from 'node:crypto';
import {business,dataRoot,taskPathContext,BusinessError} from './business.mjs';
import {startSubtask,subagentFailure,subtaskRole} from './subtasks.mjs';
import {subtaskTools,subtaskProfiles,writingReadTools} from './preset.mjs';
export {startSubtask,subagentFailure} from './subtasks.mjs';
const roles=JSON.parse(await readFile(new URL('./roles.json',import.meta.url),'utf8'));
export const name='bid-business-tools';
export const inject=['agents','tools','subprocess','subagents','llm','systemPrompt','sessionQuery'];
import {taskForAgent} from './conversations.mjs';
import {chapterTools} from './execution-guard.mjs';
import {reserveBodyAssignment,BodyTaskSlots,bodyAssignment,unverifiedAssignments} from './body-assignments.mjs';
const failurePrefixes={docx_section_create:'[创建失败]',edit_docx:'[修订失败]',docx_section_read:'[读取失败]',docx_material_inject:'[注入失败]',docx_source_inject:'[注入失败]',docx_image_insert:'[插图失败]',docx_comment_add:'[批注失败]',docx_diagram_insert:['[图示失败]','[图示渲染失败]'],docx_html_figure:['[原型失败]','[原型渲染失败]'],docx_assemble_volume:'[合册失败]',assemble_tender:'[组装失败]',validate_body:'[校验失败]',publish_artifact:'[发布失败]',update_task_progress:'[更新失败]'};
const toolResult=(name,value)=>{if(typeof value==='string'&&failurePrefixes[name]&&[failurePrefixes[name]].flat().some(prefix=>value.startsWith(prefix)))throw new Error(value);return value};
const taskOf=agent=>taskForAgent(agent)??basename(agent.session.header.cwd);
function projectPaths(value,taskId){const cwd=resolve(dataRoot,'workspace',taskId);if(Array.isArray(value))return value.map(item=>projectPaths(item,taskId));if(value&&typeof value==='object')return Object.fromEntries(Object.entries(value).map(([key,item])=>[key,projectPaths(item,taskId)]));return typeof value==='string'&&value.startsWith(cwd+'/')?relative(cwd,value):value}
export async function transcribe(ctx,prepared,exec){
 if(!prepared.needs_ocr)return prepared;
 const {provider,model}=exec.agent.session.requestHeader()?.config??exec.agent.options;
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
 const bodySlots=new BodyTaskSlots(()=>ctx.subagents.config.maxActiveSubagents.get());
 const installed=new Map();
 const install=async agent=>{
  const role=subtaskRole(agent);if(!role||installed.has(agent))return;
  const assignment=role==='tender-body-writer'?await bodyAssignment(taskOf(agent),agent.id):null;
  const allow=assignment?.read_only?subtaskTools[role].filter(name=>writingReadTools.includes(name)):subtaskTools[role];
  const persona=assignment?.read_only?roles.find(value=>value.name===role).read_only_persona:subtaskProfiles[role].persona;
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
  const taskId=taskOf(exec.agent);let active;try{active=JSON.parse(await readFile(resolve(dataRoot,'actions',taskId,'latest.json'),'utf8'))}catch(e){if(e.code!=='ENOENT')throw e}if(active?.kind==='review'&&active.end_seq==null&&!active.stopped_at&&definition.name!=='read_artifact')throw new Error('审查阶段不允许调用此业务写入工具');if(!['publish_artifact','assemble_tender','update_task_progress','docx_section_create','docx_material_inject','docx_source_inject','docx_image_insert','docx_comment_add','docx_diagram_insert','docx_html_figure','edit_docx','docx_section_repartition','docx_assemble_volume'].includes(definition.name))return toolResult(definition.name,await business(ctx,'tool',{name:definition.name,parameters},{signal:exec.signal,taskId,sessionId:exec.agent.session.id,callId:exec.callId}));const key=createHash('sha256').update(exec.agent.session.id+':'+exec.callId).digest('hex');const dir=resolve(dataRoot,'tool-receipts',taskId);await mkdir(dir,{recursive:true});const path=resolve(dir,key+'.json');
  let receipt;try{receipt=JSON.parse(await readFile(path,'utf8'))}catch(e){if(e.code!=='ENOENT')throw e}
  if(receipt?.result!==undefined)return toolResult(definition.name,receipt.result);
  if(receipt)throw new Error('该工具的上次结果不确定，请先读取实际成果再决定下一步，不能直接重复写入');
  await writeFile(path,JSON.stringify({name:definition.name,parameters}),{flag:'wx'});
  let result;
  try{result=await business(ctx,'tool',{name:definition.name,parameters},{signal:exec.signal,taskId,sessionId:exec.agent.session.id,callId:exec.callId})}
  catch(error){
   // Transactional section writes reject without publication; other failures stay uncertain.
   if(!chapterTools.has(definition.name)||error.status!==422)throw error;
   result=[failurePrefixes[definition.name]].flat()[0]+' '+error.message;
  }
  await writeFile(path+'.tmp',JSON.stringify({name:definition.name,parameters,result}));await rename(path+'.tmp',path);return toolResult(definition.name,result);
 }})}
 const sourceDocuments=exec=>business(ctx,'source_documents',{task_id:taskOf(exec.agent),session_id:exec.agent.session.id},{signal:exec.signal});
 const sourceIndex=docs=>docs.map(({source,name,kind,lines})=>({source,name,kind,lines}));
 ctx.tools.register({name:'read_source',description:'按本轮来源编号读取真实解析原文，复用原生read及其截断、行号和权限。source为阶段清单或prepare_review_documents返回的正整数；不抄写长文件名和路径。offset从1开始，limit为行数，按实际返回的下一行续读。返回真实文件名及来源清单，编号只用于本轮工具调用。',parameters:{type:'object',properties:{source:{type:'integer',minimum:1},offset:{type:'integer',minimum:1},limit:{type:'integer',minimum:1}},required:['source','offset','limit'],additionalProperties:false},output:{schema:{type:'object'},render:(_args,value)=>[{type:'text',text:JSON.stringify({source:value.source,name:value.name,sources:value.sources})},...value.content],presentationMeta:(_args,value)=>value.meta},async execute({source,offset,limit},exec){
  const docs=await sourceDocuments(exec),doc=docs.find(d=>d.source===source);
  if(!doc)throw new BusinessError(422,'请选择本轮实际来源编号：'+JSON.stringify(sourceIndex(docs)));
  const result=await ctx.tools.execute({name:'read',callId:exec.callId+':source',rootCallId:exec.rootCallId,parent:exec.token,agent:exec.agent,signal:exec.signal,arguments:{file_path:doc.path,offset,limit}});
  if(result.isError)throw new Error(result.error.message);
  if(!result.meta)throw new Error('原生read没有返回实际行号元信息，未记录读取完成');
  for(const context of result.additionalContexts??[])exec.deferContext(context);
  return {source,name:doc.name,sources:sourceIndex(docs),content:result.content,meta:result.meta};
 }});
 ctx.tools.register({name:'prepare_review_documents',description:'解析本次招标和投标文件，复用现有解析器与同模型OCR。返回sources清单：source是本轮来源编号，kind区分招标/投标，name是真实完整文件名；用read_source读取、select_evidence取证。不改写投标文件。',parameters:{type:'object',properties:{},additionalProperties:false},output:{schema:{type:'object'},render:(_args,value)=>[{type:'text',text:JSON.stringify(value)}]},async execute(_args,exec){const task_id=taskOf(exec.agent);for(const item of await business(ctx,'review_prepare',{task_id},{signal:exec.signal}))await transcribe(ctx,item.prepared,exec);return {sources:sourceIndex(await sourceDocuments(exec))}}});
 ctx.tools.register({name:'select_evidence',description:'生成业务文字前选择真实原文。selections为原生对象数组，不转成字符串。source为阶段清单或read_source返回的来源整数编号，不传文件名。完整条款用whole_lines=true、不传quote；片段用逐字唯一quote、不传whole_lines。不同要求分别取证，标题/表头只作导航；勾选项仅选生效分支。多包scope为common/current，复合行整行选择，用exclude排除完整他包分支、保留共同限制。工具发放完整id，逐字填入业务依据列，程序生成完整文件名及行号，不自行拼写id。',parameters:{type:'object',properties:{selections:{type:'array',minItems:1,items:{type:'object',properties:{source:{type:'integer',minimum:1},start:{type:'integer',minimum:1},end:{type:'integer',minimum:1},whole_lines:{const:true},quote:{type:'string',minLength:1},scope:{type:'string',enum:['common','current']},exclude:{type:'array',items:{type:'string'}}},required:['source','start','end'],additionalProperties:false,oneOf:[{required:['whole_lines'],not:{required:['quote']}},{required:['quote'],not:{required:['whole_lines']}}]}}},required:['selections'],additionalProperties:false},output:{schema:{type:'object'},render:(_a,value)=>[{type:'text',text:JSON.stringify(value)}]},async execute({selections},exec){
  const docs=await sourceDocuments(exec);
  if(!Array.isArray(selections)||!selections.length||selections.some(c=>!c||typeof c!=='object'||Array.isArray(c)||!Number.isInteger(c.source)||!docs.some(d=>d.source===c.source)||'source_id' in c))throw new BusinessError(422,'selections须为原生对象数组，每项source为本轮清单实际整数，不传长文件名或source_id：'+JSON.stringify(sourceIndex(docs)));
  const choices=selections.map(({source,...choice})=>({...choice,source_id:docs.find(d=>d.source===source).id}));
  const result=await business(ctx,'select_evidence',{task_id:taskOf(exec.agent),session_id:exec.agent.session.id,selections:choices},{signal:exec.signal});
  return {...result,failed:result.failed.map(({source_id,...failure})=>({...failure,source:docs.find(d=>d.id===source_id).source}))};
 }});
 ctx.tools.register({name:'save_review_report',description:'保存本轮完整审查。content_md是一份Markdown文本，一个一级标题后先列完整业务表，全部说明在表后。每表最后两列为招标依据、投标依据，仅填select_evidence已发放的完整id，多个以中文分号分隔。招标依据必填，实际缺失投标材料可空投标依据并如实说明。业务列动态组织，完整保留条件、限制、响应事实和结论。程序将id替换为完整文件名及行号，id不进入最终MD；保存路径由程序绑定，不普通write/edit。',parameters:{type:'object',properties:{content_md:{type:'string',description:'完整Markdown；依据列只填工具已发放id，其余列与表后说明保持既有规范和完整内容。'}},required:['content_md'],additionalProperties:false},output:{schema:{type:'object'},render:(_a,value)=>[{type:'text',text:JSON.stringify(value)}]},async execute({content_md},exec){return business(ctx,'review_save',{task_id:taskOf(exec.agent),session_id:exec.agent.session.id,content_md},{signal:exec.signal})}});

 registerNative({name:'parse_document',description:'解析已上传来源；file_name 只传含扩展名的原文件名，不传目录。扫描页与图片使用同一dsh模型，返回Markdown、大纲及元信息的项目相对路径。',parameters:{file_name:{type:'string',required:true}},output:{schema:{type:'object',properties:{},additionalProperties:true},render:(_args,value)=>[{type:'text',text:JSON.stringify(value)}]},async execute({file_name},exec){
  const task_id=taskOf(exec.agent),prepared=await transcribe(ctx,await business(ctx,'prepare',{task_id,file_name},{signal:exec.signal}),exec);
  let record;try{record=JSON.parse(await readFile(resolve(dataRoot,'actions',task_id,'latest.json'),'utf8'))}catch(error){if(error.code!=='ENOENT')throw error}
  if(record?.kind==='analyse'&&record.session_id===exec.agent.session.id&&record.end_seq==null&&!record.stopped_at){
   const scan=await business(ctx,'analysis_scan',{task_id,action_id:record.action_id},{signal:exec.signal});
   return projectPaths({...prepared,mandatory_disqualification_scan:scan},task_id);
  }
  return projectPaths(prepared,task_id);
 }});
 registerNative({name:'task',isConcurrencySafe:args=>args.subagent_type==='tender-body-writer',description:roles.map(r=>r.name+'：'+r.description).join('\n')+'。主子Agent使用同一模型。',parameters:{subagent_type:{type:'string',required:true,enum:roles.map(r=>r.name)},description:{type:'string',required:true}},output:{schema:{type:'string'},render:(_args,value)=>[{type:'text',text:value}]},async execute({subagent_type,description},exec){
  const role=roles.find(r=>r.name===subagent_type);const taskId=taskOf(exec.agent);
  let body;
  if(role.name==='tender-body-writer'){
   body=await business(ctx,'dispatch_context',{description},{signal:exec.signal,taskId});
   description=body.description;
   const bidder=await business(ctx,'bidder_snapshot',{task_id:taskId},{signal:exec.signal});
   description+='\n已确认投标主体与签字信息（仅作事实依据，不构成补写授权；仅在本轮要求范围内使用已有值）：'+JSON.stringify(bidder.snapshot)+'\n仅在本轮要求范围内读取或使用资料：公司资料按本主体，人工核对值用 read_company_asset；写作素材全库共用，使用方法按当前阶段，不因提供事实快照而增加补写或注入。';
  }
  description+='\n'+taskPathContext(taskId);
  const childId=randomUUID();let run,releaseAssignment,releaseSlot;
  try{
   if(body){releaseAssignment=await reserveBodyAssignment(ctx,taskId,childId,exec.agent.session.id,body.section_paths,exec.signal);releaseSlot=await bodySlots.acquire(exec.signal)}
   run=await startSubtask(ctx,{parent:exec.agent,signal:exec.signal,childId,label:role.description,role:role.name,prompt:[{type:'text',text:description}]});
   const result=await run.result;exec.signal.throwIfAborted();if(result.stopReason!=='completed')throw await subagentFailure(ctx,run,result,'子Agent未完成');
   await business(ctx,'inherit_asset_reads',{task_id:taskId,session_id:exec.agent.session.id,from_session_id:run.childId},{signal:exec.signal});
   if(body){
    const assignment=await bodyAssignment(taskId,childId);
    if(!assignment||assignment.status!=='active')throw new Error('正文写手的章节分配已变化，无法确认本轮成果');
    const state=await business(ctx,'state',{task_id:taskId},{signal:exec.signal});
    const missing=unverifiedAssignments(assignment.section_paths,state.body_sections,assignment.action_id);
    if(missing.length)throw new Error('正文子任务尚未完成本轮章节校验：'+missing.join('、')+'；请仅处理并校验这些章节');
   }
   const summary=result.output.filter(b=>b.type==='text').map(b=>b.text).join('\n');
   return summary;
  }finally{try{await run?.dispose()}finally{releaseSlot?.();await releaseAssignment?.()}}
 }});
}
