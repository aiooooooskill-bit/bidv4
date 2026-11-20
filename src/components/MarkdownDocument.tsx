import ReactMarkdown,{type Components} from 'react-markdown';
import {markdownPlugins,markdownText} from '../../shared/markdown.js';
import type {PluggableList} from 'unified';
import type {Root,PhrasingContent,TableCell} from 'mdast';
import {isCitationColumn} from '../../shared/evidence-references.js';
import {resolveEvidenceCitation,resolveEvidenceParagraph,type EvidenceReference} from '../../shared/evidence-citation.js';
const evidenceLink='#evidence:';
const position=(ref:EvidenceReference)=>`L${ref.start}${ref.end===ref.start?'':`–L${ref.end}`}`;
function evidenceLinks(references:EvidenceReference[]):PhrasingContent[]{
 const unique=[...new Map(references.map(ref=>[ref.citation,ref])).values()];
 return unique.flatMap((ref,index)=>{
  const value=`依据 ${position(ref)}`;
  const node:PhrasingContent=ref.source?{type:'link',url:evidenceLink+encodeURIComponent(ref.citation),title:ref.citation,children:[{type:'text',value}]}:{type:'text',value:value+'（来源未明确）'};
  return index?[{type:'break'},node]:[node];
 });
}
function citationText(node:any):string{
 if(['code','inlineCode','link','linkReference','image','imageReference'].includes(node.type))return '';
 if(node.type==='break')return '\n';
 if(node.type==='text')return node.value;
 return (node.children??[]).map(citationText).join('');
}
/** Preserve the complete document; only citation columns receive source actions. */
function lineCitations(options:{onEvidence:boolean;sourceNames:string[]}){return(tree:Root)=>{
 if(!options.onEvidence)return;
 const headings:Array<{depth:number;readingRange:boolean;source:string|null}>=[];
 let rootSource:string|null=null;
 const walk=(node:any)=>{
  if(node.type==='heading'){
   while(headings.length&&headings.at(-1)!.depth>=node.depth)headings.pop();
   headings.push({depth:node.depth,source:headings.length?headings.at(-1)!.source:rootSource,readingRange:/^(?:[一二三四五六七八九十]+、\s*)?(?:coverage\s*声明|阅读范围|来源概况(?:与阅读范围)?|来源覆盖说明|来源说明)$/.test(markdownText(node).trim())});
  }
  if(node.type==='table'){
   const headers=node.children[0].children.map((cell:TableCell)=>markdownText(cell).trim());
   for(const [index,header] of headers.entries()){
    if(!isCitationColumn(header))continue;
    node.children[0].children[index].children=[{type:'text',value:/^(?:招标|投标|响应|审查|证明)/.test(header)?header:'依据'}];
    let anchor:string|null=null;
    for(const row of node.children.slice(1)){
     const cell:TableCell|undefined=row.children[index];if(!cell)continue;
     const raw=markdownText(cell),resolved=resolveEvidenceCitation(raw,anchor,options.sourceNames);
     anchor=resolved.source;
     if(!options.onEvidence)continue;
     if(resolved.references.length)cell.children=evidenceLinks(resolved.references);
    }
   }
  }
  if(node.type==='paragraph'&&options.onEvidence&&!headings.some(heading=>heading.readingRange)){
   const text=citationText(node),declaration=text.trim().match(/^(?:依据文件|来源文件)[：:]\s*(.+?)\s*$/);
   if(declaration){
    const name=declaration[1].trim(),matches=options.sourceNames.filter(source=>name===source||name===source+'.md');
    const source=matches.length===1?matches[0]:null;
    if(headings.length)headings[headings.length-1].source=source;else rootSource=source;
   }
   const references=resolveEvidenceParagraph(text,options.sourceNames,headings.length?headings.at(-1)!.source:rootSource);
   if(references.length)node.children.push({type:'text',value:' '},...evidenceLinks(references));
  }
  node.children?.forEach(walk);
 };
 walk(tree);
}}

export interface EvidenceBinding {line:number;column:number;paragraph_hash?:string;unresolved?:string[];references:Array<{id:string;citation:string;start:number;end:number}>}
function boundCitations(options:{bindings:EvidenceBinding[]}){return(tree:Root)=>{
 const links=(bound:EvidenceBinding):PhrasingContent[]=>bound.references.flatMap((ref,index)=>{
  const link:PhrasingContent={type:'link',url:evidenceLink+ref.id,title:ref.citation,children:[{type:'text',value:`依据 L${ref.start}${ref.start===ref.end?'':`–L${ref.end}`}`}]};
  return index?[{type:'break' as const},link]:[link];
 });
 const walk=(node:any)=>{
  if(node.type==='table')for(const row of node.children.slice(1))for(const [column,cell] of row.children.entries()){
   const bound=options.bindings.find(b=>!b.paragraph_hash&&b.line===cell.position?.start.line&&b.column===column);
   if(bound){const pending=bound.unresolved??[];cell.children.push({type:'break'},...links(bound),...(pending.length?[{type:'text' as const,value:' 引用待定位：'+pending.join('；')}]:[]));}
  }
  if(node.type==='paragraph'){
   const bound=options.bindings.find(b=>b.paragraph_hash&&b.line===node.position?.start.line);
   if(bound)node.children.push({type:'text',value:' '},...links(bound),...((bound.unresolved??[]).length?[{type:'text' as const,value:' 引用待定位：'+bound.unresolved!.join('；')}]:[]));
  }
  node.children?.forEach(walk);
 };walk(tree);
}}
export function MarkdownDocument({content,onEvidence,sourceNames=[],imageUrl,boundEvidence=true,evidenceBindings=[]}:{content:string;onEvidence?:(citation:string)=>void;sourceNames?:string[];imageUrl?:(src:string)=>string|null;boundEvidence?:boolean;evidenceBindings?:EvidenceBinding[]}){
 const plugins:PluggableList=[...markdownPlugins];
 if(boundEvidence)plugins.push([boundCitations,{bindings:evidenceBindings}]);
 else plugins.push([lineCitations,{onEvidence:!!onEvidence,sourceNames}]);
 const components:Components={table:({children})=><div className="ly-table-scroll" role="region" aria-label="文档表格" tabIndex={0}><table>{children}</table></div>,a:({href,title,children})=>href?.startsWith(evidenceLink)?<button className="ly-text-button ly-evidence-button" title={title??undefined} onClick={()=>onEvidence?.(decodeURIComponent(href.slice(evidenceLink.length)))}>{children}</button>:<a href={href} title={title} target="_blank" rel="noreferrer">{children}</a>,img:({alt,src})=>{const url=src&&imageUrl?.(src);return url?<img src={url} alt={alt??''} loading="lazy"/>:<span className="ly-image-note">图片说明：{alt||'请查看原件'}</span>}};
 return <div className="ly-markdown"><ReactMarkdown skipHtml remarkPlugins={plugins} components={components}>{content}</ReactMarkdown></div>
}
