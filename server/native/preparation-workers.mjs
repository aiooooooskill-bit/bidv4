import {analysisAssignment} from './analysis-scheduler.mjs';

const assignments=new Map();
export function preparationAssignment(agent){return assignments.get(agent?.session?.id)}
export function assignPreparationWorker(childId,assignment){
 if(assignments.has(childId)||[...assignments.values()].some(value=>value.taskId===assignment.taskId&&value.stage===assignment.stage))throw new Error('本项目该准备阶段已有写手执行中');
 assignments.set(childId,assignment);
 return ()=>assignments.delete(childId);
}
export function parentSessionOf(agent){return preparationAssignment(agent)?.parentId??analysisAssignment(agent)?.parentId??agent.session.id}
