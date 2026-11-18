"""Compare independently recorded source deliverables with the compiled directory."""
from typing import Annotated, Literal
import re
import unicodedata

from pydantic import Field, StringConstraints

from ..tools.analysis_report import Strict
from ..tools.validate_analysis import citation_ranges
from ..markdown import iter_tables, markdown_text
from . import lot_analysis

ID = Annotated[str, StringConstraints(pattern=r'^O[1-9]\d*$')]
LINE = r'd([1-9]\d*)L([1-9]\d*)'
RANGE = LINE + r'(?:-L([1-9]\d*))?'
SourceLine = Annotated[str, StringConstraints(pattern='^' + LINE + '$')]
SourceRange = Annotated[str, StringConstraints(pattern='^' + RANGE + '$')]
REQUIRED = {'必交', '已触发'}
COLUMN = '原文交付项'
ANCHOR_COLUMN = '原文标题坐标'
DELIVERY_COLUMNS = ('交付项', '交付形态', '适用', '依据')
OUTLINE_COLUMNS = ('层级', '标题', '原文要求', '依据')


class Deliverable(Strict):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    evidence: list[SourceRange] = Field(min_length=1)
    state: Literal['必交', '已触发', '待确认', '不适用', '可选'] = '必交'
    note: str = Field(default='', description='适用条件、原文明示的封装或递交安排，或待核对的冲突。')
    kind: Literal['文件', '部分', '章节', '正文', '格式件', '证明', '财报'] | None = Field(
        default=None, description='原文可确定的形态。只有原文明示组成范围、需要按层级展开时用部分或章节。')
    within: SourceLine | None = Field(
        default=None, description='原文明示归属时，填写上级响应文件或部分的原文标题所在行。无指定归属填空。')
    template: list[SourceRange] = Field(default_factory=list, max_length=1, description='一个独立原表样的完整行段；多个表样分别登记。')


