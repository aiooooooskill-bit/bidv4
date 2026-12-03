import {cachedProject,loadProject} from '../lib/projectSnapshot';
import {PROJECTS_CHANGED_EVENT,touchesProjects} from '../lib/projectUpdates';
import {useWorkbenchVisible} from '../lib/workbenchVisibility';
import {LotSelection} from '../components/LotSelection';
import {ProjectFiles} from '../components/ProjectFiles';
import {WorkflowControls} from '../components/WorkflowControls';
import {BidderSetup} from '../components/BidderSetup';
import {openAgentConversation} from '../lib/agentConversation';
import {useCallback,useEffect,useRef,useState} from 'react';
import {request,json,sourceUrl,type Artifact,type Flow,type SourceFile,type WorkFile,type WorkEntry} from '../api';
import {SourcePreview} from '../components/SourcePreview';
import {ReviewWorkspace} from '../components/ReviewWorkspace';
import {BuildWorkspace,type ExecuteAction} from '../components/BuildWorkspace';
import {DocumentEditor} from '../components/DocumentEditor';
import {MarkdownDocument} from '../components/MarkdownDocument';
import {EvidenceExcerpt,type SourceExcerpt} from '../components/EvidenceExcerpt';
import {AnalysisProgress} from '../components/AnalysisProgress';
import {analysisCategories as categories} from '../../shared/analysis-progress.js';
import {evidenceSourceNames,locateEvidenceReference} from '../../shared/evidence-citation.js';
import {ExecutionControls,useExecutionInput} from '../components/ExecutionControls';
import {reportError,clearNotice,syncExecutionNotices} from '../components/NoticeCenter';
import {Modal} from '../components/Modal';
import {useNavigationGuard} from '../components/NavigationGuard';
import type {ListMode} from './TenderList';
export function ProjectWorkbench({tid,mode,onBack,onMode,onProject}:{tid:string;mode:ListMode;onBack:()=>void;onMode:(mode:ListMode)=>void;onProject:(id:string)=>void}){
 const {navigate}=useNavigationGuard();
 const [previewName,setPreviewName]=useState('');
 const [cached]=useState(()=>cachedProject(tid));
 const [buildToolbar,setBuildToolbar]=useState<HTMLDivElement|null>(null);
 const [flow,setFlow]=useState<Flow|null>(cached?.flow??null),[loading,setLoading]=useState(!cached),[sources,setSources]=useState<SourceFile[]>(cached?.sources??[]),[artifacts,setArtifacts]=useState<Artifact[]>(cached?.artifacts??[]),[work,setWork]=useState<WorkEntry[]>(cached?.work??[]),[showSource,setShowSource]=useState(true),[sourceModal,setSourceModal]=useState(false),[tab,setTab]=useState('basic'),[busy,setBusy]=useState(false),[syncing,setSyncing]=useState(!!cached),[evidence,setEvidence]=useState<(SourceExcerpt&{name:string;documentPath:string;documentHash:string|undefined})|null>(null);
 const evidenceRequest=useRef(0);
 useEffect(()=>{evidenceRequest.current++;setEvidence(null);return()=>{evidenceRequest.current++}},[tid,mode,tab,flow?.input_versions.analyse]);
 useEffect(()=>{if(evidence&&flow?.files.find(file=>file.path===evidence.documentPath)?.hash!==evidence.documentHash){evidenceRequest.current++;setEvidence(null)}},[evidence,flow?.files]);
 const input=useExecutionInput(tid,flow?.execution??null);
 const active=useRef(true),sequence=useRef(0),actionLock=useRef(false),pending=useRef<{intent:string;payload:Record<string,unknown>;created_at:number;action_id:string}|null>(null);
 const load=useCallback(async(options?:{coalesce?:boolean})=>{const current=++sequence.current;try{const snapshot=await loadProject(tid,options?.coalesce),f=snapshot.flow;if(!active.current||current!==sequence.current)return;const attempt=pending.current;if(attempt&&f.execution?.action_id===attempt.action_id)pending.current=null;syncExecutionNotices(tid,f);setFlow(f);setSyncing(false);setSources(snapshot.sources);setArtifacts(snapshot.artifacts);setWork(snapshot.work);clearNotice(tid+':project-load')}catch(e){if(active.current&&current===sequence.current)reportError(e,{id:tid+':project-load',scope:tid,title:'项目读取未完成',version:'project-load',retry:()=>load()})}finally{if(active.current&&current===sequence.current)setLoading(false)}},[tid]);
 useEffect(()=>{active.current=true;void load({coalesce:true});return()=>{active.current=false;sequence.current++}},[load,mode]);
 // 只在当前项目、父项目、子标包或同批标包有变化，或项目主会话（可能建在项目目录外）有活动时重读。
 const related=useRef<{ids:string[];session:string|null}>({ids:[],session:null});related.current={ids:[tid,flow?.lot?.parent_id,...(flow?.lot_selection?.task_ids??[]),...(flow?.batch_workflow?.lot_ids??[])].filter((id):id is string=>!!id),session:flow?.session_id??null};
 // 尚无主会话时不合并在途读取：首次绑定可能发生在上一批请求之后。
 useEffect(()=>{const changed=(event:Event)=>{if(touchesProjects(event,related.current.ids,related.current.session))void load(related.current.session?{coalesce:true}:undefined)};window.addEventListener(PROJECTS_CHANGED_EVENT,changed);return()=>window.removeEventListener(PROJECTS_CHANGED_EVENT,changed)},[load]);
 // 回到工作台或浏览器标签时补读一次：期间其他项目修改的共享主体资料等不会通过本项目会话通知。
 const visible=useWorkbenchVisible(),wasVisible=useRef(visible);
 useEffect(()=>{if(visible&&!wasVisible.current)void load();wasVisible.current=visible},[visible,load]);
 useEffect(()=>{const page=globalThis.document,shown=()=>{if(!page.hidden&&wasVisible.current)void load()};page.addEventListener('visibilitychange',shown);return()=>page.removeEventListener('visibilitychange',shown)},[load]);
 useEffect(()=>{if(!syncing&&!['running','needs_input'].includes(flow?.execution?.state??'')&&flow?.workflow?.state!=='running'&&flow?.batch_workflow?.state!=='running')return;const id=setInterval(()=>void load({coalesce:true}),3000);return()=>clearInterval(id)},[flow?.execution?.state,flow?.workflow?.state,flow?.batch_workflow?.state,syncing,load]);
 const mainFile=flow?.source_selection.main??'',supplements=flow?.source_selection.supplements.map(s=>s.file)??[];
 const disabled=!flow||busy||syncing||['running','needs_input'].includes(flow?.batch_workflow?.state??'')||flow.workflow?.state==='running'||flow.execution?.state==='running'||flow.execution?.state==='needs_input';
 const analysisExecution=flow?.execution?.kind==='analyse'||flow?.execution?.kind==='discover'?flow.execution:null;
 const discovering=analysisExecution?.kind==='discover'&&analysisExecution.state==='running';
 const execute:ExecuteAction=async(kind,sections=[],options={})=>{
  if(kind==='analyse'&&discovering){reportError(new Error('多包分析还在进行中，请等待识别完成后再开始解读。'),{id:tid+':discover-wait',scope:tid,title:'请等待包件识别'});return false}
  if(!flow||actionLock.current||disabled)return false;
  actionLock.current=true;sequence.current++;setBusy(true);
  const intent=JSON.stringify({kind,main_file:mainFile,supplements:supplements.filter(n=>n!==mainFile),sections,...options});
  let attempt=pending.current?.intent===intent?pending.current:null;
  try{
  if(!attempt){
   const requestId=crypto.randomUUID();
   // 对账服务端由 request_id 生成的 action_id，回执丢失时仍能精确识别本轮。
   const digest=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(requestId));
   attempt={intent,created_at:Date.now(),action_id:Array.from(new Uint8Array(digest),byte=>byte.toString(16).padStart(2,'0')).join(''),payload:{kind,request_id:requestId,input_version:flow.input_versions[kind],main_file:mainFile,supplements:supplements.filter(n=>n!==mainFile),sections,...options}};
  }
  pending.current=attempt;
  await request(`/page-flow/${tid}/${kind==='analyse'?'workflow':'action'}`,json('POST',kind==='analyse'?{analysis_only:true,input_versions:flow.input_versions}:attempt.payload));pending.current=null;sequence.current++;setSyncing(true);clearNotice(tid+':page-action:'+kind);await load();return true}
  catch(e){reportError(e,{id:tid+':page-action:'+kind,scope:tid,title:'操作提交未完成',submission:{kind,sections,created_at:attempt?.created_at??Date.now()}});if(e instanceof Error&&'status'in e)pending.current=null;sequence.current++;setSyncing(true);await load();return false}
  finally{actionLock.current=false;setBusy(false)}
 };
 const exportVolume=async()=>{if(!flow||busy)return;setBusy(true);try{await request(`/page-flow/${tid}/export`,json('POST',{input_version:flow.input_versions.revise}));await load();clearNotice(tid+':export')}catch(e){reportError(e,{id:tid+':export',scope:tid,title:'合册未完成'})}finally{setBusy(false)}};
 const openEvidence=async(referenceId:string,documentPath:string)=>{const seq=++evidenceRequest.current,documentHash=flow?.files.find(file=>file.path===documentPath)?.hash;try{
  let result:SourceExcerpt;
  if(documentPath.startsWith('analysis/')){
   result=await request<SourceExcerpt>('/workbench/evidence?'+new URLSearchParams({task_id:tid,analysis_path:documentPath,reference_id:referenceId}));
  }else{
   const ref=locateEvidenceReference(referenceId,work);
   const value=await request<{content:string}>('/workbench/content?'+new URLSearchParams({task_id:tid,path:ref.path,start:String(ref.start),end:String(ref.end)}));
   result={...value,source:ref.source!,start:ref.start,end:ref.end,lines:value.content.split('\n').map((text,i)=>({number:ref.start+i,segments:[{text,selected:true}]}))};
  }
  if(seq!==evidenceRequest.current)return;setEvidence({...result,name:result.source!,documentPath,documentHash});clearNotice(tid+':evidence');
 }catch(e){if(seq===evidenceRequest.current)reportError(e,{id:tid+':evidence',scope:tid,title:'依据读取未完成'})}};
 const currentSource=sources.find(f=>f.name===previewName)??sources.find(f=>f.name===mainFile)??sources.find(f=>!flow?.review?.bids.includes(f.name));
 const category=categories.find(c=>c.key===tab)!;
 const readable=(flow?.files.filter(f=>f.path.startsWith('analysis/')&&category.paths.includes(f.path.split('/').pop()!))??[]).sort((a,b)=>category.paths.indexOf(a.path.split('/').pop()!)-category.paths.indexOf(b.path.split('/').pop()!));
 const sourcePanel=<div className="bp-source-pane"><div className="source-toolbar"><select aria-label="选择原文" value={currentSource?.name??''} onChange={e=>setPreviewName(e.target.value)}>{!currentSource?<option value="">选择招标原文</option>:null}{sources.filter(f=>!flow?.review?.bids.includes(f.name)).map(f=><option value={f.name} key={f.name}>{f.name}</option>)}</select>{flow?<ProjectFiles tid={tid} flow={flow} sources={sources} disabled={disabled||!!flow.lot} onBusy={setBusy} onChanged={load} onPreview={setPreviewName}/>:null}</div>{currentSource?<SourcePreview key={currentSource.name} name={currentSource.name} url={sourceUrl(tid,currentSource)}/>:<div className="bp-empty">尚无来源文件，可在此补充上传。</div>}</div>;
 const document=(file:WorkFile)=><DocumentEditor key={file.path} tid={tid} file={file} onSaved={load} onEvidence={citation=>void openEvidence(citation,file.path)} sourceNames={evidenceSourceNames(work)}/>;
 if(!flow)return <div className="bp-analysis project-workbench"><div className="bp-detail-bar"><button className="bp-btn" onClick={onBack}>‹ 返回列表</button><span className="bp-title">{mode==='analysis'?'智能解读':mode==='build'?'标书制作':'标书审查'}</span><span className="bp-spacer"/></div><div className="bp-empty">{loading?'正在读取项目…':'项目读取未完成，请查看操作提示。'}</div></div>;
 return <div className="bp-analysis project-workbench"><div className="bp-detail-bar"><button className="bp-btn" onClick={onBack}>‹ 返回列表</button><span className="bp-title">{mode==='analysis'?'读透招标文件':mode==='build'?'标书制作':'标书审查'}</span><span className="bp-file bp-ellipsis">{flow.lot?.parent_title??flow.task.title}</span><span className="bp-spacer"/><div className="project-agent-actions" role="group" aria-label="流程与对话"><WorkflowControls tid={tid} flow={flow} onChanged={load} disabled={busy||syncing}/><button className="bp-btn" disabled={!flow.session_id} onClick={()=>{if(flow.session_id)navigate(()=>openAgentConversation(flow.session_id!))}}>Agent 对话</button></div><button className="bp-btn" onClick={()=>mode==='analysis'?setShowSource(v=>!v):setSourceModal(true)}>{mode==='analysis'&&showSource?'收起原文':'查看原文'}</button>{mode==='analysis'?<><button className="bp-btn" disabled={(!discovering&&disabled)||!mainFile||busy||syncing} onClick={()=>execute('analyse')}>开始解读</button>{discovering?<span role="status" className="bp-badge">多包分析进行中，请等待</span>:null}<button className="bp-btn" onClick={()=>onMode('build')}>制作标书</button></>:<button className="bp-btn" disabled={mode==='build'&&(disabled||!flow.body_sections.some(s=>flow.body_files.includes(s.path)))} onClick={async()=>{if(mode==='build'){if(await execute('review'))onMode('review')}else onMode('build')}}>{mode==='build'?'发起审核':'返回制作'}</button>}{flow.workflow?.state==='completed'&&flow.review.status==='reviewed'&&flow.review.report?<div className="project-result-actions" role="group" aria-label="流程成果"><button className="bp-btn" onClick={()=>navigate(()=>onMode('review'))}>查看审查报告</button></div>:null}</div><div className="project-context-row"><span className="bp-badge">{flow.lot_kind==='single'?'单包':flow.lot_kind==='multiple'?'多包':flow.lot_kind==='none'?'无独立采购包':flow.lot_kind==='uncertain'?'包件待确认':'包件未识别'}</span><BidderSetup tid={tid} flow={flow} onChanged={load}/><LotSelection tid={tid} flow={flow} onProject={onProject} onChanged={load} disabled={disabled}/>{mode==='build'?<div className="project-build-actions" ref={setBuildToolbar}/>:null}</div>{mode==='analysis'&&(analysisExecution?.kind!=='discover'||analysisExecution.state==='needs_input')?<ExecutionControls key={tid} tid={tid} hideStop={flow.workflow?.state==='running'||(flow.workflow?.state==='needs_input'&&analysisExecution?.state==='needs_input')} execution={analysisExecution} input={input} onChanged={load} progress={analysisExecution?.kind==='discover'?undefined:<AnalysisProgress progress={flow.analysis_progress}/>}/>:null}{mode==='analysis'?<><div className="bp-split" data-view={showSource?'split':'content'}>{showSource?sourcePanel:null}<div className="bp-main"><div className="bp-tabs">{categories.map(c=><button className="bp-tab" data-active={tab===c.key} key={c.key} onClick={()=>{if(tab!==c.key)navigate(()=>setTab(c.key))}}>{c.name}</button>)}</div><div className="bp-body">{readable.length?readable.map(document):<div className="bp-empty">此栏目尚无解读文件。</div>}</div></div></div></>:mode==='review'?<ReviewWorkspace tid={tid} flow={flow} sources={sources} input={input} disabled={disabled} onChanged={load} execute={execute}/>:<BuildWorkspace toolbarTarget={buildToolbar} tid={tid} syncing={syncing} flow={flow} input={input} artifacts={artifacts} disabled={disabled} busy={busy} onChanged={load} execute={execute} exportVolume={exportVolume} renderDocument={document} /> }<Modal open={sourceModal} onClose={()=>setSourceModal(false)} width="90vw" label="招标原文"><div className="library-preview"><div className="document-toolbar"><strong>招标原文</strong><button className="bp-btn" onClick={()=>setSourceModal(false)}>关闭</button></div>{sourcePanel}</div></Modal><Modal open={!!evidence} onClose={()=>{evidenceRequest.current++;setEvidence(null)}} label="原文依据"><div className="document-toolbar"><strong>{evidence?.name}</strong><button className="bp-btn" onClick={()=>{evidenceRequest.current++;setEvidence(null)}}>关闭</button></div>{evidence?.ocr_notice?<p className="bp-badge" data-tone="pending" role="status">{evidence.ocr_notice}</p>:null}{evidence?<EvidenceExcerpt value={evidence}/>:null}</Modal></div>
}
