"""Plan the writing guide from candidates the program lists."""
from __future__ import annotations

from .. import runctx
from ..services import guide_plan
from .outline import _items


def guide_candidates() -> dict:
    """列出当前各正文章节的选材情况：程序已按目录确定的章节，以及需要取舍的章节和它们在公司资料库、写作素材库中的候选。"""
    return guide_plan.candidates(runctx.current_run().task_id)


def plan_guide(choices: _items(guide_plan.Choice)) -> dict:
    """按各章节采用的候选生成并保存写作指引。choices 只填 guide_candidates 中列有 candidates 的章节；用途、依据、范围、年度和缺口由程序填写。"""
    run = runctx.current_run()
    return guide_plan.plan(run.task_id, run.conversation_id, choices)