def register(tid, items, previous, format_rows, structure):
    from .source_evidence import citation
    from .writing_plan import template_range

    source_data = lot_analysis.sources(tid)
    source_names = list(source_data)

    def resolve(ref):
        ordinal, lo, hi = re.fullmatch(RANGE, ref).groups()
        index, first, last = int(ordinal) - 1, int(lo), int(hi or lo)
        if index >= len(source_names):
            raise ValueError(f'交付项依据 {ref} 不属于当前来源')
        name = source_names[index]
        lot_analysis.select(tid, {'source': name, 'start_line': first, 'end_line': last}, source_data)
        return [name, first, last]

    # Confirmed format findings enter the same ledger with their original ranges.
    # The outline can supply more evidence and a parent for the existing entry.
    required = {}
    for entry in format_rows:
        if entry['state'] != '必交' or entry['kind'] == '递交':
            continue
        key = title_key(entry['title'])
        if key in required:
            raise ValueError('格式解读的必交项名称重复，分别注明交付项：' + entry['title'])
        required[key] = entry

    file_keys = {title_key(row['title']) for row in structure if row['level'] == '文件'}
    # The file rows and the original in-book checklist already have a verified location.
    for row in structure:
        if row['level'] != '文件' and not is_response_checklist(row['title']):
            continue
        key = title_key(row['title'])
        seed = required.get(key, {})
        required[key] = {**seed, 'title': row['title'], 'state': '必交',
                         'kind': '文件' if row['level'] == '文件' else seed.get('kind', '正文'),
                         'evidence': list(dict.fromkeys(row['evidence'] + seed.get('evidence', []))),
                         'template': seed.get('template', [])}

    prepared = []
    seeded_keys = set(required)
    used_seeds = set()
    for entry in items:
        item = Deliverable.model_validate(entry)
        key = title_key(item.title)
        if item.kind == '文件' and key not in file_keys:
            raise ValueError(f'「{item.title}」未在格式解读中确认为独立成文文件；本轮文件：' +
                             '、'.join(row['title'] for row in structure if row['level'] == '文件'))
        if key in used_seeds:
            raise ValueError(f'「{item.title}」重复登记；请合并同一交付项的依据')
        if is_submission_copy(item.title):
            raise ValueError(submission_copy_error(item.title))
        if key in seeded_keys:
            used_seeds.add(key)
        seed = required.pop(key, None)
        if seed:
            allowed = {seed['kind']}
            if seed['kind'] == '正文' and not is_response_checklist(seed['title']):
                allowed.update({'部分', '章节'})
            if (item.kind and item.kind not in allowed) or item.state not in REQUIRED:
                raise ValueError(f'「{item.title}」须按已核验的格式解读登记为必交{seed["kind"]}')
            if item.template and item.template != seed['template']:
                raise ValueError(f'「{item.title}」与已核验的原表样区段不一致')
            item = item.model_copy(update={
                'title': seed['title'], 'kind': item.kind or seed['kind'], 'template': seed['template'],
                'evidence': list(dict.fromkeys(item.evidence + seed['evidence'])),
            })
        prepared.append(item)
    prepared.extend(Deliverable.model_validate(entry) for entry in required.values())

    seen = set()
    rows = {}
    known = {identity(row): key for key, row in previous.items()}
    next_number = max((int(key[1:]) for key in previous), default=0) + 1
    for item in prepared:
        if item.state in {'已触发', '待确认', '不适用'} and not item.note.strip():
            raise ValueError(f'「{item.title}」须说明适用条件或待核对事实')
        if item.kind == '格式件' and not item.template:
            raise ValueError(f'「{item.title}」须引用实际表样，样式待核对时暂不确认制作形态')
        if item.template and item.kind not in {'格式件', '财报'}:
            raise ValueError(f'「{item.title}」的表样须对应原文格式件或财报')
        row = item.model_dump()
        row['evidence'] = [resolve(ref) for ref in item.evidence]
        row['template'] = [resolve(ref) for ref in item.template]
        row['within'] = resolve(item.within) if item.within else None
        for name, start, end in row['template']:
            if not template_begins(source_data, name, start, end, item.title):
                raise ValueError(f'「{item.title}」的表样须从对应的实际原文标题开始')
            if name.lower().endswith('.docx'):
                template_range(tid, name, f'L{start}-L{end}', citation({'name': name, 'start': start, 'end': end}))
        signature = identity(row)
        if signature in seen:
            raise ValueError(f'「{item.title}」的相同原文交付项重复登记')
        seen.add(signature)
        key = known.get(signature)
        if key is None:
            key = f'O{next_number}'
            next_number += 1
        rows[key] = row
    templates = [tuple(ref) for row in rows.values() for ref in row['template'] if row['state'] != '不适用']
    if len(set(templates)) != len(templates):
        raise ValueError('同一原文表样须归一个交付项；将共用义务并入该项的交付依据')
    if len([row for row in rows.values() if row['kind'] == '文件']) != len(file_keys):
        raise ValueError('同一响应文件在台账中只能登记一次')
    return rows


def identity(row):
    return (row['title'], tuple(sorted({tuple(ref) for ref in row['evidence']})),
            tuple(row['within'] or ()))


def covers(required, available):
    for name, lo, hi in required:
        cursor = lo
        for start, end in sorted((start, end) for source, start, end in available if source == name):
            if start > cursor:
                break
            cursor = max(cursor, end + 1)
            if cursor > hi:
                break
        if cursor <= hi:
            return False
    return True


def reference_ids(sources, ranges):
    return [f'd{sources.index(name) + 1}L{lo}' + (f'-L{hi}' if hi != lo else '')
            for name, lo, hi in ranges]


def row_ids(row):
    return tuple(key for key in row.get(COLUMN, '—').split('、') if key != '—')


def is_response_checklist(title):
    return bool(_IN_BOOK_CHECKLIST.fullmatch(title_key(title)))


def is_submission_copy(title):
    return bool(_SUBMISSION_COPY.fullmatch(title_key(title)))


def submission_copy_error(title):
    return f'「{title}」属于递交份数或标记，请登记到递交要求'


