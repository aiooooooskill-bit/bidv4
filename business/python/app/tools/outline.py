"""Compose and validate the directory in the outline stage."""
from __future__ import annotations

import contextvars
import json
import re
from typing import Annotated

from pydantic import BeforeValidator

from .. import runctx
from ..services.outline_compose import Material, Module, ScorePlacement, Skeleton, Template, adopt, compose
from ..services.outline_contract import check


_spilled = contextvars.ContextVar('outline_spilled_arguments', default=None)


def _decode(value):
    """Some models send an array argument as JSON text, at times with a stray closing bracket
    after it or with the following arguments run into the same text."""
    if not isinstance(value, str):
        return value
    text = value.strip()
    try:
        parsed, end = json.JSONDecoder().raw_decode(text)
    except json.JSONDecodeError as error:
        raise ValueError(f'参数须为数组；JSON 第 {error.lineno} 行第 {error.colno} 列语法错误') from error
    tail = text[end:].strip()
    if not tail or re.fullmatch(r'[\]\}\s]*', tail):
        return parsed
    # `[…], "scores": […]`: the rest of the call was written into this argument.
    for candidate in (text, text.rstrip('}').rstrip(), text.rstrip('}').rstrip().rstrip('}').rstrip()):
        try:
            whole = json.loads('{"_": ' + candidate + '}')
        except json.JSONDecodeError:
            continue
        _spilled.set({key: item for key, item in whole.items() if key != '_'})
        return whole['_']
    raise ValueError('这个参数的数组后面混入了无法识别的内容；每个参数单独传一个数组')


def _items(model):
    return Annotated[list[model], BeforeValidator(_decode)]


def compose_outline(skeleton: _items(Skeleton), scores: _items(ScorePlacement) = [], materials: _items(Material) = [],
                    templates: _items(Template) = []) -> dict:
    """按原文位置编排本轮目录。skeleton 指出响应文件组成清单所在行，scores 指出各评分编号归入哪个清单条目，materials 补充清单之外原文要求的材料，templates 指出未注明附件号的表样所在行。标题、顺序、依据和表样由程序从原文复制。"""
    spilled, run = _spilled.get() or {}, runctx.current_run()
    _spilled.set(None)
    return compose(run.task_id, run.conversation_id, skeleton, scores or spilled.get('scores', []),
                   materials or spilled.get('materials', []), (), templates or spilled.get('templates', []))


def adopt_material_blocks(choices: _items(Module)) -> dict:
    """在已保存的目录编排上，登记各撰写章节从候选素材中采用哪些作为下级小节。choices 取自 compose_outline 返回的 module_candidates。"""
    run = runctx.current_run()
    return adopt(run.task_id, run.conversation_id, choices)


def check_outline() -> dict:
    """核对当前目录工作稿的结构、直接依据、来源版本和已有目录保护。"""
    try:
        return check(runctx.current_run().task_id)
    except ValueError as error:
        raise ValueError(str(error) + '。请核对本轮目录编排。') from error
