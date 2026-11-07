/** Guidance after a model supplies the wrong type; never rewrite its arguments. */
export function toolFeedback(events=[]){
 const current=events.slice(Math.max(0,events.findLastIndex(event=>event.type==='turn/start')));
 const calls=new Map(current.filter(event=>event.type==='tool/call').map(event=>[event.data?.callId,event]));
 const resolved=new Set(),feedback=[];
 for(let index=current.length-1;index>=0;index--){
  if(current[index].type!=='tool/result')continue;
  const message=current[index].data?.message,call=calls.get(message?.toolCallId),name=call?.data?.name;
  if(!name)continue;
  if(!message.isError){resolved.add(name);continue}
  if(resolved.has(name))continue;
  const advice=feedbackFor(call,message);
  if(advice){feedback.push(advice);resolved.add(name);if(feedback.length===3)break}
 }
 return feedback.reverse().join('\n');
}
function feedbackFor(call,message){
 const detail=(message.content??[]).filter(item=>item.type==='text').map(item=>item.text).join('\n');
 if(call?.data?.name==='plan_lot_inputs'&&/Input should be a valid (list|dictionary)|must be an (array|object)/i.test(detail)){
  return '本包输入登记尚未执行。fields、sections、slot_ids须传原生JSON数组，section_decisions须传原生对象；不要转成字符串。使用本轮输入上下文的真实字段和章节，不猜测或重建已登记内容。';
 }
 if(call?.data?.name==='ooo_bidpliot_run'&&/unknown tool/i.test(detail)){
  return '当前自动阶段正在执行，无需再次调用 ooo_bidpliot_run；完成当前阶段后结束本轮，程序会继续。';
 }
 if(call?.data?.name==='ooo_bidpliot_answer'&&/unknown tool/i.test(detail)){
  return '阶段内不要调用 ooo_bidpliot_answer；页面答复已自动送达当前会话，直接使用。';
 }
 if(call?.data?.name==='ask_user_question'&&/questions.*(?:must be an array|type=array)/i.test(detail)){
  return '上一次提问没有提交成功。questions 必须是 JSON 数组，不要给数组加引号或转成字符串；只调用一次 ask_user_question，示例：{"questions":[{"id":"missing","question":"请确认缺失信息"}]}。不要在同一轮同时派发或写入；返回 pending 后立即停轮。';
 }
 if(call?.data?.name==='edit_docx'&&/路径越界|缺少 path|missing required property [\"']path[\"']|path[\s\S]*Field required/i.test(detail)){
  let args;try{args=typeof call.data.arguments==='string'?JSON.parse(call.data.arguments):call.data.arguments??{}}catch{args={}}
  if(!args.path)return '上次修订没有执行：edit_docx 缺少 path。请从本轮清单逐字复制以 body/ 开头、.docx 结尾的完整章节路径，并同时传 edits 数组。';
 }
 if(call?.data?.name==='write'&&/missing required property [\"']content[\"']/i.test(detail)){
  return '文件没有写入：write 必须同时提供 file_path 和完整 content。请使用项目相对路径并补全实际内容。';
 }
 if(call?.data?.name==='task'&&/正文任务首行须明确列出/.test(detail)){
  return '上次派发未启动。先调用 check_pipeline_state，按待写清单逐字复制册名/节名；description 第一行只放完整节名并用顿号分隔，不要在首行加括号、节数或说明。特殊意图另起第二行。';
 }
 if(call?.data?.name==='validate_body'&&/正文写手只处理已分配章节/.test(detail)){
  return '正文子代理只能逐节校验本次分配的路径，不能对 body 整体执行校验；完成后把结果交回主代理，由主代理执行合册及全局检查。';
 }
 if(call?.data?.name==='docx_section_create'&&/title[\s\S]*Field required/.test(detail)){
  return '本次建节未执行。docx_section_create 必须同时传 path、title；正文写入 markdown，格式件可以先建空节；path 逐字使用本次分配清单中的完整 body/*.docx 路径，title 使用对应章节名。已有文件先读取，不能擅自重建。';
 }
 if(call?.data?.name==='docx_section_create'&&/图示代码须使用图示工具|不支持 HTML 块/.test(detail)){
  return '本次建节或重建未执行，现有文件保持不变。markdown 参数只写 Markdown 正文，不放 Mermaid 或 HTML 图示代码；先创建正文节，再按需要使用图示工具，并使用本轮清单中的实际路径。';
 }
 if(call?.data?.name==='docx_comment_add'&&/段落号超范围/.test(detail)){
  return '批注未写入。先调用 docx_section_read，使用该节真实存在的段落号定位批注；不要猜测段号。';
 }
 if(call?.data?.name==='edit_docx'&&/fill 只用于写入空单元格/.test(detail)){
  return '修订未保存。先读取表格现稿；fill 只填写空单元格，已有文字需使用 replace 并提供真实 find，不能用空文本 fill。';
 }
 if(call?.data?.name==='edit_docx'&&/缺少 action/.test(detail)){
  return '修订没有执行。每条 edits 都必须指定 action：段落使用 insert_after、replace 或 delete；先用 docx_section_read 读取现有段号和原文。';
 }
 if(call?.data?.name==='edit_docx'&&/段落内未找到期望文本|删除前核对原文未命中/.test(detail)){
  return '本批修订未保存。先用 docx_section_read 重新读取当前文档，按实际段号和原文填写 find，不要沿用或猜测旧段号；不要把 P 序号、样式标签或视图标记写进 find。';
 }
 if(call?.data?.name==='edit_docx'&&/Input should be a valid list|edits.*must be an array/i.test(detail)){
  return '上一次修订没有执行。edits 必须是 JSON 数组，不要加引号或转成字符串；示例：{"path":"body/实际章节.docx","edits":[{"para":1,"action":"insert_after","text":"正文"}]}。先读取原文，使用实际路径和现有段号。';
 }
 if(call?.data?.name==='docx_diagram_insert'&&/Input should be a valid dictionary|spec.*must be an object/i.test(detail)){
  return '上一次图示没有插入。spec 必须是 JSON 对象，不要加引号或转成字符串；示例：{"dest":"body/实际章节.docx","kind":"flow","spec":{"nodes":[{"id":"a","label":"开始"},{"id":"b","label":"完成"}],"edges":[["a","b"]]}}。使用已分配的实际章节路径。';
 }
 return '';
}
