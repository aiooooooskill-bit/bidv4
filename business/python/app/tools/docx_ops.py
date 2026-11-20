"""docx 正文工具族（tender-body docx 直出路线，2026-09-06 定案）。

正文节文件 = 任务 work/body/ 下每节一个 .docx；模型不碰二进制——本工具族把
docx 翻译成文本世界（读视图/编号寻址），写入全由程序机械完成：

- docx_section_create：建节文件（标题 + 可选初始内容；已存在不覆盖，
  重写传 replace=true——旧版自动入恢复点栈）。初始内容两条通道：paragraphs
  纯文字换行分段（旧），body 块数组段落+表格混排一次成形（2026-09-14
  表格通道批，推荐——人员配置/里程碑/对比类内容用表格不用流水句）
- docx_diagram_insert：程序生成图示（表格拼装，2026-09-14 批）——layered
  分层/组织架构、gantt 甘特、radial 中心辐射；模型只给语义拓扑，灰阶版式
  全程序机械生成；图示承载承诺数据故走表格不走图片（可编辑、validate 可读）
- docx_section_read：序列化视图（P1..Pn 段落+样式+图片标记，T1..Tm 表格逐行
  展开 R行 C列= 格文本——合并格标「同左/同上」，格坐标即修订寻址）
- docx_material_inject：素材块元素级注入——从素材 docx 原件把块区间对应的
  元素（段落/表格连合并单元格、图片连关系）整体拷进目标节文件，零转写保真；
  寻址 = 素材解析时落盘的 element_map（md 行号区间 → 原件 body 子元素）；
  元素引用的样式与自动编号定义随迁（含 basedOn/link 链；编号定义按内容判定
  沿用、id 冲突时重映射并改写引用——numbering id 只是文档内部门牌号）
- docx_source_inject：招标原件拷贝——任务 sources/ 的 docx 按「整文件或 md
  行号区间」元素级拷进正文节；现场跑解析注册表拿 element_lines 定位（确定性、
  不依赖任务侧解析落盘）；格式跟随与格式件（投标函/一览表等模板填充类）场景，
  与素材注入共用同一套迁移引擎
- docx_image_insert：公司资料完整原件/独立图片插入（docx 直出
  管线的放图通道；素材块/招标件内的图走注入、不经此工具）。公司资料始终读取
  原件：PDF 全页渲染、DOCX 全部正文元素；图片全宽居中、段落标记+内容双插入修订
  （与插段同构——拒绝修订=整段含图消失）
- edit_docx：定向修订，全部落成 Word 原生修订标记（w:ins/w:del，
  author=ooo-bidpliot）——用户在 Word 审阅界面逐条接受/拒绝；正文段落按
  P 序号、表格单元格按 table/row/col（replace 改旧值、fill 填空格）；落盘前
  程序做「拒绝全部修订后文本与修订前逐字一致」的自校验（标记写坏的机械防线，
  覆盖正文与表格单元格段落）
- docx_assemble_volume：整本合册——按投标目录树序把各节 docx 合并成每册
  一个整本文件（容器节点发章标题——按树序自动编号（第X章/1.1，格式取目录
  产物 numbering 字段）、一级章前分页、页脚页码；模板填充类叶子
  产出节文件即按树序并入、未产出按附件对待不占整本位；每册先封面、再原生
  目录，正文从目录结束后另起页，封面和目录不占章号；
  空容器章标题抑制；**整本=交付态**：
  并入时按「接受全部修订」压平（节文件保留修订供审阅，改内容回节级改再
  重合册）、拷入的树外标题段摘出大纲层级（导航窗格只剩章节骨架）、
  整本是派生产物，内容真值在节文件，
  重新合册覆盖）

寻址纪律：段落序号以 docx_section_read 视图为准（body 直属段落，不含表格内
段落）；revise 提交 (序号, 期望原文 find) 双重校验防漂移，多条段落编辑按序号
从大到小应用（防插入/删除位移；表格格编辑不改变段落序号，与段落批互不影响，
另批处理）。表格的插行/删行与嵌套表格不支持（在 Word 中改）。

设计参考：document-skills 插件（Proprietary——只借思想不搬代码：修订标记
形态、组合寻址、图片三件套、生成后机械校验）；图片关系迁移走
get_or_add_image（按内容去重、自动避让 partname）。
"""
from __future__ import annotations
from .revision_edits import RevisionEdits, EDITS, Index
import functools
import hashlib
import json
import re
import tempfile
import unicodedata
import uuid
from contextlib import contextmanager
from typing import Annotated
from pydantic import Field
from ..file_lock import file_lock
from copy import deepcopy
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape
from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.opc.part import Part
from docx.parts.image import ImagePart
from docx.shared import Cm, Pt
from lxml import etree
from .. import db, publish, render_queue, runctx
from ..artifact_store import RESTORE_KEEP, sources_dir, work_dir
from ..work_paths import normalize_work_path, resolve_work_path, relative_work_path, is_within
from ..config import workspace_dir
from ..knowledge import materials_lib
from ..parse import convert as parse_convert, sha256_file
from ..parse import pdfium_kit
from ..parse.pdf import render_page_png
from . import body_contract
_AUTHOR = 'ooo-bidpliot'
_COMMENT_AUTHOR = 'ooo-bidpliot'
_VIEW_TEXT_LIMIT = 800
_CELL_TEXT_LIMIT = 60
_DIAG_HEAD_FILL = 'D9D9D9'
_DIAG_ITEM_FILL = 'F2F2F2'
_CAPTION_STYLE_NAME = 'Tender Caption'
_MAX_TABLE_COLS = 8
_MAX_TABLE_ROWS = 60
_MAX_CELL_CHARS = 200
BodyDocxPath = Annotated[str, Field(pattern=r'^body/.+\.docx$', description='本次待写清单中以 body/ 开头、以 .docx 结尾的完整章节路径')]

def _task_id() -> str | None:
    ctx = runctx.current_run()
    if ctx is None:
        return None
    return ctx.task_id

def _dest_path(task_id: str, rel: str, *, must_exist: bool) -> tuple[Path, str]:
    """正文 docx 路径解析：只放行 work/body/ 下的 .docx 文件，防目录穿越。

    返回 (绝对路径, 相对 work/ 的展示路径)；违规抛 ValueError（工具层转人话）。
    """
    rel = normalize_work_path(rel)
    if not rel.endswith('.docx'):
        raise ValueError('章节路径必须以 .docx 结尾')
    if not rel.startswith('body/'):
        raise ValueError('docx 正文只允许落在任务 work/body/ 目录下')
    root = work_dir(task_id).resolve()
    p = resolve_work_path(task_id, rel)
    body_root = root / 'body'
    if not is_within(p, body_root):
        raise ValueError('路径越界（docx 正文只允许落在任务 work/body/ 目录下）')
    from ..services.section_write import destination
    target = destination(p)
    if must_exist and not target.is_file():
        raise ValueError(f'文件不存在：work/{rel}（先用 docx_section_create 创建）')
    return (target, relative_work_path(task_id, p))

def _rotate_restore_point(dst: Path) -> None:
    """旧文件入恢复点栈（<文件名>.restorepoints/NNNN.bak、留 RESTORE_KEEP 个轮换
    ——工作台编辑恢复点同款目录形态；.bak 不匹配 rglob("*.docx")，不进面板列表与
    「本轮文件」）。栈深单一真值=artifact_store.RESTORE_KEEP。"""
    d = dst.with_name(dst.name + '.restorepoints')
    d.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime('%Y%m%d%H%M%S%f')
    dst.rename(d / f'{ts}.bak')
    points = sorted((p for p in d.iterdir() if p.is_file() and p.suffix == '.bak'))
    for old in points[:-RESTORE_KEEP]:
        old.unlink()
@contextmanager
def _docx_path_lock(path: Path):
    with file_lock(path):
        yield

_MATERIAL_VAR = 'bidv4.materials'
_ORIGINAL_VAR_PREFIX = 'bidv4.original.'

def material_usage(doc) -> list[str]:
    return list(material_receipts(doc))

def material_receipts(doc) -> dict:
    nodes = doc.settings.element.findall(qn('w:docVars'))
    values = [v.get(qn('w:val')) for n in nodes for v in n.findall(qn('w:docVar'))
              if v.get(qn('w:name')) == _MATERIAL_VAR]
    if not values:
        return {}
    if len(values) != 1:
        raise ValueError('素材使用记录重复，不能跳过校验')
    value = json.loads(values[0])
    if not isinstance(value, dict) or any(not isinstance(v, dict) for v in value.values()):
        raise ValueError('素材采用记录缺少完整性信息，请按当前指引重新注入，不猜补旧记录')
    return value

def _set_document_variable(doc, name: str, value) -> None:
    settings = doc.settings.element
    variables = settings.find(qn('w:docVars'))
    if variables is None:
        variables = OxmlElement('w:docVars')
        settings.insert_element_before(variables,
            'w:rsids', 'm:mathPr', 'w:attachedSchema', 'w:themeFontLang',
            'w:clrSchemeMapping', 'w:doNotIncludeSubdocsInStats',
            'w:doNotAutoCompressPictures', 'w:forceUpgrade', 'w:captions',
            'w:readModeInkLockDown', 'w:smartTagType', 'w:shapeDefaults',
            'w:doNotEmbedSmartTags', 'w:decimalSymbol', 'w:listSeparator')
    for v in list(variables):
        if v.get(qn('w:name')) == name:
            variables.remove(v)
    variable = OxmlElement('w:docVar')
    variable.set(qn('w:name'), name)
    variable.set(qn('w:val'), json.dumps(value, ensure_ascii=False))
    variables.append(variable)

def _set_material_usage(doc, receipts: dict) -> None:
    _set_document_variable(doc, _MATERIAL_VAR, receipts)

def original_usage(doc) -> dict:
    result = {}
    for node in doc.settings.element.findall('./' + qn('w:docVars') + '/' + qn('w:docVar')):
        name = node.get(qn('w:name')) or ''
        if name.startswith(_ORIGINAL_VAR_PREFIX):
            key = name[len(_ORIGINAL_VAR_PREFIX):]
            value = json.loads(node.get(qn('w:val')) or '')
            if key in result or not isinstance(value, dict) or not value.get('sha256'):
                raise ValueError('原件采用记录缺少完整性信息，请按当前指引重新插入')
            result[key] = value
    return result

_VML_IMAGE = '{urn:schemas-microsoft-com:vml}imagedata'
_VML_TITLE = '{urn:schemas-microsoft-com:office:office}title'
_OLE_OBJECT = '{urn:schemas-microsoft-com:office:office}OLEObject'


def _image_refs(element):
    for node in element.iter(qn('a:blip'), _VML_IMAGE):
        # Word can emit an empty imagedata child on vector shapes with no picture.
        if node.tag == _VML_IMAGE and set(node.attrib) <= {_VML_TITLE}:
            continue
        yield node, qn('r:embed') if node.tag == qn('a:blip') else qn('r:id')


def content_receipt(doc, elements, *, exact_text=False, path=None):
    """记录实际嵌入元素及有序图片摘要，不保存原文或另建账本。"""
    import posixpath
    from zipfile import ZipFile
    roots = []
    for element in elements:
        copy = deepcopy(element)
        if _accept_revisions_inplace(copy):
            roots.append(copy)
    paragraphs = [p for root in roots for p in root.iter(qn('w:p'))]
    tables = sum(1 for root in roots for _ in root.iter(qn('w:tbl')))
    rids = [node.get(attribute) for root in roots for node, attribute in _image_refs(root)]
    if any(not rid for rid in rids):
        raise ValueError('采用内容有外链图片，须嵌入实际图片后再校验')
    images = []
    if path:
        with ZipFile(path) as archive:
            member = str(doc.part.partname).lstrip('/')
            rels = posixpath.join(posixpath.dirname(member), '_rels', posixpath.basename(member) + '.rels')
            targets = {r.get('Id'): posixpath.normpath(r.get('Target').lstrip('/') if r.get('Target').startswith('/') else
                       posixpath.join(posixpath.dirname(member), r.get('Target')))
                       for r in etree.fromstring(archive.read(rels)) if r.get('TargetMode') != 'External'}
            for rid in rids:
                if rid not in targets:
                    raise ValueError('正文图片关系不存在或使用了外链')
                with archive.open(targets[rid]) as stream:
                    images.append(hashlib.file_digest(stream, 'sha256').hexdigest())
    else:
        images = [hashlib.sha256(doc.part.related_parts[rid].blob).hexdigest() for rid in rids]
    text = [hashlib.sha256(re.sub(r'\s+', '', _accepted_text(p)).encode()).hexdigest()
            for p in paragraphs if _accepted_text(p).strip()] if exact_text else []
    return {'paragraphs': len(paragraphs), 'tables': tables, 'images': images, 'text': text,
            'paragraph_ids': [p.get(qn('w14:paraId')) for p in paragraphs if p.get(qn('w14:paraId'))],
            'nonempty_ids': [p.get(qn('w14:paraId')) for p in paragraphs if p.get(qn('w14:paraId')) and _accepted_text(p).strip()]}

def adoption_receipt(doc, elements, *, exact_text=False):
    """用Word原生段落标识核对完整采用范围；仍保存在既有DOCX采用记录中。"""
    used = {p.get(qn('w14:paraId')) for p in doc.element.body.iter(qn('w:p'))}
    for element in elements:
        for paragraph in element.iter(qn('w:p')):
            value = uuid.uuid4().hex[:8].upper()
            while value in used:
                value = uuid.uuid4().hex[:8].upper()
            used.add(value)
            paragraph.set(qn('w14:paraId'), value)
    return content_receipt(doc, elements, exact_text=exact_text)

def receipt_issues(actual, receipts):
    """结构数量及原件文字/页图的顺序核对；语义适用性仍由选材负责。"""
    from collections import Counter
    def subsequence(expected, found):
        iterator = iter(found)
        return all(any(value == candidate for candidate in iterator) for value in expected)
    issues = []
    for key in ('paragraphs', 'tables'):
        if actual[key] < sum(receipt[key] for receipt in receipts):
            issues.append(f'采用内容的{key}数量不足，可能在修订或合册中丢失')
    needed = Counter(image for receipt in receipts for image in receipt['images'])
    if needed - Counter(actual['images']):
        issues.append('采用原件/整章的图片或 PDF 页图缺失，不能只保留采用记录')
    for receipt in receipts:
        if 'paragraph_ids' not in receipt:
            issues.append('采用记录缺少完整段落范围，请按当前指引重新注入，不能仅凭总段数判完整')
            continue
        if not subsequence(receipt['paragraph_ids'], actual['paragraph_ids']):
            issues.append('采用范围内的段落或表格内容被删除、移动，不能以其他段落抵数')
        if not set(receipt['nonempty_ids']) <= set(actual['nonempty_ids']):
            issues.append('采用范围内的原有正文或表格单元格被清空')
        if not subsequence(receipt['images'], actual['images']):
            issues.append('采用原件/整章的图片页序不完整或已改变')
        if not subsequence(receipt.get('text', []), actual['text']):
            issues.append('证明原件的正文不完整或已被改写，应保留原件全文')
    return list(dict.fromkeys(issues))

def _atomic_save(doc, path: Path) -> None:
    """docx 落盘原子替换：uuid 后缀 tmp + os.replace，异常清理残件。"""
    tmp = path.with_name(f'{path.name}.{uuid.uuid4().hex[:8]}.tmp')
    try:
        doc.save(tmp)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
_ELEMENT_LINES_CACHE: dict[tuple[str, float], list] = {}
_ELEMENT_LINES_CACHE_MAX = 8

def _source_element_lines(src_path: Path) -> list:
    if not src_path.is_file():
        return []
    key = (str(src_path), src_path.stat().st_mtime)
    hit = _ELEMENT_LINES_CACHE.get(key)
    if hit is not None:
        return hit
    res = parse_convert(src_path)
    from ..document import compact_source, remap_elements
    _, positions = compact_source(res.md)
    lines = remap_elements(res.info.get('element_lines') or [], positions)
    if len(_ELEMENT_LINES_CACHE) >= _ELEMENT_LINES_CACHE_MAX:
        _ELEMENT_LINES_CACHE.pop(next(iter(_ELEMENT_LINES_CACHE)))
    _ELEMENT_LINES_CACHE[key] = lines
    return lines

def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')

def _next_rev_id(doc: Document) -> int:
    ids = [int(e.get(qn('w:id'))) for e in doc.element.body.iter() if e.tag in (qn('w:ins'), qn('w:del')) and (e.get(qn('w:id')) or '').isdigit()]
    return max(ids) + 1 if ids else 1

def _has_tracked(p_el) -> bool:
    return any((e.tag in (qn('w:ins'), qn('w:del')) for e in p_el.iter()))

def _text_runs(p_el) -> list:
    """参与文本定位的 run 流：直属 w:r + w:ins 内 w:r（顺序），跳过 w:del 子树。

    同段多轮修订需要穿过本轮已落的修订标记定位（嵌套 ins>del 合法，Word
    显示为对插入内容的再修订）；定位基准 = 接受视角文本。
    """
    out: list = []

    def walk(node):
        for ch in node:
            if ch.tag == qn('w:del'):
                continue
            if ch.tag == qn('w:r'):
                out.append(ch)
                continue
            walk(ch)
    walk(p_el)
    return out

def _run_text(r) -> str:
    return ''.join((t.text or '' for t in r.findall(qn('w:t'))))

def _set_run_text(r, text: str) -> None:
    """run 文本重设：保留首个 w:t（带 preserve），其余 w:t 清空。"""
    ts = r.findall(qn('w:t'))
    if not ts:
        t = parse_xml(f"""<w:t {nsdecls('w')} xml:space="preserve">{escape(text)}</w:t>""")
        r.append(t)
        return
    ts[0].text = text
    ts[0].set(qn('xml:space'), 'preserve')
    for extra in ts[1:]:
        extra.text = ''

def _split_run_head(run, keep: int):
    """run 截为前 keep 字符，剩余文本生成新 run 插在其后（拷贝全部属性）。"""
    text = _run_text(run)
    tail = text[keep:]
    _set_run_text(run, text[:keep])
    if not tail:
        return run
    new_r = deepcopy(run)
    _set_run_text(new_r, tail)
    run.addnext(new_r)
    return new_r

def _tracked_replace(para, old: str, new: str, rev_id: int) -> None:
    """段内定向替换（接受视角定位，可穿过已有修订标记）：每个匹配 run 在原
    位置包独立 w:del（w:t→w:delText；ins 内 run 变 ins>del 合法嵌套），新文本
    以首匹配 run 的格式包 w:ins 插在末个 del 之后。"""
    p_el = para._p
    runs = _text_runs(p_el)
    full = ''.join((_run_text(r) for r in runs))
    pos = full.find(old)
    if pos < 0:
        raise ValueError(f'段落内未找到期望文本「{old[:60]}」')
    end = pos + len(old)
    off = 0
    match_runs: list = []
    for r in runs:
        rlen = len(_run_text(r))
        if rlen == 0 or off + rlen <= pos or off >= end:
            off += rlen
            continue
        if off < pos:
            r = _split_run_head(r, pos - off)
            off = pos
        run_end = off + len(_run_text(r))
        if run_end > end:
            _split_run_head(r, end - off)
        match_runs.append(r)
        off = run_end
    if not match_runs:
        raise ValueError('匹配区间为空')
    date = _now_iso()
    last_del = None
    for r in match_runs:
        for t in r.findall(qn('w:t')):
            t.tag = qn('w:delText')
        del_el = parse_xml(f'''<w:del {nsdecls('w')} w:id="{rev_id}" w:author="{_AUTHOR}" w:date="{date}"/>''')
        r.addprevious(del_el)
        del_el.append(r)
        last_del = del_el
    rpr = match_runs[0].find(qn('w:rPr'))
    rpr_xml = rpr.xml if rpr is not None else ''
    ins_el = parse_xml(f'''<w:ins {nsdecls('w')} w:id="{rev_id + 1}" w:author="{_AUTHOR}" w:date="{date}"><w:r>{rpr_xml}<w:t xml:space="preserve">{escape(new)}</w:t></w:r></w:ins>''')
    last_del.addnext(ins_el)

def _tracked_insert_after(anchor_p_el, text: str, rev_id: int, style_id: str | None=None):
    """新段落插在锚段（lxml 元素）之后，段落标记与内容均为插入修订（拒绝修订=
    整段消失）。返回新段元素——同段连续 insert_after 以返回值为下一次的锚
    （否则 addnext 紧跟定位段，同批多条会倒序）。style_id 非空时挂该样式
    （w:pStyle 挂 styleId：正文段=Tender Body，封面行=Tender Cover/Sub，
    由调用方按样式名解析，随锚段所在文档的模板有无自适应）。"""
    date = _now_iso()
    pstyle = f'<w:pStyle w:val="{style_id}"/>' if style_id else ''
    new_p = parse_xml(f'''<w:p {nsdecls('w')}><w:pPr>{pstyle}<w:rPr><w:ins w:id="{rev_id}" w:author="{_AUTHOR}" w:date="{date}"/></w:rPr></w:pPr><w:ins w:id="{rev_id + 1}" w:author="{_AUTHOR}" w:date="{date}"><w:r><w:t xml:space="preserve">{escape(text)}</w:t></w:r></w:ins></w:p>''')
    anchor_p_el.addnext(new_p)
    return new_p

def _tracked_fill(para, text: str, rev_id: int) -> None:
    """空格子填入：文本以 w:ins 追加进段落（拒绝修订=回到空格子）。

    只用于接受视角为空的表格单元格——段落本身存在（python-docx 建格自带空段），
    追加插入修订即可；沿用格子既有段落属性（对齐等）。
    """
    date = _now_iso()
    ins_el = parse_xml(f'''<w:ins {nsdecls('w')} w:id="{rev_id}" w:author="{_AUTHOR}" w:date="{date}"><w:r><w:t xml:space="preserve">{escape(text)}</w:t></w:r></w:ins>''')
    para._p.append(ins_el)

def _tracked_delete(para, rev_id: int) -> None:
    """段落删除修订：全部 run（含 w:ins 内，嵌套=删除先前的插入）文本转
    删除文本，段落标记本身也标删除（接受修订时段落真正消失；pPr/rPr 的
    w:del 置于最前——CT_ParaRPr 顺序）。"""
    p_el = para._p
    date = _now_iso()
    for r in list(p_el.iter(qn('w:r'))):
        del_el = parse_xml(f'''<w:del {nsdecls('w')} w:id="{rev_id}" w:author="{_AUTHOR}" w:date="{date}"/>''')
        r.addprevious(del_el)
        del_el.append(r)
        for t in r.findall(qn('w:t')):
            t.tag = qn('w:delText')
    ppr = p_el.find(qn('w:pPr'))
    if ppr is None:
        ppr = parse_xml(f"<w:pPr {nsdecls('w')}/>")
        p_el.insert(0, ppr)
    rpr = ppr.find(qn('w:rPr'))
    if rpr is None:
        rpr = parse_xml(f"<w:rPr {nsdecls('w')}/>")
        ppr.insert(0, rpr)
    rpr.insert(0, parse_xml(f'''<w:del {nsdecls('w')} w:id="{rev_id}" w:author="{_AUTHOR}" w:date="{date}"/>'''))

def _collect_rejected(node, parts: list) -> None:
    """「拒绝全部修订」视角收文本：跳过 w:ins 子树；w:t 与 w:delText 均计入。"""
    for ch in node:
        if ch.tag == qn('w:ins'):
            continue
        if ch.tag in (qn('w:t'), qn('w:delText')):
            parts.append(ch.text or '')
        _collect_rejected(ch, parts)