def analysis_deliverables(content):
    tables = [(headers, rows) for _, headers, rows in iter_tables(content)
              if set(DELIVERY_COLUMNS) <= set(headers or ())]
    if len(tables) != 1:
        raise ValueError('格式解读须有一张「交付项｜交付形态｜适用｜依据」原文交付清单')
    headers, rows = tables[0]
    entries = [dict(zip(headers, cells)) for _, cells in rows]
    for row in entries:
        if (not row['交付项'] or row['交付形态'] not in ('格式件', '证明', '正文', '递交')
                or row['适用'] not in ('必交', '有条件', '可选')):
            raise ValueError('原文交付清单每项须有名称、交付形态及适用性；交付形态填格式件、证明、正文或递交')
    return entries


def analysis_outline(content):
    """The response-file structure the tender itself lists, in its own order."""
    tables = [(headers, rows) for _, headers, rows in iter_tables(content)
              if set(OUTLINE_COLUMNS) <= set(headers or ())]
    if len(tables) != 1:
        raise ValueError('格式解读须有一张「层级｜标题｜原文要求｜依据」结构大纲')
    headers, rows = tables[0]
    entries = [dict(zip(headers, cells)) for _, cells in rows]
    if not entries:
        raise ValueError('结构大纲至少登记一份原文要求成文的响应文件')
    depth = -1
    for row in entries:
        if not row['标题'] or not row['依据'] or not re.fullmatch('文件|[1-9]', row['层级']):
            raise ValueError('结构大纲每行须有标题和依据；层级填「文件」或数字 1、2、3')
        level = 0 if row['层级'] == '文件' else int(row['层级'])
        if level > depth + 1:
            raise ValueError(f'结构大纲「{row["标题"]}」缺少上级：从实际成文的文件开始，子项紧跟其上级逐级登记')
        depth = level
    return entries


_COMPOSITION_HEADING = re.compile(r'^(?:响应|投标|报价)文件(?:的)?组成(?:和格式)?$')
_IN_BOOK_CHECKLIST = re.compile(r'(?:响应|投标|报价)文件(?:资料|材料)清单')
_COPY = r'正副本|正本(?:和|及|与|或)?副本|正本|副本'
_RESPONSE = r'(?:响应|投标|报价)(?:文件|书)'
_SUBMISSION_COPY = re.compile(
    rf'(?:{_RESPONSE})?(?:{_COPY})(?:{_RESPONSE})?(?:数量|份数|标注|标记|差异|效力)?'
    r'(?:[一二三四五六七八九十\d]+(?:份|套|册))?'
)
_FILE_SEPARATION = re.compile(r'(?:分别|单独|独立|分开|各自).{0,20}(?:成文|编制|装订|提交|上传|递交|成册|分册)|分册(?:装订|提交|递交)')
_OPTIONAL_SEPARATION = re.compile(r'可(?:以)?(?:分册|分别|单独|分开)')


def _composition_lines(lines):
    from .outline_compose import _style, clean_title

    for index, raw in enumerate(lines):
        if not _COMPOSITION_HEADING.fullmatch(clean_title(raw)):
            continue
        styles = []
        for line, raw in enumerate(lines[index + 1:], index + 2):
            if not raw.strip():
                continue
            style = _style(raw)
            if not styles and style[0] == 'plain' and re.search(r'包括|如下|以下|组成', raw):
                continue
            if style[0] == 'plain' or style == _style(lines[index]):
                break
            title = clean_title(raw)
            if not title:
                break
            if style in styles:
                styles = styles[:styles.index(style) + 1]
            else:
                styles.append(style)
            yield line, title, len(styles)


def volume_directory(lines, references, file_title):
    """Only bind an explicitly cited volume label to its unique matching directory."""
    from .format_compilation import _comparison_title
    from ..tools.directory_direct import strip_title_number

    labels = {_comparison_title(lines[lo - 1]) for lo, hi in references if lo == hi}
    starts = []
    normalized_file = _comparison_title(file_title)
    for i, raw in enumerate(lines[:-1]):
        if raw.strip().replace(' ', '').replace('　', '') != '目录':
            continue
        label = _comparison_title(lines[i + 1])
        if not re.fullmatch(r'\(?第[一二三四五六七八九十百0-9]+册:.+\)?', label):
            continue
        if label in labels or label in normalized_file or normalized_file == label.strip('()'):
            starts.append(i + 1)
    if len(starts) != 1:
        return {}
    items = {}
    for i in range(starts[0] + 1, len(lines)):
        raw = lines[i].strip()
        if not raw:
            continue
        match = re.match(r'^(\d+)[）)]', raw)
        if not match or int(match[1]) != len(items) + 1:
            break
        items[i + 1] = strip_title_number(raw)
    return items


