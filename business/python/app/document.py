"""LingYan conversion and evidence files; dsh owns every vision request."""
from pathlib import Path
import json
from datetime import datetime,timezone
from PIL import Image
from .parse import convert,outline_with_lines,count_nodes,sha256_file,write_atomic
from .parse.pdf import render_page_png,insert_page_text
from .parse.image import IMAGE_EXTS,_TRANSCRIBE_PROMPT
from .parse.docx_text import TEXT_VIEW
from .parse.excel import TEXT_VIEW as EXCEL_TEXT_VIEW
from .source_lines import split_source_lines
from .markdown import parse_markdown

LINE_LAYOUT = "nonempty-v2"
TABLE_BOUNDARY = "<!-- 表格分隔 -->"

def compact_source(md):
    """Remove blank lines while keeping Markdown table boundaries intact."""
    lines=split_source_lines(md)
    tables=[token for token in parse_markdown(md) if token.type=="table_open" and token.map]
    starts={token.map[0] for token in tables}; ends={token.map[1] for token in tables}
    output=[]; positions={}; after_table=False
    for index,line in enumerate(lines):
        if index in ends:after_table=True
        if not line.strip():continue
        if output and (after_table or index in starts):output.append(TABLE_BOUNDARY)
        output.append(line);positions[index+1]=len(output);after_table=False
    return "\n".join(output)+"\n",positions


def remap_elements(elements,positions):
    result=[]
    for element,start,end in elements:
        kept=[positions[line] for line in range(start,end+1) if line in positions]
        if kept:result.append([element,min(kept),max(kept)])
    return result


def prepare(src,out):
    src=Path(src);out=Path(out);out.mkdir(parents=True,exist_ok=True)
    digest=sha256_file(src);paths=[out/(src.name+s) for s in ['.md','.outline.json','.meta.json']]
    if all(p.is_file() for p in paths):
        meta=json.loads(paths[2].read_text())
        text_view={'.docx':TEXT_VIEW,'.xls':EXCEL_TEXT_VIEW,'.xlsx':EXCEL_TEXT_VIEW}.get(src.suffix.lower())
        if meta.get('sha256')==digest and meta.get('line_layout')==LINE_LAYOUT and (text_view is None or meta.get('text_view')==text_view):
            return {'cached':True,'paths':[str(p) for p in paths],'meta':meta}
    pages=[]
    if src.suffix.lower() in IMAGE_EXTS:
        md='';info={'conversion':'vision','pages':1,'tables':0};scan=[1]
    else:
        result=convert(src);md=result.md;info=result.info;scan=info.get('scanned_pages',[])
    for page in scan:
        image=out/'images'/f'page-{page}.png';image.parent.mkdir(parents=True,exist_ok=True)
        pages.append({'page':page,'path':str(image)})
    info_stat=src.stat()
    plan={'source':str(src),'out':str(out),'sha256':digest,'source_stat':[info_stat.st_size,info_stat.st_mtime_ns],'md':md,'info':info,'pages':pages}
    write_atomic(out/'plan.json',json.dumps(plan,ensure_ascii=False))
    if not pages:return finish(plan,[])
    return {'needs_ocr':True,'pages':pages,'prompt':_TRANSCRIBE_PROMPT,'plan':str(out/'plan.json')}

def render_ocr_page(plan,page):
    plan=json.loads(Path(plan).read_text())
    src=Path(plan['source']);info=src.stat()
    if [info.st_size,info.st_mtime_ns]!=plan['source_stat']:raise ValueError('来源文件已变化，请重新解析')
    item=next((p for p in plan['pages'] if p['page']==page),None)
    if item is None:raise ValueError('页面不属于本次OCR计划')
    image=Path(item['path'])
    if src.suffix.lower()=='.pdf':render_page_png(src,page,image,dpi=150)
    else:
        with Image.open(src) as im:
            if im.width*im.height>20_000_000:raise ValueError('图片超过2000万像素处理预算，请降低分辨率后重试')
            im.seek(0);im.convert('RGB').save(image)
    with Image.open(image) as im:
        if im.width*im.height>20_000_000:raise ValueError('图片超过2000万像素处理预算，请降低分辨率后重试')
    return item

def finish(plan,outputs):
    if isinstance(plan,str):plan=json.loads(Path(plan).read_text())
    src=Path(plan['source']);out=Path(plan['out'])
    if sha256_file(src)!=plan['sha256']:raise ValueError('来源文件已变化，请重新解析')
    expected=[p['page'] for p in plan['pages']]
    if [p['page'] for p in outputs]!=expected or any(not p['text'].strip() for p in outputs):raise ValueError('OCR页面未完整返回，本次解析未完成')
    md=plan['md'];info=plan['info']
    for p in outputs:
        md=insert_page_text(md,p['page'],p['text']) if src.suffix.lower()=='.pdf' else p['text']
    if outputs:info={**info,'conversion':'pdf-mixed' if src.suffix.lower()=='.pdf' else 'vision','ocr_pages':expected}
    md,positions=compact_source(md)
    if "element_lines" in info:info={**info,"element_lines":remap_elements(info["element_lines"],positions)}
    # Native Word chapters may legitimately be a short cover or declaration.
    # OCR and PDF conversions still require enough content to detect failed extraction.
    if not md.strip() or (not info.get('conversion','').startswith(('docx-', 'excel-')) and len(md.strip())<100):
        raise ValueError('解析内容为空或识别内容不足100字符，无法继续；请检查文件是否完整')
    outline=outline_with_lines(md)
    meta={'source':src.name,'sha256':plan['sha256'],'line_layout':LINE_LAYOUT,'bytes':src.stat().st_size,'chars':len(md),'headings':count_nodes(outline),'generated_at':datetime.now(timezone.utc).isoformat(timespec='seconds'),**info}
    paths=[out/(src.name+s) for s in ['.md','.outline.json','.meta.json']]
    for p,text in zip(paths,[md,json.dumps(outline,ensure_ascii=False,indent=2),json.dumps(meta,ensure_ascii=False,indent=2)]):write_atomic(p,text)
    return {'paths':[str(p) for p in paths],'meta':meta}
