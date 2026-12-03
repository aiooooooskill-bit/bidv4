type SessionEntry = {running:boolean;updatedAt:number;cwd?:string;parentId?:string;origin?:string};
type Sessions = {phase:string;ids:string[];byId:Record<string,SessionEntry|undefined>};
type SessionList = {getSnapshot:()=>Sessions;subscribe:(listener:()=>void)=>()=>void};
// projects null: the change could not be attributed and concerns every project.
// sessions: root sessions outside project directories; a chat started elsewhere
// can still be bound to a project as its main session.
export type ProjectChange = {projects:string[]|null;sessions:string[]};
export const PROJECTS_CHANGED_EVENT='ooo-bidpliot:changed';
const projectDirectory=/[\\/]workspace[\\/](t_[0-9a-f]+)[\\/]?$/i;
const knowledgeDirectory=/[\\/]workspace[\\/]knowledge[\\/]?$/i;

type Owner = {project:string}|{session:string}|'ignore'|null;
// Business sessions run in <data>/workspace/<task_id>. Subagents may inherit a cwd,
// so ownership is decided by the root session reached through subagent parents only
// (forked conversations keep parentId but are sessions of their own).
function owner(byId:Record<string,SessionEntry|undefined>,id:string):Owner{
 const seen=new Set<string>();
 for(let current:string|undefined=id;current!==undefined&&!seen.has(current);){
  seen.add(current);
  const entry:SessionEntry|undefined=byId[current];
  if(!entry)return null;
  if(entry.origin==='subagent'){if(!entry.parentId)return null;current=entry.parentId;continue}
  if(!entry.cwd)return null;
  const project=entry.cwd.match(projectDirectory)?.[1];
  return project?{project:project.toLowerCase()}:knowledgeDirectory.test(entry.cwd)?'ignore':{session:current};
 }
 return null;
}

// Session projections also change for every streamed token and retention update.
// Only catalog/activity/execution changes need a business refresh; running work
// is polled by ProjectWorkbench independently.
export function startProjectUpdates(list:SessionList,notify:(change:ProjectChange)=>void){
 const read=()=>{const value=list.getSnapshot();return {value,states:new Map(value.ids.map(id=>[id,`${value.byId[id]?.running}|${value.byId[id]?.updatedAt}`]))}};
 let previous=read();
 return list.subscribe(()=>{
  const next=read(),before=previous;previous=next;
  if(next.value.phase!==before.value.phase){notify({projects:null,sessions:[]});return}
  // Removed sessions are attributed with the snapshot that still contained them.
  const changed:Array<[string,Sessions['byId']]>=[...[...next.states].filter(([id,state])=>before.states.get(id)!==state).map(([id]):[string,Sessions['byId']]=>[id,next.value.byId]),...[...before.states.keys()].filter(id=>!next.states.has(id)).map((id):[string,Sessions['byId']]=>[id,before.value.byId])];
  const projects=new Set<string>(),sessions=new Set<string>();
  for(const [id,byId] of changed){
   const found=owner(byId,id);
   if(found===null){notify({projects:null,sessions:[]});return}
   if(found==='ignore')continue;
   if('project'in found)projects.add(found.project);else sessions.add(found.session);
  }
  if(projects.size||sessions.size)notify({projects:[...projects],sessions:[...sessions]});
 });
}

// Events without detail (or unattributed changes) concern every project. A project
// without a main session yet may be bound by any chat outside project directories.
export function touchesProjects(event:Event,ids:Array<string|null|undefined>,sessionId:string|null){
 const change=(event as CustomEvent<ProjectChange|undefined>).detail;
 if(!change?.projects||change.projects.some(id=>ids.includes(id)))return true;
 return sessionId?change.sessions.includes(sessionId):change.sessions.length>0;
}
