import {useState,useSyncExternalStore,type ReactNode} from 'react';
import {Modal} from './Modal';
import {displayText} from '../lib/displayText';
import {ApiError,type Flow,type Execution} from '../api';
import {actionSatisfied,actionNames,generationReady} from '../../shared/delivery-status.js';

type Submission=Pick<Execution,'kind'|'sections'|'created_at'>;
export type TaskNotice={id:string;scope:string;kind:'error'|'warning';title:string;message:string;detail?:string;version?:string;body?:ReactNode;execution?:Execution;submission?:Submission;action?:{label:string;run:()=>void|Promise<void>}};
let items:TaskNotice[]=[];
const dismissed=new Map<string,TaskNotice>();
const noticeVersion=(n:TaskNotice)=>JSON.stringify([n.scope,n.kind,n.title,n.message,n.detail,n.version]);
let activeScope='analysis';
let drawer=false;
let toast:TaskNotice|null=null;
const listeners=new Set<()=>void>();
let snapshot:{items:TaskNotice[];drawer:boolean;toast:TaskNotice|null;activeScope:string}={items,drawer,toast,activeScope};
const emit=()=>{snapshot={items,drawer,toast,activeScope};listeners.forEach(f=>f());};
const subscribe=(f:()=>void)=>{listeners.add(f);return()=>{listeners.delete(f);};};
export const useTaskNotices=()=>useSyncExternalStore(subscribe,()=>snapshot,()=>snapshot);
export function setNoticeScope(scope:string){activeScope=scope;toast=null;emit();}
export function putNotice(n:TaskNotice,showToast=false){
  const hidden=dismissed.get(n.id);
  if(hidden&&noticeVersion(hidden)===noticeVersion(n))return;
  dismissed.delete(n.id);
  const existing=items.find(i=>i.id===n.id);
  items=[...items.filter(i=>i.id!==n.id),n];
  if(showToast&&(!existing||existing.message!==n.message))toast=n;
  emit();
}
export function clearNotice(id:string){if(!dismissed.has(id)&&!items.some(n=>n.id===id)&&toast?.id!==id)return;dismissed.delete(id);items=items.filter(n=>n.id!==id);if(toast?.id===id)toast=null;emit();}
export function showParseNotice(tid:string,name:string,parse?:{status:'ready'|'needs_ocr'|'failed';detail?:string}){
  if(!parse)return;
  const id=tid+':source-parse:'+name;
  if(parse.status==='ready'){clearNotice(id);return}
  putNotice({id,scope:tid,kind:'warning',title:parse.status==='needs_ocr'?'文件含待识别内容':'文件解析未完成',message:parse.status==='needs_ocr'?'文件已保存；扫描页或图片需要在开始解读时使用支持图片输入的模型识别。':'文件已保存，但文字提取未完成。开始解读时会重新尝试；请检查原件。',detail:parse.detail},true);
}
function dismissNotices(notices:TaskNotice[]){
  const ids=new Set(notices.map(n=>n.id));
  // Only state-derived notices can return without a new user operation.
  for(const n of notices)if(n.execution||n.version!==undefined)dismissed.set(n.id,n);
  items=items.filter(n=>!ids.has(n.id));if(toast&&ids.has(toast.id))toast=null;emit();
}
export const executionNoticeId=(tid:string,e:Execution)=>`${tid}:execution:${e.kind}:${e.action_id}`;
export function syncExecutionNotices(tid:string,flow:Flow){
  const sourceNoticeId=tid+':analysis-source';
  const packageNoticeId=tid+':package-selection';
  const waitingLots=!flow.lot&&!flow.lot_selection&&flow.lot_candidates&&['multiple','uncertain'].includes(flow.lot_candidates.kind);
  if(waitingLots)putNotice({id:packageNoticeId,scope:tid,kind:'warning',title:'请选择参与采购包',message:'采购包已识别，请通过主体信息行的“选择采购包”确认参与范围；确认前不会继续解读、制作。',version:flow.input_versions.discover});else clearNotice(packageNoticeId);
  const analysing=flow.execution?.kind==='analyse'&&['running','needs_input'].includes(flow.execution.state);
  const message=!flow.source_selection.main?'请选择或上传主文件，再启动解读或自动完成。':
    flow.analysis_current===false&&!analysing&&!waitingLots&&flow.execution?.kind!=='discover'&&flow.files.some(f=>f.path.startsWith('analysis/'))?'来源已变化或解读尚未完成。此前成果保留，请重新解读后继续制作。':'';
  if(message)putNotice({id:sourceNoticeId,scope:tid,kind:'warning',title:'解读依据待核对',message,version:flow.input_versions.analyse});
  else clearNotice(sourceNoticeId);
  const reviewId=tid+':review-stale';
  if(flow.review.status==='stale')putNotice({id:reviewId,scope:tid,kind:'warning',title:'审查报告待更新',message:'文件或招标依据已变化，当前报告属于此前版本，请重新审核。',version:flow.input_versions.review});else clearNotice(reviewId);
  const directoryUpdate=!!flow.directory_update?.pending;
  const affected=directoryUpdate?[]:flow.body_sections.filter(section=>flow.body_files.includes(section.path)&&['stale','unverified'].includes(section.status));
  const bodyId=tid+':body-stale';
  if(affected.length)putNotice({id:bodyId,scope:tid,kind:'warning',title:'正文依据待核对',message:affected.length+'章现有Word正文的编写依据待核对。请逐章核对后保留，或按需重新生成；已有内容保留。',detail:affected.map(section=>section.display_title??section.title).join('、'),version:flow.input_versions.revise});else clearNotice(bodyId);
  const gapsId=tid+':volume-gaps',gaps=(flow.volume_states??[]).flatMap(v=>(v.warnings??[]).map(item=>v.name+'：'+item));
  if(gaps.length)putNotice({id:gapsId,scope:tid,kind:'warning',title:'整册有待处理缺口',message:'缺口不影响合册和正式发布，已在对应章节加批注；建议按需处理。',detail:gaps.join('\n'),version:JSON.stringify(gaps)});else clearNotice(gapsId);
  const preparationId=tid+':preparation-stale',preparation=directoryUpdate?[]:([{key:'guide',label:'写作指引'},{key:'promises',label:'关键事实与承诺'}] as const).filter(stage=>flow.build_preparation[stage.key]==='stale'||flow.body_files.length>0&&flow.build_preparation[stage.key]!=='ready');
  if(preparation.length)putNotice({id:preparationId,scope:tid,kind:'warning',title:'制作准备待核对',message:'请补齐或核对保存'+preparation.map(stage=>stage.label).join('、')+'后，再修改正文。',version:flow.input_versions.revise});else clearNotice(preparationId);
  if(generationReady(flow))clearNotice(tid+':export');
  const current=flow.execution;
  for(const notice of [...items,...dismissed.values()]){
    if(notice.scope!==tid)continue;
    const attempt=notice.submission;
    if(attempt){
      const completed=current?.kind===attempt.kind&&current.state==='completed'&&
        Number.isFinite(attempt.created_at)&&(current.created_at??0)>=attempt.created_at!&&
        (!attempt.sections?.length||attempt.sections.every(s=>current.sections?.some(n=>n.volume===s.volume&&n.title===s.title)));
      if(completed||actionSatisfied(flow,attempt))clearNotice(notice.id);
      continue;
    }
    const old=notice.execution;
    if(!old)continue;
    const sameAction=current?.action_id===old.action_id;
    const replaced=current?.kind===old.kind&&current.state==='completed'&&current.action_id!==old.action_id&&
      (!old.sections?.length||old.sections.every(s=>current.sections?.some(n=>n.volume===s.volume&&n.title===s.title)));
    if((sameAction&&(current.resolved||current.state==='completed'))||replaced||actionSatisfied(flow,old))clearNotice(notice.id);
  }
}
export function reportExecution(tid:string,execution:Execution){
  const id=executionNoticeId(tid,execution);
  if(execution.state!=='failed'||execution.resolved){clearNotice(id);return}
  reportError(new Error(execution.error??'本轮执行未完成'),{id,scope:tid,title:(actionNames[execution.kind]??'执行')+'未完成',execution});
}
export function openNoticeCenter(){drawer=true;toast=null;emit();}
export function closeNoticeCenter(){if(!drawer)return;drawer=false;emit();}
export function reportError(value:unknown,options:{id?:string;scope?:string;title?:string;message?:string;version?:string;retry?:()=>void|Promise<void>;retryLabel?:string;execution?:Execution;submission?:Submission}={}){
  const raw=value instanceof Error?value.message:String(value??'');if(!raw)return;
  const stale=/409|已变化|版本|过期/.test(raw);
  const network=value instanceof ApiError&&[502,503,504].includes(value.status)||/Failed to fetch|fetch failed|NetworkError|502|503/.test(raw);
  const model=/模型|凭证|图片输入|model|provider|credential|api.?key|inputModalities|image input/i.test(raw);
  const message=options.message??(stale?'内容已被更新，本次保存或提交未完成。请读取最新状态后重试。':model?'当前模型调用未完成，请检查 dsh 中的模型配置、凭证及图片输入能力。':network?'暂时无法连接服务，本次操作未完成。可重试当前操作。':/Invalid PDF|PasswordException|password|图片无法解码/i.test(raw)?'原件无法预览，请检查文件是否损坏或需要密码。':/Can't find end of central directory|invalid zip|corrupt/i.test(raw)?'Word文件无法打开，请检查原件是否为有效DOCX。':value instanceof ApiError&&[413,415].includes(value.status)?displayText(raw):value instanceof ApiError&&value.status>=400&&value.status<500&&!/[A-Za-z]{4,}|Traceback|\n/.test(raw)?displayText(raw):'本次操作未完成，已有内容保留。请重试当前操作；若仍失败，可查看详细信息。');
  putNotice({id:options.id??`${options.scope??activeScope}:error:${raw}`,scope:options.scope??activeScope,kind:'error',title:options.title??'操作未完成',message,version:options.version,execution:options.execution,submission:options.submission,detail:message!==raw?displayText(raw).slice(0,8000):undefined,action:options.retry?{label:options.retryLabel??'重新读取',run:options.retry}:undefined},true);
}
export function NoticeButton(){
  const s=useTaskNotices(),count=s.items.filter(n=>n.scope===s.activeScope).length;
  return <button className="bp-btn ly-notice-button" type="button" onClick={openNoticeCenter}>操作提示{count>0?<span className="ly-notice-count">{count}</span>:null}</button>;
}
export function TaskNoticeHost(){
  const s=useTaskNotices(),[busy,setBusy]=useState<string|null>(null);
  const list=s.items.filter(n=>n.scope===s.activeScope);
  const act=async(n:TaskNotice)=>{if(!n.action||busy)return;setBusy(n.id);try{await n.action.run();}catch(e){reportError(e,{scope:n.scope,id:n.id+':action'});}finally{setBusy(null);}};
  const close=closeNoticeCenter;
  const sections=[['warning','待处理提示'],['error','操作失败']] as const;
  return <>
    {s.toast?.scope===s.activeScope?<aside className="ly-toast" role="alert"><div><strong>{s.toast.title}</strong><p>{s.toast.message}</p></div><button type="button" className="bp-btn" onClick={openNoticeCenter}>查看详情</button><button type="button" className="ly-icon-btn" aria-label="收起操作提示" onClick={()=>{toast=null;emit();}}>×</button></aside>:null}
    <div className="ly-drawer-root"><Modal open={s.drawer} onClose={close} label="操作提示" priority>
      <header className="ly-drawer-head"><div><small>当前任务</small><h2>操作提示 <span>{list.length}</span></h2></div><div className="ly-notice-actions"><button type="button" className="bp-btn" disabled={!list.length} onClick={()=>dismissNotices(list)}>清空当前项目</button><button type="button" className="ly-icon-btn" aria-label="关闭操作提示" onClick={close} data-modal-autofocus>×</button></div></header>
      <div className="ly-drawer-body">
        {!list.length?<p className="ly-empty">当前没有待处理的操作提示。</p>:sections.map(([kind,title])=>{
          const rows=list.filter(n=>n.kind===kind);return rows.length?<section key={kind}><h3>{title} <span>{rows.length}</span></h3>{rows.map(n=><article className="ly-notice-card" data-kind={n.kind} key={n.id}><div className="ly-notice-heading"><strong>{n.title}</strong><button type="button" className="bp-btn" aria-label={'清除提示：'+n.title} onClick={()=>dismissNotices([n])}>清除</button></div><p>{n.message}</p>{n.body}{n.detail?<details><summary>详细信息</summary><pre>{n.detail}</pre></details>:null}{n.action?<button className="bp-btn" type="button" disabled={busy!==null} onClick={()=>void act(n)}>{busy===n.id?'处理中…':n.action.label}</button>:null}</article>)}</section>:null;
        })}
      </div>
      <footer className="ly-drawer-foot">问题解决后自动清除，也可手动清除当前项目提示；不会修改文档或执行状态。</footer>
    </Modal></div>
  </>;
}
