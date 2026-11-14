from .errors import BusinessError, FileDownload, IncomingFile, Response
'任务工作树 API（2026-08-31 重构：out/ → work/）：\n列出 / 读取 / 编辑 work/ 下的 markdown 过程产物 + docx 正文只读视图。\n\n过程文件不是产物（不进索引、无事件）：它是任务级共享、随流水线重跑覆盖的\n活中间态（parse→analysis→outline 的产物）。编辑走「探测 + 用户裁决 + 恢复点\n兜底」——base_hash 乐观探测（409 → 前端拉取最新/保留我的）、写前留恢复点\n（restorepoints/ 保留最近 3 个，与产物一致；）、成功后盖「修订=用户」头标记（模型重跑前的提示线索，见\ntender-analysis/tender-outline SKILL 纪律）。\njson/隐藏文件不进列表（机器格式，面板不是调试器）；parse/ 只读（引用行号的\n证据基准，手改=篡改原文）；.docx（tender-body 正文节/整本合册）只读——面板\n版式预览走 /workbench/raw 取字节（浏览器 docx-preview 本地渲染），文本结构\n视图走 /workbench/docx-view，修订标记的审阅在 Word（abs_path 供前端 reveal 唤起）。\n'
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from pydantic import BaseModel, Field
from .. import artifact_store, db
from ..source_lines import split_source_lines
from ..artifact_store import RESTORE_KEEP
from ..work_paths import resolve_work_path, is_within
from .edit_guard import require_idle
from . import lots
_RESTORE_KEEP = RESTORE_KEEP
_REVISED_RE = re.compile('修订=用户')
_REVISED_FIELD_RE = re.compile('\\s*\\|修订=[^|>]*')

def _require_task(task_id: str) -> None:
    if not db.get_task(task_id):
        raise BusinessError(status_code=404, detail='任务不存在')

def _resolve(task_id: str, path: str) -> Path:
    """把相对路径收进 <task>/work/（resolve 防 ../ 越界）；放行 .md 与 .docx。

    按页面返回的精确业务路径读取，不猜测文件名。
    """
    try:
        target = resolve_work_path(task_id, path)
    except ValueError as error:
        raise BusinessError(status_code=404, detail='工作文件不存在') from error
    if target.suffix not in ('.md', '.docx') or target.name.startswith('.'):
        raise BusinessError(status_code=404, detail='工作文件不存在')
    return target

def _editable(task_id: str, target: Path) -> bool:
    from .lots import metadata
    root = artifact_store.work_dir(task_id)
    return not is_within(target, root / 'parse')

def _preparation_stage(task_id: str, target: Path) -> str | None:
    root = artifact_store.work_dir(task_id) / 'body'
    for name, stage in [('写作指引.md', 'guide'), ('关键事实与承诺.md', 'promises')]:
        file = root / name
        if file.is_file() and target.samefile(file):
            return stage
    return None

