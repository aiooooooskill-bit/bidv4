"""Compose and validate the directory in the outline stage."""
from __future__ import annotations

import contextvars
import json
import re
from typing import Annotated

from pydantic import BeforeValidator

from .. import runctx
from ..services.outline_compose import ChapterNote, Material, ObligationPlacement, ScorePlacement, compose
from ..services.outline_contract import check, register_deliverables, deliverable_changes
from ..services.outline_reconciliation import Deliverable, SourceNode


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


def write_source_deliverables(items: _items(Deliverable), structure: _items(SourceNode)) -> dict:
    """同一次登记原文明示目录路径structure及完整交付材料items，返回O编号。两个参数都用原生数组；重新登记均须提交完整清单。structure只记原文规定的文件和目录完整路径及依据，按原文顺序；没有明示目录时仅登记实际文件，无明确成文文件可填[]，不从Markdown推断骨架。items展开材料分组，分别登记独立证照、案例、原表样，不把子材料藏在概述。evidence和template均只填行号引用数组；证明要求段不是表样。原文未定位仅提示，不以业务判断拒收。"""
    run = runctx.current_run()
    _spilled.set(None)
    from ..services import lot_analysis, outline_reconciliation
    rows = register_deliverables(run.task_id, run.conversation_id, items, structure)
    return {'items': outline_reconciliation.source_context(rows, lot_analysis.sources(run.task_id)),
            'changes': deliverable_changes(run.task_id),
            'source_outline': structure}


def compose_outline(scores: _items(ScorePlacement) = [], materials: _items(Material) = [],
                    obligations: _items(ObligationPlacement) = [],
                    notes: _items(ChapterNote) = []) -> dict:
    """保存目录编排，参数用原生数组。模型决定完整标题、归属与融合；程序保留括号和冒号内容。materials按父项先于子项明确创建全部新增节点；obligations只绑定已创建节点，找不到不自动补章；所有交付项含整册均明确绑定。scores.under与materials.under均填从册名起的完整路径数组。source_path仅用于模型明确的移动/融合，同源或近似标题不自动合并。无骨架时在“响应文件”下创建节点。unplaced是关联待处理，不是缺材料。"""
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
