"""Validate directory compilation and the analysis tables that feed it."""
import re
from collections import defaultdict

from .. import artifact_store
from ..markdown import iter_tables
from ..tools.validate_analysis import citation_ranges

COLUMNS = ('编号', '类型', '事项', '位置', '适用', '会计年度', '关联评分', '说明', '依据')
SCORE_COLUMNS = ('评分编号', '评分大项', '评分项', '响应归属', '落实方式', '依据')
DELIVERY_COLUMNS = ('递交类别', '递交事项', '适用', '操作要求', '依据')
DELIVERY_CATEGORIES = {'时间', '地点', '方式', '份数', '包装', '签署', '介质', '开标', '保证金', '其他'}
SOURCE_HEADING = '原文目录标题'
DOCUMENT_TYPES = {'文件', '部分'}
SECTION_TYPES = {'正文', '格式件', '证明', '财报', '目录页'}
CONTAINER_TYPES = DOCUMENT_TYPES | {'章节'}
OUTLINE_TYPES = CONTAINER_TYPES | SECTION_TYPES
KINDS = OUTLINE_TYPES | {'模板', '递交', '现场'}
APPLICABILITY = {'必交', '有条件', '评分', '可选'}
DEFAULT_APPLICABILITY = {'必交', '评分'}
SCORE_SEPARATOR = r'\s*[、,，]\s*'
FRONT_PAGES = ('封面', '目录')


def _front_page(row):
    if row['类型'] in ('模板', '递交', '现场'):
        return None
    if row['类型'] == '目录页' or row['事项'] in ('目录', '目录页'):
        return '目录'
    if row['事项'] == '封面':
        return '封面'
    return None


def _directory_row(row):
    from .outline_reconciliation import row_ids
    return row['适用'] in DEFAULT_APPLICABILITY or row.get(SOURCE_HEADING) == '是' or bool(row_ids(row))


def check_front_pages(doc):
    nodes = doc['directory']
    if len(nodes) < 3 or [node['目录名称'] for node in nodes[:2]] != list(FRONT_PAGES) or any(
            node.get('children') for node in nodes[:2]):
        raise ValueError(f'「{doc["name"]}」须以一级叶节点「封面」「目录」起始，之后才是正文')

    def duplicates(children):
        return any(node['目录名称'] in (*FRONT_PAGES, '目录页') or duplicates(node.get('children') or [])
                   for node in children)

    if duplicates(nodes[2:]):
        raise ValueError(f'「{doc["name"]}」的封面和目录只允许各有一处')
    if nodes[0].get('交付形态') not in ('目录容器', '正文编写', '模板或附件填充'):
        raise ValueError(f'「{doc["name"]}」的封面须采用原文格式或由合册生成')
    if nodes[1].get('交付形态') != '目录容器':
        raise ValueError(f'「{doc["name"]}」的目录须由合册自动生成')


def _business_rows(content, columns, label, markers):
    tables = list(iter_tables(content))
    matches = [(headers, records) for _, headers, records in tables
               if set(columns) <= set(headers or ())]
    if not matches:
        candidate_headers = ['｜'.join(headers) for _, headers, _ in tables
                             if headers and not markers.isdisjoint(headers)]
        detail = '；当前业务表头为「' + '」「'.join(candidate_headers) + '」' if candidate_headers else ''
        raise ValueError(label + '至少保留一张业务表，列为「' + '｜'.join(columns) + '」' + detail)
    return [dict(zip(headers, cells), line=line) for headers, records in matches for line, cells in records]


