import {readFile,writeFile,mkdir,readdir,rename} from 'node:fs/promises';
import {join} from 'node:path';
import {dataRoot,BusinessError,business} from './business.mjs';
import {sectionOperation} from './section-dispatch.mjs';

const folder=tid=>join(dataRoot,'actions',tid,'writers');
const pending=new Map();
async function save(tid,childId,value){
 const path=join(folder(tid),childId+'.json');
 await mkdir(folder(tid),{recursive:true});
 await writeFile(path+'.tmp',JSON.stringify(value));await rename(path+'.tmp',path);
}
export async function bodyAssignment(tid,childId){
 try{return JSON.parse(await readFile(join(folder(tid),childId+'.json'),'utf8'))}
 catch(error){if(error.code==='ENOENT')return null;throw error}
}
export function unverifiedAssignments(sectionPaths,sections,actionId){
 return sectionPaths.filter(path=>{
  const section=sections.find(item=>item.path===path);
  return !section||section.status!=='ready'||!section.validated_action_ids?.includes(actionId);
 });
}
export async function reserveBodyAssignment(ctx,tid,childId,parentId,sectionPaths,signal,operation){
 const record=JSON.parse(await readFile(join(dataRoot,'actions',tid,'latest.json'),'utf8'));
 if(record.session_id!==parentId||record.stopped_at||!['body','revise','build'].includes(record.kind))throw new BusinessError(409,'正文派发必须属于当前制作主线程');
 const paths=[...new Set(sectionPaths)];
 const outside=paths.filter(path=>!record.section_paths.includes(path));
 const reselect=record.kind==='build'&&!record.directory_update_version&&outside.length?(await business(ctx,'state',{task_id:tid},{signal})).body_sections.filter(s=>s.reselect).map(s=>s.path):[];
 if(!paths.length||outside.some(path=>!reselect.includes(path)))throw new BusinessError(409,'写手章节必须属于本次明确选定的制作范围');
 const inputs=await business(ctx,'body_writer_inputs',{task_id:tid},{signal});
 // Reserve synchronously before disk I/O. The durable record also protects cold resume.
 const keys=paths.map(path=>tid+':'+record.action_id+':'+path);
 if(keys.some(key=>pending.has(key)))throw new BusinessError(409,'所派章节已有写手正在处理，请等待该任务完成');
 for(const key of keys)pending.set(key,childId);
 const assignment={action_id:record.action_id,parent_id:parentId,section_paths:paths,kind:record.kind,read_only:record.read_only===true||operation==='validate',operation,status:'active',
  before_word_hashes:Object.fromEntries(paths.map(path=>[path,inputs.sections.find(s=>s.path===path)?.word_hash??null]))};
 try{
  let files;try{files=await readdir(folder(tid))}catch(error){if(error.code!=='ENOENT')throw error;files=[]}
  const previouslyAssigned=new Set();
  for(const file of files.filter(name=>name.endsWith('.json'))){
   const old=await bodyAssignment(tid,file.slice(0,-5));
   if(old?.action_id===record.action_id)for(const path of old.section_paths)if(paths.includes(path))previouslyAssigned.add(path);
   if(old?.status==='active'&&old.action_id===record.action_id&&old.section_paths.some(path=>paths.includes(path))){
    const oldId=file.slice(0,-5),parent=ctx.agents.get(parentId);
    if(ctx.agents.get(oldId)||!parent)throw new BusinessError(409,'所派章节已有未结束的写手，未启动重叠任务');
    // Official drain joins startup/cleanup before the durable owner is released.
    await ctx.subagents.drainChildren(parent,[oldId]);
    signal?.throwIfAborted();
    await save(tid,oldId,{...old,status:'released',recovered_at:Date.now()});
   }
  }
  if(previouslyAssigned.size){
   const state=await business(ctx,'state',{task_id:tid},{signal});
   const completed=paths.filter(path=>sectionOperation(record,state.body_sections.find(s=>s.path===path))==='reuse');
   if(completed.length===paths.length){for(const key of keys)pending.delete(key);return null}
   if(completed.length)throw new BusinessError(409,'部分章节已完成，请仅派发未完成章节：'+paths.filter(path=>!completed.includes(path)).join('、'));
  }
  signal?.throwIfAborted();
  const current=JSON.parse(await readFile(join(dataRoot,'actions',tid,'latest.json'),'utf8'));
  if(current.action_id!==record.action_id||current.session_id!==parentId||current.stopped_at)throw new BusinessError(409,'制作动作已变化或停止');
  await save(tid,childId,assignment);
 }catch(error){for(const key of keys)if(pending.get(key)===childId)pending.delete(key);throw error}
 let released=false;
 return async()=>{if(released)return;released=true;try{await save(tid,childId,{...assignment,status:'released',ended_at:Date.now()})}finally{for(const key of keys)if(pending.get(key)===childId)pending.delete(key)}};
}

// Queue writers at DSH's configured child capacity; document locks isolate writes.
export class BodyTaskSlots{
 active=0;queue=[];
 constructor(limit){this.limit=limit}
 async acquire(signal){
  signal.throwIfAborted();
  if(this.active>=this.limit())await new Promise((resolve,reject)=>{
   const entry={resolve:()=>{signal.removeEventListener('abort',abort);resolve()},reject};
   const abort=()=>{this.queue.splice(this.queue.indexOf(entry),1);reject(signal.reason)};
   signal.addEventListener('abort',abort,{once:true});this.queue.push(entry);
  });else this.active++;
  if(signal.aborted){this.release();signal.throwIfAborted()}
  let done=false;return()=>{if(!done){done=true;this.release()}};
 }
 release(){this.active--;while(this.queue.length&&this.active<this.limit()){this.active++;this.queue.shift().resolve()}}
}