def _flatten_rejected(doc: Document) -> str:
    """「拒绝全部修订」视角收全文（正文段落 + 表格单元格段落，顺序稳定）。

    表格部分按 表格序→行序→格序 展开——格编辑写坏修订标记（拒绝视角文本
    变化）与正文段落一样触发落盘前自校验拒绝。合并格在 row.cells 里重复
    出现，重复收集对称存在于修订前后两侧，不影响相等性比较。
    """

    def _para_rejected(p_el) -> str | None:
        ppr = p_el.find(qn('w:pPr'))
        rpr = ppr.find(qn('w:rPr')) if ppr is not None else None
        if rpr is not None and rpr.find(qn('w:ins')) is not None:
            return None
        parts: list[str] = []
        _collect_rejected(p_el, parts)
        return ''.join(parts)
    out: list[str] = []
    for p in doc.paragraphs:
        text = _para_rejected(p._p)
        if text is not None:
            out.append(text)
    for t in doc.tables:
        for row in t.rows:
            for c in row.cells:
                for p in c.paragraphs:
                    text = _para_rejected(p._p)
                    if text is not None:
                        out.append(text)
    return '\n'.join(out)

def _collect_accepted(node, parts: list) -> None:
    """「接受全部修订」视角收文本：w:ins 内容计入、w:del 子树跳过、w:delText 不计。"""
    for ch in node:
        if ch.tag == qn('w:del'):
            continue
        if ch.tag == qn('w:t'):
            parts.append(ch.text or '')
        _collect_accepted(ch, parts)

def _accepted_text(p_el) -> str:
    parts: list[str] = []
    _collect_accepted(p_el, parts)
    return ''.join(parts)

def _accept_revisions_inplace(el) -> bool:
    """元素级「接受全部修订」压平：w:del 子树丢弃（w:delText 随之消失）、
    w:ins 剥壳内容按原序上提、段落标记修订（rPr/trPr 内的 ins/del）与格式
    变更记录（*Change）清除、表格行删除标记丢弃整行。

    返回 False=元素整体消失（段落标记删除修订且内容已删净——_tracked_delete
    形态，接受修订后整段不存在）。批注锚点（commentRangeStart/End/
    commentReference）不是修订，原样保留。
    """
    for tr in list(el.findall('.//' + qn('w:tr'))):
        trpr = tr.find(qn('w:trPr'))
        if trpr is not None and trpr.find(qn('w:del')) is not None:
            tr.getparent().remove(tr)
    paras = ([el] if el.tag == qn('w:p') else []) + el.findall('.//' + qn('w:p'))
    mark_deleted = [p for p in paras if (ppr := p.find(qn('w:pPr'))) is not None and (rpr := ppr.find(qn('w:rPr'))) is not None and (rpr.find(qn('w:del')) is not None)]
    for node in list(el.iter(qn('w:del'))):
        parent = node.getparent()
        if parent is not None:
            parent.remove(node)
    for node in list(el.iter(qn('w:ins'))):
        parent = node.getparent()
        if parent is None:
            continue
        index = list(parent).index(node)
        for ch in list(node):
            parent.insert(index, ch)
            index += 1
        parent.remove(node)
    for tag in ('w:ins', 'w:del', 'w:rPrChange', 'w:pPrChange', 'w:tblPrChange', 'w:trPrChange', 'w:sectPrChange'):
        for node in list(el.iter(qn(tag))):
            parent = node.getparent()
            if parent is not None:
                parent.remove(node)
    for p in mark_deleted:
        if _accepted_text(p).strip():
            continue
        if p is el:
            return False
        parent = p.getparent()
        if parent is not None:
            parent.remove(p)
            if parent.tag == qn('w:tc') and (not any((ch.tag in (qn('w:p'), qn('w:tbl')) for ch in parent))):
                parent.append(parse_xml(f"<w:p {nsdecls('w')}/>"))
    return True

def _style_is_heading_like(style_el) -> bool:
    """样式是否「标题类」（`_heading_style_ids` 与样式迁移剥编号共用判据）：
    段落样式名含 heading/标题（大小写不敏感，改名变体 heading 5 2 天然命中）、
    或样式定义自带 outlineLvl（素材迁入的自定义标题样式多带）。"""
    name_el = style_el.find(qn('w:name'))
    name = (name_el.get(qn('w:val')) or '').lower() if name_el is not None else ''
    ppr = style_el.find(qn('w:pPr'))
    has_outline = ppr is not None and ppr.find(qn('w:outlineLvl')) is not None
    return 'heading' in name or '标题' in name or has_outline

def _heading_style_ids(doc: Document) -> set[str]:
    """样式表里大纲标题样式的 styleId 集（判据见 `_style_is_heading_like`）。
    Word 导航窗格与自动目录按样式的大纲层级取条目。"""
    ids: set[str] = set()
    for style in doc.styles:
        if style.type != WD_STYLE_TYPE.PARAGRAPH or not style.style_id:
            continue
        if _style_is_heading_like(style.element):
            ids.add(style.style_id)
    return ids

def _demote_extra_headings(doc: Document, elements) -> int:
    """树外标题摘出大纲：拷入元素里会进大纲的段落显式设 outlineLvl=9（正文级）
    ——整本导航窗格/自动目录只剩合册器按树发的章节骨架（发标题的树对账已定，
    拷入面全是树外内容：节内小标题、素材自带章标题等）。
    判据两形态（2026-09-13 批扩）：命中标题样式的段落（pStyle∈标题样式集），与
    直接挂 outlineLvl<9 的段落（无标题样式、Word 里手点大纲级别的形态——招标
    格式件常见；`_strip_copy_residue` 已在拷贝入口剥，此处兜底存量/其他路径）。
    只改段落大纲层级，样式不动——视觉（字体字号缩进）零变化。"""
    if not elements:
        return 0
    heading_ids = _heading_style_ids(doc)
    if not heading_ids:
        return 0
    demoted = 0
    for el in elements:
        for p in ([el] if el.tag == qn('w:p') else []) + el.findall('.//' + qn('w:p')):
            ppr = p.find(qn('w:pPr'))
            pstyle = ppr.find(qn('w:pStyle')) if ppr is not None else None
            style_heading = pstyle is not None and (pstyle.get(qn('w:val')) or '') in heading_ids
            direct = ppr.find(qn('w:outlineLvl')) if ppr is not None else None
            direct_lvl = 9
            if direct is not None:
                try:
                    direct_lvl = int(direct.get(qn('w:val')) or '9')
                except ValueError:
                    direct_lvl = 9
            if not style_heading and direct_lvl >= 9:
                continue
            if ppr is None:
                ppr = parse_xml(f"<w:pPr {nsdecls('w')}/>")
                p.insert(0, ppr)
            for old in ppr.findall(qn('w:outlineLvl')):
                ppr.remove(old)
            node = parse_xml(f"""<w:outlineLvl {nsdecls('w')} w:val="9"/>""")
            anchor = None
            for tail in (qn('w:rPr'), qn('w:sectPr'), qn('w:pPrChange')):
                anchor = ppr.find(tail)
                if anchor is not None:
                    break
            if anchor is not None:
                anchor.addprevious(node)
            else:
                ppr.append(node)
            demoted += 1
    return demoted
_HEAD_LEVEL_NAME = re.compile('(?:heading|标题)\\s*([1-9])', re.I)

def _src_heading_level(src_doc: Document, sid: str) -> int:
    """源标题样式的标题级别：样式名 heading N/标题 N（含改名变体 "heading 5 2"）
    取首现 N；无名次取样式 outlineLvl+1；都无按 2（节内小标题最常见级）。"""
    style = _find_by_id(src_doc.styles.element, 'w:style', 'w:styleId', sid)
    if style is None:
        return 2
    name_el = style.find(qn('w:name'))
    m = _HEAD_LEVEL_NAME.search(name_el.get(qn('w:val')) or '' if name_el is not None else '')
    if m:
        return max(1, min(int(m.group(1)), 9))
    ppr = style.find(qn('w:pPr'))
    ol = ppr.find(qn('w:outlineLvl')) if ppr is not None else None
    if ol is not None:
        try:
            return max(1, min(int(ol.get(qn('w:val')) or '1') + 1, 9))
        except ValueError:
            pass
    return 2

def _restyle_subhead_levels(out: Document, elements, src_doc: Document, heading_ids: set[str], depth: int) -> int:
    """素材内部标题按树深降级为内建标题样式；编号由原生多级列表统一处理。

    原文不加编号字符串，树外标题的大纲收录策略仍由 _demote_extra_headings 控制。
    """
    if not elements or not heading_ids:
        return 0
    level_cache: dict[str, int] = {}
    target_cache: dict[int, str | None] = {}
    moved = 0
    for el in elements:
        for p in ([el] if el.tag == qn('w:p') else []) + el.findall('.//' + qn('w:p')):
            ppr = p.find(qn('w:pPr'))
            ps = ppr.find(qn('w:pStyle')) if ppr is not None else None
            sid = ps.get(qn('w:val')) if ps is not None else None
            if sid not in heading_ids:
                continue
            if sid not in level_cache:
                level_cache[sid] = _src_heading_level(src_doc, sid)
            target = max(2, min(depth + level_cache[sid] - 1, 9))
            if target not in target_cache:
                tid = _style_id_by_name(out, f'heading {target}')
                target_cache[target] = tid or _style_id_by_name(out, f'标题 {target}')
            tid = target_cache[target]
            if not tid:
                continue
            ps.set(qn('w:val'), tid)
            moved += 1
    return moved


def _comment_texts(doc: Document) -> dict[int, str]:
    """comment id → 批注文本（无批注部件返回空——读视图/清点不因批注缺失报错）。

    python-docx 的 Document.comments 在无部件时懒创建空部件（不落盘无副作用）。
    """
    try:
        return {c.comment_id: (c.text or '').strip() for c in doc.comments if (c.text or '').strip()}
    except Exception:
        return {}

def view_lines(doc: Document) -> list[str]:
    view = []
    comment_texts = _comment_texts(doc)
    paras = doc.paragraphs
    for i, para in enumerate(paras, 1):
        style = para.style.name if para.style is not None else '?'
        imgs = len(para._p.findall('.//' + qn('a:blip')))
        bits = f'[P{i}]（{style}）'
        if imgs:
            bits += f'〔图×{imgs}〕'
        ppr = para._p.find(qn('w:pPr'))
        rpr = ppr.find(qn('w:rPr')) if ppr is not None else None
        para_deleted = rpr is not None and rpr.find(qn('w:del')) is not None
        if para_deleted:
            bits += '〔删除修订：接受后此段消失〕'
        elif _has_tracked(para._p):
            bits += '〔已含修订标记〕'
        text = _accepted_text(para._p) or '（空段落）'
        if len(text) > _VIEW_TEXT_LIMIT:
            text = text[:_VIEW_TEXT_LIMIT] + f'…（截断，全段 {len(text)} 字，请在 Word 中查看）'
        view.append(bits + text)
    for ti, t in enumerate(doc.tables, 1):
        view.append(f'[T{ti}] 表格 {len(t.rows)}行×{len(t.columns)}列（单元格按 R行C列 寻址：edit_docx 传 table/row/col；合并格标「同左/同上」）')
        prev_cells: list = []
        for ri, row in enumerate(t.rows, 1):
            bits: list[str] = []
            last_tc = None
            for ci, cell in enumerate(row.cells, 1):
                tc = cell._tc
                above = prev_cells[ci - 1] if ci <= len(prev_cells) else None
                if tc is last_tc:
                    bits.append(f'C{ci}=（同左合并格）')
                elif above is not None and tc is above._tc:
                    bits.append(f'C{ci}=（同上合并格）')
                else:
                    text = ' / '.join((s for p in cell.paragraphs if (s := _accepted_text(p._p).strip()))) or '（空）'
                    if len(text) > _CELL_TEXT_LIMIT:
                        text = text[:_CELL_TEXT_LIMIT] + '…（截断）'
                    bits.append(f'C{ci}={text}')
                last_tc = tc
            view.append(f'[T{ti}] R{ri}：' + ' '.join(bits))
            prev_cells = list(row.cells)
    if comment_texts:
        view.append('[Word批注：元数据，非正文；不可用para/find修改批注，不应为清理旧批注重建正文；批注留待Word审阅处理]')
        view.extend(f'[批注@{loc}] {text}' for loc, text in section_comments_labeled(doc))
    head = f'共 {len(paras)} 个段落、{len(doc.tables)} 个表格（段落按 P 编号，表格按 T 编号）'
    if comment_texts:
        head += f'，待办批注 {len(comment_texts)} 条'
    view.insert(0, head)
    return view

def _migrate_images(src_doc: Document, dst_doc: Document, element) -> int:
    """把元素引用的源文档图片登记进目标文档并改写引用（按内容去重、partname 自动避让）。"""
    moved = 0
    for blip, attribute in _image_refs(element):
        rid = blip.get(attribute)
        if not rid:
            raise ValueError('采用内容有外链图片或缺失嵌入关系，须提供实际图片')
        try:
            image_part = src_doc.part.related_parts[rid]
            blob = image_part.blob
        except KeyError as e:
            raise ValueError('正文图片关系缺失，不能静默略过原图片：' + rid) from e
        # 原XML已含尺寸，元素级拷贝无需重新解码图片。直接保留部件也能保全EMF等
        # Office矢量预览，避免Image.from_file仅支持位图导致Visio图被跳过。
        package = dst_doc.part.package
        digest = hashlib.sha1(blob).hexdigest()
        target = next((p for p in package.image_parts if p.sha1 == digest), None)
        if target is None:
            target = ImagePart(package.next_partname('/word/media/image%d.' + image_part.partname.ext), image_part.content_type, blob)
            package.image_parts.append(target)
        new_rid = dst_doc.part.relate_to(target, RT.IMAGE)
        blip.set(attribute, new_rid)
        moved += 1
    # 同一块内超链接也依赖源包的r:id；只拷贝可见文字会使链接失效或错指图片。
    for hyperlink in element.iter(qn('w:hyperlink')):
        rid = hyperlink.get(qn('r:id'))
        if rid:
            relation = src_doc.part.rels[rid]
            if not relation.is_external:
                raise ValueError('尚不能可靠合并内部部件超链接，请先核查原正文')
            hyperlink.set(qn('r:id'), dst_doc.part.relate_to(relation.target_ref, relation.reltype, is_external=True))
    for embedded in element.iter(_OLE_OBJECT):
        rid = embedded.get(qn('r:id'))
        relation = src_doc.part.rels.get(rid)
        if relation is None or relation.is_external or relation.target_part.rels:
            raise ValueError('嵌入对象关系缺失或含尚不支持的依赖，不能略过原对象：' + str(rid))
        source = relation.target_part
        package = dst_doc.part.package
        target = Part(package.next_partname('/word/embeddings/oleObject%d.' + source.partname.ext), source.content_type, source.blob, package)
        embedded.set(qn('r:id'), dst_doc.part.relate_to(target, relation.reltype))
    return moved


def complete_word_elements(src, indices):
    """Prepare detached body blocks for both preflight and injection."""
    children = list(src.element.body)
    bookmark_tags = (qn('w:bookmarkStart'), qn('w:bookmarkEnd'))
    internal_bookmarks = {node.get(qn('w:id')) for node in src.element.body.iter(bookmark_tags[0])
                          if (node.get(qn('w:name')) or '').startswith(('_', 'OLE_LINK'))}
    heading_ids = _heading_style_ids(src)
    selected = []
    for index in indices:
        if index < 0 or index >= len(children):
            raise ValueError('原件元素定位已变化，请重新核对选材范围')
        el = children[index]
        if el.tag == qn('w:sectPr') or (el.tag in bookmark_tags and el.get(qn('w:id')) in internal_bookmarks):
            continue
        if el.tag not in (qn('w:p'), qn('w:tbl')):
            raise ValueError(f'原件第 {index + 1} 个元素含尚不支持完整复制的对象：{el.tag.split("}")[-1]}')
        el = deepcopy(el)
        _strip_inner_sectpr(el)
        for marker in list(el.iter(*bookmark_tags)):
            if marker.get(qn('w:id')) in internal_bookmarks:
                marker.getparent().remove(marker)
        _strip_copy_residue(el, heading_ids)
        if any(not node.get(attribute) for node, attribute in _image_refs(el)):
            raise ValueError(f'原件第 {index + 1} 个元素含外链图片或缺失嵌入关系')
        for item in el.iter():
            for name, rid in item.attrib.items():
                if not name.startswith(qn('r:id').split('}')[0] + '}'):
                    continue
                relation = src.part.rels.get(rid)
                image = (item.tag == qn('a:blip') and name == qn('r:embed')
                         or item.tag == _VML_IMAGE and name == qn('r:id'))
                supported = relation is not None and (
                    (image and not relation.is_external and relation.reltype == RT.IMAGE)
                    or (item.tag == qn('w:hyperlink') and name == qn('r:id') and relation.is_external)
                    or (item.tag == _OLE_OBJECT and name == qn('r:id') and not relation.is_external
                        and not relation.target_part.rels))
                if not supported:
                    raise ValueError(f'原件第 {index + 1} 个元素含无法完整复制的依赖：{item.tag.split("}")[-1]} {rid}')
        selected.append(el)
    if not selected:
        raise ValueError('选材范围没有可复制的段落或表格')
    return selected


def word_range_indices(mapping, ranges, body_count, *, chapter=False):
    indices = set()
    for lo, hi in ranges:
        hits = [i for i, start, end in mapping if start <= hi and end >= lo]
        if not hits:
            raise ValueError(f'L{lo}-L{hi} 未映射到任何 Word 元素')
        end = (min((i for i, start, _ in mapping if start > hi), default=body_count)
               if chapter else max(hits) + 1)
        indices.update(range(min(hits), end))
    return sorted(indices)


def _remap_copied_bookmarks(doc, elements):
    """Namespace imported bookmarks and their local references as one block."""
    markers = [node for element in elements for node in element.iter(qn('w:bookmarkStart'), qn('w:bookmarkEnd'))]
    imported = set(markers)
    occupied = [node for node in doc.element.body.iter(qn('w:bookmarkStart'), qn('w:bookmarkEnd')) if node not in imported]
    next_id = max((int(node.get(qn('w:id'))) for node in occupied if (node.get(qn('w:id')) or '').isdigit()), default=0) + 1
    names, identifiers = {}, {}
    for node in markers:
        if node.tag != qn('w:bookmarkStart'):
            continue
        old_id, old_name = node.get(qn('w:id')), node.get(qn('w:name'))
        identifiers[old_id] = str(next_id)
        next_id += 1
        if old_name:
            names[old_name] = 'bid_' + uuid.uuid4().hex[:20]
            node.set(qn('w:name'), names[old_name])
    for node in markers:
        if node.get(qn('w:id')) in identifiers:
            node.set(qn('w:id'), identifiers[node.get(qn('w:id'))])
    for element in elements:
        for node in element.iter(qn('w:hyperlink')):
            anchor = node.get(qn('w:anchor'))
            if anchor in names:
                node.set(qn('w:anchor'), names[anchor])
        for node in element.iter(qn('w:instrText'), qn('w:fldSimple')):
            text = node.text if node.tag == qn('w:instrText') else node.get(qn('w:instr'))
            if not text:
                continue
            for old, new in names.items():
                text = re.sub(r'(?<=\s)' + re.escape(old) + r'(?=\s|$)', lambda _: new, text)
                text = text.replace('"' + old + '"', '"' + new + '"')
            if node.tag == qn('w:instrText'):
                node.text = text
            else:
                node.set(qn('w:instr'), text)

def _sig_shingles(text: str) -> set[str]:
    """强归一化（只留中文与字母数字）的 10 字 shingle 集合：重复注入探测用，
    格式符号（表格竖线/视图标签/列表前缀）不参与比对。"""
    s = re.sub('[^\\u4e00-\\u9fffa-zA-Z0-9]', '', text)
    return {s[i:i + 10] for i in range(max(0, len(s) - 9))}

def _strip_inner_sectpr(el) -> None:
    """剥段落 pPr 内的分节符：素材/节文件自带的分节属性（纸向/页边距/页码
    重起）随元素拷贝会中途生效、突变节文件版式（2026-09-08 实证：横向页设置
    进入节文件）。文档级分节只归节文件自身的文末 sectPr（不在拷贝面）。"""
    ppr = el.find(qn('w:pPr'))
    if ppr is None:
        return
    for sect in ppr.findall(qn('w:sectPr')):
        ppr.remove(sect)

def _remove_leading_page_breaks(elements) -> None:
    """章节新标题已承担起页职责；只去掉其正文开始前的重复分页。"""
    for element in elements:
        if element.tag != qn('w:p'):
            return
        element.get_or_add_pPr().get_or_add_pageBreakBefore().val = False
        for node in list(element.iter()):
            if node.tag == qn('w:br') and node.get(qn('w:type')) == 'page':
                node.getparent().remove(node)
            elif (node.tag == qn('w:t') and (node.text or '').strip()) or node.tag in {
                qn('w:drawing'), qn('w:pict'), qn('w:object'), qn('w:fldChar'), qn('w:instrText'),
                qn('m:oMath'), qn('m:oMathPara'),
            }:
                return

def _strip_copy_residue(el, heading_ids: set[str] | None=None) -> None:
    """拷入卫生（2026-09-13 目录乱号批；2026-09-16 批扩标题编号剥除）：剥段落
    直接挂的大纲级别与 Word 内部书签；标题类段落整棵剥自动编号。

    大纲级别是导航元数据不是版式——「保真拷贝」不含它：招标格式件/素材段落带着
    直挂 outlineLvl 进来，轻则导航出现树外条目，重则写手在该段里改写文本后整段
    正文混进大纲（实测 P469 形态）。节内小标题要走 Heading 样式（视图可见）。
    `_` 前缀书签（_Toc/_Ref…）指向源文档自己的目录/交叉引用域，我们的文档没有
    这些域——死引用留着无意义，同段拷进多个节还会造成书签 id 重复（Word 严格
    校验可能弹修复）；普通书签保留。
    编号剥除（heading_ids 传入时生效）：标题类段落（pStyle∈源文档标题样式集，
    或直挂 outlineLvl）直挂的 numPr 整棵剥——素材多级编号标题拷进节/整本会按
    素材内部层级渲染（实测 6.1 下「1.1.2.4.1 数据项定义」）；迁入样式侧的编号
    在 `_merge_missing_styles` 同步剥。正文列表（非标题段）不动，保真如旧——
    「节内小标题不自动编号」铁则从「合册不加号」扩展到「拷入的号也摘掉」。"""
    paras = [el] if el.tag == qn('w:p') else []
    paras += el.findall('.//' + qn('w:p'))
    for p in paras:
        ppr = p.find(qn('w:pPr'))
        if ppr is None:
            continue
        direct_outline = ppr.find(qn('w:outlineLvl')) is not None
        if heading_ids is not None:
            pstyle = ppr.find(qn('w:pStyle'))
            if direct_outline or (pstyle is not None and (pstyle.get(qn('w:val')) or '') in heading_ids):
                for numpr in ppr.findall(qn('w:numPr')):
                    ppr.remove(numpr)
        for ol in ppr.findall(qn('w:outlineLvl')):
            ppr.remove(ol)
    starts = [b for b in el.iter(qn('w:bookmarkStart')) if (b.get(qn('w:name')) or '').startswith('_')]
    if not starts:
        return
    dead_ids = {b.get(qn('w:id')) for b in starts}
    for b in starts:
        parent = b.getparent()
        if parent is not None:
            parent.remove(b)
    for b in list(el.iter(qn('w:bookmarkEnd'))):
        if b.get(qn('w:id')) in dead_ids:
            parent = b.getparent()
            if parent is not None:
                parent.remove(b)
_BASE_TEMPLATE = Path(__file__).resolve().parent.parent / 'resources' / 'tender_base_template.docx'
_BODY_STYLE_NAME = 'Tender Body'
_TOC_NODE_NAME = '目录'
TEMPLATE_SETTING_KEY = 'docx_template'
BUILTIN_TEMPLATE_KEY = '__builtin__'
BUILTIN_TEMPLATE_NAME = '内置标书基准版式'

def templates_dir() -> Path:
    """用户版式文件目录（data/templates/，版式库 API 与工具共用）。"""
    from .. import config
    d = config.data_dir() / 'templates'
    d.mkdir(parents=True, exist_ok=True)
    return d

def active_template_name() -> str | None:
    """默认版式的用户文件名；None=内置基准生效。"""
    from .. import db
    return (db.get_setting(TEMPLATE_SETTING_KEY) or '').strip() or None