def _parse(content):
    rows = _business_rows(content, COLUMNS, '投标编排', {'类型','位置','关联评分'})
    items = {}
    errors = []
    for row in rows:
        key, kind, name, location, applies, years, score, note, evidence = (row[col] for col in COLUMNS)
        prefix = {'文件': 'F', '部分': 'P', '模板': 'T', '递交': 'D', '现场': 'D'}.get(kind, 'R')
        label = f'投标编排表 L{row["line"]}「{key} {name}」'
        pattern = prefix + r'[1-9]\d*' + (r'[a-z]?' if prefix == 'R' else '')
        if not re.fullmatch(pattern, key) or key in items:
            errors.append(label + '编号无效或重复，按类型使用 F、P、R、T 或 D 加正整数，R 的细项可附小写字母')
            continue
        if kind not in KINDS:
            errors.append(f'{label} 类型「{kind}」无效：R 的类型只能为章节、正文、格式件、证明、财报或目录页；成文、佐证是评分落实方式')
        if kind == '递交' or kind == '现场' and score == '—':
            errors.append(f'{label} 请在递交解读登记；编排表仅保留关联评分的现场事项')
        if applies not in APPLICABILITY:
            errors.append(f'{label} 适用「{applies}」须为必交、有条件、评分或可选，触发条件填说明')
        if not name or name == '—' or not evidence or evidence == '—':
            errors.append(label + '须填写事项名和原文依据')
        if row.get(SOURCE_HEADING, '—') not in ('是', '—'):
            errors.append(label + '原文目录标题列须填“是”或“—”')
        if applies == '有条件' and note in ('', '—'):
            errors.append(label + '须在说明中写明触发条件')
        if kind in DOCUMENT_TYPES and applies != '必交':
            errors.append(label + '文件和部分须为当前已确定的结构，未确定的情况放表后待澄清')
        if kind == '章节' and applies not in DEFAULT_APPLICABILITY:
            errors.append(label + '章节只组织已确定的必交或评分子项')
        if score != '—':
            if kind not in SECTION_TYPES | {'现场'}:
                errors.append(label + '此类型的关联评分须写“—”，评分落实在对应的 R 或现场 D 行')
            elif any(not re.fullmatch(r'S[1-9]\d*', value) for value in re.split(SCORE_SEPARATOR, score)):
                errors.append(label + '关联评分须用评分解读中的 S 编号，多个用顿号分隔，无关联写“—”')
        if kind == '财报':
            if years != '待确认' and not re.fullmatch(r'(?:19|20)\d{2}(?:[、,，](?:19|20)\d{2})*', years):
                errors.append(label + '会计年度须逐年列出，无法确定时写待确认')
            elif len(set(re.split('[、,，]', years))) != len(re.split('[、,，]', years)):
                errors.append(label + '会计年度不能重复')
        elif years != '—':
            errors.append(label + f'「{kind}」行会计年度当前为「{years}」，须改为“—”；确需逐年附报表时另登记财报 R 行')
        items[key] = row
    files = [row['事项'] for row in rows if row['类型'] == '文件']
    if not files or len(set(files)) != len(files):
        errors.append('须登记至少一个成文文件，文件名不能重复')
    locations = defaultdict(set)
    template_locations = defaultdict(list)
    content_locations = {row['位置'] for row in rows if row['类型'] in OUTLINE_TYPES - {'文件'} and not _front_page(row)
                         and _directory_row(row)}
    preceding = set()
    for row in rows:
        kind, location, name = (row[k] for k in ('类型','位置','事项'))
        parent = items.get(location, {}).get('类型')
        page = _front_page(row)
        if page:
            row['事项'] = page
            expected = {'封面': {'正文', '格式件'}, '目录': {'目录页'}}[page]
            if kind not in expected or parent != '文件' or row['适用'] != '必交':
                errors.append(f'「{row["编号"]} {name}」是固定前置页，位置填写所属 F，适用为必交，类型填写{"或".join(sorted(expected))}')
        if kind == '模板' and parent == '目录页':
            errors.append(f'{row["编号"]}「{name}」应删除；{location} 是自动生成的目录页，保留 R 行及原文依据即可')
        elif (kind == '文件' and location != '—'
                or kind == '部分' and parent != '文件'
                or kind in SECTION_TYPES | {'章节'} and parent not in CONTAINER_TYPES
                or kind == '模板' and parent not in ('格式件', '财报')
                or kind in {'递交', '现场'} and location != '—' and parent not in DOCUMENT_TYPES):
            parent_name = items.get(location, {}).get('事项', '无对应项')
            errors.append(f'「{row["编号"]} {name}」位置 {location} 指向「{parent_name}」（{parent or "无类型"}）。文件无父项，部分须直属文件，章节或材料须归文件、部分或章节，模板须归格式件或财报，现场可无父项')
        if kind in OUTLINE_TYPES - {'文件'} and location not in preceding:
            errors.append(f'「{row["编号"]} {name}」须排在所属 {location} 之后，位置不能形成循环')
        if kind == '模板':
            template_locations[location].append(row)
            parent_applies = items.get(location, {}).get('适用')
            if parent_applies and parent_applies != row['适用']:
                errors.append(f'「{row["编号"]} {name}」适用性须与对应要求 {location} 一致')
        if kind == '部分':
            if name in locations[location]:
                errors.append(f'「{location}」的册内部分「{name}」重复')
            locations[location].add(name)
        if kind in CONTAINER_TYPES and row['编号'] not in content_locations:
            errors.append(f'「{row["编号"]} {name}」缺少对应成文章节或材料')
        preceding.add(row['编号'])
    for row in rows:
        key = row['编号']
        if len(template_locations[key]) > 1:
            template_ids = '、'.join(item['编号'] for item in template_locations[key])
            errors.append(f'{key}「{row["事项"]}」挂了 {template_ids} 多个模板；每个独立表单各建一条格式件 R，位置同填 {row["位置"]}，每个 T 分别指向自己的 R')
        if row['类型'] == '格式件' and not template_locations[key]:
            errors.append(f'{key}「{row["事项"]}」缺少 T 及完整表样；原文写自拟则改正文，外部已有材料改证明或财报')
    for file in (row for row in rows if row['类型'] == '文件'):
        sequence = [_front_page(row) for row in rows if row['位置'] == file['编号']
                    and row['类型'] in OUTLINE_TYPES - {'文件'}]
        pages = [page for page in sequence if page]
        if pages != [page for page in FRONT_PAGES if page in pages] or pages != sequence[:len(pages)]:
            errors.append(f'{file["编号"]} 的封面、目录原文条目只登记一次，按顺序放在册内正文及 P 行之前')
    if errors:
        raise ValueError('；'.join(errors))
    return rows


