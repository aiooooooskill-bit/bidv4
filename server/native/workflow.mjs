import {generationReady} from '../../shared/delivery-status.js';
import {mkdir,readFile,writeFile,rename} from 'node:fs/promises';
import {join} from 'node:path';
import {randomUUID} from 'node:crypto';
import {isDeepStrictEqual} from 'node:util';
import {dataRoot,BusinessError} from './business.mjs';
const stages=['analyse','outline','build','review'];
const file=tid=>join(dataRoot,'workflows',tid+'.json');
async function read(tid){try{return JSON.parse(await readFile(file(tid),'utf8'))}catch(e){if(e.code==='ENOENT')return null;throw e}}
async function save(tid,value){await mkdir(join(dataRoot,'workflows'),{recursive:true});const temporary=file(tid)+'.'+randomUUID()+'.tmp';await writeFile(temporary,JSON.stringify(value));await rename(temporary,file(tid))}
export class Workflows{
 constructor(runtime){this.runtime=runtime;this.jobs=new Map();this.records=new Map();this.starts=new Map();this.resumptions=new Map()}
 active(tid){return this.jobs.has(tid)}
 validateInputs(state,analysisOnly=false){if(!state.source_selection.main)throw new BusinessError(409,'请先选择或上传本项目的招标主文件');if(!analysisOnly&&!state.bidder?.confirmed)throw new BusinessError(409,'请先确认本项目投标主体、签字代表和签署日期');if(!analysisOnly&&state.bidder?.stale)throw new BusinessError(409,'主体资料已变化，请重新核对制作信息')}
 async plan(tid){const state=await this.runtime.state(tid),steps=[];if(!state.lot&&state.lot_selection){const plans=await Promise.all(state.lot_selection.task_ids.map(id=>this.plan(id)));return {steps:stages.map(kind=>({kind,reusable:plans.every(plan=>plan.steps.find(step=>step.kind===kind)?.reusable)})),input_versions:state.input_versions};}for(const kind of stages){let reusable=false;if(['analyse','outline'].includes(kind)){try{await this.runtime.requireCurrent(tid,kind,state);reusable=true}catch(e){if(e.status!==409)throw e}}else reusable=kind==='build'?generationReady(state):state.review.status==='reviewed';steps.push({kind,reusable})}return {steps,input_versions:state.input_versions}}
 async snapshot(tid){const record=await read(tid);if(record?.state==='needs_input'&&record.current_lot_id){const child=await read(record.current_lot_id);if(['failed','stopped'].includes(child?.state))return {...record,state:child.state,error:child.error??'当前包流程已停止'};}if(record?.state==='running'&&!this.active(tid))return {...record,state:'interrupted',error:'自动流程已中断，已有成果保留，可继续流程。'};return record}
 start(tid,options={}){if(!options.input_versions||typeof options.input_versions!=='object'||Array.isArray(options.input_versions))throw new BusinessError(422,'请先读取并确认自动完成计划');if(this.starts.has(tid))return this.starts.get(tid);const pending=this.startOnce(tid,options).finally(()=>{if(this.starts.get(tid)===pending)this.starts.delete(tid)});this.starts.set(tid,pending);return pending}
 continueAfterAnswer(tid){if(this.starts.has(tid))return this.starts.get(tid);const pending=this.startOnce(tid,{resume:true}).finally(()=>{if(this.starts.get(tid)===pending)this.starts.delete(tid)});this.starts.set(tid,pending);return pending}
 async continueAfterLiveAnswer(tid,agent,actionId){
  await agent.whenIdle();await this.runtime.settling.get(tid);await this.wait(tid);
  const record=await this.snapshot(tid);if(record?.state!=='needs_input'||record.action_id!==actionId)return;
  const state=await this.runtime.state(tid);if((state.execution?.action_id===actionId||state.execution?.repair_of===record.repair_root)&&state.execution.state==='completed')await this.continueAfterAnswer(tid);
 }
 async startOnce(tid,options={}){
  this.runtime.assertOpen();
  if(this.active(tid))return this.snapshot(tid);
  this.runtime.admit(tid,'当前项目正在提交');
  let record,ready;
  try{
  record=await read(tid);
  const state=options.parent_workflow_id?await this.runtime.state(tid):!options.resume||!record?await this.runtime.idleState(tid):await this.runtime.state(tid);
  // User starts are bound to the displayed plan. Answer continuations call
  // startOnce internally and continue the already accepted workflow.
  if(options.input_versions&&!isDeepStrictEqual(options.input_versions,state.input_versions))throw new BusinessError(409,'自动完成依据已变化，请关闭后重新确认流程');
  if(options.resume&&record){if(['running','needs_input'].includes(state.execution?.state)&&state.execution.action_id!==record.action_id)throw new BusinessError(409,'项目已有其他执行');if(state.execution?.state==='needs_input')return record}
  this.validateInputs(state,options.resume&&record?record.options.analysis_only:options.analysis_only===true);
  if(options.resume&&record&&!['completed','stopped'].includes(record.state)){
   if(record.session_id&&(state.execution?.action_id!==record.action_id||state.execution.state==='stopped'||state.execution.state==='failed')){
    const resumed=state.execution?.action_id===record.action_id&&state.execution.state==='failed'&&await this.runtime.resumeAnalysis(tid,record.action_id,state);
    if(!resumed)record.session_id=null;
   }
   for(let index=0;index<record.index;index++){const stage=stages[index];let valid=true;if(['analyse','outline'].includes(stage)){try{await this.runtime.requireCurrent(tid,stage,state)}catch(e){if(e.status!==409)throw e;valid=false}}if(stage==='build')valid=generationReady(state);if(!valid){record.index=index;record.completed=record.completed.slice(0,index);record.session_id=null;break}}
   if(!record.session_id){record.attempt=(record.attempt??0)+1;record.payload=null}
  }else record={id:randomUUID(),state:'running',index:0,completed:[],options:{page_target:options.page_target??null,numbering:options.numbering??'decimal',include_review:options.include_review===true,analysis_only:options.analysis_only===true},parent_workflow_id:options.parent_workflow_id??null,session_id:null,attempt:0};
  record.state='running';delete record.error;await save(tid,record);
  this.records.set(tid,record);ready=Promise.withResolvers();const job=Promise.resolve().then(()=>this.run(tid,record,options.agent,ready)).finally(()=>{this.jobs.delete(tid);this.records.delete(tid);void this.continueParent(tid).catch(e=>console.error(e.message))});this.jobs.set(tid,job);
  // Both entries own the same job; chat execution continues in its current turn.
  void job.catch(()=>{});
  }finally{this.runtime.release(tid)}
  await ready.promise;return {...record};
 }
 resumeAfter(tid,agent){
  const settlement=this.runtime.settling.get(tid),current=this.resumptions.get(tid);
  if(current&&current.settlement===settlement)return current.promise;
  const previousStart=this.starts.get(tid),previousJob=this.jobs.get(tid);
  const pending=Promise.all([settlement,previousStart,previousJob]).then(async([settled])=>{
   const record=await read(tid);
   if(!record||['completed','stopped'].includes(record.state)||settled&&record.action_id!==settled.action_id&&settled.repair_of!==record.action_id&&settled.repair_of!==record.repair_root)return record;
   if(settled?.repair_of){record.repair_root=settled.repair_of;record.action_id=settled.action_id;record.session_id=settled.session_id;await save(tid,record);}
   if(!settled||settled.state!=='completed'){
    record.state=settled?.state==='stopped'?'stopped':settled?.state==='needs_input'?'needs_input':'failed';
    record.error=settled?.error??(record.state==='failed'?'本阶段保存失败，已有成果保留，请查看宿主日志后重新发起。':record.state==='needs_input'?'请填写本次执行的具体问题后继续':undefined);
    await save(tid,record);return record;
   }
   return this.startOnce(tid,{resume:true});
  }).finally(()=>{
   if(this.starts.get(tid)===pending)this.starts.delete(tid);
   if(this.resumptions.get(tid)?.promise===pending)this.resumptions.delete(tid);
  });
  this.resumptions.set(tid,{settlement,promise:pending});this.starts.set(tid,pending);
  void pending.catch(e=>console.error(e.message));return pending;
 }

