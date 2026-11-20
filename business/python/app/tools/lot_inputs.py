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
    required: bool = Field(description='招标是否要求该项；待补即使必需也可留空加Word批注，不等于强制询问')
    origin: Literal['input', 'bidder', 'source', 'asset', 'response', 'deferred', 'format', 'derived'] = Field(description='input仅用于授权范围外仍需用户决定的事项；asset为匹配公司资料事实；response为按原文默认承诺/无偏离；deferred为留空批注待补；其余为主体、原文、排版和生成规则')
    value: str = Field(default='', description='asset填写已精读资料支持的值；response填写按原文默认响应；deferred留空。不编造人员或原文未明确的承诺参数')
    asset_id: str = Field(default='', description='origin=asset时当前主体实际匹配并精读的kb_ID')
    comment: str = Field(default='', description='对应各sections的真实Word批注提醒。人员匹配成功也提醒核对实际投入；response提醒履约/偏离核对；deferred说明具体缺项。不将这类事项登记input')
    rule: str = Field(default='', description='origin=derived时说明实际模板空位如何由已确认事实或成稿生成；条件不适用须说明判断条件，不得当成已确认事实')
    depends_on: list[str] = Field(default_factory=list, description='origin=derived时依赖的本清单真实事实id或实际body路径；人员未匹配等真实缺口用deferred，默认承诺和无偏离用response，不能编造企业能力')
    snapshot_path: str = Field(default='', description='origin=bidder时已确认快照的实际字段路径，例如company.name；其他来源留空')
    evidence: LotEvidence | None = Field(default=None, description='origin=source时实际逐字原文，不能把采购要求、限价当我方报价或已确认事实')


def lot_input_context() -> dict:
    """仅多包子项目：先完成写作指引，再读取实际目录、模板空位与已确认主体。当前登记完整时返回状态和pending问题；依据变化时返回新basis，重新登记并核对此前用户值。按pending原生提问后停轮。逐章覆盖实际模板字段，不预设报价、税率等业务参数。"""
    tid = runctx.current_run().task_id
    current = lot_inputs.status(tid)
    return current if current.get('complete') else lot_inputs.context(tid)


def plan_lot_inputs(basis: str, fields: list[LotInputField], section_decisions: dict[str, str]) -> dict:
    """多包正文前逐章登记，basis照抄当前64位值，数组/对象用原生参数。所有sections与slots最终覆盖且不重复；定向纠错可更新同id机器项，真实用户值保留。人员匹配到用asset并填asset_id/value/comment，未匹配用deferred留空加批注；原文明示服务承诺和偏离用response填value/evidence/comment，默认承诺、无偏离和全部响应；未知承诺参数用deferred。上述事项不登记input、不弹窗、不因required待补阻断。只有授权范围外决策用input；其他来源为bidder/source/format/derived。Word批注待办随清单交正文写手。"""
    result = lot_inputs.plan(runctx.current_run().task_id, basis, [LotInputField.model_validate(f).model_dump() for f in fields], section_decisions)
    if result['ok']:
        from ..services.build_state import record_preparation
        record_preparation(runctx.current_run().task_id, 'promises')
    return result