def list_templates_info() -> list[dict]:
    """版式库清单（读侧真值，HTTP API 与 list_templates 工具同源消费）：
    内置恒首位 + 用户版式 mtime 降序；active=命中默认位（未设默认时内置即
    默认）。stat 竞态（glob 到 stat 之间文件被删）跳行不抛。"""
    active = active_template_name()

    def _row(p: Path, *, key: str, name: str, builtin: bool) -> dict:
        st = p.stat()
        return {'name': name, 'key': key, 'builtin': builtin, 'active': key == active or (builtin and active is None), 'size': st.st_size, 'mtime': st.st_mtime}
    out = [_row(_BASE_TEMPLATE, key=BUILTIN_TEMPLATE_KEY, name=BUILTIN_TEMPLATE_NAME, builtin=True)]
    items: list[tuple[float, Path]] = []
    for p in templates_dir().glob('*.docx'):
        try:
            items.append((p.stat().st_mtime, p))
        except OSError:
            continue
    for _, p in sorted(items, reverse=True):
        try:
            out.append(_row(p, key=p.name, name=p.stem, builtin=False))
        except OSError:
            continue
    return out

def _active_template_path() -> Path:
    name = active_template_name()
    path = templates_dir()/name if name else _BASE_TEMPLATE
    if not path.is_file():raise ValueError('所选Word版式文件不存在，请在资料库重新选择版式')
    return path

def _blank_from(template: Path) -> Document:
    """从指定版式文件起建空白文档（剥离自带的样式示例段，只留 sectPr）。"""
    doc = Document(str(template))
    body = doc.element.body
    for child in list(body):
        if child.tag != qn('w:sectPr'):
            body.remove(child)
    for variables in doc.settings.element.findall(qn('w:docVars')):
        for variable in list(variables):
            if (variable.get(qn('w:name')) or '').startswith(_ORIGINAL_VAR_PREFIX):
                variables.remove(variable)
    return doc

def _new_document() -> Document:
    """从默认版式起建（格式与内容分离：版式全部活在版式文件 styles.xml；
    默认位=app_settings 的用户版式，缺省内置基准，由 scripts/
    make_base_template.py 生成维护；代码只挂样式名）。

    版式文件 body 带样式示例段（打开可直观预览/改版式），起建时整段剥离
    （body 只留 sectPr=版面/页脚），示例永不进入节文件与合册。所选版式文件缺失时明确报错，不使用其他模板。"""
    tpl = _active_template_path()
    doc = _blank_from(tpl)
    from ..services import document_format
    document_format.apply(doc, document_format.rules(_task_id()) if _task_id() else {})
    return doc

def _body_style(doc: Document):
    """Tender Body 样式对象，版式文件不带时返回 None（正文段回落 Normal，
    建节不因换版式缺样式名而失败）。"""
    try:
        return doc.styles[_BODY_STYLE_NAME]
    except KeyError:
        return None

def _style_id_by_name(doc: Document, name: str) -> str | None:
    """按样式名解析 styleId（w:pStyle 的 w:val 挂的是 styleId 不是样式名），
    无此样式返回 None——调用方回落默认样式，换版式缺样式名不失败。"""
    try:
        return doc.styles[name].element.get(qn('w:styleId'))
    except KeyError:
        return None

def _ensure_body_style(p_el, style_id: str) -> None:
    """无样式引用的素材正文段挂版式正文样式（素材拷贝归顺版式，2026-09-08
    用户拍板：素材归顺、招标格式件保真）：获得标书正文缩进/行距/对齐；
    已带样式引用（内置标题自动吃宿主定义、自定义样式走保真迁移）与表格整表
    保持原样——某段自定义素材该不该归顺是语义判断，归写作流程的改写适配
    步骤，机械层不做。"""
    ppr = p_el.find(qn('w:pPr'))
    if ppr is None:
        ppr = parse_xml(f"<w:pPr {nsdecls('w')}/>")
        p_el.insert(0, ppr)
    if ppr.find(qn('w:pStyle')) is None:
        ppr.insert(0, parse_xml(f'''<w:pStyle {nsdecls('w')} w:val="{style_id}"/>'''))

def _find_by_id(root, tag: str, attr: str, val: str):
    for e in root.findall(qn(tag)):
        if e.get(qn(attr)) == val:
            return e
    return None

def _style_name(style_el) -> str:
    ne = style_el.find(qn('w:name'))
    return ((ne.get(qn('w:val')) if ne is not None else '') or '').strip()

def _norm_style_xml(style_el) -> bytes:
    """样式定义归一化比对键：剥 styleId 属性、rsid 编辑痕迹与 default 标记
    （文档内部门牌/编辑元数据，非定义内容）——撞 id 时「定义是否等价」的判据。"""
    e = deepcopy(style_el)
    e.attrib.pop(qn('w:styleId'), None)
    e.attrib.pop(qn('w:default'), None)
    for k in list(e.attrib):
        if k.split('}')[-1].lower().startswith('rsid'):
            e.attrib.pop(k)
    return etree.tostring(e)

def _free_style_id(taken: set[str]) -> str:
    """分配未用的数字样式 id（目标既有 id 混有非数字名，数字递增最稳）。"""
    n = 1
    while str(n) in taken:
        n += 1
    return str(n)
_NUM_STYLE_GUARD_NAMES = {f'heading {i}' for i in range(1, 10)} | {f'标题 {i}' for i in range(1, 10)} | {'normal', '正文'}

def _sanitize_num_style_links(abs_el, dst_styles_root, id_remap: dict[str, str]) -> None:
    """迁入编号定义的样式绑定（lvl/pStyle）改写与防线：值按样式 id 重映射表
    改写（样式撞 id 换新 id 后链接不改写=绑到目标里同 id 的无关样式）；解析到
    目标内建标题/Normal 样式的链接剥除（见 _NUM_STYLE_GUARD_NAMES）。"""
    for lv in abs_el.findall(qn('w:lvl')):
        ps = lv.find(qn('w:pStyle'))
        if ps is None:
            continue
        v = ps.get(qn('w:val')) or ''
        if v in id_remap:
            v = id_remap[v]
            ps.set(qn('w:val'), v)
        target = _find_by_id(dst_styles_root, 'w:style', 'w:styleId', v)
        if target is not None and _style_name(target).lower() in _NUM_STYLE_GUARD_NAMES:
            lv.remove(ps)

def _merge_missing_numbering(src_doc: Document, dst_doc: Document, elements, style_id_remap: dict[str, str] | None=None) -> int:
    """编号定义迁移：按定义内容判定沿用，id 冲突时重映射——拷贝元素的编号引用
    解析到与源文档相同的定义，并改写 elements 上的引用。

    numbering id 只是文档内部门牌号：建节模板自带 numId 1-9/abstractNumId
    0-8，素材（历史标书）的 id 同样从小数字分配——同 id 不代表同定义，沿用
    目标定义会让中文编号静默变圆点、多级编号错位（2026-09-08 review 实证）。
    迁移规则：
    - dst 缺该 numId：原 id 迁入（abstractNumId 同缺则原 id 齐迁；abstractNumId
      相撞且定义不同则 abstractNum 换新 id 迁入，num 改指向新 id）；
    - dst 已有同 numId：定义内容等价才沿用；不同则分配未用的新 numId 迁入
      源定义并改写引用；
    - 同一次调用内同 numId 共享映射（块内列表编号连续）；跨调用不复用——
      不同素材块的同定义列表保持独立序列（各自从 1 开始，贴近原文语义）；
    - w:numStyleLink（num 链编号样式）不重映射，沿用目标定义——编号样式
      多为内建、语义跨文档一致。
    style_id_remap（随 `_merge_missing_styles` 返回）：迁入 abstractNum 的
    lvl/pStyle 样式绑定按表改写；解析到目标内建标题/Normal 的绑定剥除
    （`_sanitize_num_style_links`，2026-09-13 批——素材多级编号定义自带
    「heading N」绑定，不改写会绑到别人的样式甚至骨架样式上）。
    """
    try:
        src_root = src_doc.part.numbering_part.element
        dst_root = dst_doc.part.numbering_part.element
    except Exception:
        return 0
    used = sorted({n.get(qn('w:val')) for el in elements for n in el.findall('.//' + qn('w:numId')) if n.get(qn('w:val'))})
    if not used:
        return 0

    def norm_num(num_el) -> bytes:
        e = deepcopy(num_el)
        e.attrib.pop(qn('w:numId'), None)
        ref = e.find(qn('w:abstractNumId'))
        if ref is not None:
            e.remove(ref)
        return etree.tostring(e)

    def norm_abs(abs_el) -> bytes:
        e = deepcopy(abs_el)
        e.attrib.pop(qn('w:abstractNumId'), None)
        for t in ('w:nsid', 'w:tmpl'):
            for x in e.findall(qn(t)):
                e.remove(x)
        return etree.tostring(e)

    def def_key(root, nid: str) -> tuple[bytes, bytes] | None:
        num = _find_by_id(root, 'w:num', 'w:numId', nid)
        if num is None:
            return None
        ref = num.find(qn('w:abstractNumId'))
        abs_e = _find_by_id(root, 'w:abstractNum', 'w:abstractNumId', ref.get(qn('w:val'))) if ref is not None else None
        return (norm_num(num), norm_abs(abs_e) if abs_e is not None else b'')
    dst_nums = {n.get(qn('w:numId')): n for n in dst_root.findall(qn('w:num'))}
    dst_abs = {a.get(qn('w:abstractNumId')): a for a in dst_root.findall(qn('w:abstractNum'))}

    def _ints(ids) -> set[int]:
        out = set()
        for k in ids:
            try:
                out.add(int(k))
            except (TypeError, ValueError):
                continue
        return out
    free_num = max(_ints(dst_nums), default=0) + 1
    free_abs = max(_ints(dst_abs), default=0) + 1

    def add_abs(src_aid: str, new_aid: str | None=None) -> str:
        """迁 abstractNum（new_aid 缺省保留原 id）；abstractNum 必须排在全部 num 之前。
        迁入即过样式绑定防线（pStyle 改写+内建保护）。"""
        a = deepcopy(_find_by_id(src_root, 'w:abstractNum', 'w:abstractNumId', src_aid))
        aid = new_aid or src_aid
        a.set(qn('w:abstractNumId'), aid)
        _sanitize_num_style_links(a, dst_doc.styles.element, style_id_remap or {})
        first_num = dst_root.find(qn('w:num'))
        if first_num is not None:
            first_num.addprevious(a)
        else:
            dst_root.append(a)
        dst_abs[aid] = a
        return aid
    remap: dict[str, str] = {}
    moved = 0
    for nid in used:
        key = def_key(src_root, nid)
        if key is None:
            continue
        src_num = _find_by_id(src_root, 'w:num', 'w:numId', nid)
        if src_num.find(qn('w:numStyleLink')) is not None:
            continue
        if nid in dst_nums and def_key(dst_root, nid) == key:
            remap[nid] = nid
            continue
        ref = src_num.find(qn('w:abstractNumId'))
        src_aid = ref.get(qn('w:val')) if ref is not None else None
        new_aid = src_aid
        if src_aid:
            existing = dst_abs.get(src_aid)
            if existing is None:
                add_abs(src_aid)
            elif norm_abs(existing) != key[1]:
                new_aid = add_abs(src_aid, str(free_abs))
                free_abs += 1
        new_num = deepcopy(src_num)
        new_nid = nid
        if nid in dst_nums:
            while str(free_num) in dst_nums:
                free_num += 1
            new_nid = str(free_num)
            free_num += 1
        new_num.set(qn('w:numId'), new_nid)
        if src_aid and new_aid != src_aid:
            new_num.find(qn('w:abstractNumId')).set(qn('w:val'), new_aid)
        dst_root.append(new_num)
        dst_nums[new_nid] = new_num
        remap[nid] = new_nid
        moved += 1
    for el in elements:
        for n in el.findall('.//' + qn('w:numId')):
            v = n.get(qn('w:val'))
            if v in remap and remap[v] != v:
                n.set(qn('w:val'), remap[v])
    return moved

def _merge_missing_styles(src_doc: Document, dst_doc: Document, elements) -> tuple[int, dict[str, str]]:
    """把元素引用而目标缺定义的样式（段落/字符/表格样式）从源拷过来。

    元素级拷贝沿用源文档样式引用——目标缺定义时 Word 回退默认样式，自定义样式
    （带编号的标题、特殊字体段落）会丢观感。依赖链（basedOn/link/next 指向的
    样式、样式自身的编号引用）递归补齐；源也没有的（如内建样式 id 差异）不硬造。

    去重双维（2026-09-13 目录乱号批，实测素材自带「heading 2 同名+挂编号」样式
    迁入后 WPS/LibreOffice 按名解析把整本 98 行正文套上连续序号）：
    - **同 styleId**：与目标同 id 的样式**同名**（内建标题/通用样式跨文档同款，
      素材标题段沿用宿主定义——2026-09-08「素材归顺、招标件保真」拍板）或定义
      等价（`_norm_style_xml`）→ 沿用宿主定义（原行为）；同 id **异名**（不同
      素材生成器的数字 id 空间撞车，id 先到先得随合并序漂移）→ 分配未用新 id
      迁入并改写引用（元素上的 pStyle/rStyle/tblStyle 与迁入簇内部的
      basedOn/link/next）——此前静默跳过会把拷贝段绑到目标里同 id 的无关样式。
    - **同名**（大小写不敏感，含内建 heading N/normal 等）：迁入副本改名
      （"name 2"、"name 3"…直到唯一）——Word/WPS/LibreOffice 对样式存在按名
      解析路径，同名并存会让素材的编号/格式挂到全部同名段落；改名只断名字
      合并路径，styleId 绑定与观感不变。
    - **迁入标题样式剥编号**（2026-09-16，「素材自有编号保真」拍板收窄）：标题类
      段落样式（`_style_is_heading_like`，改名变体天然命中）迁入时剥掉样式定义
      里的 numPr——样式级编号与段落直挂 numPr（拷入卫生层剥）是素材编号标题的
      两条通道，只剥段落级=样式照旧出号。在下方编号迁移触发前剥，仅被标题样式
      引用的编号定义随之不再迁入（numbering.xml 不留孤儿）；正文列表样式不命中
      判据，编号定义照常迁入保真。
    - 迁入副本剥 `w:default`（源文档的默认样式标记不顶掉目标默认）。
    返回 (迁入数, 源styleId→目标styleId 重映射表)——调用方传给
    `_merge_missing_numbering` 改写 abstractNum 的 pStyle 绑定。
    """
    src_root = src_doc.styles.element
    dst_root = dst_doc.styles.element
    have_ids = {s.get(qn('w:styleId')) for s in dst_root.findall(qn('w:style'))}
    have_names = {_style_name(s).lower() for s in dst_root.findall(qn('w:style')) if _style_name(s)}
    pending = {r.get(qn('w:val')) for el in elements for tag in ('w:pStyle', 'w:rStyle', 'w:tblStyle') for r in el.findall('.//' + qn(tag)) if r.get(qn('w:val'))}
    id_remap: dict[str, str] = {}
    migrated: list = []
    visited: set[str] = set()
    moved = 0
    while pending:
        sid = pending.pop()
        if not sid or sid in visited:
            continue
        visited.add(sid)
        src_style = _find_by_id(src_root, 'w:style', 'w:styleId', sid)
        if src_style is None:
            continue
        new_sid = sid
        if sid in have_ids:
            existing = _find_by_id(dst_root, 'w:style', 'w:styleId', sid)
            if existing is not None and (_style_name(existing).lower() == _style_name(src_style).lower() or _norm_style_xml(existing) == _norm_style_xml(src_style)):
                continue
            new_sid = _free_style_id(have_ids)
        new_style = deepcopy(src_style)
        new_style.set(qn('w:styleId'), new_sid)
        new_style.attrib.pop(qn('w:default'), None)
        name = _style_name(new_style)
        if name:
            if name.lower() in have_names:
                k = 2
                while f'{name} {k}'.lower() in have_names:
                    k += 1
                name = f'{name} {k}'
                new_style.find(qn('w:name')).set(qn('w:val'), name)
            have_names.add(name.lower())
        if new_style.get(qn('w:type')) == 'paragraph' and _style_is_heading_like(new_style):
            style_ppr = new_style.find(qn('w:pPr'))
            if style_ppr is not None:
                for numpr in style_ppr.findall(qn('w:numPr')):
                    style_ppr.remove(numpr)
        dst_root.append(new_style)
        have_ids.add(new_sid)
        if new_sid != sid:
            id_remap[sid] = new_sid
        migrated.append(new_style)
        moved += 1
        for tag in ('w:basedOn', 'w:link', 'w:next'):
            ref = src_style.find(qn(tag))
            val = ref.get(qn('w:val')) if ref is not None else None
            if val and val not in visited:
                pending.add(val)
    if id_remap:
        for el in list(elements) + migrated:
            for tag in ('w:pStyle', 'w:rStyle', 'w:tblStyle', 'w:basedOn', 'w:link', 'w:next'):
                for r in el.findall('.//' + qn(tag)):
                    v = r.get(qn('w:val'))
                    if v in id_remap:
                        r.set(qn('w:val'), id_remap[v])
    if migrated:
        _merge_missing_numbering(src_doc, dst_doc, migrated, style_id_remap=id_remap)
    return (moved, id_remap)

def _merge_missing_comments(src_doc: Document, dst_doc: Document, elements) -> int:
    """把拷贝元素引用的源文档批注迁入目标文档（id 重映射，与编号迁移同构）。

    随段落 deepcopy 拷入的 commentRangeStart/End/commentReference 引用的是源文档
    comments part 的 id——不迁移则批注悬空丢失。只迁拷贝元素实际引用的条目（跳过
    被丢弃的节标题段上的锚），源里查不到的陈旧标记就地摘除防悬空。
    """
    markers = (qn('w:commentRangeStart'), qn('w:commentRangeEnd'), qn('w:commentReference'))
    nodes: list = []
    refs: set[str] = set()
    for el in elements:
        for m in el.iter(*markers):
            nodes.append(m)
            refs.add(m.get(qn('w:id')) or '')
    if not nodes:
        return 0
    id_map: dict[str, str] = {}
    for cid in sorted(refs):
        if not cid.isdigit():
            continue
        src_c = src_doc.comments.get(int(cid))
        if src_c is None:
            continue
        new_c = dst_doc.comments.add_comment(text=src_c.text or '', author=src_c.author or _COMMENT_AUTHOR, initials=src_c.initials or 'AI')
        id_map[cid] = str(new_c.comment_id)
    for m in nodes:
        old = m.get(qn('w:id')) or ''
        if old in id_map:
            m.set(qn('w:id'), id_map[old])
        else:
            m.getparent().remove(m)
    return len(id_map)


def _retain_title_comment_anchors(source_title, target):
    """原节标题由合册标题替代时，把其批注锚点移到同一章节的新标题。"""
    starts = list(source_title.iter(qn('w:commentRangeStart')))
    for marker in reversed(starts):
        target.insert(1 if target.find(qn('w:pPr')) is not None else 0, deepcopy(marker))
    for marker in source_title.iter(qn('w:commentRangeEnd')):
        target.append(deepcopy(marker))
    for marker in source_title.iter(qn('w:commentReference')):
        run = OxmlElement('w:r'); run.append(deepcopy(marker)); target.append(run)

def _tool_guard(label: str):
    """工具体兜底：意外异常（损坏 docx、IO 失败等）转失败文案返回，不打崩 run。

    工具铁律：外部输入（用户上传的招标/素材原件）半截或损坏是现实输入，
    Document()/save 抛出的非 ValueError 异常必须转字符串；具体的人话报错
    （ValueError 分支）优先于本兜底。
    """

    def deco(fn):

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except Exception as e:
                return f'[{label}失败] {type(e).__name__}: {e}'
        return wrapper
    return deco

def _shade_cell(cell, fill: str) -> None:
    """单元格底纹（w:shd 直接写 tcPr，不依赖样式表——换版式不失败）。"""
    tc_pr = cell._tc.get_or_add_tcPr()
    tc_pr.append(parse_xml(f'''<w:shd {nsdecls('w')} w:val="clear" w:color="auto" w:fill="{fill}"/>'''))

def _apply_table_borders(tbl) -> None:
    """细灰边框直接写 tblPr——不依赖 Table Grid 样式名（用户版式可能没有该名，
    无边框的表格观感即残；生成表格全部自带边框，样式名零依赖）。"""
    edges = ''.join((f'<w:{e} w:val="single" w:sz="4" w:space="0" w:color="999999"/>' for e in ('top', 'left', 'bottom', 'right', 'insideH', 'insideV')))
    tbl._tbl.tblPr.append(parse_xml(f"<w:tblBorders {nsdecls('w')}>{edges}</w:tblBorders>"))

def _caption_style(doc: Document):
    """图注/表题样式：Tender Caption（合册按样式名识别做全局重编号）；版式缺该
    样式时回落正文样式——建表不因换版式失败，编号侧缺样式=跳过重编号不误伤。"""
    try:
        return doc.styles[_CAPTION_STYLE_NAME]
    except KeyError:
        return _body_style(doc)

def _add_caption(doc: Document, text: str) -> object:
    """图注/表题居中段（中文文档惯例：表题在表格上方、图注在图示下方——调用方
    控制与表格的先后顺序即落对位置）。"""
    para = doc.add_paragraph(text.strip(), style=_caption_style(doc))
    para.alignment = WD_ALIGN_PARAGRAPH.CENTER
    return para

def _avail_width(doc: Document):
    """版心宽度（EMU）；取不到回落 15cm——生成表格的列宽按它比例分配。"""
    try:
        sec = doc.sections[-1]
        w = sec.page_width - sec.left_margin - sec.right_margin
        if isinstance(w, int) and w > 0:
            return w
    except (IndexError, TypeError):
        pass
    return Cm(15)

def _set_col_widths(tbl, ratios: list[float], avail) -> None:
    """按比例分配列宽（禁 autofit + gridCol/逐格 tcW 双写——单写 gridCol 在部分
    Word 版本会被内容自配覆盖）。须在 cell.merge 之前调用。"""
    tbl.autofit = False
    total = sum(ratios) or 1.0
    widths = [int(avail * r / total) for r in ratios]
    for i, w in enumerate(widths):
        tbl.columns[i].width = w
        for row in tbl.rows:
            row.cells[i].width = w

def _grid_table(doc: Document, grid: list[list[dict]], ratios: list[float]):
    """格子规格网格 → docx 表格（纯机械渲染后端，W1 数据表/W2 图示共用）：
    逐格落 text/fill/bold/center，自带细灰边框，列宽按 ratios 比例分版心。
    格子 dict 键均可省：text（默认空）、fill（默认无底纹）、bold、center。"""
    tbl = doc.add_table(rows=len(grid), cols=len(grid[0]))
    _apply_table_borders(tbl)
    _set_col_widths(tbl, ratios, _avail_width(doc))
    for r, row in enumerate(grid):
        for c, spec in enumerate(row):
            cell = tbl.cell(r, c)
            para = cell.paragraphs[0]
            text = str(spec.get('text', ''))
            if text:
                run = para.add_run(text)
                if spec.get('bold'):
                    run.bold = True
            if spec.get('center'):
                para.alignment = WD_ALIGN_PARAGRAPH.CENTER
            fill = spec.get('fill')
            if fill:
                _shade_cell(cell, fill)
    return tbl

def _pad_row(cells: list, ncols: int) -> list:
    """行补齐/截断到列数（模型少给多给一格都不至于建废表）。"""
    return (list(cells) + [''] * ncols)[:ncols]

def _cell_str(v) -> str:
    return str(v) if v is not None else ''

