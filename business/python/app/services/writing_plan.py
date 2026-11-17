"""写作指引的唯一契约：逐项选材，供校验、派发和采用对账共同读取。无独立状态。"""
import json
import re
from pathlib import Path
from zipfile import BadZipFile

from .. import artifact_store, db
from ..markdown import iter_tables
from ..knowledge import materials_lib

COLUMNS = ('章节路径', '用途', '招标依据', '材料', '采用范围', '要求年度', '必要适配', '缺口')
PURPOSES = {'原件证明', '事实填空', '技术整章', '格式件', '报价批注', '排版', '用户授权撰写', '资料清单'}


def parse(content):
    tables = [rows for _, header, rows in iter_tables(content) if tuple(header or ()) == COLUMNS]
    if len(tables) != 1:
        raise ValueError('写作指引须有且仅有一张选材表，表头为：' + '｜'.join(COLUMNS))
    result = []
    errors = []
    for line, cells in tables[0]:
        empty = [name for name, cell in zip(COLUMNS, cells) if not cell.strip()]
        if empty:
            errors.append(f'L{line} {cells[1] or "未指定用途"} 缺少 {"、".join(empty)}，无值请写“—”')
            continue
        row = dict(zip(COLUMNS, cells), line=line)
        # Search results cite a material as kb:<id>… or mt:<file>:b:<block>; the plan keeps the bare ID.
        row['材料'] = re.sub(r'^(?:kb:(kb_[^:\s]+)(?::\S*)?|mt:[^:\s]+:b:(blk_[^:\s]+))$',
                           lambda found: found[1] or found[2], row['材料'].strip())
        if row['用途'] in ('格式件', '报价批注') and re.fullmatch(r'L[1-9]\d*', row['采用范围']):
            row['采用范围'] += '-' + row['采用范围']
        result.append(row)
    if errors:
        raise ValueError('写作指引存在空单元格：' + '；'.join(errors))
    if not result:
        raise ValueError('写作指引选材表为空')
    return result


def read(tid):
    return parse((artifact_store.work_dir(tid) / 'body/写作指引.md').read_text(encoding='utf-8'))


def for_section(tid, path):
    rows = [row for row in read(tid) if row['章节路径'] == path]
    if not rows:
        raise ValueError(f'写作指引缺少章节：{path}')
    return rows


def years(value):
    if value == '—':
        return set()
    parts = re.split(r'[、,，\s]+', value)
    if not parts or any(not re.fullmatch(r'(?:19|20)\d{2}', part) for part in parts):
        raise ValueError('要求年度须逐个写四位会计年度，用顿号分隔；无年度写“—”')
    return set(parts)


def asset_period(item):
    fields = json.loads(item.get('business_metadata') or '{}').get('fields', {})
    if 'period' not in fields:
        return None
    period = fields['period']
    return str(period.get('value') or '') if isinstance(period, dict) else str(period or '')


def asset_years(item):
    period = asset_period(item)
    # 人工明确清空年度表示未知，不回用旧机器建议或文件名覆盖它。
    values = set(re.findall(r'(?<!\d)(?:19|20)\d{2}(?!\d)', item['file_name'] if period is None else period))
    # 多年度区间/比较年度不能证明一份独立年度报告。
    return values if len(values) == 1 else set()


def source_name(value):
    if not value.startswith('sources/') or Path(value[8:]).name != value[8:] or '\\' in value:
        raise ValueError('招标/项目来源须写 sources/ 下的实际原文件名，不带其他目录')
    return value[8:]


