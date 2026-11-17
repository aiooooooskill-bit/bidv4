import {readFile} from 'node:fs/promises';
const roles=JSON.parse(await readFile(new URL('./roles.json',import.meta.url),'utf8'));
export const writingReadTools=['read','read_image','glob','grep','skill','docx_section_read','validate_body','read_artifact','check_pipeline_state','build_preparation','search_references','search_company_assets','read_company_asset'];
export const subtaskTools={
 ocr:['read_image'],
 knowledge:[],
 'tender-analysis-writer':['next_analysis_topic','read_analysis_notes','submit_analysis_note_review','read_source','read','read_image','grep','skill','lot_analysis_context','write_analysis','write_lot_analysis'],
 'tender-guide-writer':['read','read_image','glob','grep','skill','read_artifact','check_pipeline_state','build_preparation','guide_candidates','plan_guide','search_references','search_company_assets','read_company_asset','validate_body'],
 'tender-promises-writer':['read','read_image','glob','grep','skill','read_artifact','check_pipeline_state','build_preparation','search_company_assets','read_company_asset','write','edit'],
 'tender-body-writer':['read','read_image','write','edit','glob','grep','skill','docx_section_create','docx_section_read','edit_docx','docx_diagram_insert','docx_html_figure','docx_source_inject','docx_material_inject','docx_image_insert','docx_comment_add','validate_body','check_name_residue','search_references','search_company_assets','read_company_asset','parse_document','fetch_url'],
};
export const subtaskProfiles={
 ocr:{persona:'你是招投标文档文字识别子代理。只调用read_image读取给定图片，按任务给出的转写规则返回完整Markdown转写，不修改任何文件，不提问。'},
 'tender-analysis-writer':{persona:'你是招标文件解读子任务。只处理派发的主题，依据当前已选文件的实际内容，不调用其他流程；按来源编号和实际行号提交完整解读。'},
 'tender-guide-writer':{persona:'你是写作指引准备子任务。只完成本阶段这一份准备，按 tender-body 技能第 1 步中写作指引的部分执行；不写正文、不派发、不提问。缺口按原技能由plan_guide程序登记，最终回复只报告完成情况与阻断。'},
 'tender-promises-writer':{persona:'你是关键事实与承诺准备子任务。只完成本阶段这一份准备，按 tender-body 技能第 1 步中承诺清单的部分执行；不写正文、不派发、不提问。需要用户决定的事项仅在最终回复的“待用户确认事项”中，按原来主线程会一次用 ask_user_question 提出的方式列出，保持相同的合并粒度、措辞和 id，不要为了交接而逐条拆分或新增问题；没有则说明无需提问。主线程按交回的问题原样一次提问。不得把交接格式、子任务身份、流程或交接说明写进关键事实与承诺.md，清单文件的内容和组织沿用原技能规则。'},
 knowledge:{persona:'你是投标资料管理员，负责判断资料类型、抽取时间与项目信息、整理内容说明。只输出 JSON。'},
 ...Object.fromEntries(roles.map(role=>[role.name,{persona:role.persona}])),
};
export const subtaskProviderNames=Object.keys(subtaskProfiles).map(role=>'ooo-bidpliot-'+role);