def _parse_body_blocks(blocks: list[dict]) -> tuple[list[dict] | None, str | None]:
    """校验已按工具参数类型接收的正文块。"""
    if not isinstance(blocks, list) or not blocks:
        return (None, 'body 须为非空数组（每块包含 type 和相应内容）')
    norm: list[dict] = []
    for i, blk in enumerate(blocks):
        if not isinstance(blk, dict):
            return (None, f'body 第 {i + 1} 块不是对象')
        btype = blk.get('type')
        if btype == 'p':
            text = _cell_str(blk.get('text')).strip()
            if 'text' not in blk or not isinstance(blk['text'], str):
                return (None, f'body 第 {i + 1} 块 p 缺 text')
            norm.append({'type': 'p', 'text': text, 'style': str(blk.get('style') or '').strip(),
                         'inline_tokens': blk.get('inline_tokens'), 'prefix': blk.get('prefix', ''),
                         'list_depth': blk.get('list_depth', 0)})
        elif btype == 'table':
            header = blk.get('header') or []
            rows = blk.get('rows')
            if not isinstance(header, list) or any((not isinstance(h, str) for h in header)):
                return (None, f'body 第 {i + 1} 块 table 的 header 须为字符串数组（可省略）')
            if len(header) > _MAX_TABLE_COLS:
                return (None, f'body 第 {i + 1} 块 table 列数 {len(header)} 超上限（≤{_MAX_TABLE_COLS}，列多请拆表或换横向表述）')
            if not isinstance(rows, list) or not rows:
                return (None, f'body 第 {i + 1} 块 table 缺 rows（二维字符串数组）')
            if len(rows) > _MAX_TABLE_ROWS:
                return (None, f'body 第 {i + 1} 块 table 行数 {len(rows)} 超上限（≤{_MAX_TABLE_ROWS}，超长表请拆节或精简）')
            for r, row in enumerate(rows, 1):
                if not isinstance(row, list) or any((not isinstance(v, (str, int, float)) for v in row)):
                    return (None, f'body 第 {i + 1} 块 table 第 {r} 行不是字符串数组')
                if header and len(row) > len(header):
                    return (None, f'body 第 {i + 1} 块 table 第 {r} 行 {len(row)} 列超过 header 的 {len(header)} 列——多出的列并入合适列，或补全 header；列不足可省略（自动留空）')
            ncols = len(header) or max((len(r) for r in rows))
            if ncols > _MAX_TABLE_COLS:
                return (None, f'body 第 {i + 1} 块 table 列数 {ncols} 超上限（≤{_MAX_TABLE_COLS}）')
            rows_n = [_pad_row([_cell_str(v) for v in row], ncols) for row in rows]
            for r, row in enumerate(rows_n, 1):
                for c, v in enumerate(row, 1):
                    if len(v) > _MAX_CELL_CHARS:
                        return (None, f'body 第 {i + 1} 块 table 第 {r} 行第 {c} 格 {len(v)} 字超上限（≤{_MAX_CELL_CHARS}，长文放段落不放格）')
            norm.append({'type': 'table', 'caption': _cell_str(blk.get('caption')).strip(), 'header': [h.strip() for h in header], 'rows': rows_n,
                         'table_tokens': blk.get('table_tokens')})
        else:
            return (None, f'body 第 {i + 1} 块 type 非法（{btype}，须 p 或 table）')
    return (norm, None)

def _add_data_table(doc: Document, header: list[str], rows: list[list[str]]):
    """普通数据表：表头行加粗+浅灰底纹居中，数据行不加修饰（可编辑、validate
    可读格文本——承诺数据落格不落图）。"""
    ncols = len(header) if header else max((len(r) for r in rows))
    grid: list[list[dict]] = []
    if header:
        grid.append([{'text': h, 'bold': True, 'fill': _DIAG_ITEM_FILL, 'center': True} for h in header])
    for row in rows:
        grid.append([{'text': v} for v in _pad_row(row, ncols)])
    return _grid_table(doc, grid, [1.0] * ncols)

def _markdown_body_blocks(content: str) -> list[dict]:
    """Parse model-authored Markdown into the existing Word block contract."""
    from ..markdown import parse_markdown, inline_text
    blocks = []
    heading = None
    in_table = False
    in_header = False
    row = None
    table_header = []
    table_rows = []
    table_tokens = []
    token_row = None
    lists = []
    items = []
    for token in parse_markdown(content):
        kind = token.type
        if kind in ('fence', 'code_block'):
            if (token.info or '').strip().lower() in ('mermaid', 'html'):
                raise ValueError('图示代码须使用图示工具，不能当作普通文本插入')
            blocks.append({'type': 'p', 'text': token.content.rstrip('\n')})
            continue
        if kind == 'html_block':
            if re.fullmatch(r'(?:\s*<br\s*/?>\s*)+', token.content, re.I):
                blocks.extend({'type': 'p', 'text': ''} for _ in re.finditer(r'<br\s*/?>', token.content, re.I))
                continue
            raise ValueError('不支持 HTML 块，请使用 Markdown 或图示工具')
        if kind == 'heading_open':
            heading = min(int(token.tag[1:]) + 1, 9)
        elif kind == 'heading_close':
            heading = None
        elif kind in ('bullet_list_open', 'ordered_list_open'):
            lists.append({'ordered': kind == 'ordered_list_open', 'next': int(token.attrGet('start') or 1)})
        elif kind in ('bullet_list_close', 'ordered_list_close'):
            lists.pop()
        elif kind == 'list_item_open':
            current = lists[-1]
            prefix = f"{current['next']}. " if current['ordered'] else '• '
            current['next'] += 1
            items.append(prefix)
        elif kind == 'list_item_close':
            items.pop()
        elif kind == 'table_open':
            in_table, table_header, table_rows, table_tokens = True, [], [], []
        elif kind == 'table_close':
            if not table_rows:
                raise ValueError('表格至少需要一行数据')
            blocks.append({'type': 'table', 'header': table_header, 'rows': table_rows, 'table_tokens': table_tokens})
            in_table = False
        elif kind == 'thead_open':
            in_header = True
        elif kind == 'thead_close':
            in_header = False
        elif kind == 'tr_open':
            row = []
            token_row = []
        elif kind == 'tr_close':
            if in_header:
                table_header = row
            else:
                table_rows.append(row)
            table_tokens.append(token_row)
            row = None
        elif kind == 'inline':
            if any(child.type == 'image' for child in (token.children or [])):
                raise ValueError('图片请使用 docx_image_insert，不支持 Markdown 图片')
            if any(child.type == 'html_inline' and not re.fullmatch(r'<br\s*/?>', child.content, re.I) for child in (token.children or [])):
                raise ValueError('不支持行内 HTML，请使用 Markdown 或普通文字')
            text = inline_text(token.children or []).strip()
            if in_table and row is not None:
                row.append(text)
                token_row.append(token.children or [])
            elif text:
                prefix = items[-1] if items else ''
                if items:
                    items[-1] = ''
                block = {'type': 'p', 'text': prefix + text, 'prefix': prefix,
                         'list_depth': len(lists), 'inline_tokens': token.children or []}
                if heading:
                    block['style'] = f'Heading {heading}'
                blocks.append(block)
    if not blocks:
        raise ValueError('正文为空')
    return blocks

def _append_markdown_runs(paragraph, tokens, prefix=''):
    """Preserve ordinary inline emphasis, line breaks and hyperlink targets."""
    from docx.opc.constants import RELATIONSHIP_TYPE
    from docx.oxml import OxmlElement
    if prefix:
        paragraph.add_run(prefix)
    bold = italic = False
    link = None
    for token in tokens:
        kind = token.type
        if kind == 'strong_open': bold = True
        elif kind == 'strong_close': bold = False
        elif kind == 'em_open': italic = True
        elif kind == 'em_close': italic = False
        elif kind == 'link_open':
            target = token.attrGet('href') or ''
            if not target.startswith(('https://', 'http://', 'mailto:')):
                raise ValueError('仅支持 http、https 或 mailto 链接')
            link = OxmlElement('w:hyperlink')
            rid = paragraph.part.relate_to(target, RELATIONSHIP_TYPE.HYPERLINK, is_external=True)
            link.set(qn('r:id'), rid)
            paragraph._p.append(link)
        elif kind == 'link_close': link = None
        elif kind in ('text', 'code_inline', 'softbreak', 'hardbreak', 'html_inline'):
            value = '\n' if kind in ('softbreak', 'hardbreak', 'html_inline') else token.content
            if not value:
                continue
            run = paragraph.add_run(value)
            run.bold, run.italic = bold, italic
            if kind == 'code_inline':
                run.font.name = 'Consolas'
            if link is not None:
                link.append(run._r)
        else:
            raise ValueError(f'不支持的行内 Markdown：{kind}')

def _word_template(task_id, relative):
    from .validate_analysis import citation_ranges
    _, directory, _ = body_contract.load_directory(task_id)
    for volume in (directory or {}).get('response_documents', []):
        prefix = body_contract.volume_key(body_contract.document_name(volume)) + '/' if body_contract.multi_volume(directory) else ''
        for node in body_contract._iter_nodes(volume.get('directory') or []):
            path = 'body/' + prefix + body_contract.sanitize_name(body_contract.section_identity(node)) + '.docx'
            if path != relative or node.get('交付形态') != '模板或附件填充':
                continue
            from ..services.source_evidence import documents
            names = [doc['name'] for doc in documents(task_id, 'analysis')]
            if any(name.lower().endswith('.docx') for name, _, _ in citation_ranges(node.get('依据', ''), names, {'file': None})):
                return node
    return None


@_tool_guard('创建')
def docx_section_create(path: BodyDocxPath, title: str, markdown: str='', replace: bool=False) -> str:
    """创建正文节 docx 文件（work/body/ 下，每节一文件）。

    用途：tender-body 正文阶段为一节建档（标题 + 可选初始内容）。已存在默认不
    覆盖（防误清已写内容）；**重写本节传 replace=true**（用户裁决的重写范围），
    旧版自动入恢复点栈（保留最近 3 版，文件名不变旁挂 .restorepoints/ 目录）。
    Args:
        path: 相对任务 work/ 的路径，如 body/技术部分/3.1 需求分析.docx（必须带 .docx）
        title: 节标题（写入文档一级标题样式，进目录域）
        markdown: 可选 Markdown 正文字符串，支持段落、标题、列表和表格，转换为原生 Word 结构。
               有 Word 原件的模板或附件填充节点须省略，建空节后注入原件，再用 edit_docx 填空。
               建空节供素材注入或封面定向排版时可省略；图示和原件用对应工具。
        replace: 已存在的节重写时传 true；默认 false 不覆盖
    """
    task_id = _task_id()
    if not task_id:
        return '[创建失败] 当前会话未归属任务'
    try:
        dst, rel = _dest_path(task_id, path, must_exist=False)
    except ValueError as e:
        return f'[创建失败] {e}'
    blocks: list[dict] | None = None
    if markdown:
        from ..services.writing_plan import for_section
        planned = for_section(task_id, rel)
        if not any(row['用途'] in {'事实填空', '排版', '用户授权撰写'} for row in planned):
            return '[创建失败] 本节应复制所选原件/完整章节或批注缺口，不能用 Markdown 自行重写；请省略 markdown 建空节后按指引注入'
        if _word_template(task_id, rel):
            return '[创建失败] 本节为有 Word 原件的模板或附件填充节点，不能用 Markdown 重新编写。请省略 markdown 建空节；招标格式用 docx_source_inject 按完整格式区段注入，再用 edit_docx 只填必要空位，保留原文条款和表格；证明材料用 docx_image_insert 插入实际原件，缺料用批注。'
        try:
            body = _markdown_body_blocks(markdown)
        except ValueError as error:
            return f'[创建失败] Markdown 正文无法转换：{error}'
        if body and body[0].get('style') == 'Heading 2' and body[0].get('text', '').strip() == title.strip():
            body = body[1:]
        if not body:
            return '[创建失败] Markdown 正文只有章节标题，请补充内容'
        blocks, err = _parse_body_blocks(body)
        if err:
            return f'[创建失败] {err}'
    replaced = False
    with _docx_path_lock(dst):
        if dst.exists():
            if not replace:
                existing = Document(str(dst))
                view = view_lines(existing)
                return (f'[创建失败] work/{rel} 已存在，保留现稿；请使用下方实际段落继续，不要重复创建。只有明确授权重写才传 replace=true。\n'
                        + '\n'.join(view[:30]) + ('\n（视图已截断，完整内容请调用 docx_section_read）' if len(view) > 30 else ''))
            _rotate_restore_point(dst)
            replaced = True
        doc = _new_document()
        doc.add_heading(title.strip() or '未命名', 1)
        body_style = _body_style(doc)
        n_init = 0
        n_tables = 0
        if blocks is not None:
            for blk in blocks:
                if blk['type'] == 'p':
                    style_name = blk['style'] or (body_style.name if body_style else None)
                    if blk['style'] and not _style_id_by_name(doc, blk['style']):
                        return f"[创建失败] 未找到段落样式：{blk['style']}；请使用模板中已有样式或省略 style"
                    if blk['inline_tokens'] is not None:
                        from docx.shared import Pt
                        paragraph = doc.add_paragraph(style=style_name)
                        if blk['list_depth'] > 1:
                            paragraph.paragraph_format.left_indent = Pt(18 * (blk['list_depth'] - 1))
                        try:
                            _append_markdown_runs(paragraph, blk['inline_tokens'], blk['prefix'])
                        except ValueError as error:
                            return f'[创建失败] Markdown 正文无法转换：{error}'
                    else:
                        doc.add_paragraph(blk['text'], style=style_name)
                    n_init += 1
                else:
                    if blk['caption']:
                        _add_caption(doc, blk['caption'])
                    table = _add_data_table(doc, blk['header'], blk['rows'])
                    if blk['table_tokens'] is not None:
                        try:
                            for row_index, cells in enumerate(blk['table_tokens']):
                                for col_index, tokens in enumerate(cells):
                                    paragraph = table.cell(row_index, col_index).paragraphs[0]
                                    paragraph.clear()
                                    _append_markdown_runs(paragraph, tokens)
                                    if row_index == 0:
                                        for run in paragraph.runs:
                                            run.bold = True
                        except ValueError as error:
                            return f'[创建失败] Markdown 表格无法转换：{error}'
                    n_tables += 1
        dst.parent.mkdir(parents=True, exist_ok=True)
        _set_material_usage(doc, {})
        _atomic_save(doc, dst)
    head = '[已重建] ' if replaced else '[已创建] '
    stat = f'正文 {n_init} 段' + (f'+表格 {n_tables} 张' if n_tables else '')
    view = view_lines(doc)
    return (f'{head}work/{rel}（标题「{title.strip()}」，{stat}）\n'
            '当前真实段落视图（修订只能使用现有 P 序号；一批多个新段请使用同一个现有锚点）：\n'
            + '\n'.join(view[:30]) + ('\n（视图已截断，完整内容请调用 docx_section_read）' if len(view) > 30 else '')
            + '\n下一步：贴素材底稿用 docx_material_inject；直接写内容/修订用 edit_docx。')

@_tool_guard('读取')
def docx_section_read(path: BodyDocxPath, table: Index | None = None, row: Index | None = None, col: Index | None = None, para: Index | None = None) -> str:
    """读取正文节 docx 的文本视图（段落编号 P1..Pn + 样式 + 图片/修订标记，表格 T1..Tm）。

    用途：写或修订前先读视图拿段落序号；edit_docx 的 para 序号以本视图为准。P4传para=4；T1R2C3传table=1,row=2,col=3，均为整数。
    长稿经过官方历史裁剪后中段可能不可见；传para正整数（例如218）读取该P段完整接受修订原文，不截断，不从批注猜正文。para不能与table/row/col混传。
    长单元格在概览中可能截断；同时传table、row、col三个正整数读取该格全部原文和格内段落，不读取DOCX二进制、不猜省略部分。find须完整落在同一格内段落中。
    """
    task_id = _task_id()
    if not task_id:
        return '[读取失败] 当前会话未归属任务'
    try:
        dst, rel = _dest_path(task_id, path, must_exist=True)
    except ValueError as e:
        return f'[读取失败] {e}'
    with _docx_path_lock(dst):
        doc = Document(str(dst))
    selected = (table, row, col)
    if para is not None:
        if any(value is not None for value in selected):
            return '[读取失败] para段落定位不能与table、row、col单元格定位混传'
        if not 1 <= para <= len(doc.paragraphs):
            return '[读取失败] para超出当前段落范围；使用实际P段号，不猜序号'
        return f'[P{para} 完整段落] 修订传para={para}；以下仅为接受修订后的正文，不含Word批注。\n' + _accepted_text(doc.paragraphs[para - 1]._p)
    if any(value is not None for value in selected):
        if any(value is None for value in selected):
            return '[读取失败] table、row、col须一起传入，均为正整数'
        if not (1 <= table <= len(doc.tables) and 1 <= row <= len(doc.tables[table - 1].rows)
                and 1 <= col <= len(doc.tables[table - 1].rows[row - 1].cells)):
            return '[读取失败] 单元格坐标超出实际表格范围；按概览中的T/R/C定位，不猜序号'
        cell = doc.tables[table - 1].rows[row - 1].cells[col - 1]
        return (f'[T{table}R{row}C{col} 完整单元格] 修订传table={table},row={row},col={col}；find须落在同一格内段落。\n'
                + '\n'.join(f'[格内段{i}] {_accepted_text(p._p)}' for i, p in enumerate(cell.paragraphs, 1)))
    receipts = [f'{key}：{value.get("paragraphs", 0)}段／{value.get("tables", 0)}表' for key, value in original_usage(doc).items() if key.startswith('source:')]
    return '\n'.join(view_lines(doc)) + ('\n[原文采用回执 original_key]\n' + '\n'.join(receipts) if receipts else '')

@_tool_guard('注入')
def docx_material_inject(block_id: str, dest: BodyDocxPath, chapter: str='') -> str:
    """把写作素材块注入正文节 docx（元素级拷贝：段落/表格含合并单元格、图片零转写）。

    用途：素材修订模式的底稿落地——检索（search_references）命中块后，用其块 id
    （blk_ 开头）把素材拷进目标节文件，格式与内容保真，后续用 edit_docx
    定向修订。只能采用授权范围内源一级/二级完整章节（包含全部下级图表），
    不接受任意命中片段。PDF 素材整件全页转图引用，不自行重写。缺料用批注。
    Args:
        block_id: 素材块 id（search_references 命中的引用键 mt:<fid>:b:<块id> 中的块 id）
        dest: 目标节文件（须已用 docx_section_create 创建）
        chapter: 指引采用范围中的“整章”或“章：父标题 / 子标题”，重名时带搜索结果给出的序号。
                 同一块在本节只选了一章时可省略；PDF 留空整件引用。
    """
    task_id = _task_id()
    if not task_id:
        return '[注入失败] 当前会话未归属任务'
    b = db.mt_get_block(block_id.strip())
    if not b:
        return '[注入失败] 素材块不存在（可能已被删除，请重新检索选用）'
    f = db.mt_get_file(b['file_id'])
    if not f:
        return '[注入失败] 素材文件记录缺失'
    src_path = materials_lib.mt_files_dir() / f['file_name']
    if src_path.suffix.lower() == '.pdf':
        if chapter:
            return '[注入失败] PDF 素材须整件全页引用，不接受章节选择'
        result = docx_image_insert(dest=dest, image=f"materials/files/{f['file_name']}")
        return result if not result.startswith('[插图失败]') else result.replace('[插图失败]', '[注入失败]', 1)
    if src_path.suffix.lower() != '.docx':
        return '[注入失败] 素材格式不支持完整引用，请选适用的 DOCX/PDF 原件或批注缺口；不能自行另写'
    try:
        dst, rel = _dest_path(task_id, dest, must_exist=True)
    except ValueError as e:
        return f'[注入失败] {e}'
    if not src_path.is_file():
        return '[注入失败] 素材原件文件缺失（可能已被删除）'
    element_map = materials_lib.read_element_map(f['file_name'])
    if element_map is None:
        md_path = materials_lib.mt_parse_paths(f['file_name'])[0]
        old_md = md_path.read_text(encoding='utf-8') if md_path.is_file() else None
        materials_lib.run_parse(f['id'])
        element_map = materials_lib.read_element_map(f['file_name'])
        if element_map is not None and old_md is not None and (old_md != md_path.read_text(encoding='utf-8')):
            return '[注入失败] 素材重新解析后内容行号已变化，现有素材块的勾选区间会错位——请在写作素材库重新确认该文件的勾选（删除重建相关块）后再注入'
    if element_map is None:
        return '[注入失败] 素材元素映射不可用（解析未产出），请删除后重新上传该素材'
    from ..services.writing_plan import for_section
    planned = [row['采用范围'] for row in for_section(task_id, rel) if row['材料'] == b['id']]
    selected = chapter or (planned[0] if len(planned) == 1 else '')
    if not selected or selected not in planned:
        return '[注入失败] 素材或完整章与本节指引不一致，请使用该行采用范围'
    ranges = materials_lib.chapter_ranges(b, selected)
    with _docx_path_lock(dst):
        source_hash = sha256_file(src_path)
        src = Document(str(src_path))
        dst_doc = Document(str(dst))
        body_style = _body_style(dst_doc)
        body_style_id = body_style.element.get(qn('w:styleId')) if body_style else None
        elements = complete_word_elements(src, word_range_indices(element_map, ranges, len(src.element.body), chapter=True))
        incoming = _sig_shingles(''.join(''.join(el.itertext()) for el in elements))
        if len(incoming) >= 5:
            cur = _sig_shingles(''.join(dst_doc.element.body.itertext()))
            if len(incoming & cur) / len(incoming) >= 0.6:
                scope = '、'.join(f'L{lo}-L{hi}' for lo, hi in ranges)
                return f"[注入失败] 素材块《{b.get('title') or b['id']}》（{scope}）的内容已大量出现在 work/{rel}（已注入过）——注入是追加语义，重复注入会翻倍内容；确需重新贴底稿请先重建节文件（docx_section_create 传 replace=true）"
        sect = dst_doc.element.body.find(qn('w:sectPr'))
        n_para = n_tbl = n_img = 0
        copied: list = []
        for new_el in elements:
            if new_el.tag == qn('w:p') and body_style_id:
                _ensure_body_style(new_el, body_style_id)
            n_img += _migrate_images(src, dst_doc, new_el)
            if sect is not None:
                sect.addprevious(new_el)
            else:
                dst_doc.element.body.append(new_el)
            copied.append(new_el)
            if new_el.tag == qn('w:tbl'):
                n_tbl += 1
            else:
                n_para += 1
        if n_para + n_tbl == 0:
            return '[注入失败] 映射区间内没有可注入的段落/表格元素'
        _remap_copied_bookmarks(dst_doc, copied)
        n_style, style_remap = _merge_missing_styles(src, dst_doc, copied)
        n_num = _merge_missing_numbering(src, dst_doc, copied, style_id_remap=style_remap)
        _merge_missing_comments(src, dst_doc, copied)
        ref = b['id'] + ':' + ','.join(f'L{lo}-L{hi}' for lo, hi in ranges)
        if sha256_file(src_path) != source_hash:
            return '[注入失败] 素材原件在复制期间已变化，未保存；请核对当前选材'
        receipts = material_receipts(dst_doc)
        receipts[ref] = dict(adoption_receipt(dst_doc, copied), sha256=source_hash)
        _set_material_usage(dst_doc, receipts)
        _atomic_save(dst_doc, dst)
    try:
        db.mt_touch_blocks([b['id']])
    except Exception:
        pass
    scope = '、'.join(f'L{lo}-L{hi}' for lo, hi in ranges)
    return f"[已注入] 《{b.get('title') or '素材块'}》（{scope}）→ work/{rel}：段落 {n_para} 个、表格 {n_tbl} 张、图片 {n_img} 张（内容与格式逐字节取自素材原件，样式引用沿用源文档）" + (f'，随迁样式定义 {n_style} 个、编号定义 {n_num} 组' if n_style or n_num else '') + '\n下一步：docx_section_read 拿段落序号 → edit_docx 定向修订（结合原文和本次承诺清单核对名称与参数）；有需要时用 check_name_residue 提示疑似旧名，结合上下文判断。'

