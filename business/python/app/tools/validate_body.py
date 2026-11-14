"""逐章选材、实际采用完整性、单节 DOCX 和全局节间重复检查。"""
from __future__ import annotations
import re
from pathlib import Path
from ..work_paths import normalize_work_path, resolve_work_path
from docx.oxml.ns import qn
from .. import db, runctx
from ..artifact_store import work_dir
from ..knowledge import materials_lib
from . import body_contract
from .check_residue import re_split_name, scan_residue
from .docx_ops import material_usage, _accepted_text, _heading_style_ids, section_comments_labeled, section_lines_labeled, section_text_lines
from ..markdown import markdown_text
_PLACEHOLDER_MARKS = body_contract.PLACEHOLDER_MARKS
_OVERLAP_HINT = 0.1
_DUP_RATIO = 0.5
_SHINGLE = 10
_MD_HEADING_RE = re.compile('^\\s{0,3}#{1,6}\\s')
_MD_TABLE_ROW_RE = re.compile('^\\|.*\\|\\s*$')

def _normalize(text: str) -> str:
    """以成熟解析器取 Markdown 语义文本，再消除空白及 DOCX 拼格分隔符。

    素材的标题、表格、强调、链接与纯文本终稿按同一内容口径比对。
    """
    # 同时支持素材 Markdown 和 DOCX 纯文本；表格管线是 DOCX 拼格格式。
    return re.sub(r'\s+', '', markdown_text(text).replace('|', ''))


def _shingles(text: str) -> set[str]:
    return {text[i:i + _SHINGLE] for i in range(max(0, len(text) - _SHINGLE + 1))}

def _overlap_ratio(section_text: str, block_text: str) -> float | None:
    """块 shingle 在正文中的出现比例（None=块太短，比率无意义）。"""
    bs = _shingles(_normalize(block_text))
    if len(bs) < 5:
        return None
    return len(bs & _shingles(_normalize(section_text))) / len(bs)

def _parse_id_ranges(tail: str) -> list[list[int]] | None:
    """block_ids 后缀区间「L133-L318,L400-L450」→ [[s,e],…]；空/解析失败返回
    None（回落整块——校验侧宽松，授权围栏在注入工具侧硬拦）。"""
    out: list[list[int]] = []
    for seg in re.split('[，,、]', (tail or '').strip()):
        seg = seg.strip()
        if not seg:
            continue
        a, _, b = seg.partition('-')
        try:
            lo, hi = (int(a.strip().lstrip('Ll')), int(b.strip().lstrip('Ll')))
        except ValueError:
            return None
        if lo > hi:
            lo, hi = (hi, lo)
        out.append([lo, hi])
    return out or None

def _block_text(bid: str) -> tuple[dict | None, str]:
    """按块 id 取块行与切片全文（块失效返回 (None, "")）。

    bid 支持「blk_xxx:L133-L318」后缀写法（2026-09-15 注入粒度自选批）：写手
    只注入了块内区间时，使用率按该子区间算——整块算会把子区间注入误报
    「未实质使用」；后缀解析失败回落整块。"""
    base, sep, tail = bid.partition(':')
    sub = _parse_id_ranges(tail) if sep else None
    b = db.mt_get_block(base)
    if not b:
        return (None, '')
    f = db.mt_get_file(b['file_id'])
    if not f:
        return (b, '')
    md_path, _, _ = materials_lib.mt_parse_paths(f['file_name'])
    return (b, materials_lib._slice(md_path, sub or (b.get('ranges') or [])))

def _residue_names(block_ids: list[str]) -> list[str]:
    """选用素材块所在文件名的主干词（≥4 字）——旧项目名最常见的藏身处。
    容 blk 后缀写法（取「:」前的裸 id）。"""
    names: list[str] = []
    seen: set[str] = set()
    for bid in block_ids:
        b = db.mt_get_block(bid.partition(':')[0])
        if not b:
            continue
        f = db.mt_get_file(b['file_id'])
        if not f:
            continue
        for part in re_split_name(Path(f['file_name']).stem):
            if len(part) >= 4 and part not in seen:
                seen.add(part)
                names.append(part)
    return names

