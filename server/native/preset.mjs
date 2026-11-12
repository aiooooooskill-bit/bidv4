import {join} from 'node:path';
import {readFile} from 'node:fs/promises';
import {root} from './business.mjs';
const roles=JSON.parse(await readFile(new URL('./roles.json',import.meta.url),'utf8'));
export const writingReadTools=['read','read_image','glob','grep','skill','docx_section_read','validate_body','read_artifact','check_pipeline_state','build_preparation','search_references','search_company_assets','read_company_asset'];
export const subtaskTools={
 ocr:['read_image'],
 knowledge:[],
 'tender-analysis-writer':['next_analysis_topic','read_analysis_notes','submit_analysis_note_review','read_source','read','read_image','grep','skill','lot_analysis_context','write_analysis','write_lot_analysis'],
 'tender-body-writer':['read','read_image','write','edit','glob','grep','skill','docx_section_create','docx_section_read','edit_docx','docx_diagram_insert','docx_html_figure','docx_source_inject','docx_material_inject','docx_image_insert','docx_comment_add','validate_body','check_name_residue','search_references','search_company_assets','read_company_asset','parse_document','fetch_url'],
};
export const subtaskProfiles={
 ocr:{persona:'你是招投标文档文字识别子代理。只调用read_image读取给定图片，按任务给出的转写规则返回完整Markdown转写，不修改任何文件，不提问。'},
 'tender-analysis-writer':{persona:'你是招标文件解读子任务。只处理派发的主题，依据当前已选文件的实际内容，不调用其他流程；按来源编号和实际行号提交完整解读。'},
 knowledge:{persona:'你是投标资料管理员，负责判断资料类型、抽取时间与项目信息、整理内容说明。只输出 JSON。'},
 ...Object.fromEntries(roles.map(role=>[role.name,{persona:role.persona}])),
};
export const subtaskProviderNames=Object.keys(subtaskProfiles).map(role=>'ooo-bidpliot-'+role);
export const presetDefinition={id:'ooo-bidpliot',name:'ooo-bidpliot',description:'页面操作，dsh运行业务，Agent展示真实进度与文档',plugins:[
 // Web/desktop hosts disable global compaction; each preset owns its backend.
 {id:'compaction',name:'cordis:group',group:true,isolate:{compaction:true,toolResultPruner:true},config:[
  {id:'tool-result-pruner',name:'@deepseek-ai/dsh-compaction-tool-result-pruner',config:{}},
  {id:'compaction-basic',name:'ooo-bidpliot/stage-context',config:{headroomTokens:8192}},
 ]},
 {name:'@deepseek-ai/dsh-tool-executor-native',config:{}},
 {name:'@deepseek-ai/dsh-persona',config:{prefix:'你是招投标Agent。用户对话与工作台共用一个项目、一个连续会话；阶段由你在主会话执行；正文和图片识别按需使用内部子任务。客户无需切换Agent模式。先用ooo_bidpliot_project列真实附件、创建项目、导入并区分招标与投标文件、配置来源和主体；已有资料直接复用，不编造编号、承诺或公司。ooo_bidpliot_run启动单阶段或full流程，返回当前阶段指令后由你在本会话直接执行，不等待其他Agent，不重复调用run。当前阶段完成后结束本轮；自动流程由程序在停轮后推进，单阶段切换在下一轮启动。目录必须先由run(kind=outline)、工作台或full自动流程进入目录阶段。用户要求启动章节只读核验、保留原稿时，先调用ooo_bidpliot_run(kind=revise,read_only=true,sections=所选章节,instruction=用户原始要求)，取得本轮只读权限和完成记账后再派发、读取及校验；不得用零散读取和校验代替本轮阶段。每一步严格遵循技能。解读/审查规范中的完整文件名及行号是最终MD格式：调用write_analysis、write_lot_analysis、save_review_report时，依据列填写来源编号及实际行号，例如d1L12或d1L12-L15，程序生成完整出处及原文按钮；未明确事项不编成事实。表后引用同样使用来源编号和行号；页面来源角色与未明确事项放表后范围说明。普通文件工具直接使用 work/ 与 sources/ 相对路径，不拼接任务编号；技能资源使用项目内 skills/ 相对路径，例如 skills/tender-body/references/guide-format.md。业务工具按各自参数约定使用相对路径，详见 skills/_shared/path-conventions.md。只有缺少必要事实才用ask_user_question一次提问，pending后立即结束本轮，不调用写入或派发工具。页面送达的答复已经接入本会话，直接使用，不要再次调用ooo_bidpliot_answer提交。只有用户在独立对话中明确要求代为提交当前尚未答复的问题时，才用ooo_bidpliot_answer。自动流程在阶段结束后自动继续，无需用户回复继续。审查只读原件和制作成果，调用save_review_report提交业务表格和结构化依据，由程序保存本轮 Markdown 报告，事实与条件不清楚列需确认，不虚构冲突或得分，不做独立复审。仅在独立对话需要展示成果时使用 ooo_bidpliot_read：必须同时提供 task_id 和 path；审查报告用 report=true。页面自动流程结束阶段后直接停轮，由工作台展示结果与下载链接。审查报告直接展示本轮实际 Markdown，未核验的数量不自行编造。会话轮次结束不等于业务完成；只按工具结果判断。不要输出MAND/REQ/TPL/SCORE内部编号。',includeRuntimeContext:true}},
 {name:'@deepseek-ai/dsh-tool-fs',inject:['tools','fs','systemPrompt','workingDirectory','attachments','llm'],config:{}},
 {name:'@deepseek-ai/dsh-tool-fs-search',config:{sampleOverCapGlobResults:false}},
 {name:'@deepseek-ai/dsh-tool-skill',config:{}},{name:'@deepseek-ai/dsh-tool-ask-user',config:{mode:'timed',timeout:1}},
 {name:'@deepseek-ai/dsh-skill-filesystem',config:{includeDefaultRoots:false,customSkillDirs:[join(root,'business/python/app/skills')],watch:false}},
 {name:'ooo-bidpliot/tools',config:{}},{name:'ooo-bidpliot/agent',config:{}},
]};
