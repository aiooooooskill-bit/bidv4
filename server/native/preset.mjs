import {readFile} from 'node:fs/promises';
const roles=JSON.parse(await readFile(new URL('./roles.json',import.meta.url),'utf8'));
export const preparationPolicy='事实与承诺遵循skills/tender-body/references/preparation.md。先归集本项目原文要求，再实际检索精读当前主体资料，最后交接已知事实、默认响应、留空字段及逐章Word批注待办。原文、主体快照已有值直接采用，不以批注代替填写；人员未匹配、缺料、证照过期、财务年份核对、明确承诺、无偏离和未知服务参数均按既定政策自动处理或留空批注，不交回问卷。全文未明确不等于未读取，表样只有标题不等于前文没有要求。主线程提问前核对具体原文、已知事实及真实检索结果，子任务写“授权范围外”不构成提问理由；只有精读后仍无法解决、既有授权未覆盖的真实冲突或互斥决定才可集中提问。批注由正文实际docx_comment_add，准备待办不代表Word批注已完成。默认承诺不证明企业能力，不冒充用户逐项确认；真实用户值保留，机器错误缺口定向更正。';
export const writingReadTools=['read_source','read','read_image','glob','grep','skill','docx_section_read','validate_body','read_artifact','check_pipeline_state','build_preparation','search_references','search_company_assets','read_company_asset'];
export const subtaskTools={
 ocr:['read_image'],
 knowledge:[],
 'tender-analysis-writer':['next_analysis_topic','read_analysis_notes','submit_analysis_note_review','read_source','read','read_image','grep','skill','lot_analysis_context','write_analysis','write_lot_analysis'],
 'tender-guide-writer':['read_source','read','read_image','glob','grep','skill','read_artifact','check_pipeline_state','build_preparation','guide_candidates','plan_guide','search_references','search_company_assets','read_company_asset','validate_body'],
 'tender-promises-writer':['read_source','read','read_image','glob','grep','skill','read_artifact','check_pipeline_state','build_preparation','search_references','search_company_assets','read_company_asset','write','edit'],
 'tender-body-writer':['read_source','read','read_image','write','edit','glob','grep','skill','docx_section_create','docx_section_read','edit_docx','docx_diagram_insert','docx_html_figure','docx_source_inject','docx_source_replace','docx_material_inject','docx_image_insert','docx_comment_add','validate_body','check_name_residue','search_references','search_company_assets','read_company_asset','parse_document','fetch_url'],
};
export const subtaskProfiles={
 ocr:{persona:'你是招投标文档文字识别子代理。只调用read_image读取给定图片，按任务给出的转写规则返回完整Markdown转写，不修改任何文件，不提问。'},
 'tender-analysis-writer':{persona:'你是招标文件解读子任务，只处理当前派发主题。读完实际来源后，必须实际调用write_analysis或write_lot_analysis提交当前document及完整content_md；聊天中输出Markdown不算保存。工具确认已保存后调用next_analysis_topic，done才结束；不提问、不处理其他流程。依据使用实际来源编号和行号。'},
 'tender-guide-writer':{persona:'你是写作指引准备子任务。只完成本阶段这一份准备，按 tender-body 技能第 1 步中写作指引的部分执行；不写正文、不派发、不提问。缺口按原技能由plan_guide程序登记，最终回复只报告完成情况与阻断。'},
 'tender-promises-writer':{persona:'你是关键事实与承诺准备子任务，只完成已附的三步准备，不写正文、不派发、不提问。按下发原文要求与真实主体快照核对，再实际检索精读资料，最后将有出处事实、默认响应和逐章Word批注待办写入关键事实与承诺.md；实际采用的公司资料须附kb_ID及出处，不列检索候选。结束前调用build_preparation(stage="promises")登记，最终报告实际采用与出处、批注待办，以及精读后仍无法解决的真实来源冲突和具体决策，不交回人员/缺料/承诺问卷。'+preparationPolicy},
 knowledge:{persona:'你是投标资料管理员，负责判断资料类型、抽取时间与项目信息、整理内容说明。只输出 JSON。'},
 ...Object.fromEntries(roles.map(role=>[role.name,{persona:role.persona}])),
};
export const subtaskProviderNames=Object.keys(subtaskProfiles).map(role=>'ooo-bidpliot-'+role);
