from typing import Literal
from pydantic import BaseModel, Field, ConfigDict
from .. import runctx
from ..services import lot_inputs
from .lot_analysis import LotEvidence


class LotInputField(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str = Field(description='本任务内事实id；原生提问questions.id须逐字采用此id')
    label: str = Field(min_length=1, description='本次原文/模板所需的具体事项；不使用通用固定字段表')
    sections: list[str] = Field(min_length=1, description='当前实际章节body路径')
    slot_ids: list[str] = Field(description='覆盖lot_input_context返回的实际模板slot；同一事实可合并多个slot')
    required: bool = Field(description='本次编写必需且不能留空的实际事实；依据本项目原文，不按通用材料名预设')
    origin: Literal['input', 'bidder', 'source', 'format', 'derived']
    rule: str = Field(default='', description='origin=derived时说明实际模板空位如何由已确认事实或成稿生成；条件不适用须说明判断条件，不得当成已确认事实')
    depends_on: list[str] = Field(default_factory=list, description='origin=derived时依赖的本清单事实id或实际body路径；缺失的报价、资质、人员事实仍须登记input，不能用生成规则代替')
    snapshot_path: str = Field(default='', description='origin=bidder时已确认快照的实际字段路径，例如company.name；其他来源留空')
    evidence: LotEvidence | None = Field(default=None, description='origin=source时实际逐字原文，不能把采购要求、限价当我方报价或已确认事实')


def lot_input_context() -> dict:
    """仅多包子项目：先完成写作指引，再读取实际目录、模板空位与已确认主体。当前登记完整时返回状态和pending问题；依据变化时返回新basis，重新登记并核对此前用户值。按pending原生提问后停轮。逐章覆盖实际模板字段，不预设报价、税率等业务参数。"""
    tid = runctx.current_run().task_id
    current = lot_inputs.status(tid)
    return current if current.get('complete') else lot_inputs.context(tid)


def plan_lot_inputs(basis: str, fields: list[LotInputField], section_decisions: dict[str, str]) -> dict:
    """仅多包子项目：正文前按实际章节逐批追加登记输入计划。basis逐字复制lot_input_context的64位值。fields、sections、slot_ids是原生数组，section_decisions是原生对象。只追加registered中尚未登记的章节/slot。工具返回remaining时继续原生登记，完整覆盖所有章节与slot后才开放提问。所有slot最终恰好覆盖一次；同一事实/规则可合并多个slot。用户缺失事实为input，已确认主体为bidder，真实原文为source，纯排版无标签为format，成稿序号/页码/基于真实事实的响应说明为derived（需rule及depends_on，不能冒充已确认事实）。无模板的缺失承诺也登记input。section_decisions包括所有body路径（含无slot章节）。工具直接生成关键事实与承诺；pending以其id集中原生提问，页面答复由程序落盘。"""
    result = lot_inputs.plan(runctx.current_run().task_id, basis, [LotInputField.model_validate(f).model_dump() for f in fields], section_decisions)
    if result['ok']:
        from ..services.build_state import record_preparation
        record_preparation(runctx.current_run().task_id, 'promises')
    return result
