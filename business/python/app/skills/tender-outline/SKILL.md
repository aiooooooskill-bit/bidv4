---
name: tender-outline
description: 依据当前招标解读和原文，指出组成清单与评分归属，由程序编排并发布投标目录。
---

# 投标目录

读取 work/analysis/requirements-format.md、evaluation.md、requirements-qualification.md 和 requirements-submission.md，必要时再读其他主题。通过 read_source 回查原文。按采购方原文保留显式标题和顺序。对评分和未指定标题的内容，按业务分层，给出短标题及节点概述。依据、表样、编号和发布由程序校验。实际调用 compose_outline，再调用 assemble_tender。聊天中输出 JSON 不会生成目录。递交、签章、份数、介质和现场事项由程序登记到独立递交清单并同步发布，不制作成投标文件章节。

上下文中 compilation_exists 为 true 时，若用户未提出本轮调整，可直接调用 assemble_tender 复用已核验的编排。

## 1 登记交付项

先调用 write_source_deliverables，可传 items=[]。程序按本轮格式解读登记成文文件、资料清单、必交项和原表样，返回完整台账及 O 编号。发现格式解读未覆盖的独立交付项时，在 items 补充 title、kind、state 和 evidence，有原表样时再填 template 行段和照抄附件标题行原文的 template_title（行段从附件标题行的下一行开始）；原文明示归属时用 within 引用上级标题单行。原表样中的字段和附页随整份表样保留；只有招标原文另列为独立交付项时才另行登记。

上下文的 format_outline 是已核验的原文大纲。程序直接生成册及原文节点，并自动绑定同名同据的台账项。响应文件资料清单是册内正文。单独手持或另行递交的事项沿用递交解读。

## 2 评分归属

scores 逐条填写评分解读中每个 S 编号：under 填所属业务父章（可以是 materials 新建的章节），title 填短业务标题，overview 简述应提供的响应、证明或评分条件。不得将评分原句、分数和扣分描述直接用作标题。落实方式为计算或现场的评分不需要填写，其余每个 S 编号都要填。归属按原文判断：原文指明评分材料放在哪一部分时照此填写。人员评分归项目团队，案例评分归案例与合同，服务评分归售后或服务承诺，数据和功能评分归技术方案。没有对应条目时，在该部分新建业务父章或直接归到该部分。

## 3 清单之外的材料

在 materials 填写原文大纲未列出的业务父章，按父项先于子项的顺序。title 用短业务标题，under 用所属章节标题，start 和 end 指向原文，kind 填章节。台账中的正文、证明和格式件只需给出 obligations 的完整路径，程序在已存在的父章下创建交付节点、保留类型及原件。台账确认的待触发项保留待核验标记。

## 4 调用

调用 compose_outline，传 scores、materials、obligations 和 notes。obligations 只为未自动定位的交付项给出 O 编号和完整目录路径，从册名开始逐层填入。已有原文条目无需再传一次材料；成文文件、资料清单及其他同名同据节点由程序定位。表样沿用台账中的原件范围。

返回 saved 为 false 时目录尚未保存。按 unplaced、missing_scores、issues 和 directory_paths 修正后重新调用。返回 saved 为 true 后核对 outline，调用 assemble_tender 发布。

## 5 说明和发布

给主要章节填写 notes，path 从册名开始，overview 用一句话写应交付什么及必要条件。评分节点也可用 scores 的 overview。资格父章说明其材料范围，技术父章说明其响应范围。缺少原文或适用条件待定时，保留待核验说明。素材选择在写作指引进行，目录中保留业务章节。

核对目录结构、节点概述和原表样后，调用 assemble_tender 发布并结束。歧义、冲突或证据不足的事项向用户说明出处。
