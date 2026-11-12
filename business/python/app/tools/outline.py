"""Compose and validate the directory in the outline stage."""
from __future__ import annotations

import json
from typing import Annotated

from pydantic import BeforeValidator

from .. import runctx
from ..services.outline_compose import Material, Module, ScorePlacement, Skeleton, Template, compose
from ..services.outline_contract import check


def _decode(value):
    """Some models send an array argument as its JSON text, at times with a stray closing bracket after it."""
    if isinstance(value, str):
        try:
            return json.JSONDecoder().raw_decode(value.strip())[0]
        except json.JSONDecodeError as error:
            raise ValueError(f'参数须为数组；JSON 第 {error.lineno} 行第 {error.colno} 列语法错误') from error
    return value


def _items(model):
    return Annotated[list[model], BeforeValidator(_decode)]


def compose_outline(skeleton: _items(Skeleton), scores: _items(ScorePlacement) = [], materials: _items(Material) = [],
                    modules: _items(Module) = [], templates: _items(Template) = []) -> dict:
    """按原文位置编排本轮目录。skeleton 指出响应文件组成清单所在行，scores 指出各评分编号归入哪个清单条目，materials 补充清单之外原文要求的材料，templates 指出未注明附件号的表样所在行，modules 指出各撰写章节采用哪些素材块作为下级小节。标题、顺序、依据和表样由程序从原文复制。"""
    run = runctx.current_run()
    return compose(run.task_id, run.conversation_id, skeleton, scores, materials, modules, templates)


def check_outline() -> dict:
    """核对当前目录工作稿的结构、直接依据、来源版本和已有目录保护。"""
    try:
        return check(runctx.current_run().task_id)
    except ValueError as error:
        raise ValueError(str(error) + '。请核对本轮目录编排。') from error
