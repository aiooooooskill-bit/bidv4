"""Submit and validate the directory in the outline stage."""
from __future__ import annotations

from .. import runctx
from ..services import format_compilation
from ..services.outline_contract import check, submit


def write_outline_compilation(compilation: format_compilation.CompilationArgument) -> dict:
    """提交本轮目录的文件、章节、材料、评分及原文引用。程序生成编号并核对目录结构。"""
    run = runctx.current_run()
    return submit(run.task_id, run.conversation_id, compilation)


def check_outline() -> dict:
    """核对当前目录工作稿的结构、直接依据、来源版本和已有目录保护。"""
    try:
        return check(runctx.current_run().task_id)
    except ValueError as error:
        raise ValueError(str(error) + '。请核对本轮目录编排。') from error