def template_range(tid, name, scope, basis):
    """核对实际格式区段首尾；无独立标题时使用已绑定出处和Word块边界。"""
    ranges = materials_lib.parse_ranges(scope)
    if len(ranges) != 1:
        raise ValueError('每个格式区段单列一行，不能合并多个不连续格式')
    if Path(name).suffix.lower() != '.docx':
        raise ValueError('非 DOCX 格式件需要独立完整原件；不能自行重写')
    parsed = artifact_store.work_dir(tid) / 'parse' / name / (name + '.md')
    if not parsed.is_file():
        raise ValueError('格式原件尚未解析，无法核对完整范围')
    from ..parse import outline_with_lines
    from ..tools.validate_analysis import citation_ranges
    lo, hi = ranges[0]
    known = [path.name for path in artifact_store.sources_dir(tid).iterdir() if path.is_file()]
    cited = [(start, end) for file, start, end in citation_ranges(basis, known, {'file': None})
             if file == name and start <= hi and end >= lo]
    if cited and lo > min(start for start, _ in cited):
        raise ValueError('格式采用范围遗漏了目录依据中的开头，请回读完整条款及表格')
    if cited and hi < max(end for _, end in cited):
        raise ValueError('格式采用范围遗漏了目录依据中的尾部，请回读注释及签章栏')
    pending, heading_above = list(outline_with_lines(parsed.read_text(encoding='utf-8'))), None
    while pending:
        node = pending.pop()
        if node['start_line'] == lo:
            if hi != node['end_line']:
                raise ValueError(f'格式区段须包含完整首尾 L{lo}-L{node["end_line"]}，不能截掉正文、注释或签章栏')
            return lo, hi
        if node['start_line'] == lo - 1 and node['end_line'] >= hi:
            heading_above = node
        pending.extend(node.get('children') or [])
    if heading_above:
        # Starting right below the form heading leaves the heading to the directory title, as submitted bids do.
        if hi != heading_above['end_line']:
            raise ValueError(f'格式区段须包含完整尾部至 L{heading_above["end_line"]}，不能截掉正文、注释或签章栏')
        return lo, hi
    if not cited:
        raise ValueError('格式没有独立标题且缺少本文件的直接出处，请先明确完整原件区段，不猜父章节边界')
    from ..tools.docx_ops import _source_element_lines
    source = artifact_store.sources_dir(tid) / name
    overlapping = [(start, end) for _, start, end in _source_element_lines(source) if start <= hi and end >= lo]
    if not overlapping or any(start < lo or end > hi for start, end in overlapping):
        raise ValueError('格式范围截断了Word段落或表格，请选完整原件块，不能只取表中几行')
    return lo, hi