def _scores(content):
    rows = _business_rows(content, SCORE_COLUMNS, '评分解读', {'评分项','评分编号'})
    keys = set()
    items = set()
    errors = []
    for row in rows:
        key = row['评分编号']
        label = f'评分解读 L{row["line"]}「{row["评分项"][:60]}」'
        if not re.fullmatch(r'S[1-9]\d*', key) or key in keys:
            errors.append(f'{label} 编号「{key}」须为唯一的 S 加正整数')
        if not row['评分大项'] or not row['评分项'] or not row['依据']:
            errors.append(label + '缺少评分大项、评分项或原文依据；原文无上级名称时大项填—')
        if row['响应归属'] not in ('技术', '商务', '价格', '—'):
            errors.append(f'{label} 响应归属「{row["响应归属"]}」须为技术、商务、价格或“—”')
        if row['落实方式'] not in ('成文', '佐证', '现场', '计算'):
            errors.append(f'{label} 落实方式「{row["落实方式"]}」须为成文、佐证、现场或计算')
        identity = (row['评分大项'], row['评分项'], row['依据'])
        if identity in items:
            errors.append(label + '重复登记同一评分。证明、方案或承诺等材料登记在编排表，评分行只写一次')
        items.add(identity)
        keys.add(key)
    if errors:
        raise ValueError('；'.join(errors))
    return rows


def _check_scores(tid, rows):
    path = artifact_store.work_dir(tid) / 'analysis/evaluation.md'
    if not path.is_file():
        raise ValueError('编排表须在本轮评分解读保存后登记')
    scores = {row['评分编号']: row for row in _scores(path.read_text(encoding='utf-8'))}
    _check_score_sources(tid, scores.values())
    _check_score_placements(rows, scores)


def _check_score_sources(tid, rows):
    from . import lot_analysis, lots
    from .outline_reconciliation import covers

    if lots.metadata(tid):
        return
    sources = lot_analysis.sources(tid)
    cited = [ref for row in rows for ref in citation_ranges(row['依据'], list(sources), {'file': None})]
    missing = []
    for name, source in sources.items():
        for _, headers, table in iter_tables('\n'.join(source['lines'])):
            if not headers or not {'评分项', '评分标准', '分值'} <= set(headers):
                continue
            points = headers.index('分值')
            for line, cells in table:
                if re.fullmatch(r'\d+(?:\.\d+)?\s*分?', cells[points]) and not covers([(name, line, line)], cited):
                    missing.append(f'{name} L{line}「{cells[headers.index("评分项")]}」')
    if missing:
        raise ValueError('评分解读漏掉原文有独立分值的表格行：' + '；'.join(missing))


