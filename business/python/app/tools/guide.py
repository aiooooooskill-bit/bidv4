"""Plan the writing guide from candidates the program lists."""
from __future__ import annotations

from .. import runctx
from ..services import guide_plan
from .outline import _items


def guide_candidates() -> dict:
    """列出当前各章原表样与选材建议，候选含真实id。推荐名单不代表全部资料；可继续检索并按原始kb_ID/blk_ID采用其他适用资料。"""
    run = runctx.current_run()
    return guide_plan.candidates(run.task_id, run.conversation_id)


def plan_guide(choices: _items(guide_plan.Choice)) -> dict:
    """逐章提交materials最终采用ID原生数组、assessments逐材料精读结论原生对象数组（material/conclusion/reason/evidence）及gap；数组不能编码成字符串。候选不等于采用；不适用/待核实只记assessments，不放materials。公司材料核对当前主体；业务适用性结合本项目原文与原件判断，不局限推荐。未采用填materials=[]并说明gap，制作时加Word批注；部分适用说明未覆盖要求。已有指引只重选已退回章，原招标表样取统一台账。"""
    run = runctx.current_run()
    return guide_plan.plan(run.task_id, run.conversation_id, choices)


def return_guide_material(section: str, material: str, reason: str) -> dict:
    """退回具体章节的已选 kb_/blk_ ID；缺口章节 material 填 —。reason 必填。修改阶段仅限本轮所选章节，由主线程退回重选。Word 预检或原件注入失败应报告错误。"""
    run = runctx.current_run()
    return guide_plan.return_material(run.task_id, run.conversation_id, section, material, reason)