 async wait(tid){await this.starts.get(tid);await this.jobs.get(tid);return this.snapshot(tid)}
 async run(tid,record,agent,ready){
  try{
   const lotResult=await this.runLots(tid,record,ready,agent);
   if(lotResult===true){await save(tid,record);ready.resolve();return;}
   if(lotResult==='discovered')agent=null;
   if(record.session_id)ready.resolve();
   while(record.index<(record.options.analysis_only?1:record.options.include_review?stages.length:stages.length-1)&&record.state==='running'){
    const kind=stages[record.index];let settlement=this.runtime.settling.get(tid);record.stage=kind;await save(tid,record);
    let state=await this.runtime.state(tid);
    if(state.lot&&!state.lot.current)throw new BusinessError(409,'共享招标原文或解读已变化，请重新创建标项工作空间');
    if(!record.session_id){
     // Reuse only currently valid, complete upstream work.
     let reusable=false;
     if(['analyse','outline'].includes(kind)&&!(kind==='analyse'&&record.options.analysis_only)){try{await this.runtime.requireCurrent(tid,kind,state);reusable=true}catch(e){if(e.status!==409)throw e}}
     if(kind==='build')reusable=generationReady(state);
     if(kind==='review')reusable=state.review.status==='reviewed';
     if(reusable){record.completed.push(kind);record.index++;record.payload=null;continue}
     record.payload??={kind,request_id:record.id+':'+record.index+':'+record.attempt,input_version:state.input_versions[kind],...(kind==='analyse'?{main_file:state.source_selection.main,supplements:state.source_selection.supplements.map(s=>s.file)}:{}),...(kind==='outline'?{page_target:record.options.page_target,numbering:record.options.numbering}:{}),...(kind==='build'?{sections:[]}:{} )};
     await save(tid,record);
     if(record.state!=='running')break;
     const action=await this.runtime.action(tid,record.payload,{workflowId:record.id,...(agent?{agent}:{})});settlement=this.runtime.settling.get(tid);agent=null;record.session_id=action.session_id;record.action_id=action.action_id;await save(tid,record);ready.resolve();if(record.state==='stopped'){await this.runtime.stop(tid,record.session_id,record.action_id);break}
    }
    const settled=await settlement;
    if(settlement&&!settled)throw new BusinessError(500,'本阶段保存失败，已有成果保留，请查看宿主日志后重新发起。');
    state=await this.runtime.state(tid);
    if(settled?.repair_of&&(settled.repair_of===record.action_id||settled.repair_of===record.repair_root)){
     record.repair_root=settled.repair_of;record.action_id=settled.action_id;record.session_id=settled.session_id;await save(tid,record);
    }
    if(settled?.action_id===record.action_id&&state.execution?.action_id===record.action_id)state={...state,execution:settled};
    if(record.state==='stopped')break;
    if(state.execution?.action_id!==record.action_id)throw new BusinessError(409,'当前执行已变化，自动流程已停止');
    if(state.execution.state==='stopped'){record.state='stopped';break}
    if(state.execution.state==='needs_input'){record.state='needs_input';record.error='请填写本次执行的具体问题后继续';break}
    if(state.execution.state!=='completed')throw new BusinessError(422,state.execution.error??'本阶段未完成');
    record.completed.push(kind);record.index++;record.session_id=null;record.payload=null;await save(tid,record);
   }
   if(record.state==='running')record.state='completed';
  }catch(error){if(record.state!=='stopped'){record.state='failed';record.error=error.message}}
  try{await save(tid,record);ready.resolve()}catch(error){ready.reject(error);throw error}
 }

