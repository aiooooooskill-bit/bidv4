import type {DirectoryData} from './lib/directoryTree';
import type {AnalysisProgress} from '../shared/analysis-progress.js';
export const BASE='/api/bidv4';
export type Stage='new'|'parsed'|'analyzed'|'outlined'|'drafting'|'delivered';
export interface Task {id:string;title:string;created_at:string;stage:Stage;last_activity_at?:string;review_status?:ReviewState['status'];review_mode?:'platform'|'external'}
export interface SourceFile {name:string;size:number;modified_at:string}
export interface WorkFile {evidence_bindings?:import('./components/MarkdownDocument').EvidenceBinding[];modified_at?:number;path:string;content:string;hash:string}
export interface WorkEntry {path:string;size:number;mtime:string}
export interface PageQuestion {callId:string;state:'open'|'continued';questions:Array<{id:string;header?:string;question:string;options?:Array<{label:string;description?:string}>;multiSelect?:boolean}>}
export interface Execution {continued_action_ids?:string[];repair_of?:string;warnings?:string[];read_only?:boolean;created_at?:number;resolved?:boolean;session_id:string;action_id:string;kind:string;sections?:Array<{volume:string;title:string}>;state:'running'|'needs_input'|'completed'|'failed'|'stopped';error?:string;questions:PageQuestion[]}
export interface Artifact {artifact_id:string;display_name:string;kind:string;content_seq:number;updated_at:string}
export interface PendingSourceItem {id:string;source:string;scope:string;message:string;section?:string}
export interface BodySection {content_hash?:string|null;input_basis?:string|null;pending_items?:PendingSourceItem[];generated_checklist?:boolean;validated_action_ids?:string[];modified_at?:number;volume:string;title:string;display_title:string;path:string;status:'missing'|'ready'|'stale'|'unverified'|'draft'}
export interface VolumeState {pending_items?:PendingSourceItem[];assembled?:boolean;name:string;path:string;artifact_id:string|null;status:'missing'|'ready'|'stale';blockers?:string[];warnings?:string[]}
export interface Bidder {company_id?:string;signer_id?:string;sign_date?:string;revision:number;confirmed:boolean;stale:boolean;snapshot:{company:{name:string;profile:Record<string,string>};signer:{name:string};sign_date:string}|null}
export interface ReviewState {mode:'platform'|'external';bids:string[];status:'unreviewed'|'running'|'needs_input'|'reviewed'|'stale'|'failed'|'stopped';input_version:string;report:{session_id:string;action_id:string;created_at:string;input_version:string;completed:boolean;markdown:string;evidence_bindings:import('./components/MarkdownDocument').EvidenceBinding[];documents:Array<{id:string;name:string;kind:string}>}|null}
export interface Workflow {options?:{include_review:boolean;analysis_only?:boolean};current_lot_id?:string;lot_ids?:string[];id:string;state:'running'|'needs_input'|'needs_lots'|'completed'|'failed'|'stopped'|'interrupted';stage?:string;completed:string[];error?:string;session_id?:string|null}
export interface DirectoryUpdateSection {path:string;title:string;volume:string;reason?:string}
export interface DirectoryUpdate {version:string;pending:boolean;added:DirectoryUpdateSection[];rewritten:DirectoryUpdateSection[];removed:DirectoryUpdateSection[];retained:DirectoryUpdateSection[];structural:DirectoryUpdateSection[]}
export interface Flow {directory_update?:DirectoryUpdate|null;lot_kind?:'none'|'single'|'multiple'|'uncertain'|null;batch_workflow?:Workflow|null;lot_selection?:{version:string;labels:string[];task_ids:string[]}|null;lot?:{parent_id:string;parent_title?:string;label:string;current:boolean;options?:{page_target:number|null;numbering:string;include_review:boolean}|null}|null;lot_candidates?:{kind:'none'|'single'|'multiple'|'uncertain';lots:Array<{name:string;evidence:string}>}|null;analysis_current?:boolean;workflow?:Workflow|null;session_id?:string|null;review:ReviewState;bidder?:Bidder;task:Task;execution:Execution|null;analysis_progress:AnalysisProgress[];files:WorkFile[];directory:{artifact_id:string;content_seq:number;content:DirectoryData;user_input_version?:string;user_saved_at?:number}|null;source_selection:{main:string;supplements:Array<{file:string;role:string}>;excluded:string[]};body_files:string[];body_sections:BodySection[];build_preparation:{guide:'ready'|'missing'|'stale';promises:'ready'|'missing'|'stale'};build_preparation_changes?:{guide:string[];promises:string[]};orphan_body_files:string[];volume_states:VolumeState[];input_versions:Record<string,string>}
export class ApiError extends Error {constructor(public status:number,message:string){super(message)}}
export async function request<T>(path:string, options:RequestInit={}):Promise<T> {
  const response=await fetch(BASE+path,{cache:'no-store',...options});
  if(!response.ok){const data=await response.json().catch(()=>null);throw new ApiError(response.status,typeof data?.detail==='string'?data.detail:`请求未完成（HTTP ${response.status}）`)}
  return response.json() as Promise<T>;
}
export const json=(method:string,body:unknown):RequestInit=>({method,headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
export const params=(values:Record<string,string>)=>new URLSearchParams(values).toString();
export const sourceUrl=(tid:string,file:SourceFile)=>`${BASE}/files/${encodeURIComponent(file.name)}/raw?${params({task_id:tid,v:file.modified_at+':'+file.size})}`;
export const bodyUrl=(tid:string,path:string,version:string)=>`${BASE}/workbench/raw?${params({task_id:tid,path,v:version})}`;
export const uploadExtensions=['.docx','.pdf','.xls','.xlsx','.png','.jpg','.jpeg','.gif','.webp'];
export const MAX_UPLOAD_BYTES=100*1024*1024;
export function validateUpload(file:Pick<File,'name'|'size'>,purpose:'source'|'bid'='source'){const ext=file.name.slice(file.name.lastIndexOf('.')).toLowerCase();if(!uploadExtensions.includes(ext))throw new ApiError(415,'仅支持 DOCX、PDF、XLS、XLSX、PNG、JPG、JPEG、GIF、WebP');if(purpose==='source'&&file.size>MAX_UPLOAD_BYTES)throw new ApiError(413,'文件超过100MB上限')}

export type UploadProgress={loaded:number;total:number;processing:boolean};
export function uploadFile<T>(path:string,file:File,onProgress:(progress:UploadProgress)=>void):Promise<T>{
 return new Promise((resolve,reject)=>{
  const xhr=new XMLHttpRequest(),body=new FormData();body.append('file',file);
  xhr.open('POST',BASE+path);xhr.responseType='json';
  xhr.upload.onprogress=event=>{if(event.lengthComputable)onProgress({loaded:event.loaded,total:event.total,processing:event.loaded===event.total})};
  xhr.upload.onload=()=>onProgress({loaded:file.size,total:file.size,processing:true});
  xhr.onload=()=>{if(xhr.status>=200&&xhr.status<300)resolve(xhr.response as T);else reject(new ApiError(xhr.status,typeof xhr.response?.detail==='string'?xhr.response.detail:`上传未完成（HTTP ${xhr.status}）`))};
  xhr.onerror=()=>reject(new ApiError(0,'连接中断，上传未完成，请检查网络后重试。'));
  xhr.onabort=()=>reject(new ApiError(0,'上传已取消，文件尚未确认保存。'));
  xhr.send(body);
 });
}
