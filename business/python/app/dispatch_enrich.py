"""Prepare existing writer context and bind every requested directory section.

Business writing instructions are preserved. The native dispatch operation must
resolve all requested sections before admitting a writer; unknown or ambiguous
sections cannot silently fall through into an unbounded child task.
"""

from __future__ import annotations

import difflib
import json
import logging
import re
from datetime import date
from pathlib import Path
from typing import NamedTuple

from . import artifact_store, config
from .tools import body_contract, docx_ops

from .services import build_state, writing_plan
from .services.errors import BusinessError

logger = logging.getLogger(__name__)

_ENRICH_MARK = "〔系统附"  # 幂等标记：含此标记的描述（重派/续跑再走一层）不再拼装
_MAX_SIBLINGS = 3  # 兄弟摘要上限（防派发随波数线性膨胀）
_SIBLING_HEAD_CHARS = 200
_WRAPPER_RE = re.compile(r"^(?:重写|续写|新写|撰写|补写|写)\s*")
_TAIL_RE = re.compile(r"(?:的)?(?:节|章节|小节|正文)$")

# 写作纪律内联（2026-09-12）：写手子代理 spec 无 skills 字段（deepagents 的
# SkillsMiddleware 只挂主代理），故每个写手开局都要 read_file 读一遍
# section-writing.md——实测全库该文件被读 215 次、其中 205 次在子代理，每次都是一个
# 完整往返 + 约 3.2K token 回灌。改为主代理派发时把这份方法论直接附进任务描述。
# 进程内缓存：文件内容部署期固定（改技能需重启），跨派发复用同一字符串
# （单 run 内字节稳定，遵守前缀缓存铁律）。
_SKILL_DOC = ("tender-body", "references/section-writing.md")
_skill_cache: str | None = None


def _skill_text() -> str | None:
    """写手方法论全文（section-writing.md）；不可用时返回 None（调用方跳过该段）。

    读失败只损失这一段内联，不影响其余上下文拼装。
    """
    global _skill_cache
    if _skill_cache is not None:
        return _skill_cache
    try:
        path = config.skills_source_dir().joinpath(*_SKILL_DOC)
        text = path.read_text(encoding="utf-8").strip()
        if not text:
            return None
        _skill_cache = text
        return text
    except Exception:
        logger.debug("写手方法论内联读取失败，跳过该段", exc_info=True)
        return None


def _needle(desc: str) -> str:
    """派发描述 → 节名探针：剥「重写/写」类前缀与「节」类后缀。"""
    s = _WRAPPER_RE.sub("", desc.strip())
    s = _TAIL_RE.sub("", s)
    return s.strip() or desc.strip()


def _match_leaf(needle: str, leaves: list[tuple[str, str, str]]) -> tuple[str, str, str] | None:
    """探针对账目录叶子：精确相等 > 包含 > 近似（缩写容忍，如「低代码产品方案」
    命中「低代码开发平台产品方案」），近似需显著唯一（头两名分差 ≥0.10）。

    返回 (册名, 标题, 交付形态)；0 命中或歧义返回 None——放行原文不猜。
    """
    scored: list[tuple[float, str, str, str]] = []
    for vol, title, delivery in leaves:
        st = body_contract.sanitize_name(title)
        if not needle:
            continue
        if needle == st:
            scored.append((2.0, vol, title, delivery))
        elif needle in st or st in needle:
            scored.append((1.0, vol, title, delivery))
        else:
            ratio = difflib.SequenceMatcher(None, needle, st).ratio()
            if ratio >= 0.55:
                scored.append((ratio, vol, title, delivery))
    if not scored:
        return None
    scored.sort(key=lambda x: x[0], reverse=True)
    if len(scored) > 1 and scored[0][0] - scored[1][0] < 0.10:
        return None  # 两个候选难分伯仲：多义，放行
    _, vol, title, delivery = scored[0]
    return vol, title, delivery


