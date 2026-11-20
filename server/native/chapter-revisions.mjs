import {createHash} from 'node:crypto';
import {BusinessError} from './business.mjs';
import {validationActions} from './section-dispatch.mjs';

export async function requestSectionRevision(runtime,tid,sessionId,items,signal){
 const record=await runtime.currentAction(tid);
 if(!record||!Array.isArray(record.authorized_section_paths)||!['body','build'].includes(record.kind)||record.read_only||record.session_id!==sessionId||record.end_seq!=null||record.stopped_at||record.outline_correction)throw new BusinessError(409,'仅当前正文制作主线程可以交回本轮章节修订');
 if(!Array.isArray(items)||!items.length||items.some(item=>!item||typeof item.path!=='string')||new Set(items.map(item=>item.path)).size!==items.length)throw new BusinessError(422,'请逐章集中列出一次修订要求，章节路径不能重复');
 const state=await runtime.state(tid);
 const normalized=items.map(item=>{
  if(!item||['instruction','reason','evidence'].some(key=>typeof item[key]!=='string'||!item[key].trim()))throw new BusinessError(422,'每章须提供具体instruction、reason与evidence');
  const section=state.body_sections.find(s=>s.path===item.path);
  if(!record.authorized_section_paths.includes(item.path)||section?.status!=='ready'||record.kind==='body'&&!validationActions(record).some(id=>section.validated_action_ids?.includes(id)))throw new BusinessError(409,'修订只接受本轮范围内实际已完成的章节：'+item.path);
  return {path:section.path,instruction:item.instruction.trim(),reason:item.reason.trim(),evidence:item.evidence.trim(),content_hash:section.content_hash,input_basis:section.input_basis};
 }).sort((a,b)=>a.path.localeCompare(b.path));
 const request={items:normalized};
 request.id=createHash('sha256').update(JSON.stringify(request)).digest('hex');
 if(record.section_revision){
  if(record.section_revision.id!==request.id)throw new BusinessError(409,'本轮修订已登记，请结束当前轮次，不覆盖原请求');
  return {id:request.id,registered:true,replayed:true};
 }
 if(record.chapter_repair_count)throw new BusinessError(409,'本轮集中正文修订已执行，仍有问题请如实报告，不自动循环');
 signal?.throwIfAborted();
 const latest=await runtime.currentAction(tid);
 if(latest.action_id!==record.action_id||latest.stopped_at||latest.end_seq!=null)throw new BusinessError(409,'本轮动作已变化，未登记修订');
 await runtime.updateRecord(latest,{section_revision:request});
 return {id:request.id,registered:true,instruction:'修订请求已登记。等待现有写手全部收束，立即结束本轮；程序将定向修订后继续原任务，本轮不再写入或合册。'};
}

export function checkRevisionInputs(items,state){
 for(const item of items){
  const section=state.body_sections.find(s=>s.path===item.path);
  if(!section||section.content_hash!==item.content_hash||section.input_basis!==item.input_basis||!section.content_hash)throw new BusinessError(409,'待修订正文或依据已变化，请核对后重新指定：'+item.path);
 }
}
