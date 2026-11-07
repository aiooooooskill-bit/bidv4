import {useEffect,useRef,useState} from 'react';
import {BASE,request,json,type Flow,type SourceFile,sourceUrl,validateUpload,uploadExtensions} from '../api';
import {useExecutionControls,type ExecutionInput} from './ExecutionControls';
import {SourcePreview} from './SourcePreview';
import {MarkdownDocument} from './MarkdownDocument';
import {EvidenceExcerpt,type SourceExcerpt} from './EvidenceExcerpt';
import {Modal} from './Modal';
import {reportError,clearNotice} from './NoticeCenter';
import type {ExecuteAction} from './BuildWorkspace';
export const reviewLabels:Record<string,string>={unreviewed:'未审核',running:'审核中',needs_input:'待补充信息',reviewed:'已审核',stale:'待重新审核',failed:'审核未完成',stopped:'审核已停止'};
function reviewImageUrl(tid:string,actionId:string,src:string):string|null{
 try{
  if(/^(?:[a-z][a-z0-9+.-]*:|\/\/|\/)/i.test(src))return null;
  const root='https://work.invalid/';
  const url=new URL(src.startsWith('work/')?'/'+src.slice(5):src.startsWith('review/')||src.startsWith('parse/')?'/'+src:src,root+'review/runs/'+encodeURIComponent(actionId.slice(0,16))+'.md');
  if(url.origin!==new URL(root).origin)return null;
  const path=decodeURIComponent(url.pathname.slice(1));
  if(!/^(review|parse)\//.test(path)||!/\.(?:png|jpe?g|gif|webp)$/i.test(path))return null;
  return BASE+'/workbench/review-image?'+new URLSearchParams({task_id:tid,path}).toString();
 }catch{return null}
}
export function ReviewWorkspace({tid,flow,sources,input,disabled,onChanged,execute}:{tid:string;flow:Flow;sources:SourceFile[];input:ExecutionInput;disabled:boolean;onChanged:()=>Promise<void>;execute:ExecuteAction}){
 const [saving,setSaving]=useState(false),[preview,setPreview]=useState<SourceFile|null>(null);
 const state=flow.review,report=state.report;
 const [evidence,setEvidence]=useState<SourceExcerpt|null>(null),evidenceRequest=useRef(0);
 useEffect(()=>{evidenceRequest.current++;setEvidence(null);return()=>{evidenceRequest.current++}},[tid,report?.action_id,state.input_version]);
 const openEvidence=async(referenceId:string)=>{if(!report)return;const sequence=++evidenceRequest.current;try{
  const query=new URLSearchParams({task_id:tid,action_id:report.action_id,reference_id:referenceId});
  const value=await request<SourceExcerpt>('/workbench/review-evidence?'+query);
  if(sequence!==evidenceRequest.current)return;setEvidence(value);clearNotice(tid+':review-evidence');
 }catch(error){if(sequence===evidenceRequest.current)reportError(error,{id:tid+':review-evidence',scope:tid,title:'依据读取未完成'})}};
 const replaceFile=async(kind:'tender'|'bid',file:File)=>{if(disabled||saving)return;setSaving(true);try{validateUpload(file,kind==='bid'?'bid':'source');if(kind==='tender'?state.bids.includes(file.name):file.name===flow.source_selection.main)throw new Error('招标和投标文件必须使用不同名称');const form=new FormData();form.append('file',file);await request(`/files?task_id=${tid}&purpose=${kind==='bid'?'bid':'source'}`,{method:'POST',body:form});const latest=await request<Flow>(`/page-flow/${tid}`);await request(`/page-flow/${tid}/${kind==='bid'?'review-input':'sources'}`,json('PUT',kind==='bid'?{bids:[file.name],input_version:latest.input_versions.review}:{main_file:file.name,supplements:[],input_version:latest.input_versions.analyse}));await onChanged();clearNotice(tid+':review-upload')}catch(e){reportError(e,{id:tid+':review-upload',scope:tid,title:'审查文件更新未完成'})}finally{setSaving(false)}};
 const ready=!!flow.source_selection.main&&(state.mode==='external'?!!state.bids.length:flow.body_sections.some(s=>flow.body_files.includes(s.path)));
 const {controls,form}=useExecutionControls({tid,execution:flow.execution?.kind==='review'?flow.execution:null,input,onChanged,hideStop:flow.workflow?.state==='running'||(flow.workflow?.state==='needs_input'&&flow.execution?.state==='needs_input'),stateLabel:reviewLabels[state.status]});
 return <div className="review-workspace"><div className="build-toolbar review-header"><div className="review-status">{controls??<span className="bp-badge">{reviewLabels[state.status]}</span>}<span>{state.mode==='external'?'外部文件审查':'平台标书审查'}</span></div><div className="review-actions">{state.mode==='external'?<div className="review-file-actions" role="group" aria-label="审查文件操作">{(['tender','bid'] as const).map(kind=><label key={kind} className="bp-btn">{kind==='tender'?'更新招标文件':'更新投标文件'}<input hidden type="file" accept={uploadExtensions.join(',')} disabled={disabled||saving} onChange={e=>{const file=e.target.files?.[0];e.target.value='';if(file)void replaceFile(kind,file)}}/></label>)}{(['tender','bid'] as const).map(kind=>{const file=sources.find(f=>kind==='tender'?f.name===flow.source_selection.main:state.bids.includes(f.name));return <button key={kind} className="bp-btn" disabled={!file} onClick={()=>{if(file)setPreview(file)}}>{kind==='tender'?'预览招标文件':'预览投标文件'}</button>})}</div>:null}<button className="bp-btn" data-kind="primary" disabled={disabled||saving||!ready} onClick={()=>void execute('review')}>{report?'重新审核':'开始审核'}</button></div></div>{form}<div className="review-scroll">{report?<MarkdownDocument evidenceBindings={report.evidence_bindings} content={report.markdown} sourceNames={report.documents.map(d=>d.name)} onEvidence={citation=>void openEvidence(citation)} imageUrl={src=>reviewImageUrl(tid,report.action_id,src)}/>:<div className="bp-empty">{!ready?'请先准备招标文件和待审查的投标文件。':state.status==='running'?'正在执行本轮审核…':'发起审核后查看报告。'}</div>}</div><Modal open={!!preview} label="审查原件" width="90vw" onClose={()=>setPreview(null)}>{preview?<div className="library-preview"><div className="document-toolbar"><strong>{preview.name}</strong><button className="bp-btn" onClick={()=>setPreview(null)}>关闭</button></div><SourcePreview name={preview.name} url={sourceUrl(tid,preview)}/></div>:null}</Modal><Modal open={!!evidence} label="原文依据" onClose={()=>{evidenceRequest.current++;setEvidence(null)}}><div className="document-toolbar"><strong>{evidence?.name}</strong><button className="bp-btn" onClick={()=>{evidenceRequest.current++;setEvidence(null)}}>关闭</button></div>{evidence?<EvidenceExcerpt value={evidence}/>:null}</Modal></div>
}