def _check_score_placements(rows, scores):
    linked = set()
    errors = []
    methods = {'成文': {'正文','格式件'}, '佐证': {'证明','财报','格式件'},
               '现场': {'现场'}, '计算': set()}
    for row in rows:
        keys = list(dict.fromkeys(re.split(SCORE_SEPARATOR, row['关联评分']))) if row['关联评分'] != '—' else []
        written = {key for key in keys if scores.get(key, {}).get('落实方式') == '成文'}
        if row['类型'] in methods['成文'] and len(written) > 1:
            located = set(re.findall(r'(?<![A-Za-z0-9])S[1-9]\d*(?![A-Za-z0-9])', row['说明']))
            if not written <= located:
                errors.append(f'{row["编号"]}「{row["事项"]}」关联多个独立成文评分。分别登记实际响应；原文要求共用同一表格、章节或承诺函时，在说明中按 S 编号写明每项的具体响应位置')
        for key in keys:
            if key not in scores:
                errors.append(f'{row["编号"]}「{row["事项"]}」引用了不存在的评分 {key}')
            elif scores[key]['落实方式'] == '计算':
                continue
            elif row['类型'] not in methods[scores[key]['落实方式']]:
                method = scores[key]['落实方式']
                kinds = '、'.join(sorted(methods[method]))
                errors.append(f'{row["编号"]}「{row["事项"]}」与评分 {key}「{scores[key]["评分项"]}」不符：{method}项须关联{kinds}')
            else:
                linked.add(key)
    for key, score in scores.items():
        if score['落实方式'] != '计算' and key not in linked:
            errors.append(f'{key}「{score["评分项"]}」缺少{score["落实方式"]}对应项（{score["依据"]}）')
    if errors:
        raise ValueError('投标编排与评分解读未对齐：' + '；'.join(errors))


def _delivery_rows(content):
    rows = _business_rows(content, DELIVERY_COLUMNS, '递交操作清单', {'递交类别','递交事项','操作要求'})
    errors = []
    for row in rows:
        label = f'递交操作清单 L{row["line"]}「{row["递交事项"]}」'
        if row['递交类别'] not in DELIVERY_CATEGORIES:
            errors.append(f'{label} 类别「{row["递交类别"]}」无效')
        if row['适用'] not in APPLICABILITY - {'评分'}:
            errors.append(f'{label} 适用须为必交、有条件或可选')
        for column in ('递交事项', '操作要求', '依据'):
            if row[column] in ('', '—'):
                errors.append(f'{label} 缺「{column}」')
    if errors:
        raise ValueError('；'.join(errors))
    return rows


def _submission(tid):
    path = artifact_store.work_dir(tid) / 'analysis/requirements-submission.md'
    if not path.is_file():
        raise ValueError('编排表须在本轮递交解读保存后登记')
    return _delivery_rows(path.read_text(encoding='utf-8'))


def check_analysis_table(document, content, tid=None):
    if document == 'evaluation':
        scores = _scores(content)
        if tid is not None:
            _check_score_sources(tid, scores)
    elif document == 'requirements-submission':
        _delivery_rows(content)
    elif document == 'requirements-format':
        from .outline_reconciliation import analysis_deliverables, analysis_outline, check_format_analysis
        if tid is None:
            analysis_deliverables(content)
            analysis_outline(content)
        else:
            check_format_analysis(tid, content)


def compilation_rows(tid, content):
    rows = _parse(content)
    _check_scores(tid, rows)
    delivery = _submission(tid)
    rows.extend({'编号': f'D{index}', '类型': '递交', '事项': row['递交事项'],
                 '位置': '—', '适用': row['适用'], '会计年度': '—', '关联评分': '—',
                 '说明': row['操作要求'], '依据': row['依据']}
                for index, row in enumerate(delivery, 1 + max(
                    (int(row['编号'][1:]) for row in rows if row['类型']=='现场'), default=0)))
    return rows


def read(tid):
    from .outline_contract import published_compilation
    return compilation_rows(tid, published_compilation(tid))


def years(row):
    value = row['会计年度']
    return [] if value in ('—', '待确认') else re.split('[、,，]', value)


def placements(rows):
    return {row['编号']: row for row in rows}


def delivery_checklist(rows):
    return [{column: row[column] for column in COLUMNS if column not in ('会计年度','关联评分')}
            for row in rows if row['类型'] in ('递交', '现场')]


def templates(rows):
    return {row['位置']: row for row in rows if row['类型'] == '模板'}


def _source_names(tid):
    from .page_flow import source_selection
    selection = source_selection(tid)
    return [name for name in (selection['main'], *(s['file'] for s in selection['supplements'])) if name]


def _requirement_ids(node):
    return node.get('要求编号') or []


def _directory_title(row, year=''):
    name = _front_page(row) or row['事项']
    return f'{year}年{name}' if year and year not in name else name