@_tool_guard('注入')
def docx_source_inject(dest: BodyDocxPath, item_id: str) -> str:
    """按当前章节台账item_id保真插入原表样。只传dest和item_id；来源、范围、版本由台账绑定。

    先读取写作指引中的实际插入项。范围有误先报告主线程修正台账，不自行拼source或lines。
    已有错误模板须用docx_source_replace替换，不向原稿重复追加。
    """
    task_id = _task_id()
    if not task_id:
        return '[注入失败] 当前会话未归属任务'
    try:
        dst, rel = _dest_path(task_id, dest, must_exist=True)
        from ..services import source_insertions
        item = next((entry for entry in source_insertions.items(task_id, rel) if entry['id'] == item_id), None)
        if item is None:
            return '[引用待定位] 当前章节没有此item_id，请读取当前台账插入项'
        name, scope = item['source'], item['scope']
        lines = '' if scope == '整件' else scope
    except ValueError as error:
        return '[注入失败] ' + str(error)
    sroot = sources_dir(task_id).resolve()
    src_path = (sroot / name).resolve()
    if sroot != src_path and sroot not in src_path.parents:
        return f'[注入失败] 路径越界：{name}'
    if not src_path.is_file():
        return f'[注入失败] sources/ 下没有文件：{name}（文件名以 check_pipeline_state 的 [sources]/[candidates] 段为准）'
    if src_path.suffix.lower() != '.docx':
        return f"[注入失败] 「{name}」原件不是 DOCX；独立 PDF 格式原件按指引整件插图，无法完整引用时批注缺口，不自行重写"
    lo = hi = None
    if (lines or '').strip():
        try:
            a, separator, b = (lines or '').strip().partition('-')
            lo = int(a.strip().lstrip('Ll'))
            hi = int(b.strip().lstrip('Ll')) if separator else lo
            if lo < 1 or hi < 1:
                raise ValueError('行号须为正整数')
        except ValueError:
            return '[注入失败] lines 须为「起-止」行号（如 412-430 或 L412-L430），取自 outline.json 或 analysis 出处列'
        if lo > hi:
            lo, hi = (hi, lo)
    from ..services import writing_plan, source_insertions

    def pending(error):
        message = f'《{name}》{scope}：{error}'
        source_insertions.staged_result(task_id, rel, item, False, message)
        return f'[引用待定位] {message}。item_id={item["id"]}，本项尚未插入，其余章节可以继续。'

    if lo is not None:
        try:
            lo,hi=writing_plan.template_range(task_id,name,scope,'')
        except ValueError as error:
            return pending(error)
    with _docx_path_lock(dst):
        source_hash = sha256_file(src_path)
        src = Document(str(src_path))
        dst_doc = Document(str(dst))
        parsed = work_dir(task_id) / 'parse' / name / (name + '.md')
        parse_hash = sha256_file(parsed) if parsed.is_file() else None
        receipt_key = 'source:' + name + ':' + scope
        previous = original_usage(dst_doc).get(receipt_key)
        if (previous and parse_hash and previous.get('parse_sha256') == parse_hash
                and previous['sha256'] == source_hash
                and not receipt_issues(content_receipt(dst_doc, list(dst_doc.element.body)), [previous])):
            _set_document_variable(dst_doc, _ORIGINAL_VAR_PREFIX + receipt_key, dict(previous, item_id=item['id']))
            _atomic_save(dst_doc, dst)
            source_insertions.staged_result(task_id, rel, item, True)
            return f'[已注入] 本项原件已完整保留，已绑定 item_id={item["id"]}；work/{rel} 未追加重复内容。'
        try:
            idx = (range(len(src.element.body)) if lo is None else
                   word_range_indices(_source_element_lines(src_path), [(lo, hi)], len(src.element.body)))
            elements = complete_word_elements(src, idx)
        except ValueError as error:
            return pending(error)
        incoming = _sig_shingles(''.join(''.join(el.itertext()) for el in elements))
        if len(incoming) >= 5:
            cur = _sig_shingles(''.join(dst_doc.element.body.itertext()))
            if len(incoming & cur) / len(incoming) >= 0.6:
                scope_hit = '整份文件' if lo is None else f'行号区间 {lo}-{hi}'
                return f'[注入失败] 《{name}》（{scope_hit}）的内容已大量出现在 work/{rel}（已注入过）——注入是追加语义，重复拷贝会翻倍格式件；确需重拷请先重建节文件（docx_section_create 传 replace=true）'
        sect = dst_doc.element.body.find(qn('w:sectPr'))
        n_para = n_tbl = n_img = 0
        copied: list = []
        for new_el in elements:
            n_img += _migrate_images(src, dst_doc, new_el)
            if sect is not None:
                sect.addprevious(new_el)
            else:
                dst_doc.element.body.append(new_el)
            copied.append(new_el)
            if new_el.tag == qn('w:tbl'):
                n_tbl += 1
            else:
                n_para += 1
        if n_para + n_tbl == 0:
            return pending('区间内没有可拷贝的段落/表格元素')
        _remap_copied_bookmarks(dst_doc, copied)
        n_style, style_remap = _merge_missing_styles(src, dst_doc, copied)
        n_num = _merge_missing_numbering(src, dst_doc, copied, style_id_remap=style_remap)
        _merge_missing_comments(src, dst_doc, copied)
        if sha256_file(src_path) != source_hash:
            return '[注入失败] 格式原件在复制期间已变化，未保存；请核对当前选材'
        _set_document_variable(dst_doc, _ORIGINAL_VAR_PREFIX + 'source:' + name + ':' + scope,
                               dict(adoption_receipt(dst_doc, copied), sha256=source_hash,
                                    parse_sha256=parse_hash, item_id=item['id']))
        _atomic_save(dst_doc, dst)
        source_insertions.staged_result(task_id, rel, item, True)
    scope = '整份文件' if lo is None else f'行号区间 {lo}-{hi}'
    return f'[已注入] 《{name}》（{scope}）→ work/{rel}：段落 {n_para} 个、表格 {n_tbl} 张、图片 {n_img} 张（内容与格式逐字节取自招标原件）' + (f'，随迁样式定义 {n_style} 个、编号定义 {n_num} 组' if n_style or n_num else '') + '\n下一步：docx_section_read 拿段落序号与表格格坐标 → edit_docx 填空（表格空格子 fill、旧值 replace；招标方信息保留、我方信息按承诺清单填，未定值用 docx_comment_add 加批注记待办——正文不写占位文字）→ validate_body 自查。'
@_tool_guard('替换')
def docx_source_replace(dest: BodyDocxPath, item_id: str, original_key: str, retain_paras: list[int] | None = None) -> str:
    """替换指定招标原文块；来源及新范围取当前台账item_id，original_key取docx_section_read回执。

    保留块外内容、可唯一对应的已填段落及全部Word批注。无法可靠定位或映射则保留原稿并报告，
    不通过整章重建完成局部修复。retain_paras只用于主线程明确指定、应作为本章自由正文保留的
    原稿P段号（如原文仅提供标题而允许自拟内容），不自行决定材料适用性或转移其他章节。
    """
    task_id = _task_id()
    if not task_id:
        return '[替换失败] 当前会话未归属任务'
    dst, rel = _dest_path(task_id, dest, must_exist=True)
    doc = Document(str(dst))
    receipt = original_usage(doc).get(original_key)
    if not original_key.startswith('source:') or not receipt or not receipt.get('paragraph_ids'):
        return '[替换失败] 缺少可定位的原文块采用记录，请读取现稿及回执，不猜范围'
    old_name, _, old_scope = original_key[len('source:'):].rpartition(':')
    old_source = sources_dir(task_id) / old_name
    if not old_source.is_file() or sha256_file(old_source) != receipt['sha256']:
        return '[替换失败] 旧模板来源版本无法核对，未覆盖现稿'
    old_src = Document(str(old_source))
    from ..knowledge import materials_lib
    ranges = materials_lib.parse_ranges(old_scope)
    indices = word_range_indices(_source_element_lines(old_source), ranges, len(old_src.element.body)) if ranges else range(len(old_src.element.body))
    original = complete_word_elements(old_src, indices)
    original_texts = [_accepted_text(p) for element in original for p in element.iter(qn('w:p'))]
    original_coordinates = [(index, offset) for index in indices
                            if old_src.element.body[index].tag in (qn('w:p'), qn('w:tbl'))
                            for offset, _ in enumerate(old_src.element.body[index].iter(qn('w:p')))]
    ids = receipt['paragraph_ids']
    if len(original_texts) != len(ids):
        return '[替换失败] 旧原文与采用段落数量不一致，不能可靠保留填写内容'
    wanted = set(ids)
    blocks = [el for el in doc.element.body if any(p.get(qn('w14:paraId')) in wanted for p in el.iter(qn('w:p')))]
    if not blocks or any(p.get(qn('w14:paraId')) not in wanted for el in blocks for p in el.iter(qn('w:p'))):
        return '[替换失败] 原文块与其他内容混合，未扩大删除范围'
    paragraphs = {p.get(qn('w14:paraId')): p for el in blocks for p in el.iter(qn('w:p'))}
    if wanted != paragraphs.keys():
        return '[替换失败] 旧块段落已变化，先核对现稿及原件定位'
    modified = [(text, deepcopy(paragraphs[pid]), coordinate) for pid, text, coordinate in zip(ids, original_texts, original_coordinates)
                if _accepted_text(paragraphs[pid]) != text]
    retain_paras = retain_paras or []
    if len(set(retain_paras)) != len(retain_paras) or any(index < 1 or index > len(doc.paragraphs) for index in retain_paras):
        return '[替换失败] 保留段落须使用现稿实际且不重复的P段号'
    retained = [deepcopy(doc.paragraphs[index - 1]._p) for index in retain_paras]
    retained_ids = {p.get(qn('w14:paraId')) for p in retained}
    modified_ids = {p.get(qn('w14:paraId')) for _, p, _ in modified}
    if not retained_ids <= modified_ids:
        return '[替换失败] 只保留本次旧块中明确点名的已填段落，不能借此扩展范围'
    modified = [(text, p, coordinate) for text, p, coordinate in modified if p.get(qn('w14:paraId')) not in retained_ids]
    from ..services import source_insertions
    item = next((entry for entry in source_insertions.items(task_id, rel) if entry['id'] == item_id), None)
    if item is None:
        return '[替换失败] 当前台账项已变化，请刷新本章指引'
    target_coordinates = []
    if item['source'] == old_name:
        target_ranges = materials_lib.parse_ranges(item['scope'])
        target_indices = word_range_indices(_source_element_lines(old_source), target_ranges, len(old_src.element.body)) if target_ranges else range(len(old_src.element.body))
        target_coordinates = [(index, offset) for index in target_indices
                              if old_src.element.body[index].tag in (qn('w:p'), qn('w:tbl'))
                              for offset, _ in enumerate(old_src.element.body[index].iter(qn('w:p')))]
    comment_ids = {node.get(qn('w:id')) for el in blocks for node in el.iter(qn('w:commentReference'))}
    children = list(doc.element.body)
    positions = [children.index(el) for el in blocks]
    if positions != list(range(min(positions), max(positions) + 1)):
        return '[替换失败] 旧块跨越其他内容，未扩大删除范围'
    insertion_index = min(positions)
    for el in blocks:
        doc.element.body.remove(el)
    for variable in list(doc.settings.element.iter(qn('w:docVar'))):
        if variable.get(qn('w:name')) == _ORIGINAL_VAR_PREFIX + original_key:
            variable.getparent().remove(variable)
    before_ids = {p.get(qn('w14:paraId')) for p in doc.element.body.iter(qn('w:p'))}
    _atomic_save(doc, dst)
    result = docx_source_inject(dest, item_id)
    if not result.startswith('[已注入]'):
        raise ValueError(result)
    doc = Document(str(dst))
    added = [el for el in doc.element.body if any(p.get(qn('w14:paraId')) not in before_ids for p in el.iter(qn('w:p')))]
    new_paragraphs = [p for el in added for p in el.iter(qn('w:p'))]
    if not new_paragraphs:
        current = original_usage(doc).get('source:' + item['source'] + ':' + item['scope'], {})
        present = {p.get(qn('w14:paraId')): p for p in doc.element.body.iter(qn('w:p'))}
        new_paragraphs = [present[pid] for pid in current.get('paragraph_ids', []) if pid in present]
    coordinates = dict(zip(target_coordinates, new_paragraphs)) if len(target_coordinates) == len(new_paragraphs) else {}
    for original_text, filled, coordinate in modified:
        matches = [coordinates[coordinate]] if coordinate in coordinates else [p for p in new_paragraphs if _accepted_text(p) == original_text]
        if len(matches) != 1:
            raise ValueError('已填内容在新模板中无唯一对应，未提交替换：' + _accepted_text(filled)[:80])
        target = matches[0]
        filled.set(qn('w14:paraId'), target.get(qn('w14:paraId')))
        target.getparent().replace(target, filled)
        if target in added:
            added[added.index(target)] = filled
        new_paragraphs[new_paragraphs.index(target)] = filled
    # Injection appends; restore the original block position without relying on paragraph numbering.
    for offset, element in enumerate(added):
        doc.element.body.remove(element)
        doc.element.body.insert(insertion_index + offset, element)
    for offset, paragraph in enumerate(retained):
        doc.element.body.insert(insertion_index + len(added) + offset, paragraph)
    _remap_copied_bookmarks(doc, retained)
    remaining = {n.get(qn('w:id')) for n in doc.element.body.iter(qn('w:commentReference'))}
    if new_paragraphs:
        for identifier in sorted(comment_ids - remaining):
            paragraph = new_paragraphs[0]
            start, end, run, reference = (OxmlElement(tag) for tag in ('w:commentRangeStart', 'w:commentRangeEnd', 'w:r', 'w:commentReference'))
            for node in (start, end, reference):
                node.set(qn('w:id'), identifier)
            paragraph.append(start); paragraph.append(end); run.append(reference); paragraph.append(run)
    _atomic_save(doc, dst)
    return '[已替换] ' + rel + '；已保留块外内容、可对应填写与Word批注。请回读新模板及相邻内容，按本次事项逐项核实。'


_IMG_MAX_HEIGHT = Cm(18)

def _tracked_image_paragraph(doc: Document, data: bytes):
    """全宽居中 + 段落标记/内容双插入修订的图片段（拒绝修订=整段含图消失）。
    docx_image_insert 与 docx_html_figure/docx_diagram_insert(kind=flow) 共用；
    图片无法解析抛 ValueError（调用方转人话）。图片段不挂 Tender Body（正文样式
    带首行缩进会把图推偏）。全宽等比缩放后超高（>18cm）的按高度反缩居中。"""
    sec = doc.sections[-1] if doc.sections else None
    try:
        avail = sec.page_width - sec.left_margin - sec.right_margin if sec else None
    except TypeError:
        avail = None
    width = avail if isinstance(avail, int) and avail > 0 else Cm(15)
    tmp_p = doc.add_paragraph()
    run = tmp_p.add_run()
    try:
        shape = run.add_picture(BytesIO(data), width=width)
        if shape.height > _IMG_MAX_HEIGHT:
            ratio = _IMG_MAX_HEIGHT / shape.height
            shape.height = int(_IMG_MAX_HEIGHT)
            shape.width = int(shape.width * ratio)
    except Exception as e:
        raise ValueError(f'图片无法解析（{type(e).__name__}）') from e
    date = _now_iso()
    rev_id = _next_rev_id(doc)
    ins_el = parse_xml(f'''<w:ins {nsdecls('w')} w:id="{rev_id + 1}" w:author="{_AUTHOR}" w:date="{date}"/>''')
    r_el = run._r
    r_el.addprevious(ins_el)
    ins_el.append(r_el)
    p_el = tmp_p._p
    p_el.insert(0, parse_xml(f'''<w:pPr {nsdecls('w')}><w:jc w:val="center"/><w:rPr><w:ins w:id="{rev_id}" w:author="{_AUTHOR}" w:date="{date}"/></w:rPr></w:pPr>'''))
    return p_el

def _place_after_anchor(doc: Document, p_el, after: str, label: str) -> tuple[str | None, str]:
    """段元素放位：after=P 序号锚后（可带 P 前缀），空=文末（sectPr 前）。
    返回 (错误文案|None, 位置描述)——错误文案带调用方 label 前缀。"""
    if (after or '').strip():
        try:
            idx = int((after or '').strip().lstrip('Pp'))
        except ValueError:
            return (f'{label} after 须为段落号（如 5 或 P5，以 docx_section_read 视图为准）', '')
        paras = [p for p in doc.paragraphs if p._p is not p_el]
        if not 1 <= idx <= len(paras):
            return (f'{label} 段落号超范围：after={idx}，本节视图共 {len(paras)} 段', '')
        paras[idx - 1]._p.addnext(p_el)
        return (None, f'P{idx} 之后')
    sect = doc.element.body.find(qn('w:sectPr'))
    if sect is not None:
        sect.addprevious(p_el)
    else:
        doc.element.body.append(p_el)
    return (None, '节末')

def _insert_original_docx(doc, src: Path, after: str):
    """复用元素迁移引擎，完整拷入公司 Word 原件，不经过预览图片筛选。"""
    original = Document(str(src))
    copied = []
    images = 0
    for new in complete_word_elements(original, range(len(original.element.body))):
        images += _migrate_images(original, doc, new)
        copied.append(new)
    err, where = _place_after_anchor(doc, copied[0], after, '[插图失败]')
    if err:
        return err, '', '', []
    for previous, following in zip(copied, copied[1:]):
        previous.addnext(following)
    _remap_copied_bookmarks(doc, copied)
    _merge_count, remap = _merge_missing_styles(original, doc, copied)
    _merge_missing_numbering(original, doc, copied, style_id_remap=remap)
    _merge_missing_comments(original, doc, copied)
    paragraphs = sum(1 for el in copied for _ in el.iter(qn('w:p')))
    tables = sum(1 for el in copied for _ in el.iter(qn('w:tbl')))
    return None, where, f'全部正文（段落 {paragraphs} 个、表格 {tables} 张、图片 {images} 张）', copied


@_tool_guard('插图')
def docx_image_insert(dest: BodyDocxPath, image: str, after: str='', page: int=1) -> str:
    """把公司资料完整原件或独立图片插入正文节 docx（证书复印件/扫描件/系统截图）。

    公司资料始终完整插入：PDF 全部页面（含空白页），DOCX 全部正文、表格、图片。
    即使传入公司资料的某张预览图，也会定位原件完整插入；同一原件在同一节只插一次。
    PDF 每页独立成图、保持页序；图片全宽适配、居中、带插入修订标记。
    Args:
        dest: 目标节文件（须已用 docx_section_create 创建）
        image: 图源业务参数（不使用普通文件工具的绝对路径，三类来源）：①知识库图片（相对数据根目录下的workspace/）
               knowledge/files/<原文件名>——search_company_assets 命中行会给出路径；
               knowledge/parse/<文件名>/images/ 下的预览图同样按完整原件插入；
               ②当前任务上传图 sources/<文件名>，相对当前任务目录；
               ③素材 PDF 原件 materials/files/<原文件名>——整件全页引用；
               项目独立 PDF 格式件在指引选择整件时同样全页引用。
               支持 png/jpg/bmp/gif/webp（webp 自动转 png 插入）；公司 DOCX 原件直接拷入。
        after: 插在该段落号之后（P 序号以 docx_section_read 视图为准，可带 P 前缀）；
               留空=追加到节末尾
        page: 仅非整件引用的任务 sources/ PDF 使用；已选整件原件始终插入所有页。
    """
    task_id = _task_id()
    if not task_id:
        return '[插图失败] 当前会话未归属任务'
    try:
        dst, rel = _dest_path(task_id, dest, must_exist=True)
    except ValueError as e:
        return f'[插图失败] {e}'
    segs = [s for s in (image or '').strip().replace('\\', '/').split('/') if s]
    if segs and segs[0] == task_id:
        segs = segs[1:]
    if not segs:
        return '[插图失败] 未指定图片路径'
    if segs[0] == 'sources':
        if len(segs) < 2:
            return '[插图失败] sources/ 后未指定文件名'
        base = sources_dir(task_id).resolve()
        src = (base / '/'.join(segs[1:])).resolve()
        if base != src and base not in src.parents:
            return f'[插图失败] 路径越界：{image}'
    else:
        root = workspace_dir().resolve()
        src = (root / '/'.join(segs)).resolve()
        if root != src and root not in src.parents:
            return f'[插图失败] 路径越界或不在工作区内：{image}（图源=知识库图片 knowledge/parse/…/images/ 或任务 sources/ 下的文件）'
    from ..company_store import require_asset_path
    asset=require_asset_path(task_id,src)
    if asset:
        from ..knowledge import store
        item = db.kb_get_item(asset['id'])
        src = (store.kb_files_dir() / item['file_name']).resolve()
        require_asset_path(task_id, src)
        image = f"knowledge/files/{item['file_name']}"
    if not src.is_file():
        return f'[插图失败] 原件或图片文件不存在：{image}（不能用预览图代替完整原件）'
    suffix = src.suffix.lower()
    from ..services import writing_plan
    planned = writing_plan.for_section(task_id, rel)
    material = next((f for f in db.mt_list_files() if (materials_lib.mt_files_dir() / f['file_name']).resolve() == src), None)
    source_whole = any(r['材料'] == f'sources/{src.name}' and r['采用范围'] == '整件' for r in planned) if segs[0] == 'sources' else False
    whole = bool(asset or material or source_whole)
    if all(row['用途'] == '报价批注' for row in planned) and not source_whole:
        return '[插图失败] 报价栏目只能按本节指引插入完整格式原件，不插入其他图像或材料'
    original_key = asset['id'] if asset else material['id'] if material else 'source:' + src.name + ':整件' if source_whole else None
    if asset and not any(r['材料'] == asset['id'] and r['用途'] == '原件证明' for r in planned):
        return '[插图失败] 本节指引没有选择该公司原件，请由主代理纠正选材后再注入'
    if material and not any((b := db.mt_get_block(r['材料'])) and b['file_id'] == material['id']
                            for r in planned if r['材料'].startswith('blk_')):
        return '[插图失败] 本节指引没有选择该素材原件'
    digest = hashlib.sha256(src.read_bytes()).hexdigest() if whole else None
    with _docx_path_lock(dst):
        doc = Document(str(dst))
        existing = original_usage(doc)
        if original_key in existing:
            if existing[original_key]['sha256'] != digest:
                return '[插图失败] 已插入的原件已变化，请重建本节后重新引用'
            problems = receipt_issues(content_receipt(doc, list(doc.element.body), exact_text=True), [existing[original_key]])
            if problems:
                return '[插图失败] 已有采用记录与正文不一致：' + '；'.join(problems)
            return f'[已插图] {image} 已完整插入 work/{rel}，未重复插入'
        before = _flatten_rejected(doc)
        copied = []
        if suffix == '.docx' and asset:
            err, where, stat, copied = _insert_original_docx(doc, src, after)
            if err:
                return err
            src_label = image
        else:
            src_label = image
            if suffix == '.pdf':
                n_pages = pdfium_kit.page_count(src)
                if not n_pages:
                    return '[插图失败] PDF 原件没有页面'
                if not whole and not 1 <= page <= n_pages:
                    return f'[插图失败] 页号超范围：该 PDF 共 {n_pages} 页（page 须 1-{n_pages}）'
                pages = range(1, n_pages + 1) if whole else [page]
                src_label += f' 全部 {n_pages} 页' if whole else f' 第 {page} 页（按页渲染）'
            elif suffix in ('.png', '.jpg', '.jpeg', '.bmp', '.gif', '.webp'):
                pages = [None]
            else:
                return f"[插图失败] 「{image}」不是可插入的公司资料原件或图片（{suffix or '无后缀'}）"
            previous = None
            directory = work_dir(task_id) / 'body/assets' / hashlib.sha256(rel.encode()).hexdigest()[:12] / (digest or hashlib.sha256(src.read_bytes()).hexdigest())[:16]
            from ..services.section_write import assets_path
            directory = assets_path(directory)
            directory.mkdir(parents=True, exist_ok=True)
            if whole:
                import shutil
                saved_source = directory / ('original' + suffix)
                shutil.copyfile(src, saved_source)
                if sha256_file(saved_source) != digest:
                    return '[插图失败] 复制时原件已变化，未保存'
                src = saved_source
            for pno in pages:
                tmp_png = directory / f'page-{pno or 1:04d}.png'
                if pno is not None:
                    render_page_png(src, pno, tmp_png)
                    data = tmp_png.read_bytes()
                elif suffix == '.webp':
                    from PIL import Image
                    with Image.open(src) as im:
                        buf = BytesIO()
                        im.convert('RGBA').save(buf, format='PNG')
                    data = buf.getvalue()
                    src_label += '（webp 已转 png）'
                else:
                    data = src.read_bytes()
                p_el = _tracked_image_paragraph(doc, data)
                if previous is None:
                    err, where = _place_after_anchor(doc, p_el, after, '[插图失败]')
                    if err:
                        return err
                else:
                    p_el.get_or_add_pPr().get_or_add_pageBreakBefore().val = True
                    previous.addnext(p_el)
                previous = p_el
                copied.append(p_el)
            stat = f'图片 {len(pages)} 张，全宽居中、带插入修订标记'
        if suffix != '.docx' and _flatten_rejected(doc) != before:
            return '[插图失败] 修订标记自校验未通过（未保存，文件未变）——请重试或换图源'
        if original_key:
            receipt = dict(adoption_receipt(doc, copied, exact_text=True), sha256=digest)
            _set_document_variable(doc, _ORIGINAL_VAR_PREFIX + original_key, receipt)
        _atomic_save(doc, dst)
    if asset:
        from ..services.asset_usage import record_read
        record_read(task_id,runctx.current_run().conversation_id,asset)
    return f'[已插图] {src_label} → work/{rel}（{where}）：{stat}\n下一步：docx_section_read 确认完整内容与位置；需要图注可用 edit_docx 插文字段。'
