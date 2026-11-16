"""Plan the writing guide from candidates the program lists."""
from __future__ import annotations

from .. import runctx
from ..services import guide_plan
from .outline import _items


def guide_candidates() -> dict:
    """列出当前各正文章节的选材情况：程序已按目录确定的章节，以及需要取舍的章节和它们在公司资料库、写作素材库中的候选。"""
    run = runctx.current_run()
    return guide_plan.candidates(run.task_id, run.conversation_id)


def plan_guide(choices: _items(guide_plan.Choice)) -> dict:
    """只提交采用的候选，未选的章节登记缺口。已有指引时只接受已退回章节的重选。用途、依据、范围、年度和缺口由程序填写。"""
    run = runctx.current_run()
    return guide_plan.plan(run.task_id, run.conversation_id, choices)


def return_guide_material(section: str, material: str, reason: str) -> dict:
    """退回具体章节的已选 kb_/blk_ ID；缺口章节 material 填 —。reason 必填。修改阶段仅限本轮所选章节，由主线程退回重选。Word 预检或原件注入失败应报告错误。"""
    run = runctx.current_run()
    return guide_plan.return_material(run.task_id, run.conversation_id, section, material, reason)
