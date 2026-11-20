import {installBusinessToolScope} from './native/tool-scope.mjs';
import {scopeChainOf,scopeOf} from '@deepseek-ai/dsh-scope';
import {taskPathContext} from './native/business.mjs';
import {toolFeedback} from './native/tool-feedback.mjs';
import {taskForAgent} from './native/conversations.mjs';
import {registerChatTools,projectStatus,chatAttachments} from './native/chat-tools.mjs';
const display=text=>String(text??'').replace(/\b(?:MAND|REQ|TPL|SCORE|CLAR)[-_][A-Z0-9_-]+\b/gi,'').trim();
const statusTool='ooo_bidpliot_status';
export const name='ooo-bidpliot-agent';export const inject=['tools','bidBusiness','agents','webServer','attachments','sessionQuery','subprocess','systemPrompt'];
export const chatToolNames=[statusTool,'ooo_bidpliot_project','ooo_bidpliot_run','ooo_bidpliot_answer','ooo_bidpliot_read'];
export function apply(ctx){
 const allowed=[...chatToolNames,...ctx.bidBusiness.toolNames,'read','read_image','read_source','write','edit','glob','grep','skill','ask_user_question','parse_document','task','run_preparation_writer','run_body_writers','request_section_revision','review_body_results','plan_template_replacement','prepare_review_documents','save_review_report','run_parallel_analysis','next_analysis_topic','read_analysis_notes','submit_analysis_note_review'];
 // The host chat treats relative Markdown links as local files. Use the
 // official Web runtime's loopback address, without exposing its auth token.
 const link=path=>new URL(path,'http://127.0.0.1:'+ctx.webServer.port).href;
 registerChatTools(ctx,link);
 ctx.tools.register({name:statusTool,description:'读取工作台共用的项目、真实执行状态、待答问题、主体信息、成果和下载链接；未指定项目则列出项目和本对话上传附件。',parameters:{type:'object',properties:{task_id:{type:'string'}},additionalProperties:false},output:{schema:{type:'string'},render:(_args,value)=>[{type:'text',text:value}]},async execute(args,exec){
  if(!args.task_id){const {tasks}=await ctx.bidBusiness.tasks();return JSON.stringify({tasks:tasks.slice(0,20).map(t=>({id:t.id,title:display(t.title),stage:t.stage})),...(exec?.agent?{attachments:await chatAttachments(ctx,exec.agent)}:{})})}
  const value=await projectStatus(ctx,args.task_id,link);value.outputs=value.outputs.map(o=>({...o,name:display(o.name)}));value.documents=value.documents.map(d=>({...d,name:display(d.name)}));return JSON.stringify(value);
 }});
 // Team policy is a host section in DSH rc.2. Shadow it only in the bid preset.
 ctx.systemPrompt.section({name:'team:policy',order:ctx.systemPrompt.getSectionOrder('TEAM_POLICY'),text:''});
 // Restrict this preset to its business tools, including after recompose.
 const compositionScope=scopeOf(ctx),installed=new Map(),installing=new Set();
 const belongs=agent=>scopeChainOf(scopeOf(agent.ctx)).includes(compositionScope);
 const install=agent=>{
  if(installed.has(agent))return installed.get(agent);
  if(installing.has(agent))return;
  installing.add(agent);
  try{
   const fiber=agent.ctx.inject(['tools','systemPrompt','subagents','agentLoop','agents'],c=>{c.systemPrompt.context({name:'bid-project',order:900,text:()=>{
    const tid=taskForAgent(agent);if(!tid)return '';
    const project='当前项目：'+tid+'\n'+taskPathContext(tid);
    if(!c.tools.get('edit_docx',agent))return project;
    const children=c.subagents.config.maxActiveSubagents.get(),tools=c.agentLoop.config.maxParallelToolCalls.get();
    return project+'\nDSH 正文派发容量：'+Math.min(children,tools)+' 个独立任务/波（子代理激活上限 '+children+'，工具并行上限 '+tools+'）。';
   }});c.systemPrompt.context({name:'bid-tool-recovery',order:901,required:true,text:()=>taskForAgent(agent)?toolFeedback(agent.session?.snapshotEvents?.()??[]):''});c.tools.restrict({allow:allowed});installBusinessToolScope(c,agent,allowed)});
   installed.set(agent,fiber);return fiber;
  }finally{installing.delete(agent)}
 };
 const remove=agent=>{const fiber=installed.get(agent);if(!fiber)return;installed.delete(agent);return fiber.dispose()};
 const reconcile=()=>{for(const agent of ctx.agents.list())if(belongs(agent))install(agent);else remove(agent)};
 ctx.on('agent/created',({agent})=>{if(belongs(agent))install(agent)});
 ctx.on('agent/disposed',({agent})=>{remove(agent)});
 ctx.on('tools/change',reconcile);
 ctx.effect(()=>async()=>{const fibers=[...installed.values()];installed.clear();await Promise.all(fibers.map(f=>f.dispose()))},'ooo-bidpliot-display: Agent restrictions');
 reconcile();
}