def _sibling_lines(
    task_id: str, content: dict, vols: list[str], own_titles: set[str]
) -> list[str]:
    """同册已写节的开头摘要（mtime 降序 ≤3 个，排除本任务全部节与整本合册）。

    多节任务（2026-09-15 模型自主拆分批）可能跨册：对涉及的册各取候选合并排序；
    排除集=本任务全部节名——同任务的节互见没必要（同一写手上下文里本来可见）。
    """
    multi = body_contract.multi_volume(content)
    own = {body_contract.sanitize_name(t) + ".docx" for t in own_titles}
    files: list[Path] = []
    for vol in dict.fromkeys(vols):
        # 册名存储键与正文、合册共用；不从显示册名自行拼文件夹。
        vdir = artifact_store.work_dir(task_id) / "body" / (
            body_contract.volume_key(vol) if multi else ""
        )
        if not vdir.is_dir():
            continue
        try:
            files.extend(
                f
                for f in vdir.glob("*.docx")
                if f.name not in own and not f.name.startswith(body_contract.VOLUME_PREFIX)
            )
        except OSError:
            continue
    try:
        files.sort(key=lambda f: f.stat().st_mtime, reverse=True)
    except OSError:
        return []
    out: list[str] = []
    for f in files[:_MAX_SIBLINGS]:
        try:
            head = docx_ops.head_text(f, _SIBLING_HEAD_CHARS)
        except Exception:
            continue  # 兄弟文件损坏：摘要缺一行不打断派发
        if head:
            out.append(f"- {f.stem}：{head}")
    return out


def _source_location_line(content: dict, volume: str, title: str) -> str | None:
    """Return only the exact evidence attached to this directory node."""
    matches = [node for doc in content.get('response_documents', [])
               if body_contract.document_name(doc) == volume
               for node in body_contract._iter_nodes(doc.get('directory', []))
               if body_contract.section_identity(node) == title]
    if len(matches) != 1:
        raise BusinessError(409, '目录节点不存在或不唯一，请重新读取当前目录')
    raw = str(matches[0].get('依据') or '').strip()
    return f'原件定位：{raw}；先回查该原文范围，按真实模板定位注入。' if raw else None


class SectionTarget(NamedTuple):
    """节名对账命中的目录叶子目标（含规范输出路径）。"""

    vol: str
    title: str
    delivery: str
    rel: str  # 相对任务 work/ 的节文件路径，如 body/3.1 需求分析.docx
    content: dict  # 目录产物 content（多册判定等调用方自取）
    multi: bool


def _section_target(match, content):
    vol, title, delivery = match
    multi = body_contract.multi_volume(content)
    rel = f"body/{body_contract.volume_key(vol) + '/' if multi else ''}{body_contract.sanitize_name(title)}.docx"
    return SectionTarget(vol, title, delivery, rel, content, multi)


_MULTI_SEP_RE = re.compile(r"[、，,;；＋+&]")


def dispatch_targets(desc: str, task_id: str) -> list[SectionTarget]:
    """Bind the original dispatch to canonical directory leaves before activation."""
    first = _WRAPPER_RE.sub('', desc.strip().splitlines()[0]) if desc.strip() else ''
    if not first:
        return []
    _, content, _ = body_contract.load_directory(task_id)
    if not content:
        return []
    leaves = body_contract.body_nodes_for_task(task_id, content)
    titles = sorted({body_contract.sanitize_name(title) for _, title, _ in leaves}, key=len, reverse=True)
    qualified = sorted(((f'{vol}/{body_contract.sanitize_name(title)}', (vol, title, delivery))
                        for vol, title, delivery in leaves), key=lambda item: len(item[0]), reverse=True)
    targets = []
    while first:
        # Consume complete known titles before treating punctuation as a task
        # separator: e.g. 附件1、身份证明 or 数据范围、更新频率与质量保障.
        qualified_match = next(((name, item) for name, item in qualified if first.startswith(name)
                                and (not first[len(name):].lstrip() or _MULTI_SEP_RE.match(first[len(name):].lstrip()))), None)
        if qualified_match:
            name, match = qualified_match
            first = first[len(name):]
            target = _section_target(match, content)
            if target.rel not in {t.rel for t in targets}:
                targets.append(target)
            first = _MULTI_SEP_RE.sub('', first.lstrip(), count=1).strip()
            continue
        exact = None
        for title in titles:
            if first.startswith(title):
                rest = first[len(title):].lstrip()
                if not rest or _MULTI_SEP_RE.match(rest):
                    exact = title
                    break
        if exact:
            needle, first = exact, first[len(exact):]
        else:
            match = _MULTI_SEP_RE.search(first)
            needle, first = (first[:match.start()], first[match.start():]) if match else (first, '')
        match = _match_leaf(needle if exact else _needle(needle), leaves)
        if match is None:
            return []
        target = _section_target(match, content)
        if target.rel not in {t.rel for t in targets}:
            targets.append(target)
        first = _MULTI_SEP_RE.sub('', first.lstrip(), count=1).strip()
    return targets


