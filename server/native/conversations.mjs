// A project owns one native DSH conversation. Stage/action IDs are independent.
export const conversationTasks=new Map();
export function taskForAgent(agent){let current=agent;while(current){const tid=conversationTasks.get(current.id);if(tid)return tid;const parent=current.session?.header.parentSession;if(!parent)break;current=agent.ctx?.agents?.get(parent)}return undefined}
export function pendingForAction(agent,record,questions){
 const calls=new Set(agent.session.snapshotEvents().filter(e=>e.seq>=record.start_seq&&e.type==='tool/call'&&e.data.name==='ask_user_question').map(e=>e.data.callId));
 return (questions.active??[]).filter(q=>q.state==='continued'&&calls.has(q.callId));
}