def _validate_guide(content_text: str, task_id: str) -> tuple[list[str], list[str], list[str]]:
    from ..services.build_state import guide_reference_issues
    return (guide_reference_issues(task_id, content_text), [], ['已核对逐章覆盖、用途、材料、完整范围及年度；业务适用性仍须结合原文判断'])


def _validate_section(lines: list[str], block_ids: list[str] | None, labels: list[str] | None=None) -> tuple[list[str], list[str], list[str]]:
    issues: list[str] = []
    warnings: list[str] = []
    notes: list[str] = []
    if not any((ln.strip() for ln in lines)):
        hint = '缺料用 docx_comment_add 加批注记待办'
        return ([f'正文为空——每节须有实质内容（{hint}），不得留空文件'], warnings, notes)
    for i, ln in enumerate(lines, 1):
        if any((mark in ln for mark in _PLACEHOLDER_MARKS)):
            loc = labels[i - 1] if labels and i <= len(labels) else f'P{i}'
            snippet = ln.strip()[:30]
            issues.append(f'{loc}：正文含内联占位「{snippet}」——占位文字会随交付稿出去，删除该文字、改用 docx_comment_add 加批注记待办（缺料/待澄清/待核验都落批注，不落正文）')
    for i, ln in enumerate(lines, 1):
        loc = labels[i - 1] if labels and i <= len(labels) else f'P{i}'
        if _MD_HEADING_RE.match(ln):
            issues.append(f'{loc}：行首 markdown 标题残字「{ln.strip()[:24]}」——docx 通道不解析 #，层级用 Heading 样式（建节后 edit_docx 的 insert_after 带 style）')
        elif '**' in ln:
            issues.append(f'{loc}：正文含「**」加粗残字——docx 通道不解析 markdown，星号会原样印进交付稿；删除星号用普通文本')
        elif not loc.startswith('T') and _MD_TABLE_ROW_RE.match(ln.strip()):
            issues.append(f'{loc}：整行为竖线拼的 markdown 表格残字——表格用建节 markdown 表格或 docx_diagram_insert 生成，不在正文写竖线表')
        elif '`' in ln:
            warnings.append(f'{loc}：正文含反引号——确认不是 markdown 代码残字（代码类内容用普通文字描述）')
    if block_ids is None:
        notes.append('未传 block_ids——旧名残留与素材使用率检查跳过（使用计划里选了哪些块就传哪些）')
        return (issues, warnings, notes)
    for hit in scan_residue(lines, _residue_names(block_ids), labels=labels):
        warnings.append(f'疑似残留（来自素材文件名，可能为通用术语）：{hit}——结合上下文核对，不作为完成门槛')
    for bid in dict.fromkeys(block_ids):
        b, text = _block_text(bid)
        if b is None:
            issues.append(f'素材块 {bid} 失效（块已删除）——重检索换块后重写本节或更新使用计划')
            continue
        if not text:
            warnings.append(f"素材块「{b.get('title') or bid}」取不到内容（解析产物缺失）——跳过重叠率")
            continue
        ratio = _overlap_ratio('\n'.join(lines), text)
        if ratio is None:
            continue
        if ratio < _OVERLAP_HINT:
            warnings.append(f"素材块「{b.get('title') or bid}」重叠率 {ratio:.0%}——未实质使用素材（素材修订=先把选用的区间贴进底稿再改写适配，不是看着参考另写一篇；只注入了块内区间时 block_ids 写 blk_…:L起-L止 按区间算）")
    return (issues, warnings, notes)

def _section_dup_warnings(body_dir: Path, sections: list[Path], finals: list[str]) -> list[str]:
    """节间两两查重：同一素材块进多节、或一节原文照搬另一节（2026-09-08 实测：
    同一 625 段素材块全文进了「总体建设方案」与「系统集成方案」两节）。
    重叠率 = 归一化 shingle 交集 / 较小方；短节（<5 shingle，承诺行级别）跳过；
    提示不是门禁——收尾前逐对裁决（拆块或改写）。"""
    sigs: list[tuple[str, set[str]]] = []
    for q, text in zip(sections, finals, strict=True):
        sh = _shingles(_normalize(text))
        if len(sh) < 5:
            continue
        sigs.append((q.relative_to(body_dir).with_suffix('').as_posix(), sh))
    warns: list[str] = []
    for i in range(len(sigs)):
        for j in range(i + 1, len(sigs)):
            (na, sa), (nb, sb) = (sigs[i], sigs[j])
            ratio = len(sa & sb) / min(len(sa), len(sb))
            if ratio >= _DUP_RATIO:
                warns.append(f'节间疑似重复：「{na}」与「{nb}」内容重叠约 {ratio:.0%}——同一素材进多节或原文照搬；对照写作指引素材列，拆块或改写')
    return warns