def body_dispatch(desc: str, task_id: str, section_path=None, operation=None) -> dict:
    if section_path:
        _, content, _ = body_contract.load_directory(task_id)
        targets = [_section_target(item, content) for item in body_contract.body_nodes_for_task(task_id, content)] if content else []
        targets = [target for target in targets if target.rel == section_path]
        desc = '编制 ' + section_path
    else:
        targets = dispatch_targets(desc, task_id)
    if not targets:
        raise BusinessError(422, '正文任务首行须明确列出本次目录中的节名；存在未知或多义章节，尚未启动写手')
    enriched = build_enriched_description(desc, task_id, targets=targets, operation=operation)
    if enriched is None:
        raise BusinessError(422, '正文派发上下文未生成，尚未启动写手；请核对本次指引及节名')
    return {'description': enriched, 'section_paths': [t.rel for t in targets]}


def _section_context_lines(task_id: str, target: SectionTarget, revision: bool) -> tuple[str, list[str]]:
    """单节上下文 → 输出路径、文件状态、交付形态与真实原件定位。

    单节与多节拼装共用（2026-09-15 模型自主拆分批）——逐节事实推导只存在这一份。
    """
    vol, title, delivery, rel, content = (
        target.vol, target.title, target.delivery, target.rel, target.content,
    )
    lines: list[str] = []
    exists = (artifact_store.work_dir(task_id) / rel).is_file()
    reselected = build_state.read(task_id).get('reselect_sections', {}).get(rel)
    from .services import directory_update
    plan = directory_update.snapshot(task_id)
    reselected = reselected or (plan['pending'] and rel in {item['path'] for item in plan['rewritten']})
    lines.append('本节已退回并重选素材。根据更新后的指引重建本节，已有正文时用 docx_section_create 的 replace=true；程序会保存恢复点。' if reselected and exists and not revision else
                 '派发时本节文件已存在：先读取现稿，禁止重复创建。' if exists else
                 '派发时本节文件不存在；本轮为修订，请报告缺失，不创建或改写。' if revision else
                 '派发时本节文件尚不存在：先调用 docx_section_create 创建，不要先调用 docx_section_read。')
    matching = [node for doc in content.get('response_documents', [])
                if body_contract.document_name(doc) == vol
                for node in body_contract._iter_nodes(doc.get('directory', []))
                if body_contract.section_identity(node) == title]
    if len(matching) != 1:
        raise BusinessError(409, '目录节点不存在或不唯一，请重新读取当前目录')
    display_title = matching[0]['目录名称']
    if display_title != title:
        lines.append(f'本节显示标题：{display_title}。建节时 title 使用此显示标题；章节标识仅用于定位和文件路径，不写入正文。')
    if delivery:
        lines.append(f"交付形态：{delivery}")
    section = next((s for s in build_state.sections(task_id) if s['path'] == rel), None)
    if section:
        from .services.guide_plan import rewrite_brief
        brief = rewrite_brief(section)
        if brief and brief.get('request'):
            lines.append('用户重写要求（必须落实）：' + brief['request'])
        for item in (brief or {}).get('merged_requirements', []):
            lines.append('并入本章的已删除章节「' + item['目录名称'] + '」须在本章逐项响应：' +
                         '；'.join(f'{key}：{"、".join(value) if isinstance(value, list) else value}'
                                  for key, value in item.items() if key != '目录名称'))
    location = _source_location_line(content, vol, title)
    if location:
        lines.append(location)
    lines.extend(writing_plan.context(task_id, rel))
    return f"DOCX工具path：{rel}；validate_body.section：{rel}；文件工具路径：work/{rel}", lines


