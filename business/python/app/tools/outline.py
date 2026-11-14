"""Compose and validate the directory in the outline stage."""
from __future__ import annotations

import contextvars
import json
import re
from typing import Annotated

from pydantic import BeforeValidator

from .. import runctx
from ..services.outline_compose import ChapterNote, Material, ObligationPlacement, ScorePlacement, compose
from ..services.outline_contract import check, register_deliverables
from ..services.outline_reconciliation import Deliverable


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


def write_source_deliverables(items: _items(Deliverable)) -> dict:
    """补充原文交付项及其归属。传空数组即可登记已核验的成文文件、必交项和原表样，返回全量 O 编号。"""
    run = runctx.current_run()
    _spilled.set(None)
    return {'items': register_deliverables(run.task_id, run.conversation_id, items)}


def compose_outline(scores: _items(ScorePlacement) = [], materials: _items(Material) = [],
                    obligations: _items(ObligationPlacement) = [],
                    notes: _items(ChapterNote) = []) -> dict:
    """程序从格式解读生成原文目录，自动绑定同名同据的台账项及表样。scores 提供评分短标题与业务父章，materials 补业务父章，obligations 为未自动定位的交付项指定完整目录路径，notes 填节点概述。"""
    spilled, run = _spilled.get() or {}, runctx.current_run()
    _spilled.set(None)
    return compose(run.task_id, run.conversation_id, scores or spilled.get('scores', []),
                   materials or spilled.get('materials', []),
                   obligations or spilled.get('obligations', []), notes or spilled.get('notes', []))


def check_outline() -> dict:
    """核对当前目录工作稿的结构、直接依据、来源版本和已有目录保护。"""
    try:
        return check(runctx.current_run().task_id)
    except ValueError as error:
        raise ValueError(str(error) + '。请核对本轮目录编排。') from error
