import {analysisDocuments} from './analysis-topics.mjs';
const assignments=new Map();
export function analysisAssignment(agent){return assignments.get(agent?.session?.id)}
export function assignAnalysisWorker(id,assignment){
 if(assignments.has(id))throw new Error('解读子任务已分配');
 assignments.set(id,assignment);return ()=>assignments.delete(id);
}
export function analysisQueue(){
 const pending=analysisDocuments.slice(0,-1),completed=new Set();let clarification=false;
 return {
  completed,
  take(worker){
   if(worker.current&&!worker.saved.has(worker.current))throw new Error('当前主题尚未成功保存，不能领取下一个主题');
   const index=pending.findIndex(doc=>doc!=='disqualification'||completed.has('requirements-qualification'));
   let next=index>=0?pending.splice(index,1)[0]:undefined;
   if(!next&&completed.size===analysisDocuments.length-1&&!clarification){clarification=true;next=analysisDocuments.at(-1)}
   worker.current=next??null;worker.documents=next?[next]:[];
   return next??null;
  },
  saved(worker,document){
   if(worker.current!==document||completed.has(document))throw new Error('主题不属于当前任务或已完成');
   worker.saved.add(document);completed.add(document);
  },
 };
}
// Ignore changing source coordinates for the same rejected field, while keeping its title and reason.
export function checkFormatRetry(worker, message){
 const reasons=message.split('\n').filter(Boolean).map(line=>line.replace(/第\d+行「/g,'行「')
  .replace(/d\d+L\d+(?:-L?\d+)?/gi,'<行号>').split('。本册目录候选')[0].split('。当前依据')[0]);
 const signature=JSON.stringify([...new Set(reasons)].sort());
 worker.formatAttempts=(worker.formatAttempts??0)+1;
 const repeated=signature===worker.formatFailure;
 worker.formatFailure=signature;
 if(repeated||worker.formatAttempts>=6){
  return new Error('格式解读停止：'+(repeated?'相同问题重复出现':'已达到本轮六次失败提交上限')+'。最后一次反馈：'+message);
 }
}
export async function runAnalysisLanes(runLane,{signal}={}){
 signal?.throwIfAborted();
 const controller=new AbortController(),abort=()=>controller.abort(signal.reason),queue=analysisQueue();
 signal?.addEventListener('abort',abort,{once:true});let failure;
 const fail=error=>{if(!failure){failure=error;controller.abort(error)}};
 const run=async()=>{try{await runLane(queue,controller.signal,fail)}catch(error){fail(error)}};
 try{
  await Promise.all([run(),run()]);
  if(failure)throw failure;signal?.throwIfAborted();
  const missing=analysisDocuments.filter(x=>!queue.completed.has(x));
  if(missing.length)throw new Error('解读子任务未保存：'+missing.join('、'));
 }finally{signal?.removeEventListener('abort',abort)}
}
