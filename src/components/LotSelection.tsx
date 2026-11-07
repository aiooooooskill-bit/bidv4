import {warmProject} from '../lib/projectSnapshot';
import {useCallback,useEffect,useRef,useState} from 'react';
import {request,json,type Flow} from '../api';
import {reportError,clearNotice} from './NoticeCenter';
import {Modal} from './Modal';
import {useNavigationGuard} from './NavigationGuard';

type Lot={task:{id:string};label:string;current:boolean;source_current:boolean;progress?:{state:string|null;stage:string|null;review:string}};
type Selection={version:string;labels:string[];task_ids:string[]};
type Lots={lots:Lot[];version:string;selection:Selection|null;candidates:Flow['lot_candidates']};
const lotSnapshots=new Map<string,Lots>();
const lotRequests=new Map<string,Promise<Lots>>();
async function readLots(parent:string){
 if(lotRequests.has(parent))return lotRequests.get(parent)!;
 const pending=request<Lots>(`/projects/${parent}/lots`).then(value=>{lotSnapshots.set(parent,value);if(lotSnapshots.size>12)lotSnapshots.delete(lotSnapshots.keys().next().value!);return value}).finally(()=>{if(lotRequests.get(parent)===pending)lotRequests.delete(parent)});lotRequests.set(parent,pending);return pending;
}
export function LotSelection({tid,flow,onProject,onChanged,disabled}:{tid:string;flow:Flow;onProject:(id:string)=>void;onChanged:()=>Promise<void>;disabled:boolean}){
 const parent=flow.lot?.parent_id??tid,guard=useNavigationGuard();
 const [data,setData]=useState<Lots|null>(()=>lotSnapshots.get(parent)??null),[open,setOpen]=useState(false),[chosen,setChosen]=useState<string[]>([]),[extra,setExtra]=useState(''),[busy,setBusy]=useState(false);
 const shown=useRef(''),attempt=useRef<{intent:string;id:string}|null>(null),lock=useRef(false);
 const load=useCallback(async()=>{try{const result=await readLots(parent);setData(result);clearNotice(parent+':lots')}catch(e){reportError(e,{id:parent+':lots',scope:tid,title:'采购包读取未完成'})}},[parent,tid]);
 useEffect(()=>{void load();if(flow.workflow?.state!=='running'&&flow.batch_workflow?.state!=='running')return;const timer=setInterval(()=>void load(),3000);return()=>clearInterval(timer)},[load,flow.workflow?.state,flow.batch_workflow?.state,flow.execution?.state]);
 const candidates=data?.candidates??flow.lot_candidates;
 const waiting=!flow.lot&&!!candidates&&['multiple','uncertain'].includes(candidates.kind)&&!data?.selection;
 const show=()=>{setChosen(data?.selection?.labels??[]);setExtra('');setOpen(true)};
 useEffect(()=>{if(!data||!waiting||disabled||shown.current===parent+data.version+(flow.workflow?.id??''))return;shown.current=parent+data.version+(flow.workflow?.id??'');show()},[data?.version,waiting,disabled,parent,flow.workflow?.id]);
 useEffect(()=>{for(const id of data?.selection?.task_ids.filter(id=>id!==tid).slice(0,2)??[])warmProject(id)},[data?.selection?.task_ids.join(','),tid]);
 const participate=data?.lots.filter(item=>data.selection?.task_ids.includes(item.task.id))??[];
 if(!flow.lot&&!waiting&&!participate.length)return null;
 const auto=(flow.batch_workflow??flow.workflow)?.options?.analysis_only===false&&!(flow.batch_workflow??flow.workflow)?.state.match(/^(completed|stopped)$/);
 const submit=async()=>{
  const labels=[...chosen,...(extra.trim()?[extra.trim()]:[])];if(!data||!labels.length||lock.current||guard.hasDirty)return;
  lock.current=true;setBusy(true);const intent=JSON.stringify({labels,version:data.version});if(attempt.current?.intent!==intent)attempt.current={intent,id:crypto.randomUUID()};
  try{const value=await request<Selection>(`/projects/${parent}/lots/selection`,json('POST',{labels,version:data.version,request_id:attempt.current.id}));setOpen(false);attempt.current=null;await onChanged();onProject(value.task_ids.includes(tid)?tid:value.task_ids[0])}catch(e){reportError(e,{id:parent+':lot-selection',scope:tid,title:'采购包操作未完成'});await load()}finally{lock.current=false;setBusy(false)}
 };
 const refresh=async(child:string)=>{if(!data||lock.current)return;lock.current=true;setBusy(true);try{await request(`/projects/${parent}/lots/${child}/refresh`,json('POST',{version:data.version}));await load();await onChanged()}catch(e){reportError(e,{id:parent+':lot-selection',scope:tid,title:'采购包操作未完成'})}finally{lock.current=false;setBusy(false)}};
 const confirmNone=async()=>{if(!data||lock.current)return;lock.current=true;setBusy(true);try{await request(`/projects/${parent}/lots/none`,json('POST',{version:data.version}));setOpen(false);await onChanged();await load()}catch(e){reportError(e,{id:parent+':lot-selection',scope:tid,title:'采购包操作未完成'})}finally{lock.current=false;setBusy(false)}};
 return <><div className="lot-switcher" role="group" aria-label="参与采购包"><span className="bp-muted">{waiting?'待选择采购包':flow.lot?'当前包':'参与包'}</span>{participate.map(item=><button key={item.task.id} className="bp-btn lot-chip" data-active={tid===item.task.id} aria-pressed={tid===item.task.id} title={item.label} onClick={()=>onProject(item.task.id)}>{item.label.replace(/^(包件|包|标项|标段)\s*([A-Za-z0-9一二三四五六七八九十]+)[\s:：、.-]*(.+)$/,(_,kind,id,name)=>`${kind} ${id} · ${name.slice(0,4)}`)}</button>)}<button className="bp-btn" disabled={disabled||busy||guard.hasDirty} onClick={show}>{waiting?'选择采购包':'调整'}</button>{flow.lot&&!flow.lot.current?<><button className="bp-btn" onClick={()=>onProject(parent)}>返回项目核对</button></>:null}</div><Modal open={open} onClose={()=>{if(!busy)setOpen(false)}} label="选择参与采购包" width="600px"><div className="lot-dialog"><h2>{data?.selection?'调整参与的采购包':`识别到 ${candidates?.lots.length??0} 个采购包`}</h2><p>请选择需要解读、制作的采购包，可多选。各包独立保存解读与制作成果。</p>{auto?<p>已选择自动完成；确认后继续处理全部所选包{(flow.batch_workflow??flow.workflow)?.options?.include_review?'，包含标书审核':'，不含标书审核'}。</p>:null}<div className="lot-choices">{data?.lots.filter(item=>!item.source_current).map(item=><div className="lot-source-update" key={item.task.id}><span>{item.label}：来源已更新，重新选用前请更新依据。</span><button className="bp-btn" disabled={busy} onClick={()=>void refresh(item.task.id)}>更新依据</button></div>)}{[...new Map([...(candidates?.lots??[]),...(data?.selection?.labels??[]).map(name=>({name,evidence:'已参与的采购包'}))].map(item=>[item.name,item])).values()].map(item=><label key={item.name} className="lot-choice"><input type="checkbox" checked={chosen.includes(item.name)} disabled={busy} onChange={e=>setChosen(value=>e.target.checked?[...value,item.name]:value.filter(name=>name!==item.name))}/><span><strong>{item.name}</strong><small>{item.evidence}</small></span></label>)}</div><label className="lot-manual">识别有遗漏？补充一个采购包<input aria-label="补充采购包名称" value={extra} disabled={busy} onChange={e=>setExtra(e.target.value)}/></label><div className="lot-dialog-actions"><span>已选择 {chosen.length+(extra.trim()?1:0)} 个包</span>{candidates?.kind==='uncertain'?<button className="bp-btn" disabled={busy} onClick={()=>void confirmNone()}>确认无独立采购包</button>:null}<button className="bp-btn" disabled={busy} onClick={()=>setOpen(false)}>{data?.selection?'取消':'稍后选择'}</button><button className="bp-btn" data-kind="primary" disabled={busy||guard.hasDirty||(!chosen.length&&!extra.trim())} onClick={()=>void submit()}>{busy?'提交中…':auto?'确认选包并继续自动完成':'确认并进入解读'}</button></div></div></Modal></>;
}
