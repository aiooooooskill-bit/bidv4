import {evidenceIds} from '../../shared/evidence-references.js';
/** Short labels and notices; document Markdown is rendered without this filter. */
export const displayText=(text:string)=>text.replace(evidenceIds,'').replace(/\b(?:unknown|conflicting)\b/g,m=>m==='unknown'?'原文未明确':'原文存在冲突');
