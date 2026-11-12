import {NativeToolExecutor} from '@deepseek-ai/dsh-tool-executor-native';
import {symbols} from '@deepseek-ai/cordis';

const stages=new WeakMap();
const promptScopes=new WeakMap();
export function setStageToolNames(agent,names){stages.set(agent,names?new Set(names):null)}
const withoutTeam=assembly=>({...assembly,sections:assembly.sections.filter(item=>!item.name.startsWith('team:')),contexts:assembly.contexts.filter(item=>!item.name.startsWith('team:'))});

// DSH restrict() exempts registrations in the Agent's own scope (including
// host Team tools). Filter the model's schemas as well; execution remains
// entirely in the official native executor and its policy pipeline.
export function installBusinessToolScope(ctx,agent,names){
 const base=new Set(names),allowed=name=>base.has(name)&&(!stages.get(agent)||stages.get(agent).has(name));
 class BusinessNativeExecutor extends NativeToolExecutor{
  describe(definitions){return super.describe(definitions.filter(tool=>allowed(tool.name)))}
 }
 ctx.tools.setExecutor(new BusinessNativeExecutor(ctx));
 ctx.tools.guard(exec=>exec.agent===agent&&!allowed(exec.name)?'当前业务阶段未开放此工具，请使用本轮已提供的工具完成任务':undefined);
 ctx.on('system-prompt/assemble',async(_assembly,_context,next)=>withoutTeam(await next()));
 // rc.1 installs Team in the exact Agent scope, where a second named provider
 // is illegal. Admission refresh restores required providers after assemble.
 // Adapt that public presentation method once per host, before native logging;
 // keep its registry and every ordinary Agent's result unchanged.
 const service=ctx.systemPrompt[symbols.original];
 let scope=promptScopes.get(service);
 if(!scope){
  scope={agents:new Set(),refresh:service.refreshContext};
  service.refreshContext=function(assembly,context={}){const result=scope.refresh.call(this,assembly,context);return scope.agents.has(context.agent)?withoutTeam(result):result};
  promptScopes.set(service,scope);
 }
 ctx.effect(()=>{
  scope.agents.add(agent);
  return ()=>{scope.agents.delete(agent);if(!scope.agents.size){service.refreshContext=scope.refresh;promptScopes.delete(service)}};
 },'business prompt presentation');
}