def issues(tid, content, *, preflight=True):
    from . import bidder, build_state, page_flow, delivery_materials
    from ..tools import body_contract
    from ..tools.docx_ops import _source_element_lines, complete_word_elements, word_range_indices
    from docx import Document
    from docx.opc.exceptions import PackageNotFoundError
    from lxml.etree import XMLSyntaxError
    try:
        rows = parse(content)
    except ValueError as error:
        return [str(error)]
    sections = {s['path']: s for s in build_state.sections(tid)}
    if not sections:
        return ['当前没有可对应的正文目录，不能保存写作指引']
    from .errors import BusinessError
    try:
        bidder_state = bidder.require_confirmed(tid)
        company_id = bidder_state['company_id']
    except BusinessError as error:
        return [error.detail]
    errors, covered, expected, selected, declared_gaps, seen = [], set(), {}, {}, {}, set()
    annual_files, chapter_selections = {}, set()
    from . import outline_requirements
    try:
        requirements = outline_requirements.placements(outline_requirements.read(tid))
        ledger = build_state.section_deliverables(tid, sections.values())
    except ValueError as error:
        return [str(error)]
    authoritative = {}
    for path, section in sections.items():
        finance = [requirements[key] for key in (*section['requirement_ids'], *section.get('merged_requirement_ids', ()))
                   if requirements.get(key, {}).get('类型') == '财报']
        if finance:
            year = section['accounting_year']
            if not year or any(year not in outline_requirements.years(row) for row in finance):
                errors.append(f'{path}：财报节点年度与有效解读不一致，请先核对目录')
            else:
                authoritative[path] = {year}
    for row in rows:
        path, purpose, material, scope = (row[k] for k in ('章节路径', '用途', '材料', '采用范围'))
        label = f'写作指引 L{row["line"]}（{path}）'
        try:
            if path not in sections:
                raise ValueError('章节路径不在当前正文目录中，须逐字使用待写清单路径')
            covered.add(path)
            if purpose not in PURPOSES:
                raise ValueError('用途须为：' + '、'.join(sorted(PURPOSES)))
            identity = ((path, purpose, material, scope) if material != '—' else
                        (path, purpose, material, scope, row['要求年度'], row['缺口']))
            if identity in seen:
                raise ValueError('重复选材行，请删除；同一原件不能重复凑份数')
            seen.add(identity)
            required_years = years(row['要求年度'])
            section = sections[path]
            if purpose == '原件证明' and path in authoritative and required_years != authoritative[path]:
                raise ValueError('要求年度与解读及目录不符，须为 ' + '、'.join(sorted(authoritative[path])))
            expected.setdefault(path, set()).update(required_years)
            if row['招标依据'] != section['evidence']:
                raise ValueError('招标依据须逐字使用当前目录节点依据，不能用素材或内部编号替代')
            if body_contract.is_pricing(section['display_title']) and purpose != '报价批注':
                raise ValueError('报价章节用途只能为报价批注，保留原文，不填写或提问')
            if purpose == '资料清单' or section.get('generated_checklist'):
                if not section.get('generated_checklist') or purpose != '资料清单' or material != '—' or scope != '—' or row['缺口'] != '—':
                    raise ValueError('资料清单由程序按本册实际并入内容生成，无须选材')
                continue
            if material == '—':
                if purpose not in {'排版', '用户授权撰写'} and row['缺口'] == '—':
                    raise ValueError('没有材料须点名缺口，不能默认自行生成')
                if len(required_years) > 1:
                    raise ValueError('缺少年度报告须逐年单列缺口，不能用一个笼统缺口覆盖多个年度')
                if row['缺口'] != '—':
                    declared_gaps.setdefault(path, set()).update(required_years)
                continue
            if material.startswith('kb_'):
                item = db.kb_get_item(material)
                if not item or item['company_id'] != company_id:
                    raise ValueError('公司资料 ID 不存在或不属于当前投标主体')
                if purpose == '原件证明':
                    for proof in delivery_materials.proof_rules(ledger[path]):
                        if issue := delivery_materials.mismatch(item, proof, bidder_state):
                            raise ValueError(f'「{item["title"]}」：{issue}')
                if purpose not in {'原件证明', '事实填空'}:
                    raise ValueError('公司资料用途须为原件证明或事实填空；一节可分别列多行')
                if scope != ('整件' if purpose == '原件证明' else '字段'):
                    raise ValueError('公司原件范围写整件，事实填空范围写字段')
                from ..knowledge import store
                original = store.kb_files_dir() / item['file_name']
                if not original.is_file():
                    raise ValueError('已选公司原件不存在，请核对公司资料库')
                if preflight and purpose == '原件证明' and original.suffix.lower() == '.docx':
                    src = Document(original)
                    try:
                        complete_word_elements(src, range(len(src.element.body)))
                    except ValueError as error:
                        raise ValueError(f'{original.name} / 整件：{error}') from error
                if required_years:
                    if purpose != '原件证明':
                        raise ValueError('年度报告须使用原件证明，不以事实摘录代替')
                    actual = asset_years(item)
                    if not actual or not actual <= required_years:
                        raise ValueError('所选报告年度无法与要求年度对应，请核对年度元信息；不能用比较列凑年数')
                    digest = page_flow.file_hash(original)
                    if digest in annual_files and annual_files[digest] != actual:
                        raise ValueError('另一要求年度已使用相同字节的财报原件，请逐年选择独立原件')
                    annual_files[digest] = actual
                    selected.setdefault(path, set()).update(actual)
            elif material.startswith('blk_'):
                block = db.mt_get_block(material)
                if not block:
                    raise ValueError('素材块 ID 不存在')
                file = db.mt_get_file(block['file_id'])
                if not file or not (materials_lib.mt_files_dir() / file['file_name']).is_file():
                    raise ValueError('素材原件不存在')
                if purpose != '技术整章':
                    raise ValueError('素材块用途须为技术整章')
                if Path(file['file_name']).suffix.lower() == '.pdf':
                    if scope != '整件':
                        raise ValueError('PDF 素材按整件全页引用，不能摘录后自行撰写')
                else:
                    ranges = materials_lib.chapter_ranges(block, scope)
                    selection = (path, file['id'], tuple(map(tuple, ranges)))
                    if selection in chapter_selections:
                        raise ValueError('同一原件完整章重复采用')
                    chapter_selections.add(selection)
                    if preflight:
                        mapping = materials_lib.read_element_map(file['file_name'])
                        if not mapping:
                            raise ValueError(f'{file["file_name"]} 缺少 Word 元素定位，请先完成素材解析')
                        src = Document(materials_lib.mt_files_dir() / file['file_name'])
                        try:
                            complete_word_elements(src, word_range_indices(mapping, ranges, len(src.element.body), chapter=True))
                        except ValueError as error:
                            raise ValueError(f'{file["file_name"]} / {scope}：{error}') from error
            elif material.startswith('sources/'):
                name = source_name(material)
                source = artifact_store.sources_dir(tid) / name
                if not source.is_file():
                    raise ValueError('项目来源原件不存在')
                if purpose not in {'格式件', '报价批注'}:
                    raise ValueError('项目来源在本表用于格式件/报价批注，公司证明请选公司资料 ID')
                if scope != '整件':
                    interval = template_range(tid, name, scope, row['招标依据'])
                elif name == page_flow.source_selection(tid)['main']:
                    raise ValueError('主招标文件中的格式件须选择完整格式区段，不能整份招标文件注入')
                if preflight and source.suffix.lower() == '.docx':
                    src = Document(source)
                    indices = (range(len(src.element.body)) if scope == '整件' else
                               word_range_indices(_source_element_lines(source), [interval], len(src.element.body), chapter=True))
                    try:
                        complete_word_elements(src, indices)
                    except ValueError as error:
                        raise ValueError(f'{name} / {scope}：{error}') from error
            else:
                raise ValueError('材料只能填写一个原始 kb_ / blk_ ID、sources/原文件名或“—”；多项材料分行')
        except (ValueError, StopIteration, OSError, BadZipFile, PackageNotFoundError, XMLSyntaxError) as error:
            errors.append(f'{label} [{purpose}／材料／采用范围／要求年度]：{error}')
    selected_forms = {(row['章节路径'], row['材料'], row['采用范围']) for row in rows
                      if row['用途'] in ('格式件', '报价批注')}
    for path, entries in ledger.items():
        for key, item in entries.items():
            for name, start, end in item['template']:
                scope = f'L{start}-L{end}'
                if (path, 'sources/' + name, scope) not in selected_forms:
                    errors.append(f'{key}「{item["title"]}」：{path} 须采用台账绑定的完整原表样 {name} {scope}')
    for path in sorted(sections.keys() - covered):
        errors.append(f'写作指引缺少章节：{path}')
    source_rows = {row['章节路径'] for row in rows if row['用途'] in ('格式件', '原件证明', '报价批注', '资料清单')}
    for path in sorted(covered - source_rows):
        if sections[path]['delivery'] == '模板或附件填充':
            errors.append(f'{path}：模板或附件须登记格式件、原件证明或报价批注；缺原件时明确具体缺口')
    for path, required in (expected | authoritative).items():
        missing = required - selected.get(path, set()) - declared_gaps.get(path, set())
        if missing:
            errors.append(f'{path} 缺少独立年度报告：' + '、'.join(sorted(missing)) + '；逐年选原件或明确年度缺口')
    return errors


