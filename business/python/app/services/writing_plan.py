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


def source_name(value):
    if not value.startswith('sources/') or Path(value[8:]).name != value[8:] or '\\' in value:
        raise ValueError('招标/项目来源须写 sources/ 下的实际原文件名，不带其他目录')
    return value[8:]


def template_range(tid, name, scope, basis):
    ranges=materials_lib.parse_ranges(scope)
    if len(ranges)!=1:
        raise ValueError('原件插入需要一个可读取的行范围')
    lo,hi=ranges[0]
    parsed=artifact_store.work_dir(tid)/'parse'/name/(name+'.md')
    if not parsed.is_file():
        raise ValueError('原件尚未解析，引用待定位')
    from ..source_lines import split_source_lines
    text=split_source_lines(parsed.read_text())
    if not text[max(0,lo-1):hi]:
        raise ValueError('引用范围读不到原文，待定位')
    return max(1,lo),min(hi,len(text))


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
    if path == 'promises':
        file = artifact_store.work_dir(tid) / 'body/关键事实与承诺.md'
        # The commitment writer cites adopted company originals, including facts
        # absent from the guide. Search candidates do not belong in this document.
        return set(re.findall(r'\bkb_[0-9a-f]{12}\b', file.read_text())) if file.is_file() else set()
    rows = read(tid) if path == 'guide' else for_section(tid, path)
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


def promise_material_basis(tid):
    """Version only the writing blocks actually cited as adopted commitment facts."""
    path = artifact_store.work_dir(tid) / 'body/关键事实与承诺.md'
    keys = set(re.findall(r'\bblk_[0-9a-f]{12}\b', path.read_text())) if path.is_file() else set()
    return material_basis([{'材料': key} for key in keys])


def preparation_context(tid, path):
    """Project only the explicitly addressed preparation, never another chapter's decisions."""
    from ..markdown import headings
    file = artifact_store.work_dir(tid) / 'body/关键事实与承诺.md'
    if not file.is_file():
        return '本节准备尚未生成；不能据此推断没有资料或没有原文要求。'
    content = file.read_text()
    titles = headings(content)
    lines = content.splitlines()
    # Both are project-relative paths to the same actual file; no title similarity match.
    relative = path.removeprefix('body/')
    address = re.compile(r'(?<![\w/])(?:work/)?(?:body/)?' + re.escape(relative) + r'(?![\w/])')
    selected, common = [], []
    for i, heading in enumerate(titles):
        end = next((h.line - 1 for h in titles[i + 1:] if h.level <= heading.level), len(lines))
        fragment = '\n'.join(lines[heading.line - 1:end])
        if address.search(heading.title):
            selected.append(fragment)
        elif heading.level == 2 and heading.title in ('项目与主体事实', '页面原生答复'):
            common.append(fragment)
    from . import lots, lot_inputs
    if lots.metadata(tid):
        receipt = json.loads(lot_inputs._path(tid).read_text())
        values = lot_inputs._values(tid)
        selected += [json.dumps({**field, 'current_value': values[field['id']]}, ensure_ascii=False)
                     for field in receipt['fields'] if path in field['sections']]
    return '\n\n'.join([*common, *selected]) if selected else '\n\n'.join([*common, '本节未定位到逐章准备条目。主线程应定向补齐，不能把未定位当作缺料；实际准备文件为work/body/关键事实与承诺.md。'])


def context(tid, path):
    """只展开本节选材；公司事实由人工核对精读工具提供，不能把摘要当事实。"""
    from .build_state import section_deliverables
    entries = section_deliverables(tid).get(path, {})
    from .outline_reconciliation import source_context
    from .lot_analysis import sources
    result = [f'{"上级共同要求（只响应本节相关内容）" if item.get("inherited") else "本节原文交付项"} {key}「{item["title"]}」：' +
              '；'.join(f'{name}（L{start}-L{end}）' for name, start, end in item['evidence'])
              for key, item in entries.items()]
    for key, item in source_context(entries, sources(tid)).items():
        if item.get('note'):
            result.append(f'{key} 适用条件及说明：{item["note"]}')
        for excerpt in item['requirement_sources']:
            result.append(f'{key} 完整依据：{excerpt["source"]}\n{excerpt["text"]}')
        if item.get('template'):
            result.append(f'{key} 原表样「{item.get("template_title", "")}」：' +
                          '；'.join(f'{name}（L{lo}-L{hi}）' for name, lo, hi in item['template']) +
                          '。采用此完整原格式，注入前回读；不得以要求摘录或公司素材替代表样。')
        if item.get('pending_references'):
            result.append(f'{key} 引用待定位：' + '；'.join(item['pending_references']))
    result.append('本节写作指引（逐项完成，各项缺口写清 Word 批注，不要求照抄句子）：')
    from . import source_insertions
    for item in source_insertions.items(tid, path):
        result.append(f'原件插入项 item_id={item["id"]}；来源={item["source"]}；计划范围={item["scope"]}。'
                      '调用docx_source_inject只传dest和item_id；范围有误先交主线程修正台账，不能在调用时覆盖。其他材料成功不会清除此项待办。')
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
    from . import build_state, page_flow
    from ..knowledge import store
    from ..parse import pdfium_kit
    from ..tools.docx_ops import original_usage, material_receipts, content_receipt, receipt_issues, section_comments_labeled
    rows = for_section(tid, path)
    originals, materials = original_usage(doc), material_receipts(doc)
    comments = '\n'.join(text for _, text in section_comments_labeled(doc))
    dependencies = build_state.read(tid).get('asset_dependencies', {}).get(path, {}).get('assets', {})
    errors, receipts = [], {}
    planned_proofs = {row['材料'] for row in rows if row['用途'] == '原件证明'}
    for key in originals:
        if key.startswith('kb_') and key not in planned_proofs:
            item = db.kb_get_item(key)
            errors.append('正文仍含未选用的公司原件，请按更正后的选材重做本节：' + (item['title'] if item else key))
    from . import source_insertions
    source_items = {item['row']: item for item in source_insertions.items(tid, path) if not item['extra']}
    for index, row in enumerate(rows):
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
        if index in source_items:
            receipt = next((receipt for receipt in originals.values() if receipt.get('item_id') == source_items[index]['id']), None)
        else:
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
