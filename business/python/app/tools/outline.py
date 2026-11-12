"""Compose and validate the directory in the outline stage."""
from __future__ import annotations

from .. import runctx
from ..services.outline_compose import Material, ScorePlacement, Skeleton, compose
from ..services.outline_contract import check


def compose_outline(skeleton: list[Skeleton], scores: list[ScorePlacement] = [], materials: list[Material] = []) -> dict:
    """按原文位置编排本轮目录。skeleton 指出响应文件组成清单所在行，scores 指出各评分编号归入哪个清单条目，materials 补充清单之外原文要求的材料。标题、顺序、依据和表样由程序从原文复制。"""
    run = runctx.current_run()
    return compose(run.task_id, run.conversation_id, skeleton, scores, materials)


def check_outline() -> dict:
    """核对当前目录工作稿的结构、直接依据、来源版本和已有目录保护。"""
    try:
        return check(runctx.current_run().task_id)
    except ValueError as error:
        raise ValueError(str(error) + '。请核对本轮目录编排。') from error