def body_global_checks(body_dir: Path, files: list[Path] | None = None, check_promises: bool = True) -> dict:
    """全局收尾比对：承诺清单的每个值是否落进了正文（单向：清单→正文）+ 节间查重。

    匹配 = 去空白归一化后的子串（「90 天」↔「90天」视为一致）；未在任何正文节
    出现的值点名提示（该节未写或值被改写，核对后补落正文或修正清单）。节间查重
    独立于承诺清单（清单缺失/格式不对也照跑——两节大面积重叠才是它要抓的事）。
    全部为提示级——提示不是门禁；反向「正文出现与清单不一致的值」属语义审阅，
    不在此判。
    """
    sections = files if files is not None else [q for q in sorted(body_dir.rglob('*.docx')) if not (q.parent == body_dir and q.name.startswith(body_contract.VOLUME_PREFIX))]
    sections = [q for q in sections if not body_contract.is_pricing(q.stem)]
    if not sections:
        return {'summary': '[校验通过] body 全局：暂无正文节——跳过承诺比对', 'warnings': [], 'notes': []}

    def _final_text(q: Path) -> str:
        from ..parse.docx_text import load_text_document
        return '\n'.join(section_text_lines(load_text_document(q)[0]))
    finals: list[str] = []
    broken: list[str] = []
    readable: list[Path] = []
    for q in sections:
        try:
            finals.append(_final_text(q))
            readable.append(q)
        except Exception:
            broken.append(f'{q.parent.name}/{q.name}')
    if broken and (not finals):
        return {'summary': '[校验失败] body 全局：正文节全部损坏', 'warnings': ['正文节全部损坏（' + '、'.join(broken) + '）——删除重建或人工核查'], 'notes': []}
    sections = readable
    dup_warns = _section_dup_warnings(body_dir, sections, finals)
    skip_note: str | None = None
    promise_summary = ''
    warn_lines: list[str] = []
    promise_path = body_dir / body_contract.PROMISE_NAME
    if not check_promises:
        skip_note = '承诺清单未就绪或已过期，未进行当前承诺比对'
    elif not promise_path.is_file():
        skip_note = '无关键事实与承诺清单，未进行承诺比对'
    else:
        skip_note = '承诺文档由模型读取，本次程序未进行逐项语义比对'
    warn_lines.extend(dup_warns)
    if broken:
        warn_lines.append('损坏节（无法按终稿视角读取，已跳过、未参与比对/查重）：' + '、'.join(broken) + '——删除重建或人工核查')
    head = f'[校验通过] body 全局：{len(sections)} 节正文{promise_summary}' if skip_note is None else f'[校验通过] body 全局：{skip_note}'
    if dup_warns:
        head += f'，节间查重 {len(dup_warns)} 对疑似重复'
    return {'summary': head, 'warnings': warn_lines, 'notes': [skip_note] if skip_note else []}

def _validate_body_global(body_dir: Path) -> str:
    result = body_global_checks(body_dir)
    from ..services import build_state
    ctx = runctx.current_run()
    errors = []
    for section in build_state.sections(ctx.task_id):
        path = work_dir(ctx.task_id) / section['path']
        if section.get('generated_checklist') or not path.is_relative_to(body_dir):
            continue
        if not path.is_file():
            errors.append(section['path'] + ' 尚未产出')
            continue
        issues, _, _ = validate_docx_file(path, section_title=section['display_title'], task_id=ctx.task_id, section_path=section['path'])
        errors.extend(section['path'] + '：' + issue for issue in issues)
    head = f'[校验未通过] body 全局：逐章实际采用共 {len(errors)} 处问题' if errors else result['summary']
    return '\n'.join([head, *errors, *[f'⚠️ {m}' for m in result['warnings']]])