def scaffold(rows):
    """Render the known file and section topology in the existing draft format."""
    blocks = {row['编号']: [] for row in rows if row['类型'] in CONTAINER_TYPES}
    source_templates = templates(rows)
    for row in rows:
        kind, key, name, location = (row[k] for k in ('类型','编号','事项','位置'))
        if kind in ('部分', '章节'):
            blocks[location].append((row, '', blocks[key]))
        elif kind in SECTION_TYPES and _directory_row(row):
            blocks[location].extend((row, year, []) for year in (years(row) or ['']))

    def render(node, depth=0):
        row, year, children = node
        kind, key = row['类型'], row['编号']
        evidence = source_templates.get(key, row)['依据']
        mode = {'部分':'目录容器','章节':'目录容器','目录页':'目录容器','格式件':'模板或附件填充',
                '证明':'模板或附件填充','财报':'模板或附件填充'}.get(kind, '正文编写')
        if row['适用'] == '有条件':
            mode = '待核验'
        name = _directory_title(row, year)
        year_field = ' | 年度=' + year if year else ''
        note = row['说明'].replace('|', '｜') if row['说明'] not in ('', '—') else ''
        if row['适用'] not in DEFAULT_APPLICABILITY:
            note = '，'.join(filter(None, (row['适用'], note)))
        if not note:
            note = {'格式件': '采用招标原表样，保留条款、表格及签章栏。',
                    '证明': '按招标依据核对并提供适用的证明原件。'}.get(kind, '')
        overview = f' | 概述={note}' if note else ''
        result = ['  '*depth + f'- {name} :: 交付形态={mode} | 要求={key} | 依据={evidence}{year_field}{overview}']
        for child in children:
            result.extend(render(child, depth+1))
        return result

    result = []
    for row in rows:
        if row['类型'] != '文件':
            continue
        key, name = row['编号'], row['事项']
        result.extend((f'# 响应文件：{name} :: 文件={key}', '', '## 目录'))
        front = {_front_page(node[0]): node for node in blocks[key] if _front_page(node[0])}
        for page in FRONT_PAGES:
            result.extend(render(front[page]) if page in front else [f'- {page} :: 交付形态=目录容器'])
        for child in blocks[key]:
            if not _front_page(child[0]):
                result.extend(render(child))
        result.append('')
    return '\n'.join(result)


