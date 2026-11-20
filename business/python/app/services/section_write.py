"""单节工具先改临时DOCX；来源核验后提交，失败恢复原文件与制作账本。"""
from contextvars import ContextVar
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import re

from .. import artifact_store
from . import build_state, page_flow, source_usage

_active = ContextVar('section_write', default=None)


def destination(path):
    active = _active.get()
    if active is None:
        return path
    target, staged, _, _, _ = active
    if path.resolve() != target:
        raise ValueError('单节写入目标发生变化，未保存')
    return staged


def assets_path(final):
    active = _active.get()
    if active is None:
        return final
    _, staged, assets, root, _ = active
    relative = final.relative_to(root)
    candidate = staged.parent / 'assets' / relative
    assets[final] = candidate
    return candidate


def source_result(event):
    active = _active.get()
    if active is None:
        return False
    active[4].append(event)
    return True


def execute(tid, relative, session, consumed_sources, replace, operation, tool_name):
    from ..tools.docx_ops import _dest_path, _docx_path_lock
    target, relative = _dest_path(tid, relative, must_exist=False)
    with TemporaryDirectory(prefix='.section-write-', dir=artifact_store.work_dir(tid)) as directory:
        staged = Path(directory) / target.name
        with _docx_path_lock(target):
            original = target.read_bytes() if target.is_file() else None
        if original is not None:
            staged.write_bytes(original)
        before_hash = page_flow.file_hash(staged) if staged.is_file() else None
        assets = {}
        events = []
        token = _active.set((target.resolve(), staged, assets, artifact_store.work_dir(tid) / 'body/assets', events))
        try:
            result = operation()
        finally:
            _active.reset(token)
        if not staged.is_file() or page_flow.file_hash(staged) == before_hash or re.match(r'^\[[^\]]*失败\]', str(result)):
            if events:
                from . import source_insertions
                with artifact_store.write_lock(), _docx_path_lock(target):
                    if (target.read_bytes() if target.is_file() else None) != original:
                        raise ValueError('正文已更新，请按当前原稿重新定位')
                    value = build_state.read(tid)
                    source_insertions.apply(tid, relative, value, events)
                    build_state.save(tid, value)
            return result
        if tool_name == 'edit_docx':
            from .section_revalidation import _admission
            if _admission(tid, session, relative):
                # 明确的局部修订可删改技术底稿；生成阶段仍须保全完整章。
                # 只更新既有采用记录，不改证明原件的完整性基线。
                from io import BytesIO
                from docx import Document
                from ..tools.docx_ops import material_receipts, content_receipt, _set_material_usage, _atomic_save
                doc = Document(str(staged))
                receipts = material_receipts(doc)
                if receipts and original is not None:
                    previous_doc = Document(BytesIO(original))
                    previous = content_receipt(previous_doc, list(previous_doc.element.body))
                    actual = content_receipt(doc, list(doc.element.body))
                    removed = set(previous['paragraph_ids']) - set(actual['paragraph_ids'])
                    cleared = set(previous['nonempty_ids']) - set(actual['nonempty_ids'])
                    for receipt in receipts.values():
                        if 'paragraph_ids' not in receipt:
                            continue
                        keep = [pid for pid in receipt['paragraph_ids'] if pid not in removed]
                        if not keep:
                            continue  # 全部删除须重新选材；不抹掉原有不完整问题。
                        receipt['paragraphs'] -= len(receipt['paragraph_ids']) - len(keep)
                        receipt['paragraph_ids'] = keep
                        receipt['nonempty_ids'] = [pid for pid in receipt['nonempty_ids'] if pid not in cleared]
                    _set_material_usage(doc, receipts)
                    _atomic_save(doc, staged)
        # Existing multi-file writes take the same publication-lock -> DOCX-lock order.
        # No shared publication lock is held while the model tool builds/renders its draft.
        with artifact_store.write_lock(), _docx_path_lock(target):
            if (target.read_bytes() if target.is_file() else None) != original:
                raise ValueError('正文已由其他写入更新，本次临时改动未保存；请读取最新文件后重试')
            state_path = artifact_store.work_dir(tid) / 'body/.build-state.json'
            before_state = state_path.read_text() if state_path.is_file() else None
            value = build_state.read(tid)
            if events:
                from . import source_insertions
                source_insertions.apply(tid, relative, value, events)
            source_usage.record_use(tid, value, relative, consumed_sources, replace)
            from .asset_usage import attach_reads
            # Validate prospective dependencies without publishing file or metadata.
            attach_reads(tid, deepcopy(value), relative, session, replace, document_path=staged)
            restore = None
            removed_points = []
            published_assets = []
            word_published = False
            try:
                for final, candidate in assets.items():
                    if final.exists():
                        for part in candidate.iterdir():
                            existing = final / part.name
                            if not existing.is_file() or page_flow.file_hash(existing) != page_flow.file_hash(part):
                                raise ValueError('同版本原件或页图与已保存副本不一致，未提交本次正文')
                    else:
                        final.parent.mkdir(parents=True, exist_ok=True)
                        candidate.replace(final)
                        published_assets.append((final, candidate))
                target.parent.mkdir(parents=True, exist_ok=True)
                staged.replace(target)
                word_published = True
                section = next((s for s in build_state.sections(tid) if s['path'] == relative), None)
                if section:
                    build_state._record_write_locked(tid, section, value, session, replace)
                elif consumed_sources:
                    build_state.save(tid, value)
                if (replace or tool_name == 'docx_source_replace') and original is not None:
                    points = target.with_name(target.name + '.restorepoints')
                    points.mkdir(parents=True, exist_ok=True)
                    restore = points / (datetime.now().strftime('%Y%m%d%H%M%S%f') + '.bak')
                    restore.write_bytes(original)
                    for old in sorted(points.glob('*.bak'))[:-artifact_store.RESTORE_KEEP]:
                        removed_points.append((old, old.read_bytes()))
                        old.unlink()
            except Exception:
                for final, candidate in reversed(published_assets):
                    final.replace(candidate)
                if word_published:
                    if original is None:
                        target.unlink(missing_ok=True)
                    else:
                        staged.write_bytes(original)
                        staged.replace(target)
                if before_state is None:
                    state_path.unlink(missing_ok=True)
                else:
                    artifact_store._atomic_write(state_path, before_state)
                for old, content in removed_points:
                    old.write_bytes(content)
                if restore is not None:
                    restore.unlink(missing_ok=True)
                raise
        return result