_HTML_MAX_BYTES = 100 * 1024
_SCRIPT_BLOCK_RE = re.compile('<script\\b[^>]*>.*?</script\\s*>|<script\\b[^>]*/\\s*>', re.I | re.S)
_IFRAME_TAG_RE = re.compile('</?iframe\\b[^>]*/?\\s*>', re.I)
_ON_ATTR_RE = re.compile('\\son[a-z]+\\s*=\\s*(?:\\"[^\\"]*\\"|\'[^\']*\'|[^\\s>]+)', re.I)

def _sanitize_html(html: str) -> str:
    return _ON_ATTR_RE.sub('', _IFRAME_TAG_RE.sub('', _SCRIPT_BLOCK_RE.sub('', html)))

@_tool_guard('原型')
def docx_html_figure(dest: BodyDocxPath, html: str, after: str='', caption: str='') -> str:
    """把界面原型渲染成图片插入正文节 docx（webview 光栅化）。

    用途：系统界面/功能页的原型图——模型只写 HTML，渲染由应用自带的前端 webview
    完成（隐藏 iframe + html2canvas，本机离线、零外部依赖）。适用于「方案节要展示
    系统长什么样」的场景；不适用于真实系统截图（那是 docx_image_insert 的事）。
    仅用户明确要求新增原型图且已在本节指引说明时调用；素材已有图随整章注入，不重画。
    Args:
        dest: 目标节文件（相对任务 work/，须已用 docx_section_create 创建）
        html: 原型页 HTML——**全部样式内联**（<style> 或 style 属性），禁外链
               资源/字体/图片（外链会被内容安全策略拦掉，页面会缺件）、禁脚本
               （会被剥除）；≤100KB、建议 ≤150 行；写法示例见 section-writing.md
               「界面原型」
        after: 插在该段落号之后（P 序号以 docx_section_read 视图为准，可带 P 前缀）；
               留空=追加到节末尾
        caption: 图片下方居中图注（如「审批模块界面原型」——不带编号，整本合册时
               按树序全局编号）；空=不加图注

    渲染产物自动带「界面原型 · 示意图」角标（wrapper 固定注入，防止原型被误当
    真实截图）；图片全宽居中、带插入修订标记；渲染源 HTML 落盘
    work/body/assets/ 留底。前端渲染服务不可用/超时（应用不在前台等）时返回
    失败提示——改用文字描述界面或批注记待补，勿反复重试。
    """
    task_id = _task_id()
    if not task_id:
        return '[原型失败] 当前会话未归属任务'
    try:
        dst, rel = _dest_path(task_id, dest, must_exist=True)
    except ValueError as e:
        return f'[原型失败] {e}'
    raw = (html or '').strip()
    if not raw:
        return '[原型失败] html 为空——界面原型须给出完整 HTML（全部样式内联）'
    n_bytes = len(raw.encode('utf-8'))
    if n_bytes > _HTML_MAX_BYTES:
        return f'[原型失败] html {n_bytes // 1024}KB 超上限（≤100KB）——精简页面或拆成多张原型'
    clean = _sanitize_html(raw)
    assets_dir = dst.parent / 'assets'
    assets_dir.mkdir(parents=True, exist_ok=True)
    (assets_dir / f'{uuid.uuid4().hex}.html').write_text(clean, encoding='utf-8')
    return _render_and_insert(task_id, dst, rel, after, caption, {'kind': 'html', 'html': clean}, '[原型失败]', f'[已插原型] work/{rel}：界面原型 1 张（webview 渲染，带角标）')

def _insert_rendered_png(dst: Path, rel: str, after: str, caption: str, png: bytes, label: str) -> tuple[str | None, str | None]:
    """渲染产物 PNG 落进节文件（docx_html_figure 与 docx_diagram_insert kind=flow
    共用）：全宽居中+插入修订的图片段、锚定放位、自校验后加图注（图注在图下方，
    无修订新建段——自校验须在加图注之前做，否则拒绝视角比对误判）。
    返回 (错误文案|None, 成功文案|None)。label 用于错误前缀（[原型失败]/[图示失败]）。"""
    with _docx_path_lock(dst):
        doc = Document(str(dst))
        before = _flatten_rejected(doc)
        try:
            p_el = _tracked_image_paragraph(doc, png)
        except ValueError as e:
            return (f'{label} 渲染产物异常（{e}）——请重试一次，再败则降级处理', None)
        err, where = _place_after_anchor(doc, p_el, after, label)
        if err:
            return (err, None)
        if _flatten_rejected(doc) != before:
            return (f'{label} 修订标记自校验未通过（未保存，文件未变）——请重试', None)
        cap = (caption or '').strip()
        if cap:
            p_el.addnext(_add_caption(doc, cap)._p)
        _atomic_save(doc, dst)
    return (None, where)

def _render_and_insert(task_id: str, dst: Path, rel: str, after: str, caption: str, payload: dict, label: str, stat: str) -> str:
    """经 webview 光栅化队列渲染并插入（html 原型/mermaid 流程共用）：
    登记渲染请求 → 阻塞等待回执 → 插 PNG；超时/失败给降级文案（不死等不卡 run）。
    label 为错误前缀（[原型失败]/[图示失败]），降级前缀由它派生（[原型渲染失败]）。"""
    rid = render_queue.register(task_id, rel, after, caption, payload)
    png = render_queue.wait(rid)
    if png is None:
        return f"{label.replace('失败]', '渲染失败]')} 前端渲染服务未响应（应用可能不在前台或渲染超时）——改用文字描述该内容，或 docx_comment_add 批注记待补后继续；不要原地反复重试"
    err, where = _insert_rendered_png(dst, rel, after, caption, png, label)
    if err:
        return err
    bits = f'{stat}（{where}）'
    if (caption or '').strip():
        bits += '，图注 1 段（图注段使其后段落序号 +1）\n（最新读视图如下——后续修订按此序号定位即可，无需再调 docx_section_read）\n' + '\n'.join(view_lines(Document(str(dst))))
    else:
        bits += '。图片段显示〔图×1〕；图注须在插入时经 caption 参数给出——漏了可接受无图注，或 docx_comment_add 批注（锚定图片附近段落）请用户在 Word 补；不要再调本工具补图注（会重复出图）'
    return bits

@_tool_guard('批注')
def docx_comment_add(path: BodyDocxPath, text: str, after: str='') -> str:
    """给正文节 docx 加一条 Word 批注——缺料/待澄清/待核验等待办的唯一落点。

    批注锚定在指定段落上：Word 审阅侧栏可见（作者 ooo-bidpliot）、打印与 PDF
    导出默认不带；docx_section_read 视图末尾以[批注@P序号]独立显示，批注不属于可修订正文，validate_body
    清点待办批注，合册时批注原样迁移进整本。**正文里禁止写【待补】【待澄清】
    占位文字**（会进交付稿）——缺什么、要用户裁决什么、哪个数字待核验，都走本工具。
    Args:
        path: 目标节文件（相对任务 work/，须已用 docx_section_create 创建）
        text: 批注内容——写清缺什么/要澄清什么（如「项目经理 PMP 证书编号缺失，
              需向用户确认后回填」）
        after: 锚定段落号（P 序号以 docx_section_read 视图为准，可带 P 前缀）；
               留空=节末最后一段
    """
    task_id = _task_id()
    if not task_id:
        return '[批注失败] 当前会话未归属任务'
    if not (text or '').strip():
        return '[批注失败] 批注内容为空——写清缺什么/要澄清什么'
    try:
        dst, rel = _dest_path(task_id, path, must_exist=True)
    except ValueError as e:
        return f'[批注失败] {e}'
    with _docx_path_lock(dst):
        doc = Document(str(dst))
        paras = doc.paragraphs
        if not paras:
            return '[批注失败] 本节没有段落可锚定'
        if (after or '').strip():
            try:
                idx = int((after or '').strip().lstrip('Pp'))
            except ValueError:
                return '[批注失败] after 须为段落号（如 5 或 P5，以 docx_section_read 视图为准）'
            if not 1 <= idx <= len(paras):
                return f'[批注失败] 段落号超范围：after={idx}，本节视图共 {len(paras)} 段'
            para, where = (paras[idx - 1], f'P{idx}')
        else:
            para, where = (paras[-1], f'P{len(paras)}')
        runs = para.runs or [para.add_run('')]
        doc.add_comment(runs, text=text.strip(), author=_COMMENT_AUTHOR, initials='AI')
        _atomic_save(doc, dst)
        total = len(_comment_texts(doc))
    snippet = text.strip()[:30] + ('…' if len(text.strip()) > 30 else '')
    return f'[已加批注] work/{rel} {where}：「{snippet}」（本节待办批注共 {total} 条）\n待办批注收尾必须逐条向用户点名（validate_body 也会清点）；正文里不要写占位文字。'

def _grid_layered(layers: list[dict]) -> tuple[list[list[dict]], list[float]]:
    """分层/组织架构网格：域头列+四成员列，层间 ↓ 箭头行，层内 >4 项折行。"""
    grid: list[list[dict]] = []
    for i, layer in enumerate(layers):
        chunks = [layer['items'][j:j + 4] for j in range(0, len(layer['items']), 4)] or [[]]
        for k, chunk in enumerate(chunks):
            row: list[dict] = [{'text': layer['title'] if k == 0 else '', 'bold': True, 'fill': _DIAG_HEAD_FILL, 'center': True}]
            for c in range(4):
                row.append({'text': chunk[c], 'fill': _DIAG_ITEM_FILL, 'center': True} if c < len(chunk) else {})
            grid.append(row)
        if i < len(layers) - 1:
            grid.append([{}, {}, {'text': '↓', 'center': True}, {}, {}])
    return (grid, [0.18, 0.205, 0.205, 0.205, 0.205])

def _grid_gantt(tasks: list[dict], weeks: int, milestones: list[dict]):
    """甘特网格：任务行×周列，区间格填色即时间条（空文本+底纹），里程碑行 ◆。
    周列窄格是形态本身——列数上限不适用，由 weeks ≤36 上限管横向溢出。"""
    head_cell = {'bold': True, 'fill': _DIAG_HEAD_FILL, 'center': True}
    grid: list[list[dict]] = [[{'text': '任务', **head_cell}] + [{'text': f'W{w}', **head_cell} for w in range(1, weeks + 1)]]
    for t in tasks:
        row = [{'text': t['name']}]
        for w in range(1, weeks + 1):
            row.append({'fill': _DIAG_HEAD_FILL} if t['start'] <= w <= t['end'] else {})
        grid.append(row)
    for m in milestones:
        row = [{'text': m['label']}]
        for w in range(1, weeks + 1):
            row.append({'text': '◆', 'center': True} if w == m['week'] else {})
        grid.append(row)
    return (grid, [0.22] + [(1 - 0.22) / weeks] * weeks)

def _grid_radial(center: str, left: list[str], right: list[str], below: list[str]):
    """中心辐射网格：中列（建表后纵向合并）+左右翼+↓下方行——返回 (网格, 列宽比,
    中列行数) 供 merge。"""
    mid = max(len(left), len(right), 1)
    grid: list[list[dict]] = []
    for i in range(mid):
        lv = {'text': left[i], 'fill': _DIAG_ITEM_FILL, 'center': True} if i < len(left) else {}
        rv = {'text': right[i], 'fill': _DIAG_ITEM_FILL, 'center': True} if i < len(right) else {}
        grid.append([lv, {'text': '→' if i < len(left) else '', 'center': True}, {'text': center if i == 0 else '', 'bold': True, 'fill': _DIAG_HEAD_FILL, 'center': True}, {'text': '←' if i < len(right) else '', 'center': True}, rv])
    if below:
        grid.append([{}, {}, {'text': '↓', 'center': True}, {}, {}])
        for item in below:
            grid.append([{}, {}, {'text': item, 'fill': _DIAG_ITEM_FILL, 'center': True}, {}, {}])
    return (grid, [0.26, 0.08, 0.32, 0.08, 0.26], mid)

def _parse_diagram_spec(kind: str, data: dict) -> tuple[dict | list | None, str | None]:
    """图示 spec 解析与校验（各 kind 逐字段校验、超限给修复写法）。"""
    if not isinstance(data, dict):
        return (None, 'spec 须为对象')

    def _strs(v: list | None, label: str, where: str) -> tuple[list[str] | None, str | None]:
        if v is None:
            return ([], None)
        if not isinstance(v, list):
            return (None, f'{where} 的 {label} 须为字符串数组')
        out = [_cell_str(x).strip() for x in v]
        if any((not x for x in out)):
            return (None, f'{where} 的 {label} 含空项')
        if any((len(x) > _MAX_CELL_CHARS for x in out)):
            return (None, f'{where} 的 {label} 有条目超 {_MAX_CELL_CHARS} 字上限')
        return (out, None)
    if kind == 'layered':
        layers = data.get('layers')
        if not isinstance(layers, list) or not layers:
            return (None, 'layered 须带 layers：[{"title":"主数据域","items":["公司","组织","职位","人员"]}, …]')
        norm: list[dict] = []
        for i, ly in enumerate(layers, 1):
            if not isinstance(ly, dict):
                return (None, f'layers 第 {i} 项不是对象')
            title = _cell_str(ly.get('title')).strip()
            items, err = _strs(ly.get('items'), 'items', f'layers 第 {i} 项')
            if err:
                return (None, err)
            if not title or not items:
                return (None, f'layers 第 {i} 项缺 title 或 items（均必填、items 非空）')
            if len(title) > _MAX_CELL_CHARS:
                return (None, f'layers 第 {i} 项 title 超 {_MAX_CELL_CHARS} 字上限')
            norm.append({'title': title, 'items': items})
        return (norm, None)
    if kind == 'gantt':
        tasks = data.get('tasks')
        if not isinstance(tasks, list) or not tasks:
            return (None, 'gantt 须带 tasks：[{"name":"需求调研","start":1,"end":4}, …]（周号从 1 起）')
        try:
            weeks = int(data.get('weeks') or 0)
        except (TypeError, ValueError):
            return (None, 'weeks 须为整数（周数，可省略——按任务最晚结束周推定）')
        norm_tasks: list[dict] = []
        for i, t in enumerate(tasks, 1):
            if not isinstance(t, dict):
                return (None, f'tasks 第 {i} 项不是对象')
            name = _cell_str(t.get('name')).strip()
            if not name:
                return (None, f'tasks 第 {i} 项缺 name')
            try:
                start, end = (int(t.get('start')), int(t.get('end')))
            except (TypeError, ValueError):
                return (None, f'tasks 第 {i} 项 start/end 须为整数（周号从 1 起）')
            if start < 1 or end < start:
                return (None, f'tasks 第 {i} 项区间非法（须 1 ≤ start ≤ end）')
            norm_tasks.append({'name': name, 'start': start, 'end': end})
            weeks = max(weeks, end)
        if weeks > 36:
            return (None, f'总周数 {weeks} 超上限（≤36）——长周期请以月为单位聚合（如 {{"name":"需求调研","start":1,"end":2}} 的 start/end 按月计）')
        milestones_raw = data.get('milestones') or []
        if not isinstance(milestones_raw, list):
            return (None, 'milestones 须为数组：[{"week":4,"label":"需求评审"}, …]（可省略）')
        norm_ms: list[dict] = []
        for i, m in enumerate(milestones_raw, 1):
            if not isinstance(m, dict):
                return (None, f'milestones 第 {i} 项不是对象')
            label = _cell_str(m.get('label')).strip()
            if not label:
                return (None, f'milestones 第 {i} 项缺 label')
            try:
                week = int(m.get('week'))
            except (TypeError, ValueError):
                return (None, f'milestones 第 {i} 项 week 须为整数')
            if not 1 <= week <= weeks:
                return (None, f'milestones 第 {i} 项 week={week} 超出总周数 {weeks}')
            norm_ms.append({'week': week, 'label': label})
        return ({'tasks': norm_tasks, 'weeks': weeks, 'milestones': norm_ms}, None)
    center = _cell_str(data.get('center')).strip()
    if not center:
        return (None, 'radial 须带 center："人员主记录"（中心主题）')
    left, err = _strs(data.get('left'), 'left', 'radial')
    if err:
        return (None, err)
    right, err = _strs(data.get('right'), 'right', 'radial')
    if err:
        return (None, err)
    below, err = _strs(data.get('below'), 'below', 'radial')
    if err:
        return (None, err)
    if not (left or right or below):
        return (None, 'radial 至少给 left/right/below 之一（中心之外要有内容）')
    return ({'center': center, 'left': left, 'right': right, 'below': below}, None)
_FLOW_MAX_NODES = 20
_FLOW_MAX_EDGES = 30
_FLOW_LABEL_MAX = 20
_FLOW_SHAPES = {'rect', 'diamond', 'round'}

def _parse_flow_spec(data: dict) -> tuple[dict | None, str | None]:
    """flow spec 校验与规范化：{"nodes":[{"id","label","shape"?}],"edges":[[from,to,label?]]}。"""
    nodes_raw = data.get('nodes')
    edges_raw = data.get('edges')
    if not isinstance(nodes_raw, list) or not nodes_raw:
        return (None, 'flow 须带 nodes：[{"id":"a","label":"提交故障"}, {"id":"b","label":"判定级别","shape":"diamond"}]')
    if not isinstance(edges_raw, list) or not edges_raw:
        return (None, 'flow 须带 edges：[["a","b"],["b","c","重大"]]（第三元素=边标签）')
    if len(nodes_raw) > _FLOW_MAX_NODES:
        return (None, f'节点数 {len(nodes_raw)} 超上限（≤{_FLOW_MAX_NODES}）——拆成两张图或精简步骤')
    if len(edges_raw) > _FLOW_MAX_EDGES:
        return (None, f'连线数 {len(edges_raw)} 超上限（≤{_FLOW_MAX_EDGES}）——拆成两张图')
    nodes: list[dict] = []
    ids: set[str] = set()
    for i, n in enumerate(nodes_raw, 1):
        if not isinstance(n, dict):
            return (None, f'nodes 第 {i} 项不是对象')
        nid = _cell_str(n.get('id')).strip()
        label = _cell_str(n.get('label')).strip()
        shape = _cell_str(n.get('shape') or 'rect').strip() or 'rect'
        if not nid or not label:
            return (None, f'nodes 第 {i} 项缺 id 或 label（均必填）')
        if not re.fullmatch('[A-Za-z0-9_\\-]{1,16}', nid):
            return (None, f'节点 id「{nid}」须为 ≤16 位的字母数字/下划线/连字符（edges 用它引用）')
        if nid in ids:
            return (None, f'节点 id「{nid}」重复')
        if len(label) > _FLOW_LABEL_MAX:
            return (None, f'节点「{nid}」label {len(label)} 字超上限（≤{_FLOW_LABEL_MAX}）')
        if shape not in _FLOW_SHAPES:
            return (None, f"节点「{nid}」shape 须为 {'/'.join(sorted(_FLOW_SHAPES))}（默认 rect）")
        ids.add(nid)
        nodes.append({'id': nid, 'label': label, 'shape': shape})
    edges: list[list[str]] = []
    for i, e in enumerate(edges_raw, 1):
        if not isinstance(e, list) or len(e) not in (2, 3):
            return (None, f'edges 第 {i} 条须为 [from, to] 或 [from, to, "标签"]')
        fr, to = (_cell_str(e[0]).strip(), _cell_str(e[1]).strip())
        if fr not in ids or to not in ids:
            return (None, f'edges 第 {i} 条引用了不存在的节点（{fr}→{to}）')
        label = _cell_str(e[2]).strip() if len(e) == 3 else ''
        if label and len(label) > _FLOW_LABEL_MAX:
            return (None, f'edges 第 {i} 条标签 {len(label)} 字超上限（≤{_FLOW_LABEL_MAX}）')
        edges.append([fr, to, label])
    return ({'nodes': nodes, 'edges': edges}, None)

def _flow_to_mermaid(parsed: dict) -> str:
    """规范化的 flow 拓扑 → mermaid flowchart 文本（纵向下行）。label 里的引号/
    竖线转成实体/全角，防语法注入——输入已过校验，这里是保险带。"""
    lines = ['flowchart TD']

    def esc(label: str, pipe_to_full: bool) -> str:
        out = label.replace('\\', '\\\\').replace('"', '#quot;')
        return out.replace('|', '｜') if pipe_to_full else out
    for n in parsed['nodes']:
        if n['shape'] == 'diamond':
            lines.append(f'''  {n['id']}{{"{esc(n['label'], False)}"}}''')
        elif n['shape'] == 'round':
            lines.append(f'''  {n['id']}("{esc(n['label'], False)}")''')
        else:
            lines.append(f'''  {n['id']}["{esc(n['label'], False)}"]''')
    for edge in parsed['edges']:
        fr, to = (edge[0], edge[1])
        label = edge[2] if len(edge) > 2 else ''
        if label:
            lines.append(f'  {fr} -->|{esc(label, True)}| {to}')
        else:
            lines.append(f'  {fr} --> {to}')
    return '\n'.join(lines)

