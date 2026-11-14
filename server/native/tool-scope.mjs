const stages = new WeakMap();

export function setStageToolNames(agent, names) {
 if (names) stages.set(agent, new Set(names));
 else stages.delete(agent);
}

export function installBusinessToolScope(ctx, agent, names) {
 const allowed = new Set(names);
 ctx.tools.guard(exec => {
  if (exec.agent !== agent) return;
  const stage = stages.get(agent);
  if (!allowed.has(exec.name) || (stage && !stage.has(exec.name))) {
   return '当前业务阶段未开放此工具，请使用本轮已提供的工具完成任务';
  }
 });
}
