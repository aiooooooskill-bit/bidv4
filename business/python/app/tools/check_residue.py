"""按需扫描素材中可能存在的旧名称；结果仅作上下文判断提示。"""
from __future__ import annotations
from pathlib import Path
import re
from .. import db, runctx
from ..knowledge.roles import item_meta

def scan_residue(lines: list[str], names: list[str], labels: list[str] | None=None) -> list[str]:
    """逐名扫描行，返回告警文案块（纯函数：check_name_residue 与 validate_body 共用）。

    names 由调用方组装（硬级/弱级分别调用），这里只做行级子串扫描；labels
    逐行给定位（docx 节传 P 段号/T 行号——与 docx_section_read 视图互查），
    缺省 L 行号。
    """
    found: list[str] = []
    for name in names:
        hits: list[str] = []
        for i, ln in enumerate(lines, 1):
            if name in ln:
                ctx = ln.strip()
                loc = labels[i - 1] if labels and i <= len(labels) else f'L{i}'
                hits.append(f"{loc}：{ctx[:60]}{('…' if len(ctx) > 60 else '')}")
        if hits:
            found.append(f'残留「{name}」× {len(hits)} 处：' + '；'.join(hits[:5]))
    return found

def _split_stem(file_name: str) -> list[str]:
    """文件名主干词（≥4 字）——弱级来源（项目名常混通用产品词，可能误报）。"""
    import re
    stem = Path(file_name).stem
    return [p for p in re.split('[\\s（）()\\-_—【】\\[\\]]+', stem) if p]

def check_name_residue(text: str, source_item_id: str | None=None, old_names: list[str] | None=None,
                       current_names: list[str] | None=None) -> str:
    """按需扫描可能来自旧素材的名称，所有命中均为提示，由模型结合上下文判断。

    Args:
        text: 需要核对的正文文本。
        source_item_id: 可选的知识库或素材库来源，用于获取来源名称或文件名线索。
        old_names: 从素材中实际识别出的可能旧名称。
        current_names: 从本项目已确认资料或完整 Markdown 中识别的当前名称；仅精确排除。
    """
    try:
        candidates = [n.strip() for n in old_names or [] if isinstance(n, str) and len(n.strip()) >= 2]
        filename_names = []
        if source_item_id:
            item = db.kb_get_item(source_item_id)
            file_name = None
            if item:
                file_name = item['file_name']
                for code in ('project_name', 'client'):
                    value = item_meta(item, code)
                    if isinstance(value, str) and len(value.strip()) >= 2:
                        candidates.append(value.strip())
            else:
                material = db.mt_get_file(source_item_id)
                if material:
                    file_name = material['file_name']
            if file_name:
                filename_names = [name for name in _split_stem(file_name) if len(name) >= 4]

        protected = {name.strip() for name in current_names or [] if isinstance(name, str) and name.strip()}
        current = runctx.current_run()
        if current and current.task_id:
            from ..services import bidder
            state = bidder.status(current.task_id)
            if state.get('confirmed') and not state.get('stale'):
                snapshot = state.get('snapshot') or {}
                protected.update(value['name'] for key in ('company', 'signer')
                                 if (value := snapshot.get(key) or {}).get('name'))

        def unique(names):
            return list(dict.fromkeys(name for name in names if name not in protected))
        candidates = unique(candidates)
        filename_names = unique(name for name in filename_names if name not in candidates)
        lines = (text or '').splitlines()
        named_hits = scan_residue(lines, candidates)
        filename_hits = scan_residue(lines, filename_names)
        if not candidates and not filename_names:
            return '[旧名检查提示] 没有可供扫描的名称线索；不能据此判断正文不存在旧名称。'
        if not named_hits and not filename_hits:
            return '[旧名检查提示] 当前候选名称未命中；不能据此判断正文不存在其他旧名称。'
        parts = ['[疑似旧名提示] 以下仅为文本匹配，不构成错误或完成门槛；请结合当前项目、案例和引用上下文判断。']
        if named_hits:
            parts.extend(['候选名称：', *named_hits])
        if filename_hits:
            parts.extend(['来源文件名线索：', *filename_hits])
        return '\n'.join(parts)
    except Exception as e:
        return f'[旧名检查提示] 暂时无法完成扫描：{type(e).__name__}: {e}；请结合原文自行判断。'

def re_split_name(stem: str) -> list[str]:
    import re
    return [p for p in re.split('[\\s（）()\\-_—【】\\[\\]]+', stem) if p]
