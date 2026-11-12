import {resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {pythonExecutable} from '../platform.mjs';
import {resolveDataDirectory} from '../data-location.mjs';
export const root=fileURLToPath(new URL('../..',import.meta.url));
export const dataRoot=await resolveDataDirectory(root);
export function taskPathContext(taskId){
 return ['当前工作目录是本项目。普通文件工具只用 work/、sources/ 或 skills/ 开头的项目相对路径；不能拼任务编号，也不要复制或拼接绝对路径。skills/ 是本项目的业务技能入口，references/ 应写成 skills/<技能名>/references/…。',
  'DOCX 工具的 path/dest、validate_body.section 和 docx_format_rule.evidence_path 使用相对任务 work/ 的路径（例如 body/章节.docx），不加 work/。docx_image_insert.image 使用知识库图源 knowledge/…（相对全局工作区）或本任务来源 sources/…（相对当前任务）。',
 ].join('\n');
}
export class BusinessError extends Error{constructor(status,message){super(message);this.status=status}}
export async function business(ctx,operation,args={},options={}){
 const child=ctx.subprocess.spawn({argv:[pythonExecutable(root),'-X','utf8',resolve(root,'business/python/runner.py')],cwd:root,stdio:{stdin:'pipe',stdout:{maxBytes:16*1024*1024},stderr:{maxBytes:8192}},graceMs:1000,signal:options.signal});
 child.stdin.on('error',()=>{});child.stdin.end(JSON.stringify({operation,args,data_root:dataRoot,task_id:options.taskId,session_id:options.sessionId,call_id:options.callId,read_id:options.readId}));
 try{
  const result=await child.done;options.signal?.throwIfAborted();
  const output=child.collected.stdout.readFrom(0).text;
  let value;try{value=JSON.parse(output)}catch{throw new BusinessError(500,'业务工具未能返回结果：'+child.collected.stderr.readFrom(0).text.slice(-2000))}
  if(result.exitCode!==0||value.error)throw new BusinessError(value.status??500,value.error??'业务工具执行未完成');
  return value.result;
 }finally{child.terminate();await child.waitForExit()}
}