@_tool_guard('图示')
def docx_diagram_insert(dest: BodyDocxPath, kind: str, spec: dict, after: str='', caption: str='') -> str:
    """在正文节插入程序生成的图示（表格拼装 + webview 渲染）
    ——评委按图找要点比按段落找快，方案节的详实度工具。

    适用：实施进度（kind=gantt）、项目组织/团队层级/系统与数据分层架构
    （kind=layered）、以某物为中心的关系说明（kind=radial）、**带分支回环的流程图**
    （kind=flow——故障处置/审批流转/业务流程；渲染走 webview 光栅化出 PNG，模型
    只给 JSON 拓扑，程序翻译成 mermaid 文本）。**不适用**：纯叙述内容（加图不
    加分）、承诺函/函件类格式节。普通数据表（配置清单/对比矩阵）用建节 markdown 的
    表格，不用本工具。按写作指引「图示」列的计划执行，计划外插图会在收尾
    对账被点名。
    Args:
        dest: 目标节文件（相对任务 work/，须已用 docx_section_create 创建）
        kind: layered（分层/组织架构）| gantt（甘特）| radial（中心辐射）|
              flow（分支回环流程图）
        spec: 直接传对象（不要编码成 JSON 字符串），各 kind 的拓扑——
              layered: {"layers":[{"title":"主数据域","items":["公司","组织","职位","人员"]}, …]}
                       （组织架构=逐层 1..n 项的 layered）
              gantt:   {"tasks":[{"name":"需求调研","start":1,"end":4}, …],
                        "weeks":24, "milestones":[{"week":4,"label":"需求评审"}]}
                       （start/end 为周号从 1 起；weeks 可省略按最晚结束周推定，≤36；
                         长周期按月聚合）
              radial:  {"center":"人员主记录","left":["公司与组织","职位与任职"],
                        "right":["任免业务","干部考察"],"below":["同步批次","数据版本"]}
              flow:    {"nodes":[{"id":"a","label":"提交故障"},
                                 {"id":"b","label":"判定级别","shape":"diamond"},
                                 {"id":"c","label":"应急处置","shape":"round"}],
                        "edges":[["a","b"],["b","c","重大"],["c","b","重判"]]}
                       （节点 id 使用不超过16位的英文字母、数字、下划线或连字符，中文只放 label；边引用 id。
                        shape∈rect默认/diamond判断/round起止；边第三元素=标签
                        「是/否/重大」；分支回环随意——布局归渲染器；≤20 节点≤30 边，
                        超限拆图）
        after: 插在该段落号之后（P 序号以 docx_section_read 视图为准，可带 P 前缀）；
               留空=追加到节末尾
        caption: 图示下方居中图注（如「故障处置流程」——不带编号，整本合册时
               按树序全局编号；空=不加图注）
    """
    task_id = _task_id()
    if not task_id:
        return '[图示失败] 当前会话未归属任务'
    try:
        dst, rel = _dest_path(task_id, dest, must_exist=True)
    except ValueError as e:
        return f'[图示失败] {e}'
    if kind not in ('layered', 'gantt', 'radial', 'flow'):
        return '[图示失败] kind 须为 layered|gantt|radial|flow（线框属后续批次）'
    if kind == 'flow':
        if not isinstance(spec, dict):
            return '[图示失败] spec 须为对象'
        parsed_flow, err = _parse_flow_spec(spec)
        if err:
            return f'[图示失败] {err}'
        mermaid = _flow_to_mermaid(parsed_flow)
        return _render_and_insert(task_id, dst, rel, after, caption, {'kind': 'flow', 'mermaid': mermaid}, '[图示失败]', f"[已插图示] flow → work/{rel}：流程图 1 张（webview 渲染，节点 {len(parsed_flow['nodes'])}/连线 {len(parsed_flow['edges'])}）")
    parsed, err = _parse_diagram_spec(kind, spec)
    if err:
        return f'[图示失败] {err}'
    with _docx_path_lock(dst):
        doc = Document(str(dst))
        if kind == 'layered':
            grid, ratios = _grid_layered(parsed)
            tbl = _grid_table(doc, grid, ratios)
            stat = f'{len(parsed)} 层'
        elif kind == 'gantt':
            grid, ratios = _grid_gantt(parsed['tasks'], parsed['weeks'], parsed['milestones'])
            tbl = _grid_table(doc, grid, ratios)
            stat = f"{len(parsed['tasks'])} 项任务×{parsed['weeks']} 周"
        else:
            grid, ratios, mid = _grid_radial(parsed['center'], parsed['left'], parsed['right'], parsed['below'])
            tbl = _grid_table(doc, grid, ratios)
            if mid > 1:
                tbl.cell(0, 2).merge(tbl.cell(mid - 1, 2))
            stat = f"中心「{parsed['center']}」"
        cap_el = None
        if (caption or '').strip():
            cap_el = _add_caption(doc, caption)._p
        if (after or '').strip():
            try:
                idx = int(after.strip().lstrip('Pp'))
            except ValueError:
                return '[图示失败] after 须为段落号（如 5 或 P5，以 docx_section_read 视图为准）'
            paras = doc.paragraphs
            if not 1 <= idx <= len(paras):
                return f'[图示失败] 段落号超范围：after={idx}，本节视图共 {len(paras)} 段'
            paras[idx - 1]._p.addnext(tbl._tbl)
            if cap_el is not None:
                tbl._tbl.addnext(cap_el)
            where = f'P{idx} 之后'
        else:
            where = '节末'
        _atomic_save(doc, dst)
        t_no = [t._tbl for t in doc.tables].index(tbl._tbl) + 1
    bits = f'[已插图示] {kind} → work/{rel}（{where}，表格 T{t_no}，{stat}）'
    if cap_el is not None:
        bits += '，图注 1 段（图注段使其后段落序号 +1）\n（最新读视图如下——后续修订按此序号定位即可，无需再调 docx_section_read）\n' + '\n'.join(view_lines(doc))
    else:
        bits += '。表格不占段落序号（P 编号不变）；图注须在插入时经 caption 参数给出——漏了可接受无图注，或 docx_comment_add 批注（锚定表格附近段落）请用户在 Word 补；不要再调本工具补图注（会重复出表）'
    return bits

@_tool_guard('修订')
def edit_docx(path: BodyDocxPath, edits: RevisionEdits) -> str:
    """对正文节 docx 做定向修订，全部落成 Word 原生修订标记（用户在 Word 中审阅接受/拒绝）。

    用途：素材底稿注入后的适配修订（换公司名/项目名/参数）、招标格式件填空
    （函件空栏/表格空格子）、局部新写、删除无关段。每处修订在 Word 修订视图可见
    （作者 ooo-bidpliot）；程序落盘前自校验「拒绝全部修订后与修订前逐字一致」
    （覆盖正文段落与表格单元格），标记损坏即拒绝保存。
    Args:
        path: 目标节文件（相对任务 work/，如 body/技术部分/3.1 需求分析.docx）
        edits: 原生结构化数组（不编码成JSON字符串），两类条目（不可混在同一条里）——正文段落
              {"para": 段落序号, "action": "replace|insert_after|delete",
               "find": 期望原文片段（replace 必填，delete 可选；用于防段落漂移）,
               "text": 新文本（insert_after 可传空字符串插入空段）; "style": 样式名（仅 insert_after 可选，如
               "Tender Cover"/"Tender Cover Sub"——封面等非正文段落挂指定
               版式；样式不存在回落正文样式并在返回中注记）}；表格单元格
               {"table": 整数表序号（T1填1）, "row": 整数行, "col": 整数列,
               "action": "replace|fill", "find": 格内期望原文（replace 必填，须
               完整出现在同一格内段落）, "text": 新文本}——fill 仅限空格子
               （接受视角为空，填空动作）。replace 只替换首处命中；同段多条按
               接受视角顺序定位。多条段落编辑按序号从大到小应用（防位移），
               表格格编辑不改段落数、另批处理。表格插行/删行、嵌套表格不支持
               （在 Word 中改）。
    返回：逐条结果（每处修订的定位与落点摘要）。删段/替换/填空**不改变段落
               序号**（删除段原位保留删除标记，视图仍给原序号）；插段使其后
               段落序号 +1 位移——含插段的批次返回直接附最新读视图（段落序号
               已按插段后计），后续修订按返回定位即可，**无需再调 docx_section_read
               回读确认**（逐条结果即确认）。
    """
    task_id = _task_id()
    if not task_id:
        return '[修订失败] 当前会话未归属任务'
    try:
        dst, rel = _dest_path(task_id, path, must_exist=True)
    except ValueError as e:
        return f'[修订失败] {e}'
    with _docx_path_lock(dst):
        doc = Document(str(dst))

        def failure(detail, location=None, find=None):
            witness = ''
            if location is not None and find:
                original = Document(str(dst))
                matches, seen = [], set()
                for ti, table in enumerate(original.tables, 1):
                    for ri, row in enumerate(table.rows, 1):
                        for ci, cell in enumerate(row.cells, 1):
                            if cell._tc in seen:
                                continue
                            seen.add(cell._tc)
                            if any(find in _accepted_text(p._p) for p in cell.paragraphs):
                                matches.append((ti, ri, ci))
                if len(matches) == 1 and matches[0] != location:
                    t, r, c = matches[0]
                    witness = f'\n原稿唯一匹配候选：T{t}R{r}C{c}，请定点回读核对。'
            return ('[修订失败] ' + detail + witness
                    + '\n本批未保存。用 docx_section_read 按原坐标回读，再提交仍需执行的整批编辑。')

        try:
            items = [item.model_dump(exclude_none=True) for item in EDITS.validate_python(edits, strict=True)]
        except ValueError as error:
            return failure(str(error))
        template = _word_template(task_id, rel)
        if template:
            if body_contract.is_pricing(template['目录名称']):
                return failure('报价内容保留原文，不填写或改写；只用docx_comment_add添加Word批注请用户后续补充，不发起补充提问。')
            source_blocks = [receipt.get('paragraph_ids', []) for key, receipt in original_usage(doc).items() if key.startswith('source:')]
            protected = {pid for ids in source_blocks for pid in ids}
            block_ends = {ids[-1] for ids in source_blocks if ids}
            for item in items:
                if item['action'] not in ('replace', 'fill'):
                    para = item.get('para', 0)
                    pid = doc.paragraphs[para - 1]._p.get(qn('w14:paraId')) if 0 < para <= len(doc.paragraphs) else None
                    if not source_blocks or (pid in protected and not (item['action'] == 'insert_after' and pid in block_ends)):
                        return failure('不能删除原表样段落或在原表样内部插段；原文明示的自由内容可写在已注入原文块之后，原条款和表格保留。缺值保留原空白并添加Word批注。')
        para_items = [item for item in items if 'para' in item]
        cell_items = [item for item in items if 'table' in item]
        paras = doc.paragraphs
        before = _flatten_rejected(doc)
        applied = 0
        body_style = _body_style(doc)
        body_style_id = body_style.element.get(qn('w:styleId')) if body_style else None
        done: list[str | None] = []
        inserts_pending: list[tuple[int, object, str, int]] = []
        touched_paras: list[int] = []
        touched_cells: list[tuple[int, int, int]] = []

        def _snip(s: str, n: int=20) -> str:
            s = s.replace('\n', ' ')
            return s[:n] + ('…' if len(s) > n else '')
        insert_anchors: dict[int, object] = {}
        style_notes: set[str] = set()
        for it in sorted(para_items, key=lambda x: x['para'], reverse=True):
            i = it['para']
            if i < 1 or i > len(paras):
                return failure(f'段落序号 {i} 超出范围（本批开始时共 {len(paras)} 段；只能使用原有段号，不能使用本批尚未插入的段号。连续插入可为多条 insert_after 使用同一个现有 para，按数组顺序插入）')
            para = paras[i - 1]
            rev_id = _next_rev_id(doc)
            act = it['action']
            try:
                if act == 'replace':
                    _tracked_replace(para, str(it['find']), str(it['text']), rev_id)
                    done.append(f"P{i} 替换「{_snip(str(it['find']))}」→「{_snip(str(it['text']))}」")
                    touched_paras.append(i)
                elif act == 'insert_after':
                    anchor = insert_anchors.get(i, para._p)
                    style_id = body_style_id
                    style_name = it.get('style')
                    if isinstance(style_name, str) and style_name.strip():
                        resolved = _style_id_by_name(doc, style_name.strip())
                        if resolved is None:
                            style_notes.add(style_name.strip())
                        else:
                            style_id = resolved
                    new_el = _tracked_insert_after(anchor, str(it['text']), rev_id, style_id=style_id)
                    insert_anchors[i] = new_el
                    inserts_pending.append((i, new_el, str(it['text']), len(done)))
                    done.append(None)
                else:
                    if it.get('find') and it['find'] not in _accepted_text(para._p):
                        return failure(f'P{i}：删除前核对原文未命中，未执行删除')
                    _tracked_delete(para, rev_id)
                    done.append(f'P{i} 删除（原位保留删除标记，序号不变）')
                    touched_paras.append(i)
            except ValueError as e:
                return failure(f'P{i}：{e}')
            applied += 1
        for it in cell_items:
            t_no, r, c = (it['table'], it['row'], it['col'])
            if t_no < 1 or t_no > len(doc.tables):
                return failure(f'表格序号 {t_no} 超出范围（现共 {len(doc.tables)} 张；序号以 docx_section_read 为准）')
            tbl = doc.tables[t_no - 1]
            if r < 1 or r > len(tbl.rows) or c < 1 or (c > len(tbl.columns)):
                return failure(f'T{t_no} 单元格坐标 ({r},{c}) 超出范围（{len(tbl.rows)}行×{len(tbl.columns)}列；坐标以视图 R行C列 为准）')
            cell_paras = tbl.cell(r - 1, c - 1).paragraphs
            rev_id = _next_rev_id(doc)
            if it['action'] == 'fill':
                if any((_accepted_text(p._p).strip() for p in cell_paras)):
                    return failure(f'T{t_no}({r},{c}) 非空格子不能用 fill——read 视图取该格原文片段改用 replace')
                _tracked_fill(cell_paras[0], str(it['text']), rev_id)
                done.append(f"T{t_no} R{r}C{c} 填空「{_snip(str(it['text']))}」")
                touched_cells.append((t_no, r, c))
            else:
                find = str(it['find'])
                target = next((p for p in cell_paras if find in _accepted_text(p._p)), None)
                if target is None:
                    return failure(f'T{t_no}({r},{c}) 格内未找到期望文本「{find[:60]}」（find 须完整出现在同一格内段落）', (t_no, r, c), find)
                try:
                    _tracked_replace(target, find, str(it['text']), rev_id)
                    done.append(f"T{t_no} R{r}C{c} 替换「{_snip(find)}」→「{_snip(str(it['text']))}」")
                    touched_cells.append((t_no, r, c))
                except ValueError as e:
                    return failure(f'T{t_no}({r},{c})：{e}')
            applied += 1
        if inserts_pending:
            final_idx = {id(p._p): n for n, p in enumerate(doc.paragraphs, 1)}
            for orig_i, el, text, di in inserts_pending:
                n = final_idx.get(id(el))
                done[di] = f'P{n} 新段（插在原 P{orig_i} 后）「{_snip(text)}」' if n else f'原 P{orig_i} 后插段「{_snip(text)}」'
        if _flatten_rejected(doc) != before:
            return failure('修订标记一致性自校验未通过（未保存）——请重读视图核对序号与原文后重试')
        _atomic_save(doc, dst)
    bits = f'[已修订] work/{rel}：{applied} 处已落成 Word 修订标记（作者 {_AUTHOR}），在 Word 中审阅可逐条接受/拒绝：\n  ' + '\n  '.join((str(x) for x in done))
    if style_notes:
        bits += f"（注：样式 {'、'.join(sorted(style_notes))} 不存在，该段已用正文样式）"
    if inserts_pending:
        bits += '\n（本批含插段，其后段落序号已位移；最新读视图如下——后续修订按此序号定位即可，无需再调 docx_section_read）\n' + '\n'.join(view_lines(doc))
    else:
        now_parts: list[str] = []
        for i in dict.fromkeys(touched_paras):
            para = doc.paragraphs[i - 1]
            if para is None:
                continue
            ppr = para._p.find(qn('w:pPr'))
            rpr = ppr.find(qn('w:rPr')) if ppr is not None else None
            para_deleted = rpr is not None and rpr.find(qn('w:del')) is not None
            if para_deleted:
                now_parts.append(f'P{i} 现文：（已标记删除，接受修订后此段消失）')
            else:
                txt = _accepted_text(para._p).replace('\n', ' ')
                now_parts.append(f'P{i} 现文：{_snip(txt, _VIEW_TEXT_LIMIT)}')
        for t_no, r, c in dict.fromkeys(touched_cells):
            cell = doc.tables[t_no - 1].cell(r - 1, c - 1)
            txt = ' / '.join((s for p in cell.paragraphs if (s := _accepted_text(p._p).strip())))
            now_parts.append(f"T{t_no}R{r}C{c} 现文：{_snip(txt or '（空）', 60)}")
        bits += '\n（删段/替换/填空均不改变段落序号——删除段原位保留删除标记、视图序号不变，无需回读视图确认。修订后建议 check_name_residue 扫旧名残留。）'
        if now_parts:
            bits += '\n改动后现文（接受修订视角，无需回读确认）：\n  ' + '\n  '.join(now_parts)
    return bits

def _tree_nodes(nodes: list[dict], depth: int=1):
    """目录树先序遍历产出 (深度, 标题, 是否容器, 交付形态, 原节点)——合册的章序
    真值是树序，不是文件名序；原节点供空容器抑制按对象身份对位。"""
    for n in nodes:
        children = n.get('children') or []
        title = str(n.get('目录名称') or '').strip()
        mode = str(n.get('交付形态') or '').strip()
        if title:
            yield (depth, title, bool(children), mode, n)
        yield from _tree_nodes(children, depth + 1)

def _leaf_will_emit(node: dict, wroot: Path, vol_dir: str) -> bool:
    """叶子是否会产出整本内容：需正文的（含缺文件——标题照发、缺失另有点名）恒
    真；模板填充类以节文件存在为准（含格式件与附件壳节）。与合册主循环同一判定。"""
    children = node.get('children') or []
    if children:
        title = body_contract.sanitize_name(body_contract.section_identity(node))
        own = wroot / ('body/' + (vol_dir + '/' if vol_dir else '') + title + '.docx')
        return own.is_file() or _subtree_will_emit(children, wroot, vol_dir)
    title = str(node.get('目录名称') or '').strip()
    if not title:
        return False
    if body_contract.sanitize_name(title) == _TOC_NODE_NAME:
        return True
    mode = str(node.get('交付形态') or '').strip()
    if mode not in body_contract.NON_PROSE_DELIVERY:
        return True
    stem = body_contract.sanitize_name(body_contract.section_identity(node))
    rel = f'body/{vol_dir}/{stem}.docx' if vol_dir else f'body/{stem}.docx'
    return (wroot / rel).is_file()

def _subtree_will_emit(nodes: list[dict], wroot: Path, vol_dir: str) -> bool:
    """容器子树是否还有将产出的叶子——全无则抑制容器章标题（子节点全走「按附件
    对待」被跳过，信息由目录页「另附」行承载；2026-09-14 拍板，兜底防线）。"""
    return any((_leaf_will_emit(n, wroot, vol_dir) for n in nodes))

def _empty_containers(nodes: list[dict], wroot: Path, vol_dir: str) -> set[int]:
    """收集子树无任何将产出叶子的容器节点（id() 集，主循环按对象身份跳过）。"""
    out: set[int] = set()
    for n in nodes:
        children = n.get('children') or []
        if children:
            out |= _empty_containers(children, wroot, vol_dir)
            if not _leaf_will_emit(n, wroot, vol_dir):
                out.add(id(n))
        elif n.get('交付形态') == '目录容器' and str(n.get('目录名称') or '').strip() != _TOC_NODE_NAME and not _leaf_will_emit(n, wroot, vol_dir):
            # A structural container without children or an existing file is
            # not a missing attachment and must not block publication.
            out.add(id(n))
    return out

def _body_tail(out: Document):
    """正文当前最后一个内容元素（sectPr 前）——机械目录页的插入锚点；无内容返回 None。"""
    for el in reversed(list(out.element.body.iterchildren())):
        if el.tag != qn('w:sectPr'):
            return el
    return None

def _insert_mechanical_toc(out: Document, anchor, entries):
    from ..services.document_pagination import insert_toc
    return insert_toc(out, anchor, entries)

_SELF_NUMBERED = re.compile('^(第([一二三四五六七八九十百]+|\\d+)章|[一二三四五六七八九十]+、|（[一二三四五六七八九十]+）|\\d{1,2}(\\.\\d+)*[ \u3000])')

_CAP_NUM_STRIP_RE = re.compile('^[图表]\\s*[0-9０-９\\-－—–.．]+\\s*')

def _caption_style_ids(doc: Document) -> set[str]:
    """样式名 Tender Caption 的 styleId 集（合册按样式名识别图注/表题；版式缺
    该样式=建注时回落正文样式，识别不中=跳过重编号，不误伤）。"""
    ids = set()
    for st in doc.styles:
        sid = getattr(st, 'style_id', None)
        if sid and st.name == _CAPTION_STYLE_NAME:
            ids.add(sid)
    return ids

def _renumber_captions(copied: list, cap_ids: set[str], chapter: int, counters: dict, numbered: bool) -> int:
    """节内图注/表题重编号（合册全局序的节级增量，2026-09-14 批）：「表」=后随
    表格的图注段（表题在表格上方——建节 Markdown 表格形态）、「图」=其余（docx_
    diagram_insert 的图注在表格下方，表格拼装但语义为图）。编号与章节标题同一
    树序原则：节文件不带编号（树位置合册才知道）；numbered=False（目录产物
    不编号档）退化为全册平铺「图 N/表 N」。返回重编号数。"""
    n = 0
    for i, el in enumerate(copied):
        if el.tag != qn('w:p'):
            continue
        ppr = el.find(qn('w:pPr'))
        pstyle = ppr.find(qn('w:pStyle')) if ppr is not None else None
        if pstyle is None or (pstyle.get(qn('w:val')) or '') not in cap_ids:
            continue
        nxt = copied[i + 1] if i + 1 < len(copied) else None
        kind = '表' if nxt is not None and nxt.tag == qn('w:tbl') else '图'
        key = (kind, chapter if numbered else 0)
        counters[key] = counters.get(key, 0) + 1
        label = f'{kind} {chapter}-{counters[key]}' if numbered else f'{kind} {counters[key]}'
        ts = el.findall('.//' + qn('w:t'))
        if not ts:
            continue
        text = ''.join((t.text or '' for t in ts))
        ts[0].text = f"{label} {_CAP_NUM_STRIP_RE.sub('', text).strip()}".strip()
        ts[0].set(qn('xml:space'), 'preserve')
        for t in ts[1:]:
            t.text = ''
        n += 1
    return n

def _is_title_para(p_el, title: str) -> bool:
    """节文件首段是否为其自带标题段（合册时跳过——标题由合册器按树深重发）。

    判据统一为「样式非空且接受视角文本=节标题」：只看 Heading1 会把注入素材
    自带的章标题段（Heading1、文本≠节标题）静默剥掉——素材内容丢失；宁可
    保守漏剥（首段与树标题写法有出入时合册重复发标题，可见可修）。
    """
    ppr = p_el.find(qn('w:pPr'))
    pstyle = ppr.find(qn('w:pStyle')) if ppr is not None else None
    style_val = pstyle.get(qn('w:val')) or '' if pstyle is not None else ''
    return bool(style_val) and _accepted_text(p_el).strip() == title.strip()

def _drop_redundant_opening_heading(children, source, titles):
    """Drop only a plain opening subheading equal to its already emitted section title."""
    from ..services.heading_numbering import strip_heading_prefix
    heading_ids = _heading_style_ids(source)
    protected = {qn('w:drawing'), qn('w:pict'), qn('w:object'), qn('w:hyperlink'),
                 qn('w:bookmarkStart'), qn('w:bookmarkEnd'), qn('w:commentRangeStart'),
                 qn('w:commentRangeEnd'), qn('w:commentReference'), qn('w:fldChar'), qn('w:fldSimple')}
    for index, child in enumerate(children):
        if child.tag != qn('w:p') or any(node.tag in protected for node in child.iter()):
            break
        if not _accepted_text(child).strip():
            continue
        style = child.find('./' + qn('w:pPr') + '/' + qn('w:pStyle'))
        if style is None or style.get(qn('w:val')) not in heading_ids:
            break
        accepted = deepcopy(child)
        if not _accept_revisions_inplace(accepted):
            break
        strip_heading_prefix(accepted)
        normalized = ''.join((node.text or '') for node in accepted.iter(qn('w:t'))).strip()
        if normalized in {name.strip() for name in titles if name and name.strip()}:
            return children[:index] + children[index + 1:]
        break
    return children

def _embedded_own_title(children, source, title):
    """节副本携带前节尾文时，只按唯一同名原生标题定位，不猜正文语义。"""
    def key(text):
        return re.sub(r'\s+', '', re.sub(r'[（(](?:格式|附件)[^）)]*[）)]', '', text))
    ids = _heading_style_ids(source)
    found = []
    for index, child in enumerate(children):
        if child.tag != qn('w:p'): continue
        style = child.find('./'+qn('w:pPr')+'/'+qn('w:pStyle'))
        if style is not None and style.get(qn('w:val')) in ids and key(_accepted_text(child)) == key(title):
            found.append(index)
    return found[0] if len(found) == 1 else None

def section_lines_labeled(doc: Document) -> list[tuple[str, str]]:
    """(定位标签, 文本) 序列：段落 P{i}、表格行 T{t}R{r}。

    行集与 section_text_lines 同源同序——标签供 validate_body 的占位/残留提示
    定位（与 docx_section_read 视图互查，表格行不再被标成越界的 P 号）。
    合并单元格的行文本含重复格文本（python-docx row.cells 口径），只影响
    可读性不影响校验。
    """
    out: list[tuple[str, str]] = []
    for i, p in enumerate(doc.paragraphs, 1):
        out.append((f'P{i}', _accepted_text(p._p)))
    for ti, t in enumerate(doc.tables, 1):
        for ri, row in enumerate(t.rows, 1):
            cells = [''.join((_accepted_text(p._p) for p in c.paragraphs)) for c in row.cells]
            out.append((f'T{ti}R{ri}', ' | '.join(cells)))
    return out

