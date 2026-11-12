import {unified} from 'unified';
import remarkParse from 'remark-parse';
import remarkGfm from 'remark-gfm';

// Preserve the actual paragraphs following the first table, including notes
// between tables. Headings and file identity remain available for context.
export function analysisNotes(markdown){
 const tree=unified().use(remarkParse).use(remarkGfm).parse(markdown);
 const blocks=[];let firstTable=Infinity;let heading='';
 function visit(node){
  if(node.type==='heading'){heading=markdown.slice(node.position.start.offset,node.position.end.offset);return}
  if(node.type==='table'){firstTable=Math.min(firstTable,node.position.start.offset);return}
  if(node.type==='paragraph'&&node.position.start.offset>firstTable){blocks.push({line:node.position.start.line,heading,text:markdown.slice(node.position.start.offset,node.position.end.offset)});return}
  for(const child of node.children??[])visit(child);
 }
 visit(tree);return blocks;
}
// Never silently cut off input: a long paragraph is continued using offset.
export function notePage(blocks,cursor=0,limit=4000){
 const serial=JSON.stringify(blocks);const chars=Array.from(serial);
 if(!Number.isInteger(cursor)||cursor<0||cursor>chars.length)throw new Error('说明读取位置无效');
 return {content:chars.slice(cursor,cursor+limit).join(''),next_cursor:cursor+limit<chars.length?cursor+limit:null,total:chars.length};
}

export function reviewNotes(document,notes,items){
 const byline=new Map(items.map(item=>[item.line,item]));
 if(items.length!==notes.length||byline.size!==items.length||notes.some(item=>!byline.has(item.line)))throw new Error('请按读取结果逐段提交，包含无问题段落：'+JSON.stringify(notes.map(item=>item.line)));
 const issues=[];
 for(const note of notes){for(const [index,text] of byline.get(note.line).issues.entries()){
  if(!text.trim())throw new Error('问题内容不能为空');
  issues.push({id:document+':'+note.line+':'+(index+1),document,line:note.line,text,original:note.text});
 }}
 return issues;
}
export function reconcileNotes(content,reviews){
 const known=[...reviews.values()].flat();
 const marker=/<!--\s*note-issue:([a-z0-9-]+:\d+:\d+)\s*-->/g;
 const supplied=new Set([...content.matchAll(marker)].map(match=>match[1]));
 const invalid=[...supplied].filter(id=>!known.some(item=>item.id===id));
 if(invalid.length)throw new Error('说明问题编号不存在：'+invalid.join('、'));
 const paragraphs=new Map();
 for(const item of known)if(!supplied.has(item.id))paragraphs.set(item.document+':'+item.line,item.original);
 content=content.replace(marker,'');
 if(paragraphs.size)content+='\n\n## 待核对的其他说明\n\n以下为前序解读中已提出、汇总时未明确覆盖的线索，请结合原文核对：\n\n'+[...paragraphs.values()].map(text=>'- '+text.replace(/\n/g,' ')).join('\n')+'\n';
 return content;
}