def publication_requirements(tid):
    from . import outline_requirements
    return {row['编号'] for row in outline_requirements.read(tid)
            if row['适用'] == '必交' and row['类型'] in outline_requirements.SECTION_TYPES}


def publication_gaps(mandatory, rows, section):
    if mandatory.isdisjoint((*section['requirement_ids'], *section.get('merged_requirement_ids', ()))):
        return []
    return [row['缺口'] for row in rows if row['缺口'] != '—'
            and row['用途'] in ('原件证明', '格式件', '技术整章', '用户授权撰写')]


def asset_ids(tid, path):
    rows = read(tid) if path in ('guide', 'promises') else for_section(tid, path)
    return {r['材料'] for r in rows if r['材料'].startswith('kb_')}


def material_basis(rows):
    """Bind selected Word/PDF sources to the exact file and authorization."""
    from .page_flow import file_hash
    result = {}
    for key in {r['材料'] for r in rows if r['材料'].startswith('blk_')}:
        block = db.mt_get_block(key)
        file = db.mt_get_file(block['file_id']) if block else None
        path = materials_lib.mt_files_dir() / file['file_name'] if file else None
        if not path or not path.is_file():
            result[key] = None
            continue
        md = materials_lib.mt_parse_paths(file['file_name'])[0]
        result[key] = {'file': file['id'], 'ranges': block.get('ranges'), 'sha256': file_hash(path),
                       'parse': file_hash(md) if md.is_file() else None}
    return result


def context(tid, path):
    """只展开本节选材；公司事实由人工核对精读工具提供，不能把摘要当事实。"""
    from .build_state import section_deliverables
    entries = section_deliverables(tid).get(path, {})
    result = [f'本节原文交付项 {key}「{item["title"]}」：' +
              '；'.join(f'{name}（L{start}-L{end}）' for name, start, end in item['evidence'])
              for key, item in entries.items()]
    result.append('本节写作指引（逐项完成，各项缺口写清 Word 批注，不要求照抄句子）：')
    for row in for_section(tid, path):
        result.append('；'.join(f'{key}：{row[key]}' for key in COLUMNS[1:]))
        material = row['材料']
        if material.startswith('kb_'):
            item = db.kb_get_item(material)
            if not item:
                raise ValueError('公司资料已删除，请更新指引')
            result.append(f'公司资料 item_id={material}；原件文件名={item["file_name"]}；'
                          f'原件路径=knowledge/files/{item["file_name"]}；'
                          f'年度元信息={asset_period(item) or "未登记"}；'
                          '事实填空须 read_company_asset 使用当前人工核对值；原件证明须完整插入。公司库文件不填入 source_files。')
        elif material.startswith('blk_'):
            block = db.mt_get_block(material)
            file = db.mt_get_file(block['file_id']) if block else None
            if not file:
                raise ValueError('素材已删除，请更新指引')
            result.append(f'素材 block_id={material}；标题={block["title"]}；来源文件={file["file_name"]}；'
                          f'范围={row["采用范围"]}；备注={block.get("note") or "—"}；'
                          f'解析稿={materials_lib.mt_parse_paths(file["file_name"])[0]}。'
                          '用 docx_material_inject 注入完整章节，不照摘要另写；素材文件不填入 source_files。')
    return result


