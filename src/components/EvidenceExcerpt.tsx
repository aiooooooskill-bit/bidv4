import ReactMarkdown from 'react-markdown';
import {useEffect,useRef} from 'react';
import type {Root} from 'mdast';
import {sourceMarkdownPlugins,markdownSourceMap} from '../../shared/markdown.js';
export interface SourceExcerpt {name?:string;source?:string;content:string;start:number;end:number;lines:Array<{number:number;segments:Array<{text:string;selected:boolean}>}>;ocr_notice?:string|null}

/** Highlight exact source characters inside the existing GFM table/paragraph view. */
function selection(options:{value:SourceExcerpt}){return(tree:Root)=>{
 const ranges:Array<[number,number]>=[];let at=0;
 for(const line of options.value.lines){for(const part of line.segments){if(part.selected)ranges.push([at,at+part.text.length]);at+=part.text.length}at++}
 const walk=(node:any)=>{
  if(!node.children)return;
  node.children=node.children.flatMap((child:any)=>{
   if(child.type!=='text'||child.position?.start.offset===undefined){walk(child);return[child]}
   const {text,positions}=markdownSourceMap(child,options.value.content);
   const output:any[]=[];let buffer='',selected:boolean|undefined;
   const flush=()=>{if(buffer)output.push(selected?{type:'strong',data:{hName:'mark'},children:[{type:'text',value:buffer}]}:{type:'text',value:buffer});buffer=''};
   for(let index=0;index<text.length;index++){
    const {start:a,end:b}=positions[index],hit=ranges.some(([x,y])=>x<b&&y>a);
    if(selected!==hit){flush();selected=hit}buffer+=text[index];
   }
   flush();return output;
  });
 };walk(tree);
}}
export function EvidenceExcerpt({value}:{value:SourceExcerpt}){
 const root=useRef<HTMLDivElement>(null);
 useEffect(()=>{root.current?.querySelector('mark')?.scrollIntoView({block:'center',inline:'nearest'})},[value]);
 return <div ref={root} className="bp-source-excerpt" aria-label="定位原文"><div className="bp-source-location">原文 L{value.start}{value.end===value.start?'':`–L${value.end}`}</div><div className="ly-markdown"><ReactMarkdown skipHtml remarkPlugins={[...sourceMarkdownPlugins,[selection,{value}]]} components={{table:({children})=><div className="ly-table-scroll"><table>{children}</table></div>}}>{value.content}</ReactMarkdown></div></div>;
}
