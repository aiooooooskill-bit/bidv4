# 文件路径约定

会话工作目录由 DSH 绑定到当前项目，子任务继承该工作目录。普通文件工具 `read`、`read_image`、`write`、`edit`、`glob`、`grep` 直接使用 `work/…`、`sources/…`、`_meta/…` 相对路径，不拼接任务 ID。工具返回的绝对路径可以直接使用；跨项目文件不可访问。

- `skills/…` 是当前项目内的技能入口，直接用于普通文件工具。例如 `skills/_shared/evidence-rules.md`；`references/…` 改写成 `skills/<技能名>/references/…`。不要拼接绝对路径。
- DOCX 工具的 `path`、`dest` 和 `validate_body.section` 使用相对任务 `work/` 的路径，例如 `body/技术册/实施方案.docx`；`docx_format_rule.evidence_path` 使用 `parse/<文件名>/<文件名>.md`。这些业务参数不加任务绝对路径、任务 ID 或 `work/`。
- `parse_document.file_name`、`docx_source_inject.source` 只传原文件名（含扩展名）。`publish_artifact.draft_path` 使用 `_meta/staging/<草稿名>.json`。
- `docx_image_insert.image` 的知识库图源为 `knowledge/parse/<文件名>/images/<图片名>` 或 `knowledge/files/<原文件名>`，相对全局工作区；本任务图源为 `sources/<原文件名>`，相对当前任务。这些是图片业务工具的参数。普通文件工具查看同一知识库图片时使用 `<全局工作区绝对路径>/knowledge/parse/…`，查看本任务原件时使用 `sources/…`。
- 公司资料位于数据根目录的 `workspace/knowledge/`，写作素材位于 `workspace/materials/`，用户 Word 版式位于 `templates/`。三者跨任务共享；版式查询使用 `list_templates`，公司资料与素材使用对应检索工具。宿主会话和附件由宿主当前配置管理，不从插件数据目录推测其位置。

正文子代理使用当前项目相对路径及分配的章节路径；DOCX 工具仍使用 `body/…` 相对路径。目录阶段由主代理直接填写当前轮返回的目录工作稿路径。

响应文件的册名是业务名称，须逐字保留采购原文；目录片段、正文册目录与整册 Word 共用程序返回的唯一册目录键，清洗或截断后追加原册名摘要，再返回真实路径。册名含斜杠、冒号或超长不构成招标歧义，不登记“落盘命名待裁决”等待澄清项，不要求用户改册名或决定文件系统路径。