def format_outline(tid, content, data=None):
    from . import lots
    from .format_compilation import _matches_heading

    data = lot_analysis.sources(tid) if data is None else data
    names = list(data)
    listed = [] if lots.metadata(tid) else [
        (name, line, title, depth) for name, source in data.items()
        for line, title, depth in _composition_lines(source['lines'])
    ]
    in_book_checklists = {title_key(title) for _, _, title, _ in listed if is_response_checklist(title)}
    rows = []
    anchors = {}
    volume_items = {}
    missing_volume = {}
    siblings = []
    for row in analysis_outline(content):
        refs = list(citation_ranges(row['依据'], names, {'file': None}))
        title = row['标题']
        level = row['层级']
        if is_submission_copy(title):
            raise ValueError(submission_copy_error(title))
        if not refs:
            raise ValueError('结构大纲缺少原文依据：' + title)
        if any(not 1 <= lo <= hi <= len(data[name]['lines']) for name, lo, hi in refs):
            raise ValueError('结构大纲依据超出解析稿范围：' + title)
        if level == '文件':
            if title_key(title) in in_book_checklists:
                raise ValueError('资料清单须归入响应文件的正文大纲，不能登记为文件：' + title)
            volume_items = {}
            for name in dict.fromkeys(ref[0] for ref in refs):
                items = volume_directory(data[name]['lines'], [(lo, hi) for source, lo, hi in refs if source == name], title)
                volume_items.update({(name, line): label for line, label in items.items()})
            missing_volume.update(volume_items)
            siblings = [({}, set())]
        else:
            matches = [(name, lo) for name, lo, hi in refs
                       if lo == hi and _matches_heading(title, data[name]['lines'][lo - 1])]
            candidates = [(name, line) for (name, line), label in volume_items.items()
                          if _matches_heading(title, label)]
            if len(matches) != 1 or candidates and matches[0] not in candidates:
                hints = '、'.join(f'{reference_ids(names, [(name, line, line)])[0]} {data[name]["lines"][line-1][:90]}'
                                 for name, line in candidates)
                raise ValueError(f'结构大纲「{title}」须引用实际清单标题所在单行，并使用原文标题。'
                                 f'当前依据：{row["依据"]}。本册目录候选：{hints or "未唯一定位，请回读所属分册的目录"}。表样范围填入交付项。')
            name, line = matches[0]
            if (name, line) in anchors:
                raise ValueError(f'结构大纲重复引用同一清单条目：{title}')
            if (name, line) in volume_items and level == "1":
                missing_volume.pop((name, line), None)
            depth = int(level)
            siblings = siblings[:depth]
            source_order, titles = siblings[-1]
            if title_key(title) in titles:
                raise ValueError(f'结构大纲同级标题重复：{title}')
            if line <= source_order.get(name, 0):
                raise ValueError(f'结构大纲「{title}」须按原文同级顺序登记')
            source_order[name] = line
            titles.add(title_key(title))
            siblings.append(({}, set()))
            anchors[(name, line)] = (depth, len(rows))
        rows.append({'level': level, 'title': title, 'requirement': row['原文要求'],
                     'evidence': reference_ids(names, refs),
                     **({'anchor': reference_ids(names, [(name, line, line)])[0]} if level != '文件' else {})})
    files = [row for row in rows if row['level'] == '文件']
    if len({title_key(row['title']) for row in files}) != len(files):
        raise ValueError('结构大纲的成文文件名称重复')
    if len(files) > 1:
        for row in files:
            for ref in row['evidence']:
                ordinal, start, end = re.fullmatch(RANGE, ref).groups()
                clause = '\n'.join(data[names[int(ordinal) - 1]]['lines'][int(start) - 1:int(end or start)])
                if _FILE_SEPARATION.search(clause) and not _OPTIONAL_SEPARATION.search(clause):
                    break
            else:
                raise ValueError(f'「{row["title"]}」须有单独成文、装订或上传的原文依据')
    issues, missing, previous = [], [], {}
    for name, line, title, depth in listed:
        label = f'{reference_ids(names, [(name, line, line)])[0]}「{title}」'
        if (name, line) not in anchors:
            missing.append(label)
            continue
        actual_depth, position = anchors[(name, line)]
        if actual_depth != depth or position <= previous.get(name, -1):
            issues.append(label)
        previous[name] = position
    missing.extend(f'{reference_ids(names, [(name, line, line)])[0]}「{title}」'
                   for (name, line), title in missing_volume.items())
    if missing:
        raise ValueError('结构大纲漏登原文组成清单：' + '、'.join(missing)
                         + '。请保留已核对的其他大纲条目与交付清单，只补齐缺项')
    if issues:
        raise ValueError('结构大纲须保留原文组成清单的层级和顺序：' + '、'.join(issues))
    return rows