def build_enriched_description(desc: str, task_id: str, *, targets=None, operation=None) -> str | None:
    """瘦派发描述 → 补全派发说明；不适合拼装返回 None（调用方拒绝派发）。

    模型原话永远第一行（UI 子代理卡标题取首行）；其后是程序拼的上下文块。
    多节派发：首行列多个节名时共享块一份 + 逐节块每节一份；全部节名必须
    成功绑定，不能静默忽略未知节名。描述长度不改变当前阶段与输出路径契约。
    """
    try:
        if not isinstance(desc, str) or not desc.strip() or _ENRICH_MARK in desc:
            return None
        guide_path = artifact_store.work_dir(task_id) / body_contract.GUIDE_RELPATH
        if not guide_path.is_file():
            raise BusinessError(422, '尚无逐章选材指引，请先完成写作规划')
        issues = build_state.guide_reference_issues(task_id, guide_path.read_text())
        if issues:
            raise BusinessError(422, '；'.join(issues))
        targets = dispatch_targets(desc, task_id) if targets is None else targets
        if not targets:
            return None
        execution = config.data_dir() / 'actions' / task_id / 'latest.json'
        action = json.loads(execution.read_text()) if execution.is_file() else {}
        revision = action.get('kind') == 'revise'
        read_only = action.get('read_only') is True or operation == 'validate'
        start = '仅按原始要求读取指定现稿位置并逐节validate_body，完成后返回摘要' if read_only else '先docx_section_read读取现稿，按指定范围定向修订' if revision else '先核对本节用途与选材，按完整原件/整章注入，缺口加Word批注，不自行另写'
        chain = '按原始要求指定位置读取现稿→' if read_only else '读取现稿→按原始要求定向处理→' if revision else '建节→注入→改写→'
        if len(targets) == 1:
            # 单节：提供一份共享上下文与本节的两类输出路径
            path_line, ctx_lines = _section_context_lines(task_id, targets[0], revision)
            out = [
                desc.strip(),
                f"{_ENRICH_MARK}：本节派发上下文（程序自动生成，直接使用；"
                "本节选材与承诺原文在下方，无需 check_pipeline_state）。"
                "材料已按本节展开，摘要不代替原件。发现不适用或失效材料须报告主代理纠正选材，"
                "不得强行注入或自动生成替代；不用内部依据编号。"
                + start,
                "当前工作目录为项目目录，普通文件工具使用 work/ 相对路径",
                path_line,
                # 天级日期（写手子代理不继承任务上下文块拿不到日期，模型自编日期
                # 不可信——封面/投标函等落款用这行；单日内字节稳定，前缀缓存无伤）
                f"今天日期：{date.today().isoformat()}",
                *ctx_lines,
            ]
        else:
            out = [
                desc.strip(),
                f"{_ENRICH_MARK}：本任务派发上下文（程序自动生成，直接使用；本任务"
                f"共 {len(targets)} 节，**逐节完成**——每节独立走 {chain}"
                "validate_body 自查，全部节完成才收尾；各节选材分别在下方，无需 check_pipeline_state）。"
                "先核对每节用途、原件和完整范围；发现不适用或失效材料报告主代理，"
                "不得强行注入或自行生成替代；不要把一节选材用到另一节。",
                "当前工作目录为项目目录，普通文件工具使用 work/ 相对路径",
                f"今天日期：{date.today().isoformat()}",
            ]
            for i, t in enumerate(targets, 1):
                path_line, ctx_lines = _section_context_lines(task_id, t, revision)
                out.append(f"【第 {i} 节：{t.title}】")
                out.append(path_line)
                out.extend(ctx_lines)
        if not revision and not read_only:
            out.append('本节准备必须落实到实际正文：先逐项完成下列填写/默认响应，再整理必要名称。采用原文明示值，不自行换成更短时限或额外承诺。未知字段留空，实际docx_comment_add；不以批注替代已知值，不发问。')
            for target in targets:
                out.extend(['【本节事实、默认响应和批注任务：'+target.rel+'】', writing_plan.preparation_context(task_id, target.rel)])
        sibs = _sibling_lines(
            task_id, targets[0].content, [t.vol for t in targets], {t.title for t in targets}
        )
        if sibs:
            out.append("兄弟节开头摘要（避免重复展开）：")
            out.extend(sibs)
        parsed = sorted(p.resolve() for p in (artifact_store.work_dir(task_id) / 'parse').glob('*/*.md') if p.is_file())
        if parsed:
            out.append('本任务实际解析稿路径（read直接使用，不要从来源名推测解析文件名；按上述出处行号局部读取）：')
            out.extend(str(p.relative_to(artifact_store.work_dir(task_id).parent)) for p in parsed)
        plans = {target.rel: action.get('template_replacements', {}).get(target.rel) for target in targets}
        if any(plans.values()):
            out.append('本轮主线程明确安排的模板块替换（只处理对应块）：' + json.dumps(plans, ensure_ascii=False))
        for target in targets:
            assessment = build_state.read(task_id).get('guide_assessments', {}).get(target.rel)
            if assessment:
                out.append('本节材料适用性台账结论：' + json.dumps(assessment, ensure_ascii=False))
        if action.get('revision_items'):
            revisions = [item for item in action['revision_items'] if item['path'] in {target.rel for target in targets}]
            if {item['path'] for item in revisions} != {target.rel for target in targets}:
                raise BusinessError(409, '本章没有对应的定向修订请求，未派发')
            out.extend(['本章系统交回修订要求（仅执行所分配路径，不是用户新增事实）：',
                        json.dumps([{key: item[key] for key in ('path', 'instruction', 'reason', 'evidence')} for item in revisions], ensure_ascii=False)])
        elif action.get('instruction'):
            out.extend(['本轮页面原始要求（不能因派发摘要省略而丢失；仅在当前已分配章节内执行，主线程事项不由写手重复；后续用户明确修正优先）：', action['instruction']])
        if not revision and not read_only:
            out.append('本轮明确生成所分配章节，无需非空附加说明。新生成按当前要求处理；继续任务复用本链已完成内容，只补未完成范围。不能仅校验旧稿就声称重新生成，内容未变则如实报告核验复用。')
        if read_only:
            out.append('当前阶段：只读。仅完成本轮原始要求明确指定的读取、核验及逐节validate_body；现有规划、素材、主体快照、承诺与待办不扩大任务范围。不自动转为业务实质审查或追加取证，不修订、不插图、不新增批注。完成已分配范围后汇报真实操作、工具结果和仍有的待办，直接返回主线程。')
            return '\n'.join(out)
        if revision:
            out.append('当前阶段：局部修订。先docx_section_read读取现稿；只修改本轮要求涉及的片段，保留未被点名的方案、标题、表格、时间单位和图片。删除未确认承诺时，改写该片段使句意完整，不得为规避校验清空整段方案。仅用户明确要求删除整段时使用delete；不创建、不整章重建；仅当上述主线程明确安排模板替换时使用docx_source_replace，来源及范围取当前台账。不自行追加材料或把现稿改成精简新稿。失败按工具返回的真实视图恢复，先核对原文是否已被替换，不猜段号。逐节validate_body并汇报全部待办，不把批注或规划缺口变成本轮新增任务。')
            return '\n'.join(out)
        # 写作方法论内联：写手子代理没有 SkillsMiddleware，此前每节都要自己
        # read_file 读一遍（205 次实测）；这段已在任务描述里，开局不必再读。
        skill = _skill_text()
        if skill:
            out.append(
                "写作纪律（完整方法论已在下方给出——**不要再 read_file "
                "section-writing.md**，直接照此执行）："
            )
            out.append(skill)
        return "\n".join(out)
    except BusinessError:
        raise
    except Exception:
        logger.debug("派发说明拼装失败，拒绝派发（task=%s）", task_id, exc_info=True)
        return None