def _hash(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8')).hexdigest()

def _restore_dir(target: Path) -> Path:
    """恢复点栈目录（与文件同名同级）。条目 .bak 后缀不匹配 rglob("*.md")：
    既不进 GET /workbench 列表，也不进 run_files「本轮文件」收录口径。"""
    return target.with_name(target.name + '.restorepoints')

def _restore_points(target: Path) -> list[Path]:
    """栈内恢复点按文件名序（时间戳前缀单调递增）。"""
    d = _restore_dir(target)
    if not d.is_dir():
        return []
    return sorted((p for p in d.iterdir() if p.is_file() and p.suffix == '.bak'))

def _push_restore_point(target: Path) -> None:
    """写前留底：当前内容入栈，保留最近 RESTORE_KEEP 个。"""
    if not target.exists():
        return
    d = _restore_dir(target)
    d.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime('%Y%m%d%H%M%S%f')
    (d / f'{ts}.bak').write_text(target.read_text(encoding='utf-8'), encoding='utf-8')
    for old in _restore_points(target)[:-_RESTORE_KEEP]:
        old.unlink()

def _revised(text: str) -> bool:
    return bool(_REVISED_RE.search(text.splitlines()[0] if text else ''))

def _stamp_revised(text: str) -> str:
    """盖「修订=用户」头标记：首行是 HTML 注释则原注释内追加/更新字段；
    否则首行前插一行注释（2026-09-04 起分析产物不再有模型写的头部，
    前插是常态路径；存量带头部的旧文件走注释内追加分支）。"""
    now = datetime.now(timezone.utc).isoformat(timespec='seconds')
    field = f' | 修订=用户 {now}'
    lines = text.splitlines()
    if lines and lines[0].lstrip().startswith('<!--') and lines[0].rstrip().endswith('-->'):
        head = _REVISED_FIELD_RE.sub('', lines[0])
        lines[0] = head.rstrip()[:-2].rstrip() + field + ' -->'
        return '\n'.join(lines) + ('\n' if text.endswith('\n') else '')
    return f'<!-- 工作文件{field} -->\n' + text

def _has_restore(target: Path) -> bool:
    return bool(_restore_points(target))

def _entry(p: Path, root: Path) -> dict:
    rel = p.relative_to(root).as_posix()
    st = p.stat()
    common = {'path': rel, 'abs_path': str(p), 'mtime': datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(timespec='seconds'), 'size': st.st_size}
    if p.suffix == '.docx':
        return {**common, 'revised': False, 'editable': False, 'has_restore': _has_restore(p)}
    text_head = ''
    with p.open(encoding='utf-8', errors='replace') as f:
        text_head = f.readline()
    return {**common, 'revised': bool(_REVISED_RE.search(text_head)), 'editable': not is_within(p.resolve(), root / 'parse'), 'has_restore': _has_restore(p)}

async def list_workbench(task_id: str):
    """列出 work/ 全部 markdown 与 docx（json/隐藏文件排除），扁平相对路径清单。

    work/artifacts/（登记产物包）子树跳过——包内文件（tender.volume 的整本 docx）
    走产物卡通道，不进工作台列表（此前包内无 .md/.docx 所以不漏，文件型产物
    落地后必漏，2026-09-13 补上；与 run_files 的收录口径对齐）。
    """
    _require_task(task_id)
    root = artifact_store.work_dir(task_id)
    entries: list[dict] = []
    if root.is_dir():
        for p in sorted(list(root.rglob('*.md')) + list(root.rglob('*.docx'))):
            if not p.name.startswith('.') and p.is_file():
                if p.relative_to(root).parts[0] == 'artifacts':
                    continue
                entries.append(_entry(p, root))
    return {'files': entries}

def _reject_docx(target: Path, *, writing: bool) -> None:
    """docx 走专用只读通道：md 的 meta/content/写/恢复端点一律明确拒绝（不猜二进制）。"""
    if target.suffix == '.docx':
        hint = '编辑请用 Word（「在文件夹中显示」后双击打开），面板只提供只读视图' if writing else 'docx 的只读文本视图走 GET /workbench/docx-view'
        raise BusinessError(status_code=400, detail=f'docx 是 Word 正文文件（二进制）——{hint}')

async def read_meta(task_id: str, path: str):
    """轻量探测：编辑器轮询外部更新只比哈希，不拉全文。"""
    _require_task(task_id)
    target = _resolve(task_id, path)
    if not target.is_file():
        raise BusinessError(status_code=404, detail='工作文件不存在')
    _reject_docx(target, writing=False)
    text = target.read_bytes().decode('utf-8') if path.startswith('parse/') else target.read_text(encoding='utf-8')
    return {'hash': _hash(text), 'revised': _revised(text), 'editable': _editable(task_id, target), 'has_restore': _has_restore(target)}

async def read_content(task_id: str, path: str, start: int | None=None, end: int | None=None):
    """工作文件全文（md 文本）。可选 start/end（1 基闭区间行号，2026-09-13 内存
    修复批）：行切片形态——溯源卡等「只看几十行上下文」的消费方不再整份拉 MB 级
    解析稿回来 split。两参须成对、start≥1、end≥start（422）；越界向文件实际行数
    clamp；切片时响应附 total_lines（additive）。hash/revised 恒按全文算（与编辑
    保存链路的 base_hash 口径一致）。不传两参行为不变。
    """
    _require_task(task_id)
    target = _resolve(task_id, path)
    if not target.is_file():
        raise BusinessError(status_code=404, detail='工作文件不存在')
    _reject_docx(target, writing=False)
    if (start is None) != (end is None):
        raise BusinessError(status_code=422, detail='start/end 行号须成对提供')
    if start is not None and (start < 1 or end < start):
        raise BusinessError(status_code=422, detail='行号区间无效')
    text = target.read_bytes().decode('utf-8') if path.startswith('parse/') else target.read_text(encoding='utf-8')
    resp = {'content': text, 'hash': _hash(text), 'revised': _revised(text), 'editable': _editable(task_id, target), 'has_restore': _has_restore(target)}
    if path.startswith('analysis/'):
        from .source_evidence import _bindings, digest
        binding=_bindings(task_id).get(path)
        resp['evidence_bindings']=binding['cells'] if binding and binding['hash']==digest(text) else []
    if start is not None:
        lines = split_source_lines(text) if path.startswith('parse/') else text.split('\n')
        total = len(lines)
        if path.startswith('parse/'):
            resp['content'] = '\n'.join(lines[start - 1:min(end, total)])
        else:
            s, e = (min(start, total), min(end, total))
            resp['content'] = '\n'.join(lines[s - 1:e])
        resp['total_lines'] = total
    return resp

async def read_evidence(task_id: str, analysis_path: str, reference_id: str):
    """The popup consumes the exact selection that produced this MD link."""
    from ..config import data_dir
    from .page_flow import file_hash
    from .source_evidence import bound_document, excerpt
    _require_task(task_id)
    parts=analysis_path.split('/')
    if len(parts)!=2 or parts[0]!='analysis' or not parts[1].endswith('.md'):
        raise BusinessError(422,'依据必须关联当前解读文件')
    target=_resolve(task_id,analysis_path)
    if not target.is_file():
        raise BusinessError(404,'解读文件不存在')
    binding=bound_document(task_id,analysis_path,target.read_text())
    if reference_id not in [ref['id'] for cell in binding['cells'] for ref in cell['references']]:
        raise BusinessError(422,'依据不属于当前解读文件')
    sidecar=data_dir()/'evidence-versions'/task_id/(parts[1]+'.json')
    if not sidecar.is_file() or json.loads(sidecar.read_text()).get('analysis_hash')!=file_hash(target):
        raise BusinessError(409,'解读版本已变化，请重新核对')
    result=excerpt(task_id,reference_id,'analysis')
    return result

async def read_docx_view(task_id: str, path: str):
    """docx 正文只读文本视图：段落编号+样式+图片/修订标记+表格概览。

    与模型侧 docx_section_read 是同一份序列化（tools/docx_ops.view_lines）——
    面板不渲染格式：浏览内容结构用本视图，看格式/审修订标记经 abs_path
    reveal 到文件夹后用 Word 打开。不进 dto 契约（与 /workbench/meta 同先例）。
    """
    _require_task(task_id)
    target = _resolve(task_id, path)
    if not target.is_file():
        raise BusinessError(status_code=404, detail='工作文件不存在')
    if target.suffix != '.docx':
        raise BusinessError(status_code=400, detail='本端点只服务 .docx（markdown 用 /workbench/content）')
    from docx import Document
    from ..tools.docx_ops import view_lines
    return {'lines': view_lines(Document(str(target))), 'abs_path': str(target)}
_DOCX_MEDIA_TYPE = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'

async def read_raw(task_id: str, path: str):
    """Download the exact Markdown or DOCX work file; DOCX also feeds local preview."""
    _require_task(task_id)
    target = _resolve(task_id, path)
    if not target.is_file():
        raise BusinessError(status_code=404, detail='工作文件不存在')
    media_type = _DOCX_MEDIA_TYPE if target.suffix == '.docx' else 'text/markdown; charset=utf-8'
    return FileDownload(target, filename=target.name, media_type=media_type)

async def read_review_image(task_id: str, path: str):
    """Serve only raster figures inside this task's review or parsed sources."""
    _require_task(task_id)
    root = artifact_store.work_dir(task_id).resolve()
    try:
        target = resolve_work_path(task_id, path)
    except ValueError as error:
        raise BusinessError(status_code=404, detail='图片不存在') from error
    allowed = (root / 'review', root / 'parse')
    media = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
             '.gif': 'image/gif', '.webp': 'image/webp'}
    if target.suffix.lower() not in media or not target.is_file() or not any(is_within(target.resolve(), folder) for folder in allowed):
        raise BusinessError(status_code=404, detail='图片不存在')
    return FileDownload(target, filename=target.name, media_type=media[target.suffix.lower()])