def adoption_issues(tid, path, doc, actual_path):
    """从计划查实际采用，不从已注入项目反推“全部完成”。"""
    from . import bidder, build_state, delivery_materials, page_flow
    from ..knowledge import store
    from ..parse import pdfium_kit
    from ..tools.docx_ops import original_usage, material_receipts, content_receipt, receipt_issues, section_comments_labeled
    rows = for_section(tid, path)
    originals, materials = original_usage(doc), material_receipts(doc)
    comments = '\n'.join(text for _, text in section_comments_labeled(doc))
    dependencies = build_state.read(tid).get('asset_dependencies', {}).get(path, {}).get('assets', {})
    errors, receipts = [], {}
    planned_proofs = {row['材料'] for row in rows if row['用途'] == '原件证明'}
    proofs = delivery_materials.proof_rules(build_state.section_deliverables(tid).get(path, {}))
    if proofs and (planned_proofs - {'—'} or any(key.startswith('kb_') for key in originals)):
        for proof in proofs:
            issues, _ = delivery_materials.embedded_evidence(bidder.status(tid), proof, doc, actual_path)
            errors.extend(issues)
    elif proofs and content_receipt(doc, list(doc.element.body), path=actual_path)['images']:
        errors.append('本节含未经选材台账核准的图片，请按证据条件重做')
    for key in originals:
        if key.startswith('kb_') and key not in planned_proofs:
            item = db.kb_get_item(key)
            errors.append('正文仍含未选用的公司原件，请按更正后的选材重做本节：' + (item['title'] if item else key))
    for row in rows:
        material, purpose, scope = (row[k] for k in ('材料', '用途', '采用范围'))
        if row['缺口'] != '—' and not comments.strip():
            errors.append('本节缺口尚未添加 Word 批注：' + row['缺口'])
        if material == '—':
            continue
        if material.startswith('kb_'):
            asset = db.kb_get_item(material)
            if not asset:
                errors.append('选用公司资料已不存在：' + material)
                continue
            if purpose == '事实填空':
                if material not in dependencies:
                    errors.append('事实填空尚未精读并登记当前人工核对值：' + material)
                continue
            key, source = material, store.kb_files_dir() / asset['file_name']
        elif material.startswith('blk_'):
            block = db.mt_get_block(material)
            file = db.mt_get_file(block['file_id']) if block else None
            if not file:
                errors.append('选用素材已不存在：' + material)
                continue
            source = materials_lib.mt_files_dir() / file['file_name']
            if source.suffix.lower() == '.pdf':
                key = file['id']
            else:
                ranges = materials_lib.chapter_ranges(block, scope)
                key = material + ':' + ','.join(f'L{lo}-L{hi}' for lo, hi in ranges)
                receipt = materials.get(key)
                if not receipt:
                    errors.append('计划的完整技术章节尚未注入：' + key)
                    continue
                if receipt['sha256'] != page_flow.file_hash(source):
                    errors.append('已采用技术素材原件已变化：' + material)
                receipts['material:' + key] = receipt
                continue
        else:
            name = source_name(material)
            key, source = 'source:' + name + ':' + scope, artifact_store.sources_dir(tid) / name
        receipt = originals.get(key)
        if not receipt:
            errors.append('计划的完整原件/格式区段尚未插入：' + key)
            continue
        if not source.is_file() or receipt['sha256'] != page_flow.file_hash(source):
            errors.append('已采用原件版本不一致：' + key)
        if source.suffix.lower() == '.pdf' and len(receipt['images']) != pdfium_kit.page_count(source):
            errors.append('PDF 原件未完整逐页插入：' + key)
        receipts['original:' + key] = receipt
    if receipts:
        actual = content_receipt(doc, list(doc.element.body), exact_text=True, path=actual_path)
        errors.extend(receipt_issues(actual, list(receipts.values())))
    return errors