def title_key(title):
    from ..tools.directory_direct import strip_title_number

    text = unicodedata.normalize('NFKC', title)
    text = strip_title_number(re.sub(r'^格式[一二三四五六七八九十百0-9]+\s*[、.：:]?\s*', '', text))
    text = re.sub(r'\(格式\)$|格式$', '', text).strip()
    text = re.sub(r'声明函$', '声明', text)
    return re.sub(r'[^\w\u3400-\u9fff]', '', text)


def template_begins(sources, name, lo, hi, title):
    key = title_key(title)
    return lo < hi and any(title_key(markdown_text(raw.lstrip('#- ').strip())) == key
                           for raw in sources[name]['lines'][lo - 1:min(lo + 1, hi)])


def coverage(content, ledger, sources):
    """The format analysis independently enumerates actual in-book deliverables."""
    issues = []
    for row in analysis_deliverables(content):
        if row['适用'] == '可选' or row['交付形态'] == '递交':
            continue
        refs = list(citation_ranges(row['依据'], sources, {'file': None}))
        if not refs:
            raise ValueError('格式解读交付项缺少原文依据：' + row['交付项'])
        title, kind = row['交付项'], row['交付形态']
        allowed = REQUIRED if row['适用'] == '必交' else REQUIRED | {'待确认', '不适用'}
        matches = [item for item in ledger.values()
                   if (item['kind'] == kind or kind == '正文' and item['kind'] in ('部分', '章节'))
                   and item['state'] in allowed and title_key(item['title']) == title_key(title)]
        if not any(covers(refs, item['evidence'] + item['template']) for item in matches):
            issues.append(f'「{title}」未按格式解读登记为{kind}，依据 ' + '、'.join(reference_ids(sources, refs)))
    if issues:
        raise ValueError('原文交付台账漏登：' + '；'.join(issues))


def check_source_qualification(tid, ledger, *, analysis=False, sources=None):
    """Check independently enumerable source lists, including a form printed later."""
    from .outline_compose import clean_title
    from . import lots

    if lots.metadata(tid):
        return
    issues = []
    data = lot_analysis.sources(tid) if sources is None else sources
    for number, (name, source) in enumerate(data.items(), 1):
        lines = source['lines']
        forms = {}
        for line, raw in enumerate(lines, 1):
            raw = raw.strip().lstrip('# ').strip()
            if re.search(r'[（(]格式[）)]$', raw):
                forms[title_key(raw)] = line
        for index, raw in enumerate(lines):
            if not re.search(r'(?:须|应|必须)提供以下(?:有效)?资格证明(?:文件|材料)[：:]\s*$', raw):
                continue
            for offset, item in enumerate(lines[index + 1:], index + 2):
                if not re.match(r'^\s*(?:[-*+]\s+)?(?:[（(][一二三四五六七八九十\d]+[）)]|\d+[、.．])', item):
                    break
                title = clean_title(item)
                if not title:
                    break
                identity = title_key(title)
                form = forms.get(identity)
                kinds = {'格式件'} if form else {'证明', '正文', '格式件'}
                if not form and re.search(r'复印件|截图|扫描件|影印件', title):
                    kinds = {'证明'}
                eligible = [entry for entry in ledger.values() if title_key(entry['title']) == identity
                            and entry['state'] in REQUIRED and entry['kind'] in kinds
                            and covers([(name, offset, offset)], entry['evidence'])]
                if form and analysis:
                    eligible = [entry for entry in eligible if covers([(name, form, form)], entry['evidence'])]
                elif form:
                    eligible = [entry for entry in eligible
                                if any(source_name == name and lo == form for source_name, lo, _ in entry['template'])]
                if not eligible:
                    detail = f'，表样起于 d{number}L{form}' if form else ''
                    issues.append(f'「{title}」须登记 d{number}L{offset}{detail}')
    if issues:
        label = '格式解读' if analysis else '原文交付台账'
        raise ValueError(label + '的资格证明清单未完整登记，普通证件复印件或截图归证明：' + '；'.join(issues))