 async continueParent(tid){
  if(this.runtime.closed)return;
  const child=await read(tid);
  if(!child?.parent_workflow_id||child.state==='needs_input')return;
  const state=await this.runtime.state(tid),parentId=state.lot?.parent_id;
  if(!parentId||this.active(parentId))return;
  const parent=await read(parentId);
  if(parent?.id===child.parent_workflow_id&&parent.state==='needs_input'&&parent.current_lot_id===tid){if(child.state==='completed')await this.startOnce(parentId,{resume:true});else{parent.state=child.state==='stopped'?'stopped':'failed';parent.error=child.error;await save(parentId,parent);}}
 }
 async runLots(tid,record,ready,agent){
  let discovered=false;
  let state=await this.runtime.state(tid);
  if(state.lot)return false;
  if(!state.lot_candidates){
   record.stage='discover';record.session_id=null;await save(tid,record);
   const action=await this.runtime.action(tid,{kind:'discover',request_id:record.id+':discover:'+record.attempt,input_version:state.input_versions.discover,main_file:state.source_selection.main,supplements:state.source_selection.supplements.map(s=>s.file)},{workflowId:record.id,...(agent?{agent}:{})});
   discovered=true;record.session_id=action.session_id;record.action_id=action.action_id;await save(tid,record);ready.resolve();
   await this.runtime.settling.get(tid);
   if(record.state==='stopped')return true;
   state=await this.runtime.state(tid);
   if(state.execution?.state!=='completed'){
    record.state=state.execution?.state==='needs_input'?'needs_input':'failed';record.error=state.execution?.error??'采购包识别尚未完成';return true;
   }
   record.session_id=null;
  }
  if(!['multiple','uncertain'].includes(state.lot_candidates?.kind))return discovered?'discovered':false;
  if(!state.lot_selection){record.state='needs_lots';record.stage='discover';record.error='请选择需要解读、制作的采购包';return true;}
  const ids=state.lot_selection.task_ids;
  // A confirmed selection owns this batch; changes never alter a running batch.
  if(JSON.stringify(record.lot_ids)!==JSON.stringify(ids)){record.lot_ids=ids;record.lot_index=0;}
  ready.resolve();
  while(record.lot_index<ids.length&&record.state==='running'){
   const childId=ids[record.lot_index];record.current_lot_id=childId;record.session_id=null;record.stage='lots';await save(tid,record);
   const childState=await this.runtime.state(childId);
   if(!childState.lot?.current)throw new BusinessError(409,'采购包来源已变化，请先更新项目依据');
   const existing=await read(childId);
   await this.start(childId,{...record.options,resume:!!existing&&existing.parent_workflow_id===record.id&&existing.state!=='stopped',parent_workflow_id:record.id,input_versions:childState.input_versions});
   const result=await this.wait(childId);
   if(record.state==='stopped')return true;
   if(result.state!=='completed'){
    record.state=result.state==='needs_input'?'needs_input':result.state==='stopped'?'stopped':'failed';
    record.error=childState.lot.label+'：'+(result.error??(result.state==='needs_input'?'等待补充信息':'流程尚未完成'));return true;
   }
   record.lot_index++;await save(tid,record);
  }
  if(record.state==='running'){record.state='completed';record.completed=stages.slice(0,record.options.analysis_only?1:record.options.include_review?4:3);}
  return true;
 }
 async stop(tid,expected){
  const record=this.records.get(tid)??await read(tid);
  if(expected&&(!record||('workflow_id' in expected?record.id!==expected.workflow_id:record.session_id!==expected.session_id||record.action_id!==expected.action_id)))throw new BusinessError(409,'当前执行已变化');
  if(!record)return {ok:true};record.state='stopped';await save(tid,record);
  // The running loop shares this object through its job; stop the actual Agent
  // and let its persisted stopped state terminate the loop before another phase.
  if(record.current_lot_id){const child=await read(record.current_lot_id);if(child&&!['completed','stopped'].includes(child.state))await this.stop(record.current_lot_id);}
  if(record.session_id)await this.runtime.stop(tid,record.session_id,record.action_id);
  await this.jobs.get(tid);
  const current=await read(tid);current.state='stopped';await save(tid,current);return {ok:true};
 }
 async close(){await Promise.allSettled([...this.starts.values()]);await Promise.all([...this.jobs.keys()].map(tid=>this.stop(tid)))}
}