def check(tid, docs, sources=None, *, rows=None):
    from ..tools.directory_direct import strip_title_number
    rows = read(tid) if rows is None else rows
    sources = _source_names(tid) if sources is None else sources
    items = placements(rows)
    source_templates = templates(rows)
    expected_templates = {key: set(citation_ranges(row['依据'], sources, {'file':None}))
                          for key, row in source_templates.items()}
    files = [row for row in rows if row['类型'] == '文件']
    errors = []
    expected_files = [(row['编号'],row['事项']) for row in files]
    actual_files = [(doc.get('file_id'),doc['name']) for doc in docs]
    if actual_files != expected_files:
        errors.append('成文文件或顺序不符：' + '、'.join(f'{key} {name}' for key, name in expected_files))
    template_owners = {}
    for key, evidence in expected_templates.items():
        if items[key]['类型'] != '格式件' or not evidence:
            continue
        location = items[key]['位置']
        while items[location]['类型'] == '章节':
            location = items[location]['位置']
        signature = (location, frozenset(evidence))
        if signature in template_owners:
            previous = template_owners[signature]
            errors.append(f'{previous}「{items[previous]["事项"]}」与 {key}「{items[key]["事项"]}」在同一位置重复采用一个模板')
        else:
            template_owners[signature] = key
    found = defaultdict(list)
    order = defaultdict(list)

    def walk(nodes, location, depth=0):
        for node in nodes:
            refs = _requirement_ids(node)
            evidence = set(citation_ranges(node['依据'], sources, {'file': None})) if node.get('依据') else set()
            actual_location = location
            if len(refs) > 1:
                errors.append(f'「{node["目录名称"]}」须分别落实各编排项，一个节点只绑定一个要求编号')
            if node.get('children') and not refs:
                errors.append(f'「{node["目录名称"]}」的分组须先登记在目录编排表中')
            if (node.get('会计年度') or node.get('交付形态') in ('模板或附件填充', '混合')) and not refs:
                errors.append(f'「{node["目录名称"]}」须关联编排表中的实际要求编号')
            if refs and not node.get('依据'):
                errors.append(f'「{node["目录名称"]}」须保留可定位的原文依据')
            for key in refs:
                row = items.get(key)
                if not row or row['类型'] not in OUTLINE_TYPES - {'文件'}:
                    errors.append(f'「{node["目录名称"]}」引用了无效编排项 {key}')
                    continue
                kind = row['类型']
                if row['位置'] != location or kind == '部分' and depth != 0:
                    errors.append(f'「{node["目录名称"]}」的 {key} 应位于 {row["位置"]}，当前位于 {location}')
                    continue
                if row.get(SOURCE_HEADING) == '是' and node['目录名称'] != strip_title_number(_directory_title(row, node.get('会计年度') or '')):
                    errors.append(f'{key} 原文指定标题须保留为「{row["事项"]}」')
                if kind in ('部分', '章节'):
                    if node.get('交付形态') != '目录容器' or not node.get('children'):
                        errors.append(f'{key}「{row["事项"]}」须保留为有下属制作节点的目录容器')
                    actual_location = key
                elif _front_page(row) == '封面' and node['目录名称'] != '封面':
                    errors.append(f'{key}「{row["事项"]}」必须落实在本册首页封面')
                elif kind == '目录页':
                    if node['目录名称'] != '目录' or node.get('交付形态') != '目录容器' or node.get('children'):
                        errors.append(f'{key}「{row["事项"]}」须为合册生成的目录页')
                elif row['适用'] == '有条件' and node.get('交付形态') != '待核验':
                    errors.append(f'{key}「{row["事项"]}」的适用性仍待确认')
                elif kind == '格式件' and row['适用'] != '有条件' and node.get('交付形态') != '模板或附件填充':
                    errors.append(f'{key}「{row["事项"]}」须按原格式交付')
                elif row['适用'] != '有条件' and node.get('交付形态') in ('待核验','目录容器'):
                    errors.append(f'{key}「{row["事项"]}」须落实到可制作节点')
                if kind in SECTION_TYPES and node.get('children'):
                    errors.append(f'{key}「{row["事项"]}」是独立制作项，子项应放在其所属章节下')
                if kind == '财报' and node.get('children'):
                    errors.append(f'{key}「{row["事项"]}」的每个会计年度须是独立材料节点')
                if kind != '财报' and node.get('会计年度') and not any(items.get(i,{}).get('类型') == '财报' for i in refs):
                    errors.append(f'{key}「{row["事项"]}」不能填写会计年度')
                if key in expected_templates and not expected_templates[key] <= evidence:
                    errors.append(f'{key}「{row["事项"]}」须保留 {source_templates[key]["编号"]} 的完整格式依据')
                found[key].append(node.get('会计年度') if kind == '财报' else '')
                if len(found[key]) == 1:
                    order[location].append(key)
            walk(node.get('children') or [], actual_location, depth+1)

    for doc in docs:
        key = doc.get('file_id')
        check_front_pages(doc)
        for node, page in zip(doc['directory'], FRONT_PAGES):
            expected = [row['编号'] for row in rows if row['位置'] == key and _front_page(row) == page]
            if _requirement_ids(node) != expected or not expected and node.get('交付形态') != '目录容器':
                errors.append(f'「{doc["name"]}」的{page}须沿用原文编排项，未登记原文时由合册生成')
        walk(doc['directory'], key)
    for row in rows:
        kind, key, name = (row[k] for k in ('类型','编号','事项'))
        if kind not in OUTLINE_TYPES - {'文件'}:
            continue
        if kind == '财报' and row['会计年度'] == '待确认' and row['适用'] in ('必交','评分'):
            errors.append(f'{key}「{name}」会计年度待确认，请按原文起算条件核对编排')
            continue
        actual = found[key]
        if not _directory_row(row) and not actual:
            continue
        required = years(row) if kind == '财报' else ['']
        if set(actual) != set(required) or len(actual) != len(required):
            errors.append(f'{key}「{name}」' + ('须分别落实年度 ' + '、'.join(required)
                          if kind == '财报' else '须落实一次') + f'（{row["依据"]}）')
    for location, actual in order.items():
        expected = [row['编号'] for row in rows if row['位置'] == location and row['编号'] in actual]
        if actual != expected:
            errors.append(f'「{location}」节点顺序与当前编排表不符：' + '、'.join(expected))
    if errors:
        raise ValueError('目录业务对账未通过：' + '；'.join(dict.fromkeys(errors)))