def check_format_analysis(tid, content):
    entries = analysis_deliverables(content)
    data = lot_analysis.sources(tid)
    structure = format_outline(tid, content, data)
    names = list(data)
    projected = {index: {'title': row['交付项'], 'kind': row['交付形态'],
                         'state': '待确认' if row['适用'] == '有条件' else row['适用'],
                         'evidence': list(citation_ranges(row['依据'], names, {'file': None}))}
                 for index, row in enumerate(entries)}
    rows, issues = [], []
    keys = set()
    directory_anchors = set()
    for file in structure:
        if file['level'] != '文件':
            continue
        for ordinal, name in enumerate(names, 1):
            refs = [re.fullmatch(RANGE, ref) for ref in file['evidence']]
            spans = [(int(m[2]), int(m[3] or m[2])) for m in refs if int(m[1]) == ordinal]
            if spans:
                directory_anchors.update((name, line) for line in volume_directory(data[name]['lines'], spans, file['title']))
    for row in projected.values():
        refs = row['evidence']
        key = title_key(row['title'])
        if row['kind'] != '递交' and is_submission_copy(row['title']):
            issues.append(submission_copy_error(row['title']) + '，交付形态填「递交」或移到递交解读')
            continue
        if key in keys:
            issues.append(f'「{row["title"]}」重复；同一交付项只登记一行，义务行与表样行段都写在这一行的依据列，用分号分隔')
        keys.add(key)
        forms = list(dict.fromkeys(tuple(ref) for ref in refs
                                  if row['kind'] == '格式件' and template_begins(data, *ref, row['title'])))
        forms = [form for form in forms if (form[0], form[1]) not in directory_anchors]
        if is_response_checklist(row['title']) and row['kind'] == '格式件' and not forms:
            issues.append(f'「{row["title"]}」引用的是组成清单标题，无独立原表样时形态填正文')
            continue
        if row['kind'] == '格式件' and any((name, lo) in directory_anchors and hi > lo for name, lo, hi in refs) and not forms:
            issues.append(f'交付项「{row["title"]}」的行段从分册目录条目开始。目录义务可引单行；表样须另引实际附件标题至表尾。')
        if row['kind'] == '格式件' and len(forms) != 1:
            issues.append('原表样须引用从实际标题到签章栏的唯一区段：' + row['title'])
        if not refs:
            issues.append('交付项缺少原文依据：' + row['title'])
        rows.append({**row, 'evidence': reference_ids(names, refs), 'template': reference_ids(names, forms)})
    try:
        check_source_qualification(tid, projected, analysis=True, sources=data)
    except ValueError as error:
        issues.append(str(error))
    if issues:
        raise ValueError('请保留原有结构大纲，一次修正原文交付清单：\n' + '\n'.join(issues))
    return rows, structure


