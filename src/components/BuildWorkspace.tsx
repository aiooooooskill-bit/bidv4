import {createPortal} from 'react-dom';
import {useWorkbenchVisible} from '../lib/workbenchVisibility';
import {deliveryReady,generationReady,actionNames} from '../../shared/delivery-status.js';
import {useEffect,useRef,useState} from 'react';
import {BASE,bodyUrl,request,json,type Flow,type Artifact,type WorkFile,type VolumeState} from '../api';
import {useExecutionControls,type ExecutionInput} from './ExecutionControls';
import {DirectoryPanel} from './DirectoryPanel';
import {SourcePreview} from './SourcePreview';
import {Modal} from './Modal';
import {OutlineOptionsDialog} from './OutlineOptionsDialog';
import {useNavigationGuard} from './NavigationGuard';
import {reportError,clearNotice,putNotice,closeNoticeCenter} from './NoticeCenter';
import {MenuButton} from './MenuButton';
import type {EditNode} from '../lib/directoryTree';

export type ExecuteAction=(kind:string,sections?:Array<{volume:string;title:string}>,options?:Record<string,unknown>)=>Promise<boolean>;
type Selection={volume:string;title:string};
type VolumeEntry={v:VolumeState;a?:Artifact;kind:'ready'|'draft'|'history'|'missing';target:{artifact?:string;draft?:string}|null};
const volumeStatus=(e:VolumeEntry)=>e.kind==='ready'?(e.v.pending_items?.length?`已生成 · ${e.v.pending_items.length} 项待定位`:'整册已就绪'):e.kind==='draft'?(e.v.assembled?'整册草稿'+(e.v.blockers?.length?` · ${e.v.blockers.length} 项待处理`:''):'草稿未按当前内容更新'):e.kind==='history'?'历史版本，待重新合册':'尚未合册';
const VolumeDot=({kind}:{kind:VolumeEntry['kind']})=><span className="bp-volume-dot" data-state={kind} aria-hidden="true"/>;
const countDirectoryNodes=(nodes:EditNode[]):number=>nodes.reduce((count,node)=>count+1+countDirectoryNodes(node.children??[]),0);
export function BuildWorkspace({toolbarTarget,tid,flow,input,artifacts,disabled,busy,syncing,onChanged,execute,exportVolume,renderDocument}:{toolbarTarget?:HTMLElement|null;tid:string;flow:Flow;input:ExecutionInput;artifacts:Artifact[];disabled:boolean;busy:boolean;syncing:boolean;onChanged:()=>Promise<void>;execute:ExecuteAction;exportVolume:()=>Promise<void>;renderDocument:(file:WorkFile)=>React.ReactNode}){
 const {navigate,hasDirty}=useNavigationGuard();
 const [tab,setTab]=useState('directory'),[selected,setSelected]=useState<Selection|null>(null),[volumeId,setVolumeId]=useState<string|null>(null),[orphan,setOrphan]=useState<string|null>(null),[outlineOpen,setOutlineOpen]=useState(false),[action,setAction]=useState<'guide'|'promises'|'revise'|null>(null),[instruction,setInstruction]=useState('');
 const guide=flow.files.find(f=>f.path==='body/写作指引.md'),promises=flow.files.find(f=>f.path==='body/关键事实与承诺.md');
 const section=flow.body_sections.find(s=>s.volume===selected?.volume&&s.title===selected?.title);
 const displaySection=(s:Selection)=>flow.body_sections.find(item=>item.volume===s.volume&&item.title===s.title)?.display_title??s.title;
 const selectedBody=section&&flow.body_files.includes(section.path)?section.path:null;
 const noticeIdentity=selectedBody?JSON.stringify([tid,selected,selectedBody,flow.input_versions.revise]):null;
 const [acceptedSection,setAcceptedSection]=useState<string|null>(null),[accepting,setAccepting]=useState(false);
 const [regenerate,setRegenerate]=useState<Selection|null>(null);
 const [discardOpen,setDiscardOpen]=useState(false),[discarding,setDiscarding]=useState(false);
 const total=flow.body_sections.length,generated=flow.body_sections.filter(s=>flow.body_files.includes(s.path)).length,unfinished=flow.body_sections.filter(s=>s.status==='draft').length;
 const affected=flow.body_sections.filter(s=>s.status==='stale'||s.status==='unverified');
 const volumes=artifacts.filter(a=>a.kind==='tender.volume'),volume=volumes.find(a=>a.artifact_id===volumeId);
 const currentVolumes=flow.volume_states,readyVolumes=currentVolumes.filter(v=>v.status==='ready'&&!v.pending_items?.length).length;
 const directoryCount=flow.directory?.content.response_documents?.reduce((count,document)=>count+countDirectoryNodes(document.directory??[]),0)??0;
 const historicalVolumes=volumes.filter(a=>!currentVolumes.some(v=>v.artifact_id===a.artifact_id));
 const artifactUrl=(a:Artifact)=>`${BASE}/artifacts/${a.artifact_id}/file?v=${a.content_seq}`;
 // 每册一个预览入口：已就绪→正式整册；有草稿→草稿；只剩旧整册→历史版本；都没有则不可预览。
 const volumeEntries:VolumeEntry[]=currentVolumes.map(v=>{const a=volumes.find(a=>a.artifact_id===v.artifact_id);const kind=v.status==='ready'&&a?'ready':v.status==='stale'?'draft':a?'history':'missing';return {v,a,kind,target:kind==='draft'?{draft:v.path}:a?{artifact:a.artifact_id}:null}});
 const isActive=(e:VolumeEntry)=>!!e.target&&(e.target.artifact?volumeId===e.target.artifact:orphan===e.target.draft);
 const openVolume=(e:VolumeEntry)=>{if(!e.target)return;setVolumeId(e.target.artifact??null);setOrphan(e.target.draft??null)};
 const previewEntry=volumeEntries.find(isActive);
 const previewTitle=previewEntry?previewEntry.v.name+(previewEntry.kind==='draft'?'（草稿）':previewEntry.kind==='history'?'（历史版本）':''):volume?volume.display_name+'（历史版本）':orphan?.split('/').pop();
 const volumeNoticeIds=useRef<string[]>([]);
 const volumeNoticeKey=JSON.stringify(volumeEntries.map(e=>[e.v.name,e.kind,e.v.assembled,e.v.artifact_id,e.a?.content_seq,e.v.blockers,e.v.pending_items]));
 useEffect(()=>{
  const notices=volumeEntries.filter(e=>e.kind==='draft'||e.kind==='history'||!!e.v.pending_items?.length).map(e=>{
   const pending=e.v.pending_items??[],blockers=e.v.blockers??[],draft=e.kind==='draft'&&!!e.v.assembled;
   return {id:`${tid}:volume:${e.v.name}`,scope:tid,kind:'warning' as const,title:`${e.v.name}：${pending.length?`已生成，${pending.length} 项待定位`:draft?'整册草稿已生成':'整册未就绪'}`,
    message:pending.length?'可预览和下载；在相关章节补插原件后重新合册。':draft?(blockers.length?`草稿可预览，以下 ${blockers.length} 项处理后重新合册即可就绪。`:'草稿可预览，合册导出后即可就绪。'):'当前整册按旧目录或旧正文合成，继续制作标书或合册导出后会重新合册。',
    detail:pending.length?pending.map(item=>'· '+item.message).join('\n'):blockers.length?blockers.map(item=>'· '+item).join('\n'):undefined,version:volumeNoticeKey,
    action:{label:'预览整册',run:()=>{openVolume(e);closeNoticeCenter()}}};
  });
  for(const id of volumeNoticeIds.current)if(!notices.some(n=>n.id===id))clearNotice(id);
  notices.forEach(n=>putNotice(n));
  volumeNoticeIds.current=notices.map(n=>n.id);
 },[tid,volumeNoticeKey]);
 useEffect(()=>()=>{volumeNoticeIds.current.forEach(clearNotice);volumeNoticeIds.current=[]},[tid]);
 const locked=disabled||hasDirty,prepared=flow.build_preparation?.guide==='ready'&&flow.build_preparation?.promises==='ready';
 const preparationNeeded=([{key:'guide',label:'写作指引',file:guide},{key:'promises',label:'关键事实与承诺',file:promises}] as const).filter(stage=>flow.build_preparation?.[stage.key]!=='ready');
 const stalePreparation=['guide','promises'].filter(stage=>flow.build_preparation?.[stage as 'guide'|'promises']==='stale');
 const update=flow.directory_update?.pending?flow.directory_update:null;
 const complete=deliveryReady(flow),generatedComplete=generationReady(flow);
 const pendingCount=flow.body_sections.reduce((count,section)=>count+(section.pending_items?.length??0),0);
 const execution=['outline','guide','promises','body','revise','build'].includes(flow.execution?.kind??'')?flow.execution:null;
 const failed=execution?.state==='failed'&&!execution.resolved,failedLabel=(actionNames[execution?.kind??'']??'本轮执行')+'未完成';
 const previewUrl=volume?`${BASE}/artifacts/${volume.artifact_id}/file?v=${volume.content_seq}`:orphan?bodyUrl(tid,orphan,flow.input_versions.revise):selectedBody?bodyUrl(tid,selectedBody,flow.input_versions.revise):null;
 const previewName=volume?volume.display_name+'.docx':orphan??selectedBody;
 const running=['running','needs_input'].includes(execution?.state??'');
 const reviseReason=hasDirty?'请先保存当前修改，再修改当前章。':running?'当前任务尚未结束，请等待或停止后再修改。':disabled?'当前操作尚未结束，请稍后再修改。':!selectedBody?'本章尚无正文，请先生成当前章。':!prepared?'修改当前章前，请先完成以下写作准备。':undefined;
 const buildPhase=flow.build_preparation?.guide!=='ready'?'准备写作指引':flow.build_preparation?.promises!=='ready'?'准备关键事实与承诺':'逐章生成正文与合册';
 const pendingQuestion=execution?.questions?.flatMap(g=>g.questions)[0];
 const panelNeeded=execution?.state==='needs_input';
 const visible=useWorkbenchVisible();
 const questionCount=execution?.questions?.reduce((count,group)=>count+group.questions.length,0)??0,panelId=`preparation-panel-${tid}`;
 const panelIdentity=JSON.stringify([tid,panelNeeded?[execution?.session_id,execution?.questions]:null]);
 const [panelOpen,setPanelOpen]=useState(panelNeeded);
 const panelRef=useRef<HTMLElement>(null),panelToggle=useRef<HTMLButtonElement>(null);
 const closePanel=()=>{setPanelOpen(false);if(panelRef.current?.contains(document.activeElement))panelToggle.current?.focus()};
 useEffect(()=>setPanelOpen(panelNeeded),[panelIdentity,panelNeeded]);
 useEffect(()=>{
  if(!visible||!panelNeeded||!panelOpen)return;
  // 使用冒泡监听；现有 Modal 在捕获阶段处理 Escape 并阻止传播。
  const close=(event:KeyboardEvent)=>{if(event.key==='Escape'&&!event.defaultPrevented){event.preventDefault();closePanel()}};
  window.addEventListener('keydown',close);
  return()=>window.removeEventListener('keydown',close);
 },[visible,panelNeeded,panelOpen]);
 const phase=execution?.state==='needs_input'?`等待${pendingQuestion?.header??'补充信息'}答复`:execution?.kind==='body'?(flow.build_preparation?.guide!=='ready'?'准备写作指引':flow.build_preparation?.promises!=='ready'?'整理关键事实与承诺':`正在生成${execution.sections?.map(displaySection).join('、')??'所选章节'}`):execution?.kind==='build'?buildPhase:({outline:'正在生成目录',guide:'正在生成写作指引',promises:'正在生成关键事实与承诺',body:'正在生成章节',revise:'正在修改章节'} as Record<string,string>)[execution?.kind??'']??'正在执行';
 useEffect(()=>{if(selected&&!section){setSelected(null);setVolumeId(null)}},[selected,section]);
 const pick=(volume:string,title:string)=>{setSelected({volume,title});setVolumeId(null);setOrphan(null)};
 const accept=async()=>{if(!selected||locked||!prepared||accepting)return;setAccepting(true);try{await request(`/page-flow/${tid}/accept-section`,json('POST',{...selected,input_version:flow.input_versions.revise}));setAcceptedSection(noticeIdentity);clearNotice(tid+':accept-section');await onChanged()}catch(e){reportError(e,{id:tid+':accept-section',scope:tid,title:'章节依据确认未完成'})}finally{setAccepting(false)}};
 const discardUpdate=async()=>{if(!update||locked||discarding)return;setDiscarding(true);try{await request(`/page-flow/${tid}/discard-directory-update`,json('POST',{version:update.version}));clearNotice(tid+':discard-directory-update');setDiscardOpen(false);await onChanged()}catch(e){reportError(e,{id:tid+':discard-directory-update',scope:tid,title:'退出按新目录制作未完成'})}finally{setDiscarding(false)}};
 useEffect(()=>{
  const id=tid+':directory-update';
  if(!update){clearNotice(id);return}
  const groups=[['新增',update.added],['重写',update.rewritten],['移除',update.removed],['仅调整编排',update.structural]] as const;
  putNotice({id,scope:tid,kind:'warning',title:'目录已调整，可按新目录重新制作',
   message:`保留正文 ${update.retained.length} 章 · 新增 ${update.added.length} 章 · 重写 ${update.rewritten.length} 章 · 移除 ${update.removed.length} 章。点击「按新目录重新制作」，自动同步写作指引与已确认承诺，只更新变更范围并重新合册。`,
   detail:groups.filter(([,items])=>items.length).map(([label,items])=>label+'：\n'+items.map(item=>'· '+item.title+(item.reason?'：'+item.reason:'')).join('\n')).join('\n\n')||undefined,
   version:update.version,action:{label:'改按完整流程制作',run:()=>setDiscardOpen(true)}});
 },[tid,update?.version,update?.pending]);
 useEffect(()=>()=>clearNotice(tid+':directory-update'),[tid]);
 const openAction=(kind:NonNullable<typeof action>)=>{setInstruction('');setAction(kind)};
 const confirmRegenerate=async()=>{if(!regenerate||locked||busy||stalePreparation.length)return;if(await execute('body',[regenerate],{instruction:'重新生成当前章，按当前目录、写作指引与关键事实与承诺重写本章；仅重写此章，保留其他正文。'}))setRegenerate(null)};
 const stateLabel=syncing?'正在同步执行状态…':running?phase:generatedComplete&&pendingCount?`已生成，${pendingCount} 项待定位`:complete?'标书已制作':failed?failedLabel:execution?.state==='stopped'?'已停止':execution?.resolved?(actionNames[execution.kind]??'本轮成果')+'已就绪':execution?.state==='completed'?'本轮已结束':'待开始';
 const {controls,form}=useExecutionControls({tid,execution:execution,input,onChanged,hideStop:flow.workflow?.state==='running'||(flow.workflow?.state==='needs_input'&&execution?.state==='needs_input'),layout:'build',stateLabel,statusState:syncing?'running':complete&&!running?'completed':undefined,progress:<>
  <div className="build-status-metrics" aria-label="制作进度"><span className="build-status-group"><span className="build-status-dot" data-state={flow.directory?'ready':'missing'} aria-hidden="true"/><span>{flow.directory?'目录已保存':'目录未生成'}</span>{flow.directory?<small>{directoryCount} 项</small>:null}</span><span className="build-status-group" aria-label={`正文生成进度：${generated} / ${total} 章`}><span>正文</span><strong>{generated} / {total}</strong><span>章</span></span><span className="build-status-group" aria-label={`整册就绪：${readyVolumes} / ${currentVolumes.length} 册`}><span>整册就绪</span><strong>{readyVolumes} / {currentVolumes.length}</strong><span>册</span></span><span className="build-status-group">{flow.directory?(flow.directory.content.page_target==null?'不限篇幅':`目标 ${flow.directory.content.page_target} 页`):'篇幅待设置'}</span></div>
  {unfinished||affected.length||hasDirty||failed?<div className="build-status-notes">{unfinished?<span>{unfinished} 章待完成</span>:null}{affected.length?<span data-tone="warning">{affected.length} 章待核对或更新</span>:null}{hasDirty?<strong data-tone="warning">请先保存当前修改，再发起制作操作。</strong>:null}{failed?<strong data-tone="error">{failedLabel}，请查看错误提示</strong>:null}</div>:null}
 </>});
 const tabs=<div className="bp-tabs">{[['directory','目录与章节'],['guide','写作指引'],['promises','关键事实与承诺']].map(([key,label])=><button className="bp-tab" data-active={tab===key} key={key} onClick={()=>{if(tab!==key)navigate(()=>setTab(key))}}>{label}</button>)}</div>;
 const allReady=volumeEntries.length>0&&volumeEntries.every(e=>e.kind==='ready');
 const orphanFiles=flow.orphan_body_files??[];
 const volumeMenu=volumeEntries.length>3||historicalVolumes.length>0||orphanFiles.length>0;
 const volumeControl=volumeMenu?<MenuButton label="整册" active={!!(volumeId||orphan)}>
   {volumeEntries.length?<div className="bp-menu-section" role="group" aria-label="当前整册"><div className="bp-menu-heading" aria-hidden="true">当前整册</div>{volumeEntries.map(e=><button key={e.v.name} role="menuitem" className="bp-menu-item" disabled={!e.target} data-active={isActive(e)} onClick={()=>openVolume(e)}><VolumeDot kind={e.v.pending_items?.length?'draft':e.kind}/><span>{e.v.name}</span><small>{volumeStatus(e)}</small></button>)}</div>:null}
   {historicalVolumes.length?<div className="bp-menu-section" role="group" aria-label="历史整册"><div className="bp-menu-heading" aria-hidden="true">历史整册</div>{historicalVolumes.map(a=><div className="bp-menu-row" key={a.artifact_id}><button role="menuitem" className="bp-menu-item" data-active={volumeId===a.artifact_id} onClick={()=>{setVolumeId(a.artifact_id);setOrphan(null)}}><span>{a.display_name}</span><small>预览</small></button><a role="menuitem" className="bp-menu-item bp-menu-aside" href={artifactUrl(a)} download>下载</a></div>)}</div>:null}
   {orphanFiles.length?<div className="bp-menu-section" role="group" aria-label="已不在当前目录中的正文"><div className="bp-menu-heading" aria-hidden="true">已不在当前目录中的正文</div>{orphanFiles.map(path=><button key={path} role="menuitem" className="bp-menu-item" data-active={orphan===path} onClick={()=>{setOrphan(path);setVolumeId(null)}}><span>{path.split('/').pop()}</span><small>预览</small></button>)}</div>:null}
  </MenuButton>:volumeEntries.map(e=><button key={e.v.name} className="bp-btn bp-volume-button" disabled={!e.target} title={volumeStatus(e)} aria-label={`${volumeEntries.length===1?'整册':e.v.name}：${volumeStatus(e)}`} data-active={isActive(e)} onClick={()=>openVolume(e)}><VolumeDot kind={e.v.pending_items?.length?'draft':e.kind}/>{volumeEntries.length===1?'整册':e.v.name}</button>);
 const toolbar=<><button className="bp-btn" disabled={locked||!flow.analysis_current} title={!flow.analysis_current?'请先完成招标解读':undefined} onClick={()=>setOutlineOpen(true)}>{flow.directory?'智能调整目录':'智能生成目录'}</button>
   <button className="bp-btn" data-kind="primary" disabled={locked||!flow.bidder?.confirmed||flow.bidder?.stale||!flow.directory||!total||generatedComplete||(!!stalePreparation.length&&!update)} onClick={()=>void (update?execute('build',[],{directory_update_version:update.version}):execute('build',[]))}>{update?'按新目录重新制作':generatedComplete?(complete?'标书已制作':'已生成，有待办'):generated?'继续制作标书':'开始制作标书'}</button>
   {allReady?(volumeEntries.length===1?<a className="bp-btn" href={artifactUrl(volumeEntries[0].a!)} download>下载 Word</a>:<MenuButton label="下载 Word"><div className="bp-menu-section" role="group" aria-label="下载整册">{volumeEntries.map(e=><a key={e.v.name} role="menuitem" className="bp-menu-item" href={artifactUrl(e.a!)} download><span>{e.a!.display_name}.docx</span></a>)}</div></MenuButton>):<button className="bp-btn" disabled={locked||!generated} onClick={()=>void exportVolume()}>合册导出</button>}
 </>;
 return <>
  {toolbarTarget?createPortal(toolbar,toolbarTarget):null}
  {controls}
  {panelNeeded?<div className="preparation-summary" role="status"><div><strong>制作需要补充信息</strong><span>请在核对面板填写{questionCount?` ${questionCount} 项`:''}制作信息后继续。</span></div><button ref={panelToggle} className="bp-btn" aria-expanded={panelOpen} aria-controls={panelId} onClick={()=>setPanelOpen(open=>!open)}>{panelOpen?'收起核对面板':'打开核对面板'}</button></div>:null}
  <div className="build-workspace" data-panel-open={panelNeeded&&panelOpen}><div className="build-content">
  {tab!=='directory'?tabs:null}
  {tab==='directory'?<div className="build-layout">
   <div className="directory-pane">{tabs}
   {flow.directory?<DirectoryPanel tid={tid} value={flow.directory} onSaved={onChanged} locked={disabled} onSelect={pick} selected={selected} statuses={flow.body_sections}/>:<div className="bp-empty">{flow.analysis_current?'点击“智能生成目录”，选择目标篇幅与编号方式。':'完成招标解读后，可在这里生成投标目录。'}</div>}
   </div>
   <div className="chapter-pane"><div className="document-toolbar"><strong>{previewTitle??section?.display_title??'Word 文档预览'}</strong><span className="bp-spacer"/>
    {volumeControl}
    {volumeId||orphan?<button className="bp-btn" onClick={()=>{setVolumeId(null);setOrphan(null)}}>返回章节预览</button>:selected&&!section?.generated_checklist?<>
     <button className="bp-btn" disabled={locked||!section||!!stalePreparation.length} title={hasDirty?'请先保存当前修改':running?'当前操作尚未结束':stalePreparation.length?'请先核对过期的写作准备':!prepared?'自动补齐写作准备后，只生成所选章':undefined} onClick={()=>selectedBody?setRegenerate({...selected}):void execute('body',[selected],{instruction:''})}>{selectedBody?'重新生成当前章':'生成当前章'}</button>
     {prepared&&acceptedSection!==noticeIdentity&&['stale','unverified'].includes(section?.status??'')&&selectedBody?<button className="bp-btn" disabled={locked||accepting} onClick={()=>void accept()}>{accepting?'确认中…':'已核对，保留当前章'}</button>:null}
     <button className="bp-btn" disabled={locked||!selectedBody||!prepared} title={reviseReason} aria-describedby={!prepared?`chapter-preparation-${tid}`:undefined} onClick={()=>openAction('revise')}>修改当前章</button>
    </>:null}
   </div>
   {!update&&!volumeId&&!orphan&&!prepared&&(selectedBody||stalePreparation.length>0)?<section className="chapter-preparation" id={`chapter-preparation-${tid}`} aria-label="写作准备">
    {preparationNeeded.map(stage=><div className="chapter-preparation-item" key={stage.key}><div><strong>{stage.label}</strong><span>{!stage.file?'尚未生成':flow.build_preparation[stage.key]==='stale'?flow.build_preparation_changes?.[stage.key]?.join('；')||'依据已变化，请核对并保存':'已有文件，请核对并保存'}</span>{stage.key==='promises'&&flow.build_preparation.guide!=='ready'?<small>请先完成写作指引</small>:null}</div><button className="bp-btn" disabled={locked||(!stage.file&&stage.key==='promises'&&flow.build_preparation.guide!=='ready')} onClick={()=>stage.file?navigate(()=>setTab(stage.key)):openAction(stage.key)}>{stage.file?'核对':'补齐'}{stage.label}</button></div>)}
   </section>:null}


   {previewUrl&&previewName?<SourcePreview key={previewUrl} name={previewName.endsWith('.docx')?previewName:previewName+'.docx'} url={previewUrl}/>:<div className="bp-empty">{section?.generated_checklist?'资料清单将在合册时按实际并入的内容生成。':selected?'本章节尚无正文。点击“生成当前章”可自动补齐写作准备并生成本章。':'点击左侧章节查看 Word 文档。'}</div>}
   </div>
  </div>:tab==='guide'||tab==='promises'?<><div className="build-toolbar"><span>{tab==='guide'?'按当前目录规划章节写法与素材。':'统一全文的项目事实与具体承诺值。'}</span><span className="bp-spacer"/><button className="bp-btn" disabled={locked||!flow.directory||(tab==='promises'&&flow.build_preparation?.guide!=='ready')} onClick={()=>openAction(tab)}>{tab==='guide'?'生成写作指引':'生成承诺清单'}</button></div><div className="work-document">{(tab==='guide'?guide:promises)?renderDocument((tab==='guide'?guide:promises)!):<div className="bp-empty">{tab==='guide'?'尚无写作指引，可单独生成或由“开始制作标书”自动准备。':'尚无关键事实与承诺，可单独生成或由“开始制作标书”自动准备。'}</div>}</div></>:null}
  </div>{panelNeeded&&panelOpen?<aside ref={panelRef} className="preparation-panel" id={panelId} aria-label="制作核对面板"><div className="preparation-panel-header"><strong>制作信息核对</strong><button className="bp-btn" aria-label="收起核对面板" onClick={closePanel}>收起</button></div><div className="preparation-panel-content">
   {form}
  </div></aside>:null}</div>
  {outlineOpen?<OutlineOptionsDialog value={flow.directory?.content} busy={busy} onClose={()=>setOutlineOpen(false)} onSubmit={options=>execute('outline',[],{...options,instruction:flow.directory?'按当前已保存目录调整，保留人工编排；只调整符合当前目标篇幅和编号设置所必需的内容。':''})}/>:null}
  <Modal open={discardOpen} onClose={()=>{if(!discarding)setDiscardOpen(false)}} label="改按完整流程制作" role="alertdialog" width="520px"><div className="bp-confirm-dialog"><h2>改按完整流程制作</h2><p>将退出“按新目录重新制作”，不再限定只更新变更章节。之后按原有流程：在写作指引、关键事实与承诺页签核对并保存，再继续制作标书。已有正文和已移入历史的旧章节文件都保留。</p><div className="workflow-actions"><button className="bp-btn" disabled={discarding} onClick={()=>setDiscardOpen(false)}>取消</button><button className="bp-btn" data-kind="primary" disabled={locked||running||discarding} onClick={()=>void discardUpdate()}>{discarding?'处理中…':'确认改用完整流程'}</button></div></div></Modal>
  <Modal open={!!regenerate} onClose={()=>{if(!busy)setRegenerate(null)}} label="重新生成当前章" role="alertdialog" width="520px"><div className="outline-options"><h2>重新生成当前章</h2><p>将按当前目录、写作指引和关键事实与承诺，重写《{regenerate?displaySection(regenerate):''}》（{regenerate?.volume}）的全部正文，可能覆盖本章的人工修改。其他章节保持不变。</p><div className="dialog-actions"><button className="bp-btn" data-modal-autofocus disabled={busy} onClick={()=>setRegenerate(null)}>取消</button><button className="bp-btn" data-kind="primary" disabled={locked||busy||!!stalePreparation.length} onClick={confirmRegenerate}>{busy?'正在提交…':'确认重新生成'}</button></div></div></Modal>
  <Modal open={!!action} onClose={()=>{if(!busy)setAction(null)}} label={action==='revise'?'修改当前章':action==='guide'?'生成写作指引':'生成承诺清单'} width="600px"><div className="outline-options"><h2>{action==='revise'?'修改当前章':action==='guide'?'生成写作指引':'生成承诺清单'}</h2><label>{action==='revise'?'修改要求':'补充要求（选填）'}<textarea data-modal-autofocus aria-label="本次操作要求" value={instruction} disabled={busy} rows={6} onChange={e=>setInstruction(e.target.value)} placeholder={action==='promises'?'填写已经确定的具体承诺值；缺失项将在制作时集中询问。':'填写本次写作或修改要求。'}/></label><div className="dialog-actions"><button className="bp-btn" disabled={busy} onClick={()=>setAction(null)}>取消</button><button className="bp-btn" data-kind="primary" disabled={locked||busy||(action==='revise'&&!instruction.trim())} onClick={async()=>{if(action&&await execute(action,action==='revise'&&selected?[selected]:[],{instruction}))setAction(null)}}>确认{action==='revise'?'修改':'生成'}</button></div></div></Modal>
 </>;
}
