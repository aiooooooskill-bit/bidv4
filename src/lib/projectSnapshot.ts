import {request,type Artifact,type Flow,type SourceFile,type WorkEntry} from '../api';
export type ProjectSnapshot={flow:Flow;sources:SourceFile[];artifacts:Artifact[];work:WorkEntry[]};
const snapshots=new Map<string,{value:ProjectSnapshot;time:number}>();
const pending=new Map<string,Promise<ProjectSnapshot>>();
const revisions=new Map<string,number>();
export const cachedProject=(tid:string)=>snapshots.get(tid)?.value;
export function loadProject(tid:string,coalesce=false):Promise<ProjectSnapshot>{
 if(coalesce&&pending.has(tid))return pending.get(tid)!;
 const revision=(revisions.get(tid)??0)+1;revisions.set(tid,revision);
 const loading=Promise.all([
  request<Flow>(`/page-flow/${tid}`),request<{files:SourceFile[]}>(`/files?task_id=${tid}`),
  request<{artifacts:Artifact[]}>(`/artifacts?task_id=${tid}`),request<{files:WorkEntry[]}>(`/workbench?task_id=${tid}`),
 ]).then(([flow,sources,artifacts,work])=>{
  const value={flow,sources:sources.files,artifacts:artifacts.artifacts,work:work.files};
  if(revisions.get(tid)===revision){snapshots.delete(tid);snapshots.set(tid,{value,time:Date.now()});if(snapshots.size>12){const oldest=snapshots.keys().next().value!;snapshots.delete(oldest);revisions.delete(oldest);}}
  return value;
 }).finally(()=>{if(pending.get(tid)===loading)pending.delete(tid)});
 pending.set(tid,loading);return loading;
}
export function warmProject(tid:string){
 if(Date.now()-(snapshots.get(tid)?.time??0)<5000)return;
 void loadProject(tid,true).catch(()=>{});
}