def validate_body(section: str, block_ids: list[str] | None=None) -> str:
    """机器校验正文产物：逐章选材计划、实际原件/整章完整性及节间查重。

    可传 section="body/写作指引.md" 核对已保存指引的目录覆盖、材料、范围及年度；选材用 plan_guide 提交。写完一节
    正文后传该节路径与使用计划选用的素材块 id
    （docx 节按接受全部修订后的终稿视角校验，docx_comment_add 落的待办批注清点进
    收尾点名、内联占位判不过；定位段落为 P 段号、表格行为 T 行号）；
    整本收尾传 section="body"（目录）检查节间疑似重复；承诺内容由模型读取，不做程序语义比对。
    [校验通过] 才算该节完成；[校验未通过] 逐条给出
    「文件:行号 现状→修复」。本轮写作范围内的就绪稿件复核失败会退回待校验，
    已有正文与旧合稿保留；所需章节全部通过才算阶段完成。内容检查不重写DOCX。
    明确选定的局部修订范围内，核对当前依据后通过校验可登记核验保留，
    无需为完成状态虚构文字修改；普通检查不刷新过期依据。
    Args:
        section: work/ 下的相对路径（如 body/写作指引.md、body/技术部分/3.1
                 项目理解.docx）；传 "body" 触发全局承诺比对
        block_ids: 本节使用计划选用的素材块 id（blk_…，search_references 的
                   evidence 里带；只注入了块内区间时写 blk_…:L起-L止 按区间算
                   使用率；校验指引与全局模式时忽略）
    """
    try:
        ctx = runctx.current_run()
        task_id = ctx.task_id if ctx else None
        if not task_id:
            return '[校验失败] 缺少任务上下文：正文产物在当前任务的 work/body/ 下'
        raw = normalize_work_path(section)
        wroot = work_dir(task_id).resolve()
        p = resolve_work_path(task_id, raw)
        if p.is_dir():
            return _validate_body_global(p)
        if not p.exists():
            return f'[校验失败] {raw} 不存在'
        if p.suffix == '.docx':
            from ..services.build_state import sections as directory_sections
            current = next((item for item in directory_sections(task_id) if item['path'] == raw), None)
            issues, warnings, notes = validate_docx_file(p, block_ids, current['display_title'] if current else None, task_id=task_id, section_path=raw)
        elif (guide := wroot / 'body' / body_contract.GUIDE_NAME).is_file() and p.samefile(guide):
            content_text = p.read_text(encoding='utf-8', errors='replace')
            issues, warnings, notes = _validate_guide(content_text, task_id)
        else:
            return '[校验失败] 正文仅支持 DOCX；写作指引使用原生 MD（或传 body 跑全局比对）'
        head = f'[校验通过] {raw}' if not issues else f'[校验未通过] {raw} 共 {len(issues)} 处问题（按提示修复后重新运行 validate_body，全部通过才算完成）：'
        parts = [head]
        parts.extend((f'- {i}' for i in issues))
        if issues and p.suffix == '.docx':
            point = next((match[1] for issue in issues if (match := re.match(r'^P(\d+)：', issue))), None)
            if point:
                parts.append(f'[定点回读] docx_section_read(path="{raw}", para={point})取得该P段完整原文；其他问题按实际P段号回读，不猜段号或表格位置。')
        parts.append(f'[待办批注/占位] 共 {len(notes)} 处（收尾汇报逐条点名，不得只字不提）：' if notes else '[待办批注/占位] 无')
        parts.extend((f'- {n}' for n in notes))
        parts.extend((f'⚠️ {w}' for w in warnings))
        return '\n'.join(parts)
    except Exception as e:
        return f'[校验失败] {type(e).__name__}: {e}'