def section_text_lines(doc: Document) -> list[str]:
    """docx 正文文本行（**接受全部修订后的终稿视角**——评委最终看到的文本）。

    段落逐行 + 表格每行单元格拼接。行序与 docx_section_read 视图的 P 编号
    **严格一致**：段落标记被标删的段（整段删除修订）以空行占位——空行对
    占位清点/残留扫描/素材使用率/承诺比对全部无操作，而 P 段号不漂移（校验
    提示里的定位与视图可互查）。插入修订算在内（终稿存在）、删除修订的内容
    不算（终稿消失）。
    """
    return [text for _label, text in section_lines_labeled(doc)]

def section_comments_labeled(doc: Document) -> list[tuple[str, str]]:
    """(锚定段落 P 标签, 批注文本)——待办批注的定位清点（validate_body 消费）。

    只扫正文级段落（commentRangeStart 是段落直接子元素）；锚在表格格内或跨段的
    批注落在「?」兜底行——宁可位置不明也不漏清点。
    """
    texts = _comment_texts(doc)
    if not texts:
        return []
    out: list[tuple[str, str]] = []
    anchored: set[int] = set()
    for i, para in enumerate(doc.paragraphs, 1):
        for m in para._p.findall(qn('w:commentRangeStart')):
            raw = m.get(qn('w:id')) or ''
            if not raw.isdigit():
                continue
            cid = int(raw)
            anchored.add(cid)
            t = texts.get(cid)
            if t:
                out.append((f'P{i}', t))
    out.extend((('?', t) for cid, t in texts.items() if cid not in anchored))
    return out

def head_text(path: str | Path, max_chars: int=200) -> str:
    """docx 开头文本（接受修订视角）：前几段/表格行非空文本拼到 max_chars 截断。

    派发拼装的兄弟节摘要用（dispatch_enrich）——给并发写手看兄弟节开头、
    防跨节重复表达。文件损坏由调用方决定跳过（本函数不吞异常）。
    """
    doc = Document(str(path))
    parts: list[str] = []
    used = 0
    for text in section_text_lines(doc):
        t = text.strip()
        if not t:
            continue
        parts.append(t)
        used += len(t)
        if used >= max_chars:
            break
    return ''.join(parts)[:max_chars]

def _publish_volume(task_id: str, dst: Path, vol: str, merged: int, images: int, comments: int, pagination: dict) -> str:
    """合册产出机械发布为 tender.volume 产物（聊天产物卡/面板交付入口）。

    发布失败不影响合册结果（文件仍在 work/body/，重跑合册可补发布）；发布
    走 publish.publish_file_artifact——按册名复用身份、docx 内容级去重。
    """
    try:
        ctx = runctx.current_run()
        data = dst.read_bytes()
        if pagination.get('unresolved_page_references'):
            raise ValueError('资料页码仍有未定位项，不能发布整册')
        verification = pagination['export_verification']
        if verification.get('unresolved_toc_entries'):
            raise ValueError('目录条目缺少实际章节，不能发布整册：'+'、'.join(verification['unresolved_toc_entries']))
        from ..services.export_validation import document_digest
        if not verification['verified'] or document_digest(dst) != verification['document_digest']:
            raise ValueError('导出文件与最终排版核验记录不一致，未发布')
        meta = publish.publish_file_artifact('tender.volume/tender-volume-docx@1', file_path=dst, content_meta={'filename': dst.name, 'book': vol, 'size': len(data), 'sha256': hashlib.sha256(data).hexdigest(), 'merged_sections': merged, 'images': images, 'comments': comments, 'field_update': 'on_open'}, display_name=vol, source={'skill': 'tender-body', 'thread_id': ctx.conversation_id if ctx else None, 'run_id': ctx.run_id if ctx else None}, task_id=task_id, conversation_id=ctx.conversation_id if ctx else None)
        from ..services.build_state import record_volume
        record_volume(task_id, vol, meta['artifact_id'])
        seq = meta.get('_seq')
        ver = f'（第 {seq} 版）' if isinstance(seq, int) else ''
        if meta.get('_unchanged'):
            return f"{vol}：内容与已发布版本一致{ver}，未重复发布（{meta.get('artifact_id')}）"
        return f"{vol}：已发布为整本标书成果{ver} {meta.get('artifact_id')}（聊天产物卡可预览/下载）"
    except Exception as e:
        return f'⚠️ {vol}：整本产物发布失败（{type(e).__name__}: {e}）——文件仍在 work/body/，重新合册可补发布'

@_tool_guard('合册')
def docx_assemble_volume() -> str:
    """按投标目录树序把正文节 docx 合册成整本文件（每册一个，tender-body 收尾必调）。

    用途：全部节完成后调用，产出 work/body/整本-<册名>.docx。容器章由本工具发
    标题（层级随树深，Word 可自动生成目录）、叶子节内容元素级拷入（图片/表格
    原样保留）、一级章前分页、页脚页码；模板填充类叶子（目录标非正文）**产出
    节文件即按树序并入**（拷原件填空的格式件本就是标书组成部分）、未产出的按
    附件对待不占整本位（返回行点名且阻止发布）。标题使用原生多级列表关联
    Heading 1–9；格式取目录产物的 numbering 字段，缺省 1/1.1/1.1.1；
    每册按封面、自动目录、正文的固定顺序合册。封面独立无页码，目录从第1页
    开始计页，正文在目录结束后另起一页。封面没有原文格式时以已确认的项目信息
    生成。模板填充类节点按实际成稿并入；缺少章节时不发布整册。
    节内修订按「接受全部修订」压平，树外标题不进入目录。整本是派生产物，改内容
    回节文件层改（或让模型改）再重新调用本工具覆盖合册，直接手改整本会被下次
    合册覆盖。**章节齐全且当前文件可读取时，合册自动发布为整本标书产物**（每册
    一条；docx 内容未变不重复发布）；否则只保留工作区合册，不覆盖旧发布包。
    """
    task_id = _task_id()
    if not task_id:
        return '[合册失败] 当前会话未归属任务'
    _, content, _ = body_contract.load_directory(task_id)
    if content is None:
        return '[合册失败] 无投标目录产物（或内容不可读）——合册按目录树排序，请先 tender-outline 生成目录'
    docs = content.get('response_documents') or []
    if not docs:
        return '[合册失败] 目录产物没有响应文件树'
    from ..services.outline_requirements import check_front_pages
    for doc in docs:
        check_front_pages(doc)
    multi = body_contract.multi_volume(content)
    numberer_scheme = str(content.get('numbering') or '').strip() or 'decimal'
    wroot = work_dir(task_id).resolve()
    from ..services.build_state import read as read_build_state
    recorded = read_build_state(task_id)
    if recorded.get('returned_materials'):
        return '[合册失败] 以下章节仍有已退回的选材，请先重选并重新校验：' + '、'.join(sorted(recorded['returned_materials']))
    section_titles = recorded.get('section_titles', {})
    from ..services import document_format, document_pagination
    format_rules = document_format.rules(task_id)
    consumed: set[str] = set()
    reports: list[str] = []
    volume_rels = {f"body/{body_contract.VOLUME_PREFIX}{body_contract.volume_key(body_contract.document_name(d))}.docx" for d in docs}
    known_body_paths = {'body/' + (body_contract.volume_key(vol) + '/' if multi else '') + body_contract.sanitize_name(title) + '.docx'
                        for vol, title, _ in body_contract.body_nodes_for_task(task_id, content)}
    published_volumes = {'body/' + body_contract.VOLUME_PREFIX + body_contract.volume_key(row['display_name']) + '.docx'
                         for row in db.list_artifact_index(task_id=task_id) if row['kind'] == 'tender.volume'}
    unassigned = {p.relative_to(wroot).as_posix() for p in (wroot / 'body').rglob('*.docx')} - known_body_paths - volume_rels - published_volumes
    pending = set(recorded.get('pending_sections', {})) & known_body_paths
    from ..services import build_state, writing_plan
    from ..parse.docx_text import load_text_document
    sections = build_state.sections(task_id)
    checklists = {section['path'] for section in sections if section.get('generated_checklist')}
    pending -= checklists
    if pending:
        reports.append('待处理：以下章节沿用既有待校验记录：' + '、'.join(sorted(pending)))
    plan_errors = build_state.guide_reference_issues(task_id, (wroot / 'body/写作指引.md').read_text(encoding='utf-8'))
    for section in sections:
        path = wroot / section['path']
        if path.is_file() and section['path'] not in checklists:
            plan_errors.extend(section['path'] + '：' + issue for issue in
                               writing_plan.adoption_issues(task_id, section['path'], load_text_document(path)[0], path))
    reports.extend('待处理：'+error for error in plan_errors)
    current_volumes = {item['name']: item for item in build_state.volume_states(task_id, recorded)}
    seen_vols: dict[str, str] = {}
    for doc in docs:
        vol = body_contract.document_name(doc)
        vol_key = body_contract.volume_key(vol)
        if vol_key in seen_vols:
            reports.append(f'⚠️ 册名「{vol}」与「{seen_vols[vol_key]}」清洗后同名（节目录与整本文件会互覆），本册未合册——请在目录产物中改册名后重新合册')
            continue
        seen_vols[vol_key] = vol
        if current_volumes.get(vol, {}).get('status') == 'ready' and not unassigned:
            consumed.update(section['path'] for section in sections if section['volume'] == vol)
            reports.append(f'{vol}：正文、依据和已发布整册未变，复用原整册')
            continue
        vol_dir = vol_key if multi else ''
        dst_rel = f'body/{body_contract.VOLUME_PREFIX}{vol_key}.docx'
        nodes = list(_tree_nodes(doc.get('directory') or []))
        self_numbered: list[str] = []
        empty_ids = _empty_containers(doc.get('directory') or [], wroot, vol_dir)
        out = _new_document()
        document_format.apply(out, format_rules)
        from ..services.heading_numbering import HeadingNumbering
        numberer = HeadingNumbering(out, numberer_scheme)
        merged = n_img = n_comment = n_cap = n_sub = 0
        merged_receipts = []
        cap_counters: dict = {}
        missing: list[str] = []
        unfilled: list[tuple[str, int]] = []
        suppressed: list[str] = []
        merged_once: dict[str, str] = {}
        dup_content: list[tuple[str, str]] = []
        self_volumed: list[str] = []
        placeholders: list[str] = []
        toc_entries: list[tuple[str, str, int]] = []
        checklist_anchors = []
        included = []
        toc_anchor = None
        owned_paths = set(recorded.get('sections', {})) | set(recorded.get('pending_sections', {}))
        for idx, (depth, title, is_container, mode, node) in enumerate(nodes):
            if idx == 1:
                toc_anchor = _body_tail(out)
                continue
            is_cover = idx == 0
            if is_cover and mode == '目录容器':
                from ..services.bidder import require_confirmed
                snapshot = require_confirmed(task_id)['snapshot']
                document_pagination.add_cover(out, db.get_task(task_id)['title'],
                                              vol if multi else '', snapshot)
                continue
            node_path = 'body/' + (vol_dir + '/' if vol_dir else '') + body_contract.sanitize_name(body_contract.section_identity(node)) + '.docx'
            if mode == '待核验' and node_path not in known_body_paths:
                continue
            if id(node) in empty_ids and node_path not in owned_paths and not (wroot / node_path).is_file():
                suppressed.append(title)
                continue
            if _SELF_NUMBERED.match(title):
                self_numbered.append(title)
            stem = body_contract.sanitize_name(body_contract.section_identity(node))
            rel_src = f'body/{vol_dir}/{stem}.docx' if vol_dir else f'body/{stem}.docx'
            h = None
            if rel_src not in checklists and not is_container and mode in body_contract.NON_PROSE_DELIVERY and not (wroot / rel_src).is_file():
                unfilled.append((title, depth))
                if not is_cover:
                    toc_entries.append(('', f'{title}（另附）', depth))
                continue
            if not is_cover:
                h = out.add_heading(title, min(depth, 9))
                prefix = numberer.heading(h._p, min(depth, 9))
                toc_entries.append((prefix, title, depth))
                if depth == 1:
                    h.paragraph_format.page_break_before = True
            if rel_src in checklists:
                checklist_anchors.append((h._p, rel_src, title))
                consumed.add(rel_src)
                continue
            if is_container and not (wroot / rel_src).is_file() and rel_src not in known_body_paths:
                continue
            src_path = wroot / rel_src
            if not src_path.is_file():
                missing.append(title)
                continue
            if rel_src == dst_rel:
                self_volumed.append(title)
                continue
            first = merged_once.get(rel_src)
            if first is not None:
                dup_content.append((title, first))
                continue
            merged_once[rel_src] = title
            consumed.add(rel_src)
            src = Document(str(src_path))
            for label, text in section_lines_labeled(src):
                for mark in body_contract.PLACEHOLDER_MARKS:
                    if mark in text:
                        i = text.find(mark)
                        placeholders.append(f'{title}({label})：{text[i:i + 24].strip()}')
                        break
            from .body_repartition import _blocks
            children = _blocks(src)
            own_names = [title, body_contract.section_identity(node), *section_titles.get(rel_src, [])]
            own_titles = []
            leading = set()
            if children and children[0].tag.split('}')[-1] == 'p' and any(_is_title_para(children[0], name) for name in own_names):
                own_titles.append(children[0])
                children = children[1:]
            if h is not None:
                own_indices = {index for name in own_names if (index := _embedded_own_title(children, src, name)) is not None}
                own_index = next(iter(own_indices)) if len(own_indices) == 1 else None
                if own_index is not None:
                    leading = set(children[:own_index])
                    own_titles.append(children[own_index])
                    children = children[:own_index] + children[own_index+1:]
            if h is not None and not leading:
                children = _drop_redundant_opening_heading(children, src, own_names)
            expected_copy = content_receipt(src, children)
            copied: list = []
            leading_copies = []
            src_heading_ids = _heading_style_ids(src)
            for el in children:
                new_el = deepcopy(el)
                _strip_inner_sectpr(new_el)
                _strip_copy_residue(new_el, src_heading_ids)
                if not _accept_revisions_inplace(new_el):
                    continue
                n_img += _migrate_images(src, out, new_el)
                copied.append(new_el)
                sect = out.element.body.find(qn('w:sectPr'))
                if h is not None and el in leading:
                    h._p.addprevious(new_el)
                    leading_copies.append(new_el)
                elif sect is not None:
                    sect.addprevious(new_el)
                else:
                    out.element.body.append(new_el)
            copy_issues = receipt_issues(content_receipt(out, copied), [expected_copy])
            if copy_issues:
                return '[合册失败] ' + title + '：' + '；'.join(copy_issues)
            merged_receipts.append(expected_copy)
            if not (is_cover or mode in body_contract.NON_PROSE_DELIVERY):
                n_sub += _restyle_subhead_levels(out, copied, src, src_heading_ids, depth)
            if is_cover:
                document_format.preserve_cover(src,copied)
                document_pagination.clear_cover_breaks(copied)
            _remap_copied_bookmarks(out, copied)
            _style_n, style_remap = _merge_missing_styles(src, out, copied)
            if h is not None:
                _remove_leading_page_breaks(copied)
                if leading_copies and h.paragraph_format.page_break_before:
                    document_pagination.start_page(leading_copies[0])
                    h.paragraph_format.page_break_before = False
            _merge_missing_numbering(src, out, copied, style_id_remap=style_remap)
            _demote_extra_headings(out, copied)
            # 迁移素材编号后再分配整册编号，避免误把输出列表当作源列表重映射。
            numberer.subheads(copied, depth if not (is_cover or mode in body_contract.NON_PROSE_DELIVERY) else 0, _SELF_NUMBERED)
            cap_ids = _caption_style_ids(src)
            if cap_ids:
                n_cap += _renumber_captions(copied, cap_ids, max(numberer.counters[1], 1), cap_counters, numberer_scheme != 'none')
            if not is_cover:
                document_format.apply(out, format_rules, copied)
            comment_elements = list(copied)
            for own_title in own_titles:
                if list(own_title.iter(qn('w:commentReference'), qn('w:commentRangeStart'), qn('w:commentRangeEnd'))):
                    target = h._p if h is not None else next((p for element in copied for p in ([element] if element.tag == qn('w:p') else element.iter(qn('w:p')))), None)
                    if target is None:
                        target = out.add_paragraph()._p
                        copied.append(target); comment_elements.append(target)
                    _retain_title_comment_anchors(own_title, target)
                    if h is not None and h._p not in comment_elements:
                        comment_elements.insert(0, h._p)
            n_comment += _merge_missing_comments(src, out, comment_elements)
            has_content = expected_copy['tables'] or expected_copy['images'] or any(
                _accepted_text(p).strip() for element in children for p in element.iter(qn('w:p')))
            if h is not None and has_content:
                included.append([prefix, title])
            merged += 1
        if merged == 0:
            notes: list[str] = []
            if missing:
                notes.append('缺失：' + '、'.join(missing))
            if unfilled:
                notes.append('模板填充类未产出 ' + str(len(unfilled)) + ' 节（按附件对待）：' + '、'.join((t for t, _d in unfilled)))
            if self_volumed:
                notes.append('标题与整本产物同名未并入：' + '、'.join(self_volumed) + '（请改节点名后重新合册）')
            detail = f"（{'；'.join(notes)}）" if notes else '（目录树无叶子节点）'
            reports.append(f'{vol}：无已写节文件{detail}，未产出整本')
            continue
        if toc_anchor is None:
            reports.append(f'{vol}：缺少封面成稿，未产出整本')
            continue
        generated = []
        for anchor, rel_src, title in checklist_anchors:
            header = ['章节编号', '实际并入的响应文件内容']
            table = _add_data_table(out, header, included)
            anchor.addnext(table._tbl)
            checklist = _new_document()
            checklist.add_heading(title, 1)
            _add_data_table(checklist, header, included)
            generated.append((rel_src, checklist))
        document_format.compact_heading_stacks(out)
        toc_start,toc_rows = _insert_mechanical_toc(out,toc_anchor,toc_entries)
        document_pagination.configure_sections(out,toc_start,format_rules)
        reports.append(f'{vol}：目录页已生成（{len(toc_rows)} 条，页码由 Word 或 WPS 打开时更新）')
        try:
            dst, rel = _dest_path(task_id, f'body/{body_contract.VOLUME_PREFIX}{body_contract.volume_key(vol)}.docx', must_exist=False)
        except ValueError as e:
            return f'[合册失败] {e}'
        with _docx_path_lock(dst):
            dst.parent.mkdir(parents=True, exist_ok=True)
            # 先完成域/书签核验再覆盖工作稿；不调用外部软件、不生成PDF。
            with tempfile.TemporaryDirectory(prefix='bid-word-fields-') as layout_dir:
                layout_path = Path(layout_dir)/'volume.docx'
                pagination = document_pagination.finalize(out,layout_path,toc_rows)
            merge_issues = receipt_issues(content_receipt(out, list(out.element.body)), merged_receipts)
            if merge_issues:
                return '[合册失败] 最终整册内容不完整：' + '；'.join(merge_issues)
            _atomic_save(out, dst)
            from ..services.export_validation import document_digest
            if document_digest(dst) != pagination['export_verification']['document_digest']:
                raise ValueError('最终合册与已校验Word不一致，未发布')
            for rel_src, checklist in generated:
                checklist_path = wroot / rel_src
                checklist_path.parent.mkdir(parents=True, exist_ok=True)
                _atomic_save(checklist, checklist_path)
                build_state.record_section(task_id, rel_src)
            dst.with_suffix('.pagination.json').write_text(json.dumps(pagination,ensure_ascii=False,indent=2))
            reports.append(f'{vol}：已生成标题编号及页脚')
            from ..services import build_state
            blockers, warnings = build_state.volume_review(task_id, vol)
            if not (missing or unfilled or self_volumed or dup_content or unassigned):
                build_state.record_assembly(task_id, doc, dst)
            # 部分或待校验的合册留在工作区，不能覆盖旧发布包及发布印记。
            if blockers:
                pub_line = f'{vol}：整册未就绪，草稿已保存，未发布：' + '；'.join(blockers)
            elif missing or unfilled or self_volumed or dup_content or unassigned:
                pub_line = f'{vol}：本册章节未全部并入，未发布整册；请补齐后重新合册'
                if unassigned:
                    pub_line += '；仍有未归集的既有正文：' + '、'.join(sorted(unassigned))
            else:
                pub_line = _publish_volume(task_id, dst, vol, merged, n_img, n_comment, pagination)
            if warnings:
                pub_line += f'\n{vol}：以下缺口不影响发布，请按需处理：' + '；'.join(warnings)
        bits = f'{vol}：合并 {merged} 节 → work/{rel}'
        if n_img:
            bits += f'（含图片 {n_img} 张）'
        if n_comment:
            bits += f'（含批注 {n_comment} 条待处理）'
        if n_cap:
            bits += f'（图注/表题编号 {n_cap} 处）'
        if n_sub:
            bits += f'（节内小标题降级 {n_sub} 段）'
        if missing:
            bits += f"；缺失 {len(missing)} 节未并入：{'、'.join(missing)}"
        reports.append(bits)
        reports.append(pub_line)
        if placeholders:
            shown = '；'.join(placeholders[:8]) + ('…' if len(placeholders) > 8 else '')
            reports.append(f'⚠️ {vol}：正文含 {len(placeholders)} 处内联占位【待补/待澄清】（占位文字会进交付稿——删除该文字，改用 docx_comment_add 加批注记待办）：' + shown)
        if unfilled:
            reports.append(f'{vol}：模板填充类未产出 {len(unfilled)} 节（按附件对待，不占整本位）：' + '、'.join((t for t, _d in unfilled)))
        if suppressed:
            shown = '、'.join(suppressed[:8]) + ('…' if len(suppressed) > 8 else '')
            reports.append(f'{vol}：{len(suppressed)} 个容器章节整体未产出（其下均为另附件/未建节，不发章标题）：{shown}')
        if self_volumed:
            reports.append(f"⚠️ {vol}：{len(self_volumed)} 个节点标题与整本产物文件同名（{'、'.join(self_volumed[:6])}{('…' if len(self_volumed) > 6 else '')}）——上一轮整本不会被当节内容并入，该节内容实缺，请把节点改名后重新合册")
        if dup_content:
            pairs = '；'.join((f'「{t}」与「{f}」' for t, f in dup_content[:6])) + ('…' if len(dup_content) > 6 else '')
            reports.append(f'⚠️ {vol}：{len(dup_content)} 处清洗后同名的节点（{pairs}）——同名内容只并入一次，整本会出现有标题无内容的节；请改目录标题其一后重新合册')
        if self_numbered:
            shown = '、'.join(self_numbered[:6]) + ('…' if len(self_numbered) > 6 else '')
            reports.append(f'⚠️ {vol}：{len(self_numbered)} 个目录节点名自带编号（{shown}）——合册已再按树序自动编号，会出现「第一章 一、xxx」式双重编号；请在目录产物中把节点名改为不带编号的纯标题后重新合册')
    orphans: list[str] = []
    body_root = wroot / 'body'
    if body_root.is_dir():
        for p in sorted(body_root.rglob('*.docx')):
            rel_path = p.relative_to(wroot).as_posix()
            if rel_path in volume_rels or rel_path in published_volumes or rel_path in consumed:
                continue
            orphans.append(rel_path)
    lines = ['[已合册]', *reports]
    if orphans:
        shown = '、'.join(orphans[:8]) + ('…' if len(orphans) > 8 else '')
        lines.append(f'⚠️ {len(orphans)} 个节文件未并入（目录无对应节点，先看 check_pipeline_state 的 [body] 段对账）：{shown}')
    lines.append('整本是派生产物：改内容请回节文件层改，再重新调用本工具覆盖合册。')
    return '\n'.join(lines)
