"""Validate the actual single-volume directory draft before publication."""
from .. import runctx
from ..services.outline_contract import check


def check_outline() -> dict:
    """核对当前目录工作稿的结构、直接依据、来源版本和已有目录保护。"""
    try:
        return check(runctx.current_run().task_id)
    except ValueError as error:
        raise ValueError(str(error) + '；请修正当前目录工作稿后重新检查。') from error
