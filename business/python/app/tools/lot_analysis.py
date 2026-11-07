from typing import Literal
from pydantic import BaseModel, Field, ConfigDict
from .. import runctx
from ..services import lot_analysis


class LotEvidence(BaseModel):
    model_config=ConfigDict(extra='forbid')
    source:str
    start_line:int=Field(ge=1)
    end_line:int=Field(ge=1)
    quote:str=''
    exclude:list[str]=Field(default_factory=list)
    scope:Literal['common','current']


def write_analysis(document: Literal['structure','requirements-qualification','requirements-submission','requirements-business','requirements-format','evaluation','disqualification','clarifications'], content_md:str) -> dict:
    """单包或选包前结构识别：先select_evidence，再提交完整content_md（Markdown文本）。保留原有业务表和表后说明。每表最后一列名为依据，只填成功返回的完整id，多处以中文分号分隔；其他列按实际主题完整组织。程序将id换为完整真实文件名与行号，id不保存到最终MD。无条目保留空表。多包子项目用write_lot_analysis。"""
    from ..services import lots
    from ..services.report_markdown import save_analysis,model_markdown
    run=runctx.current_run()
    if lots.info(run.task_id):raise ValueError('多包子项目请使用write_lot_analysis')
    return save_analysis(run.task_id,run.conversation_id,document,model_markdown(content_md))


def lot_analysis_context() -> dict:
    """仅多包子项目：取得本包身份及真实来源范围。真正单包不调用。"""
    return lot_analysis.context(runctx.current_run().task_id)


def write_lot_analysis(document: Literal['structure','requirements-qualification','requirements-submission','requirements-business','requirements-format','evaluation','disqualification','clarifications'], content_md:str) -> dict:
    """仅多包：先select_evidence选择共用/本包条款，再提交完整content_md（Markdown文本）。标题包含本包完整名称。每个业务表最后一列名为依据，只填成功返回的完整id，多处以中文分号分隔；其他列完整保留全部主体、条件、材料和后果。全部表格在前、文字说明在后；id由程序替换为真实文件名和行号，不保存到最终MD。无条目保留空表。不普通write/edit。"""
    from ..services.report_markdown import save_analysis,model_markdown
    run=runctx.current_run();lot_analysis.scope(run.task_id)
    return save_analysis(run.task_id,run.conversation_id,document,model_markdown(content_md))
