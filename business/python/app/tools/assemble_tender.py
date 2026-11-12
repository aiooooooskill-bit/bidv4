"""Parse and publish a directly cited Markdown directory."""
import json
import re
from pydantic import ValidationError
from .. import publish, runctx
from ..artifact_store import work_dir
from . import body_contract
from ..markdown import headings, sections, iter_tables, list_items, parse_markdown
CONTRACT_KEY = 'tender.directory/tender-response-docs@1'

def _md_to_tree(md: str, *, source: str | None = None) -> list[dict]:
    """无序列表语法树 → 目录树；有序列表不符合目录业务契约。"""
    root = []
    stack = [(-1, root)]
    for item in list_items(md, source=source):
        if item.ordered:
            continue
        node = {'目录名称': item.text, 'level': item.depth, 'children': []}
        while stack[-1][0] >= item.depth:
            stack.pop()
        stack[-1][1].append(node)
        stack.append((item.depth, node['children']))
    _assign_levels(root, 1)
    return root


def _assign_levels(nodes: list[dict], base: int) -> list[dict]:
    for n in nodes:
        n['level'] = base
        _assign_levels(n.get('children', []), base + 1)
    return nodes


def _tree_skipped_lines(dir_md: str) -> list[str]:
    """实际解析进目录的列表项之外的非空原文，供丢节点警告使用。"""
    used = {line for item in list_items(dir_md)
            for line in range(item.line, item.end_line + 1)}
    used.update(line for token in parse_markdown(dir_md)
                if token.type == 'hr' and token.level == 0 and token.map
                for line in range(token.map[0] + 1, token.map[1] + 1))
    return [text.strip() for line, text in enumerate(dir_md.splitlines(), 1)
            if text.strip() and line not in used]


def _extract_section(body: str, name: str) -> str:
    return next((text for heading, text in sections(body, 2) if heading.title == name), '')


def _before_section(body: str, name: str) -> str:
    end = next((h.line - 1 for h in headings(body) if h.level == 2 and h.title == name), None)
    return '\n'.join(body.splitlines()[:end])


def _parse_meta(md: str) -> dict[str, str]:
    """项目信息按列表或标准 Markdown 表格读取。"""
    meta = {}
    content = _extract_section(md, '项目信息')
    for item in list_items(content, source=md):
        if item.ordered:
            continue
        m = re.fullmatch(r'(.+?)[：:]\s*(.+)', item.text)
        if m:
            meta[m.group(1).strip()] = m.group(2).strip()
    for _, header, rows in iter_tables(content, source=md):
        if len(header) != 2:
            continue
        for _, cells in rows:
            if cells[0]:
                meta[cells[0]] = cells[1]
    return meta


def assemble_tender() -> str:
    """发布当前经过直接依据、版本与目录结构检查的目录。"""
    try:
        ctx = runctx.current_run()
        task_id = ctx.task_id if ctx else None
        if not task_id:
            return '[组装失败] 缺少任务上下文'
        from ..services.outline_contract import _load, _validated, record_publication
        from ..services.outline_requirements import compilation_rows, delivery_checklist, scaffold
        from ..services.source_evidence import active
        out_root = work_dir(task_id)
        value = _load(task_id)
        record = active(task_id, ctx.conversation_id, kinds=('outline',))
        if record['action_id'] != value['action_id'] or not value.get('compilation'):
            return '[组装失败] 请先提交本轮目录编排'
        rows = compilation_rows(task_id, value['compilation'])
        docs = _validated(task_id, value, rows=rows)
        draft = scaffold(rows)
        _, previous, _ = body_contract.load_directory(task_id)
        content = {'response_documents': docs, 'delivery_checklist': delivery_checklist(rows),
                   'meta': previous.get('meta', {}) if isinstance(previous, dict) else _parse_meta(draft)}
        if isinstance(previous, dict):
            content.update({k: previous[k] for k in ('numbering', 'page_target') if k in previous})
        options_path = out_root/'outline/.generation-options.json'
        if options_path.is_file():
            options = json.loads(options_path.read_text())
            content.update({k: options[k] for k in ('numbering', 'page_target')})
        manifest = publish.publish_artifact(CONTRACT_KEY, content, display_name=None,
            source={'skill':'tender-outline', 'thread_id':ctx.conversation_id, 'run_id':ctx.run_id},
            task_id=task_id, conversation_id=ctx.conversation_id)
        record_publication(task_id, value, draft)
        options_path.unlink(missing_ok=True)
        return '[组装发布成功] 投标目录（' + manifest['artifact_id'] + '）：目录已发布，后续按当前成果读取。'
    except (publish.PublishError, ValidationError, ValueError, OSError) as error:
        return f'[组装失败] {error}'
