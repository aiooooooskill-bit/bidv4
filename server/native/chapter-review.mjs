import {readFile,readdir} from 'node:fs/promises';
import {join} from 'node:path';
import {dataRoot,BusinessError,business} from './business.mjs';
import {validationActions} from './section-dispatch.mjs';

async function records(tid,ids){
 const values=[];
 for(const id of ids){try{values.push(JSON.parse(await readFile(join(dataRoot,'actions',tid,id+'.json'),'utf8')))}catch(error){if(error.code!=='ENOENT')throw error}}
 return values;
}
export async function missingChapterReviews(record,state){
 const history=[...await records(record.task_id,validationActions(record)),record];
 return (record.writer_required_paths??[]).filter(path=>{
  const section=state.body_sections.find(s=>s.path===path);
  return !section||!history.some(action=>{
   const review=action.section_reviews?.[path];
   return review&&review.outcome!=='incomplete'&&review.content_hash===section.content_hash&&review.input_basis===section.input_basis;
  });
 });
}

export async function reviewChapters(runtime,tid,session,items){
 const record=await runtime.currentAction(tid);
 if(!record||record.session_id!==session||!['body','build','revise'].includes(record.kind)||record.end_seq!=null||record.stopped_at)throw new BusinessError(409,'仅本轮制作主线程可回读核对章节结果');
 if(!Array.isArray(items)||!items.length||items.some(i=>!i||typeof i.path!=='string')||new Set(items.map(i=>i.path)).size!==items.length)throw new BusinessError(422,'逐章提交一次处理结论');
 const state=await runtime.state(tid),folder=join(dataRoot,'actions',tid,'writers');
 let files;try{files=await readdir(folder)}catch(error){if(error.code!=='ENOENT')throw error;files=[]}
 const assignments=await Promise.all(files.filter(f=>f.endsWith('.json')).map(async f=>JSON.parse(await readFile(join(folder,f),'utf8'))));
 const reviews={...record.section_reviews};
 for(const item of items){
  if(!(record.writer_required_paths??[]).includes(item.path)||!['modified','satisfied','incomplete'].includes(item.outcome)||!item.explanation?.trim()||!Array.isArray(item.evidence)||!item.evidence.length||item.evidence.some(v=>typeof v!=='string'||!v.trim()))throw new BusinessError(422,'只核对本轮章节，提供modified/satisfied/incomplete、具体说明及实际回读位置');
  const section=state.body_sections.find(s=>s.path===item.path);
  const writers=assignments.filter(a=>validationActions(record).includes(a.action_id)&&a.section_paths.includes(item.path));
  if(!writers.length||writers.some(a=>a.status==='active'))throw new BusinessError(409,'本章尚未完成子Agent执行与收束：'+item.path);
  if(item.outcome!=='incomplete'){
   const events=runtime.ctx.agents.get(session)?.session.snapshotEvents()??[];
   const ended=Math.max(...writers.map(a=>a.ended_at??0));
   const reads=events.filter(e=>e.type==='tool/call'&&e.seq>=record.start_seq&&e.time>=ended&&e.data.name==='docx_section_read').filter(e=>{
    try{const args=typeof e.data.arguments==='string'?JSON.parse(e.data.arguments):e.data.arguments;return args.path===item.path}catch{return false}
   });
   const read=reads.some(call=>events.some(e=>e.type==='tool/result'&&e.data.message?.toolCallId===call.data.callId&&!e.data.message.isError));
   if(!read)throw new BusinessError(409,'请在子Agent结束后实际docx_section_read回读本章，再确认处理结论：'+item.path);
  }
  if(item.outcome!=='incomplete'&&section?.status!=='ready')throw new BusinessError(409,'本章实际文件尚未就绪：'+item.path);
  if(item.outcome==='modified'&&!writers.some(a=>section.word_hash&&Object.hasOwn(a.before_word_hashes??{},item.path)&&a.before_word_hashes[item.path]!==section.word_hash))throw new BusinessError(409,'未见正文或批注变化；采用记录重绑不算修改。原已满足请说明依据，否则报告incomplete：'+item.path);
  if(item.outcome==='satisfied'&&writers.some(a=>section.word_hash&&Object.hasOwn(a.before_word_hashes??{},item.path)&&a.before_word_hashes[item.path]!==section.word_hash))throw new BusinessError(409,'本轮正文已有变化，请按实际修改报告modified并说明位置，不能记为原稿无需修改：'+item.path);
  reviews[item.path]={...item,content_hash:section?.content_hash,input_basis:section?.input_basis};
 }
 const latest=await runtime.currentAction(tid);
 if(!latest||latest.action_id!==record.action_id||latest.stopped_at||latest.end_seq!=null)throw new BusinessError(409,'核对期间动作已变化，未提交');
 await runtime.updateRecord(latest,{section_reviews:reviews});
 return {reviewed:items.map(i=>i.path),incomplete:items.filter(i=>i.outcome==='incomplete').map(i=>i.path)};
}

export async function planTemplateReplacement(runtime,tid,session,items){
 const record=await runtime.currentAction(tid);
 if(!record||record.kind!=='revise'||record.read_only||record.session_id!==session||record.stopped_at||record.end_seq!=null)throw new BusinessError(409,'模板替换只由当前修改主线程明确安排');
 if(!Array.isArray(items)||!items.length||items.some(i=>!i||typeof i.path!=='string')||new Set(items.map(i=>i.path)).size!==items.length)throw new BusinessError(422,'每章只登记一个明确模板替换任务');
 const plans={...record.template_replacements};
 for(const item of items){
  if(!record.section_paths.includes(item.path)||typeof item.reason!=='string'||!item.reason.trim()||typeof item.evidence!=='string'||!item.evidence.trim()||typeof item.item_id!=='string'||typeof item.original_key!=='string')throw new BusinessError(422,'只安排所选章节，并说明本次明确替换要求及原文依据');
  if(item.retain_paras!==undefined&&(!Array.isArray(item.retain_paras)||item.retain_paras.some(n=>!Number.isInteger(n)||n<1)||new Set(item.retain_paras).size!==item.retain_paras.length))throw new BusinessError(422,'保留段落须为回读所得的不同正整数P编号');
  const input=await business(runtime.ctx,'template_replacement_inputs',{path:item.path},{taskId:tid});
  if(!input.items.some(i=>i.id===item.item_id)||!input.original_keys.includes(item.original_key))throw new BusinessError(409,'请使用当前台账item_id与现稿实际original_key');
  plans[item.path]=item;
 }
 const latest=await runtime.currentAction(tid);
 if(!latest||latest.action_id!==record.action_id||latest.stopped_at||latest.end_seq!=null)throw new BusinessError(409,'登记期间动作已变化，未提交模板替换任务');
 await runtime.updateRecord(latest,{template_replacements:plans});
 return {planned:items.map(i=>i.path),next:'调用run_body_writers，由子Agent仅替换登记块并回读；其他正文保留'};
}