def reconcile(deliverables, rows, docs, sources):
    from .outline_requirements import _front_page, placements, templates

    for item in deliverables.values():
        if is_submission_copy(item['title']):
            raise ValueError(submission_copy_error(item['title']))

    def refs(row):
        return citation_ranges(row['依据'], sources, {'file': None})

    def references(ranges):
        return '、'.join(reference_ids(sources, ranges))

    def paths(nodes, parent):
        for node in nodes:
            if is_submission_copy(node['目录名称']):
                raise ValueError(submission_copy_error(node['目录名称']))
            here = (*parent, node['目录名称'])
            for key in node.get('要求编号', []):
                mapped.setdefault(key, []).append(' / '.join(here))
            paths(node.get('children') or [], here)

    by_id = placements(rows)
    forms = templates(rows)
    declared_forms = {tuple(ref): key for key, item in deliverables.items()
                      if item['state'] != '不适用' for ref in item['template']}
    mapped = {}
    for doc in docs:
        if is_submission_copy(doc['name']):
            raise ValueError(submission_copy_error(doc['name']))
        mapped[doc['file_id']] = [doc['name']]
        paths(doc['directory'], (doc['name'],))

    bindings = {}
    errors = []
    for owner, form in forms.items():
        keys = row_ids(by_id[owner])
        for name, lo, hi in refs(form):
            for (source, start, end), expected in declared_forms.items():
                if source == name and start <= hi and lo <= end and expected not in keys:
                    errors.append(f'「{by_id[owner]["事项"]}」错误采用了 {expected}「{deliverables[expected]["title"]}」的表样')

    for row in rows:
        keys = row_ids(row)
        if row['类型'] == '文件' and not any(
                deliverables.get(key, {}).get('kind') == '文件' and deliverables[key]['state'] in REQUIRED
                for key in keys):
            errors.append(f'「{row["事项"]}」缺少已确认的独立成文交付项。先核对登记的文件 O 编号，再填在 files 的 obligations')
        for key in keys:
            if key not in deliverables or key in bindings:
                errors.append(f'{row["编号"]} 引用了未知或重复的交付项 {key}')
            elif (row['类型'] in {'模板', '现场', '递交'} or _front_page(row) == '目录'
                  or row['类型'] in {'文件', '部分', '章节'} and deliverables[key]['kind'] != row['类型']):
                errors.append(f'{row["编号"]} 不是 {key} 的制作节点，请绑定实际文件或材料')
            else:
                bindings[key] = row

    results = []
    for key, item in deliverables.items():
        row = bindings.get(key)
        node_paths = mapped.get(row['编号'], []) if row else []
        label = f'{key}「{item["title"]}」'
        if item['state'] in REQUIRED and not node_paths:
            errors.append(label + '缺少目录制作节点')
        if item['state'] == '不适用' and node_paths:
            errors.append(label + '不适用于本次响应，仍出现在目录中')
        if item['state'] == '待确认' and node_paths and row['适用'] != '有条件':
            errors.append(label + '适用条件待确认，须保留为待核验')
        if row:
            if item['template'] and title_key(item['title']) != title_key(row['事项']):
                errors.append(label + f'的表样不能归到「{row["事项"]}」')
            if is_response_checklist(item['title']) and title_key(item['title']) != title_key(row['事项']):
                errors.append(label + f'必须绑定原文资料清单，当前绑定到「{row["事项"]}」')
            if item['state'] in REQUIRED and row['适用'] != '必交':
                errors.append(label + '须落实为必交')
            if item['kind'] and row['类型'] != item['kind']:
                errors.append(label + f'须按原文以{item["kind"]}落实')
            if not covers(item['evidence'], refs(row)):
                errors.append(label + '未保留交付依据 ' + references(item['evidence']))
            if item['template'] and (row['编号'] not in forms or
                    {tuple(ref) for ref in item['template']} != set(map(tuple, refs(forms[row['编号']])))):
                errors.append(label + '未保留实际完整表样 ' + references(item['template']))
            if item['within']:
                parent = by_id.get(row['位置'])
                name, line, _ = item['within']
                anchor = f'{sources.index(name) + 1}:{line}'
                while parent:
                    if parent.get(ANCHOR_COLUMN) == anchor:
                        break
                    if parent['类型'] == '文件' and any(
                            deliverables[key]['kind'] == '文件'
                            and covers([(name, line, line)], deliverables[key]['evidence'])
                            for key in row_ids(parent) if key in deliverables):
                        break
                    parent = by_id.get(parent['位置'])
                if not parent:
                    errors.append(label + '未落实到原文指定的上级位置 ' + references([item['within']]))
        results.append((key, item, node_paths))
    if errors:
        raise ValueError('原文交付项对账未通过：' + '；'.join(errors))
    return results

