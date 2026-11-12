"""写作素材库域（v2 手工构建，2026-09-04）：素材块 = 用户勾选的章节区间集合 + 备注。

与知识库彻底分离：自己的文件（materials/files/）、自己的解析产物
（materials/parse/<文件名（含扩展名）>/md+outline，2026-09-17 起）、自己的块真值
（blocks.json）。流程 = 上传 → 后台解析（纯机械，不做抽取/图片）→ 用户在目录树勾选
→ 建块（多区间）→ 备注。零 LLM——块的价值判断归用户，程序只做机械（行号夹紧/
嵌套区间去重叠/内容切片/检索段落盘）。

块检索段复用 kb_segments（item_id=素材文件 id mt_ 前缀；事实检索按 kb_items
映射过滤天然隔离）。块 id 只在一个 blocks.json 生命周期内稳定，删块=引用失效。
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from pathlib import Path

from .. import db
from .. import config as cfg
from ..parse import convert as parse_convert
from ..parse import outline_with_lines, write_atomic

logger = logging.getLogger(__name__)

# 在跑解析（单飞）：连点/重复触发跳过
_inflight: set[str] = set()

# element_map.json 坐标系版本。v1 = 表格整块折叠坐标（2026-09-10 前的旧产物，
# 表格后行号累计漂移、按行号注入会拷错元素）；v2 = 表格逐行展开、与最终 md
# 对齐。读侧只认 ≥ 此版本——旧版返回 None，注入侧的「补跑解析 + md 漂移比对」
# 路径自动接管（坐标系修复 md 逐字节不变，比对必放行）。
ELEMENT_MAP_VERSION = 2


def mt_files_dir() -> Path:
    return cfg.materials_dir() / "files"


def mt_parse_dir(file_name: str) -> Path:
    """解析产物目录使用完整文件名，不同扩展名分别隔离。"""
    return cfg.materials_dir() / "parse" / file_name


def mt_parse_paths(file_name: str) -> tuple[Path, Path, Path]:
    """(md, outline.json, blocks.json) 三产物路径。"""
    d = mt_parse_dir(file_name)
    return (
        d / f"{file_name}.md",
        d / f"{file_name}.outline.json",
        d / "blocks.json",
    )


def parse_ranges(value: str) -> list[list[int]]:
    result = []
    for part in re.split(r'[、,，]', value):
        match = re.fullmatch(r'L([1-9]\d*)-L?([1-9]\d*)', part.strip())
        if not match or int(match[1]) > int(match[2]):
            raise ValueError('采用范围须为 L起-L止，多个完整章节用顿号分隔')
        result.append([int(match[1]), int(match[2])])
    return result


def chapter_candidates(block):
    """返回授权范围内可按完整标题路径选择的一级、二级章节。"""
    file = db.mt_get_file(block['file_id'])
    if not file or Path(file['file_name']).suffix.lower() != '.docx':
        raise ValueError('技术整章注入需要 DOCX 原件；PDF 使用整件全页引用，缺少适用材料则批注，不能自行另写')
    path = mt_parse_paths(file['file_name'])[0]
    if not path.is_file():
        raise ValueError('素材解析稿不存在，请先完成素材解析')
    text = path.read_text(encoding='utf-8')
    titles = {}
    def visit(nodes, parent=()):
        for node in nodes:
            title = (*parent, node['标题'])
            if node['level'] <= 2:
                titles.setdefault(' / '.join(title), []).append([node['start_line'], node['end_line']])
            visit(node.get('children') or [], title)
    visit(outline_with_lines(text))
    result = {}
    for title, ranges in titles.items():
        for i, (lo, hi) in enumerate(ranges, 1):
            if any(start <= lo and hi <= stop for start, stop in block.get('ranges') or []):
                name = f'章：{title} #{i}' if len(ranges) > 1 else f'章：{title}'
                result[name] = [lo, hi]
    return result


def chapter_ranges(block, value='整章'):
    candidates = chapter_candidates(block)
    if value == '整章' and len(candidates) == 1:
        return list(candidates.values())
    if value in candidates:
        return [candidates[value]]
    allowed = '；'.join(f'{title}（L{lo}-L{hi}）' for title, (lo, hi) in candidates.items())
    raise ValueError('完整章无法唯一定位或不在块授权范围内；可采用：' + (allowed or '无'))


def read_element_map(file_name: str) -> list[list[int]] | None:
    """docx 元素映射（[body 子元素全序索引, 起行, 止行]，最终 md 行号闭区间）。

    仅 docx 原件解析时产出（pdf/txt 无元素可映射）；缺文件、损坏或**版本过旧**
    返回 None，调用方据此决定是否重跑解析补产（run_parse 幂等，md 内容不变）。
    版本护栏见 ELEMENT_MAP_VERSION：坐标系语义变过版，旧版 map 与现行 md 行号
    对不齐（表格后错位），宁可重跑解析也不能直接消费。
    """
    p = mt_parse_dir(file_name) / "element_map.json"
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("version"), int):
        return None
    if data["version"] < ELEMENT_MAP_VERSION:
        return None
    el = data.get("element_lines")
    return el if isinstance(el, list) and el else None


def ensure_dirs() -> None:
    mt_files_dir().mkdir(parents=True, exist_ok=True)



def unique_file_path(file_name: str) -> Path:
    """同名加序号（同 hash 在 API 层已拦截，这里防同异 hash 同名）。"""
    cand = mt_files_dir() / file_name
    if not cand.exists():
        return cand
    stem, ext = Path(file_name).stem, Path(file_name).suffix
    i = 2
    while (mt_files_dir() / f"{stem} ({i}){ext}").exists():
        i += 1
    return mt_files_dir() / f"{stem} ({i}){ext}"


def delete_file_disk(file_name: str) -> None:
    """删文件连带解析产物（目录级，容错）。"""
    src = mt_files_dir() / file_name
    if src.is_file():
        src.unlink(missing_ok=True)
    import shutil

    shutil.rmtree(mt_parse_dir(file_name), ignore_errors=True)


# ---------- 解析（后台，纯机械） ----------

def schedule_parse(fid: str) -> bool:
    try:
        run_parse(fid)
    except Exception as error:
        from ..services.errors import BusinessError
        if isinstance(error, BusinessError):
            raise
        db.mt_update_file(fid,parse_status='failed',error=str(error))
    return True

def run_parse(fid: str) -> dict:
    from ..services.library_files import mutation_lock
    with mutation_lock('mt', fid):
        return _run_parse(fid)


def _run_parse(fid: str) -> dict:
    """解析主体：本地 parse_convert → md + outline 落盘 → ready。无 LLM、无图片。"""
    f = db.mt_get_file(fid)
    if not f:
        return {}
    src = mt_files_dir() / f["file_name"]
    if not src.is_file():
        db.mt_update_file(fid, parse_status="failed", error="原件缺失")
        return db.mt_get_file(fid) or {}
    db.mt_update_file(fid, parse_status="parsing", error=None)
    try:
        result = parse_convert(src)
    except Exception as e:
        db.mt_update_file(fid, parse_status="failed", error=f"解析失败：{e}")
        return db.mt_get_file(fid) or {}
    md_text = result.md
    outline = outline_with_lines(md_text) if md_text else []
    md_path, outline_path, _ = mt_parse_paths(f["file_name"])
    md_path.parent.mkdir(parents=True, exist_ok=True)
    # 重解析前旧 md 行数（块区间沿用旧行号，行数变化=区间漂移，须提示用户复核）
    old_lines = len(md_path.read_text(encoding="utf-8").splitlines()) if md_path.is_file() else None
    if md_text:
        write_atomic(md_path, md_text)
    else:
        md_path.unlink(missing_ok=True)
    write_atomic(outline_path, json.dumps(outline, ensure_ascii=False, indent=2))
    element_lines = (result.info or {}).get("element_lines")
    if element_lines:
        # docx 元素映射（行号区间 → 原件 body 子元素），素材元素级注入的寻址基础
        write_atomic(
            mt_parse_dir(f["file_name"]) / "element_map.json",
            json.dumps({"version": ELEMENT_MAP_VERSION, "file_name": f["file_name"], "element_lines": element_lines}, ensure_ascii=False),
        )
    warnings: list[str] = []
    if not outline:
        warnings.append("未识别到目录结构——无法挑章节（该文件没有可用标题）")
    if md_text and old_lines is not None and len(md_text.splitlines()) != old_lines and read_blocks(fid):
        warnings.append(f"重解析后行号有变化（{old_lines}→{len(md_text.splitlines())} 行），素材块的勾选区间可能错位，请复核")
    db.mt_update_file(
        fid,
        parse_status="ready",
        error="；".join(warnings) or None,
    )
    # 重解析收尾：块索引与检索段跟随新 md 重建（无块时 no-op，上传路径不受影响）
    try:
        _sync_blocks(fid)
        reindex_blocks(fid)
    except Exception as error:
        logger.exception("素材块索引同步异常：%s", fid)
        db.kb_replace_segments(fid, [])
        db.mt_update_file(fid, parse_status="failed", error=f"素材索引更新失败，请重新解析：{error}")
    return db.mt_get_file(fid) or {}


def read_outline(fid: str) -> list[dict]:
    """目录树（勾选界面数据源：全层级带行号 + 节点字数）。

    字数按节点区间实算（剥页锚注释行、与块切片同口径），只增强内存返回，
    不改 outline.json 落盘格式；md 缺失（解析前）时不带 chars。
    """
    f = db.mt_get_file(fid)
    if not f:
        return []
    _, outline_path, _ = mt_parse_paths(f["file_name"])
    if not outline_path.is_file():
        return []
    try:
        data = json.loads(outline_path.read_text(encoding="utf-8"))
    except ValueError:
        return []
    nodes = data if isinstance(data, list) else []
    md_path, _, _ = mt_parse_paths(f["file_name"])
    lines: list[str] | None = None
    if md_path.is_file():
        try:
            lines = md_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            lines = None

    def fill_chars(list_: list[dict]) -> None:
        for n in list_:
            s, e = n.get("start_line"), n.get("end_line")
            if lines is not None and isinstance(s, int) and isinstance(e, int) and 1 <= s <= e:
                chunk = [
                    ln.replace("<!--", "").replace("-->", "").strip()
                    for ln in lines[s - 1 : e]
                ]
                n["chars"] = len("\n".join(ln for ln in chunk if ln))
            fill_chars(n.get("children") or [])

    fill_chars(nodes)
    return nodes


# ---------- 块（真值 blocks.json + 索引 + 检索段） ----------

def read_blocks(fid: str) -> list[dict]:
    f = db.mt_get_file(fid)
    if not f:
        return []
    _, _, blocks_path = mt_parse_paths(f["file_name"])
    if not blocks_path.is_file():
        return []
    try:
        data = json.loads(blocks_path.read_text(encoding="utf-8"))
    except ValueError:
        return []
    blocks = data.get("blocks") if isinstance(data, dict) else data
    if not isinstance(blocks, list):
        return []
    return [b for b in blocks if isinstance(b, dict) and b.get("id")]


def write_blocks(fid: str, blocks: list[dict]) -> None:
    f = db.mt_get_file(fid)
    if not f:
        return
    _, _, blocks_path = mt_parse_paths(f["file_name"])
    write_atomic(blocks_path, json.dumps(
        {"version": 1, "blocks": blocks}, ensure_ascii=False, indent=2,
    ))


def _squash_ranges(raw: list, total_lines: int) -> list[list[int]]:
    """区间机械校验：夹紧到 [1, total]、丢弃无效区间、嵌套/重叠去重（被包含的丢弃）、排序。"""
    cleaned: list[list[int]] = []
    for r in raw:
        if not isinstance(r, (list, tuple)) or len(r) != 2:
            continue
        try:
            s, e = int(r[0]), int(r[1])
        except (TypeError, ValueError):
            continue
        s, e = max(1, s), min(total_lines, e)
        if e < s:
            continue
        if any(s >= cs and e <= ce for cs, ce in cleaned):
            continue  # 被已有区间包含（勾了父子节点）
        cleaned = [(cs, ce) for cs, ce in cleaned if not (cs >= s and ce <= e)]
        cleaned.append((s, e))
    return [list(r) for r in sorted(cleaned)]


def slice_sections(md_path: Path, ranges: list[list[int]]) -> list[dict]:
    """按区间逐节切片（页锚点等注释行剥掉）；[{start, end, text}]，空节丢弃。"""
    if not md_path.is_file():
        return []
    lines = md_path.read_text(encoding="utf-8").splitlines()
    out: list[dict] = []
    for s, e in ranges:
        chunk = [
            ln.replace("<!--", "").replace("-->", "").strip()
            for ln in lines[s - 1 : e]
        ]
        text = "\n".join(ln for ln in chunk if ln)
        if text:
            out.append({"start": s, "end": e, "text": text})
    return out


def _slice(md_path: Path, ranges: list[list[int]]) -> str:
    """按区间拼接块内容（slice_sections 的拼接投影）。"""
    return "\n\n".join(sec["text"] for sec in slice_sections(md_path, ranges))


# 纯图片段的 md 占位行（parse/docx.py 产出；一段多图也只一行）
_IMAGE_PLACEHOLDER = "![](图片)"


def block_image_count(file_name: str, ranges: list) -> int:
    """块区间内图片段数（占位行计数；段内嵌图/一段多图不可见，旧解析无占位恒 0）。"""
    md_path, _, _ = mt_parse_paths(file_name)
    if not md_path.is_file():
        return 0
    try:
        lines = md_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return 0
    n = 0
    for r in ranges or []:
        if not (isinstance(r, (list, tuple)) and len(r) == 2):
            continue
        s, e = max(1, int(r[0])), min(len(lines), int(r[1]))
        n += sum(1 for ln in lines[s - 1 : e] if ln.strip() == _IMAGE_PLACEHOLDER)
    return n


def block_content(bid: str) -> dict | None:
    """块内容（预览用）：分节切片 + chars 实算；块/文件缺失返回 None。"""
    b = db.mt_get_block(bid)
    if not b:
        return None
    f = db.mt_get_file(b["file_id"])
    if not f:
        return None
    md_path, _, _ = mt_parse_paths(f["file_name"])
    sections = slice_sections(md_path, b.get("ranges") or [])
    return {
        "id": b["id"],
        "title": b["title"],
        "chars": sum(len(sec["text"]) for sec in sections),
        "sections": sections,
    }


def search_block_ids(q: str, limit: int = 48) -> set[str]:
    """FTS 检索命中的素材块 id（块的标题+备注+正文都在检索段里）。

    供块列表 ?q= 过滤用；检索失败/无有效关键词回退空集（调用方仍有
    标题/备注本地匹配兜底）。
    """
    from . import fts

    expr = fts.build_match_expr(q)
    if expr is None:
        return set()
    try:
        hits = db.kb_search_segments(expr, limit=limit)
    except Exception:
        logger.exception("素材块 FTS 检索失败：%s", q)
        return set()
    return {
        h["material_id"]
        for h in hits
        if str(h.get("item_id", "")).startswith("mt_") and h.get("material_id")
    }


def reindex_blocks(fid: str) -> None:
    """重建该文件全部块的检索段（标题+备注+内容；复用 kb_segments，item_id=mt id）。"""
    from . import fts

    f = db.mt_get_file(fid)
    if not f:
        return
    md_path, _, _ = mt_parse_paths(f["file_name"])
    segs: list[dict] = []
    for b in read_blocks(fid):
        text = _slice(md_path, b.get("ranges") or [])
        raw = "\n".join(x for x in (b.get("title"), b.get("note"), text) if x)
        if not raw.strip():
            continue
        first_start = (b.get("ranges") or [[None]])[0][0]
        segs.append({
            "section_path": b.get("title"),
            "material_id": b["id"],
            "line_start": first_start,
            "line_end": None,
            "page_start": None,
            "raw": raw,
        })
    db.kb_replace_segments(
        fid,
        [{**s, "body": fts.segment_for_fts(s.pop("raw"))} for s in segs],
    )


def _sync_blocks(fid: str) -> None:
    """blocks.json 真值 → mt_blocks 索引行。"""
    rows = []
    md_path, _, _ = mt_parse_paths((db.mt_get_file(fid) or {}).get("file_name", ""))
    for b in read_blocks(fid):
        chars = len(_slice(md_path, b.get("ranges") or []))
        rows.append({
            "id": b["id"], "title": b.get("title") or "",
            "note": b.get("note") or "",
            "ranges": json.dumps(b.get("ranges") or [], ensure_ascii=False),
            "chars": chars,
        })
    db.mt_replace_blocks(fid, rows)


def create_block(fid: str, title: str, note: str, ranges: list) -> dict | None:
    """建块：区间校验（夹紧/嵌套去重）→ 真值追加 → 索引+检索段同步。"""
    f = db.mt_get_file(fid)
    if not f or f.get("parse_status") != "ready":
        return None
    md_path, _, _ = mt_parse_paths(f["file_name"])
    total = len(md_path.read_text(encoding="utf-8").splitlines()) if md_path.is_file() else 0
    cleaned = _squash_ranges(ranges, total)
    if not cleaned:
        return None
    blocks = read_blocks(fid)
    block = {
        "id": f"blk_{uuid.uuid4().hex[:12]}",
        "title": (title or "").strip()[:120] or "未命名素材块",
        "note": (note or "").strip()[:2000],
        "ranges": cleaned,
    }
    blocks.append(block)
    write_blocks(fid, blocks)
    _sync_blocks(fid)
    reindex_blocks(fid)
    return db.mt_get_block(block["id"])


def update_block(bid: str, title: str | None = None, note: str | None = None) -> dict | None:
    """改标题/备注（真值+索引+检索段同步）。"""
    b = db.mt_get_block(bid)
    if not b:
        return None
    fid = b["file_id"]
    blocks = read_blocks(fid)
    for x in blocks:
        if x.get("id") == bid:
            if title is not None:
                x["title"] = title.strip()[:120] or x["title"]
            if note is not None:
                x["note"] = note.strip()[:2000]
    write_blocks(fid, blocks)
    _sync_blocks(fid)
    reindex_blocks(fid)
    return db.mt_get_block(bid)


def delete_block(bid: str) -> bool:
    b = db.mt_get_block(bid)
    if not b:
        return False
    fid = b["file_id"]
    write_blocks(fid, [x for x in read_blocks(fid) if x.get("id") != bid])
    _sync_blocks(fid)
    reindex_blocks(fid)
    return True


def delete_file(fid: str) -> bool:
    """删文件：库行+块+段+磁盘。"""
    f = db.mt_get_file(fid)
    if not f:
        return False
    db.mt_delete_file(fid)
    delete_file_disk(f["file_name"])
    return True
