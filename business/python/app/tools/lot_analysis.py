from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field, ConfigDict
from .. import runctx
from ..services import lot_analysis

Document = Literal['structure','requirements-qualification','requirements-submission','requirements-business','requirements-format','evaluation','disqualification','clarifications']


class LotEvidence(BaseModel):
    model_config=ConfigDict(extra='forbid')
    source:str
    start_line:int=Field(ge=1)
    end_line:int=Field(ge=1)
    quote:str=''
    exclude:list[str]=Field(default_factory=list)
    scope:Literal['common','current']


def _write(document, content_md):
    from ..services import source_evidence
    from ..services.report_markdown import model_markdown, save_analysis
    run=runctx.current_run()
    report = model_markdown(content_md, documents=source_evidence.documents(run.task_id, 'analysis'))
    return save_analysis(run.task_id, run.conversation_id, document, report)


def write_analysis(document: Document, content_md: str) -> dict:
    """保存本轮单包招标解读。content_md 是完整 Markdown，每表最后一列为依据，例如 d1L12 或 d1L12-L15。"""
    from ..services import lots
    run=runctx.current_run()
    if lots.info(run.task_id):raise ValueError('多包子项目请使用write_lot_analysis')
    return _write(document, content_md)


def lot_analysis_context() -> dict:
    """仅多包子项目：取得本包身份及真实来源范围。真正单包不调用。"""
    return lot_analysis.context(runctx.current_run().task_id)


def write_lot_analysis(document: Document, content_md: str) -> dict:
    """保存本轮多包子项目招标解读。标题包含当前包完整名称，content_md 是完整 Markdown，每表最后一列为依据。"""
    run=runctx.current_run();lot_analysis.scope(run.task_id)
    return _write(document, content_md)