class WorkbenchWrite(BaseModel):
    task_id: str
    path: str
    content: str
    base_hash: str
    force: bool = False

async def write_content(body: WorkbenchWrite):
    _require_task(body.task_id)
    require_idle(body.task_id)
    target = _resolve(body.task_id, body.path)
    if not target.is_file():
        raise BusinessError(status_code=404, detail='工作文件不存在')
    _reject_docx(target, writing=True)
    if not _editable(body.task_id, target):
        raise BusinessError(status_code=403, detail='解析产物只读（引用行号的证据基准，修改请重新上传解析）')
    current = target.read_text(encoding='utf-8')
    if not body.force and _hash(current) != body.base_hash:
        raise BusinessError(status_code=409, detail='文件已被其他修改更新（可能是模型重跑），请选择拉取最新或保留你的版本')
    stage = _preparation_stage(body.task_id, target)
    if stage:
        from .build_state import validate_preparation
        try:
            validate_preparation(body.task_id, stage, body.content, evidence_hash=body.base_hash)
        except ValueError as error:
            raise BusinessError(422, str(error))
        if stage == 'promises':
            from .build_state import snapshot
            if snapshot(body.task_id)['build_preparation']['guide'] != 'ready':
                raise BusinessError(409, '请先核对并保存当前写作指引，再保存承诺清单')
    # Keep the existing source snapshot when a user edits an already-bound
    # analysis document. Source bytes are still checked when evidence is read;
    # never create a binding for an unbound or externally modified document.
    evidence_sidecar = None
    evidence_version = None
    root = artifact_store.work_dir(body.task_id)
    submitted = body.content
    binding = None
    if target.parent == (root / 'analysis').resolve():
        from .report_markdown import for_task
        submitted = for_task(body.task_id, 'analysis', submitted)
        from .outline_requirements import check_analysis_table
        try:
            check_analysis_table(target.stem, submitted, body.task_id)
        except ValueError as error:
            raise BusinessError(422, str(error)) from error
    if target.parent == (root / 'analysis').resolve():
        from ..config import data_dir
        from .page_flow import file_hash
        import json
        evidence_sidecar = data_dir() / 'evidence-versions' / body.task_id / (target.name + '.json')
        try:
            candidate = json.loads(evidence_sidecar.read_text(encoding='utf-8'))
            if candidate.get('analysis_hash') == file_hash(target) and isinstance(candidate.get('sources'), dict):
                evidence_version = candidate
        except (OSError, ValueError, TypeError):
            pass
    _push_restore_point(target)
    text = _stamp_revised(submitted)
    if target.parent == (root / 'analysis').resolve():
        from .source_evidence import rebind_edit, publish
        binding=rebind_edit(body.task_id,body.path,current,text)
        publish(body.task_id,body.path,text,binding)
        receipt=artifact_store.meta_dir(body.task_id)/'lot-analysis'/(target.stem+'.json')
        if receipt.is_file():
            value=json.loads(receipt.read_text())
            if value.get('file_hash')==_hash(current):
                value['file_hash']=_hash(text)
                artifact_store._atomic_write(receipt,json.dumps(value,ensure_ascii=False))
    elif stage == 'guide':
        from .build_state import save_user_guide
        try:
            save_user_guide(body.task_id, target, current, text)
        except ValueError as error:
            raise BusinessError(422, str(error)) from error
    elif stage == 'promises' and lots.metadata(body.task_id):
        from .lot_inputs import save_user_content
        save_user_content(body.task_id, text, body.base_hash)
    else:
        artifact_store._atomic_write(target, text)
    if evidence_version is not None:
        evidence_version['analysis_hash'] = _hash(text)
        artifact_store._atomic_write(evidence_sidecar, json.dumps(evidence_version, ensure_ascii=False))
    if stage == 'promises':
        from .build_state import record_preparation
        record_preparation(body.task_id, stage, evidence_hash=_hash(text))
    return {'ok': True, 'hash': _hash(text)}
