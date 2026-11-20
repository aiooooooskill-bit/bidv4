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
APPLICABILITY = {'必交', '有条件', '评分', '可选', '不适用'}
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
    if row['适用'] == '不适用':
        return False
    return row['适用'] in DEFAULT_APPLICABILITY or row.get(SOURCE_HEADING) == '是' or bool(row_ids(row))


def check_front_pages(doc):
    nodes = doc['directory']
    if len(nodes) < 2 or [node['目录名称'] for node in nodes[:2]] != list(FRONT_PAGES) or any(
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
    return [dict(zip(headers, cells), line=line) for headers, records in matches for line, cells in records]


def _parse(content):
    return _business_rows(content,COLUMNS,'投标编排',{'类型','位置','关联评分'})


def _scores(content):
    return _business_rows(content,SCORE_COLUMNS,'评分解读',{'评分项','评分编号'})


def _delivery_rows(content):
    return _business_rows(content,DELIVERY_COLUMNS,'递交操作清单',{'递交类别','递交事项','操作要求'})


def _submission(tid):
    path = artifact_store.work_dir(tid) / 'analysis/requirements-submission.md'
    if not path.is_file():
        raise ValueError('编排表须在本轮递交解读保存后登记')
    return _delivery_rows(path.read_text(encoding='utf-8'))


def compilation_rows(tid, content):
    rows = _parse(content)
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
        if row['适用'] == '不适用':
            continue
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
        if key in source_templates:
            mode = '模板或附件填充'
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