def validate_docx_file(p: Path, block_ids: list[str] | None = None, section_title: str | None = None, *, task_id=None, section_path=None):
    """Original DOCX terminal-view checks, also available for an external review input."""
    from ..parse.docx_text import load_text_document
    doc, _ = load_text_document(p)
    labeled = section_lines_labeled(doc)
    adoption, planned_blocks, missing_only = [], [], False
    if task_id:
        from ..services import writing_plan
        rows = writing_plan.for_section(task_id, section_path)
        adoption = writing_plan.adoption_issues(task_id, section_path, doc, p)
        planned_blocks = [row['材料'] + ':' + ','.join(f'L{lo}-L{hi}' for lo, hi in materials_lib.chapter_ranges(db.mt_get_block(row['材料']), row['采用范围']))
                          for row in rows if row['材料'].startswith('blk_') and row['采用范围'] != '整件']
        missing_only = all(row['材料'] == '—' and row['缺口'] != '—' for row in rows)
    if body_contract.is_pricing(section_title or p.stem):
        notes = [f'{loc}〔批注〕：{text}' for loc, text in section_comments_labeled(doc)]
        has_original = (doc.tables or list(doc.element.iter(qn('w:drawing'), '{urn:schemas-microsoft-com:vml}imagedata'))
                        or any(text.strip() and text.strip() not in {p.stem, section_title} for _, text in labeled))
        issues = [] if has_original else ['报价章节尚未保留原文格式；请注入原文，不填写报价内容']
        if not notes:
            issues.append('报价原文须有 Word 批注，请用户后续自行补充；不发起补充提问')
        return adoption + issues, ['报价字段不进行内容或完整性验收，不因未填写金额、税率、发票等阻断制作；保留原文及批注。'], notes
    effective_blocks = list(dict.fromkeys(material_usage(doc) + planned_blocks + (block_ids or [])))
    issues, warnings, notes = _validate_section([t for _, t in labeled], effective_blocks, labels=[lbl for lbl, _ in labeled])
    if (labeled and not any(t.strip() and t.strip() not in {p.stem, section_title} for _, t in labeled)
            and not doc.tables and not list(doc.element.iter(qn('w:drawing'))) and not missing_only):
        issues.append('正文仅有节标题，不能代替声明/函件全文；按本节原格式补齐正文，未知字段保留批注')
    # Joined native cell text contains synthetic pipes. Inspect actual cell
    # paragraphs when detecting literal Markdown tables instead.
    for ti, table in enumerate(doc.tables, 1):
        for ri, row in enumerate(table.rows, 1):
            if any(_MD_TABLE_ROW_RE.match(_accepted_text(p._p).strip()) for cell in row.cells for p in cell.paragraphs):
                issues.append(f'T{ti}R{ri}：单元格含竖线拼的 markdown 表格残字——请改为原生 Word 表格，不在单元格中填写 Markdown 表格文本')
    notes.extend((f"{loc}〔批注〕：{t[:50]}{('…' if len(t) > 50 else '')}" for loc, t in section_comments_labeled(doc)))
    outline_paras = [str(i) for i, para in enumerate(doc.paragraphs, 1) if (ppr := para._p.find(qn('w:pPr'))) is not None and ppr.find(qn('w:outlineLvl')) is not None]
    if outline_paras:
        shown = '、'.join((f'P{x}' for x in outline_paras[:6])) + ('…' if len(outline_paras) > 6 else '')
        notes.append(f'〔大纲级别〕{len(outline_paras)} 段直挂大纲级别（{shown}）——历史拷贝残留，Word 导航窗格会出现树外条目（合册会自动摘出）；如需正文层级请改用标题样式')
    heading_ids = _heading_style_ids(doc)
    numbered_style_ids: set[str] = set()
    for sid in heading_ids:
        style_el = doc.styles.element.find(f'''{qn('w:style')}[@{qn('w:styleId')}="{sid}"]''')
        sppr = style_el.find(qn('w:pPr')) if style_el is not None else None
        if sppr is not None and sppr.find(qn('w:numPr')) is not None:
            numbered_style_ids.add(sid)

    def _para_numbered(para) -> bool:
        ppr = para._p.find(qn('w:pPr'))
        if ppr is None:
            return False
        pstyle = ppr.find(qn('w:pStyle'))
        sid = pstyle.get(qn('w:val')) if pstyle is not None else None
        if ppr.find(qn('w:numPr')) is not None:
            return sid in heading_ids
        return sid in numbered_style_ids
    numbered_paras = [str(i) for i, para in enumerate(doc.paragraphs, 1) if _para_numbered(para)]
    if numbered_paras:
        shown = '、'.join((f'P{x}' for x in numbered_paras[:6])) + ('…' if len(numbered_paras) > 6 else '')
        notes.append(f'〔自动编号〕{len(numbered_paras)} 个标题段带自动编号（{shown}）——素材拷入残留，整本会渲染素材内部层级号（合册会自动剥除）；无需处理，继续写作即可')
    return adoption + issues, warnings, notes
