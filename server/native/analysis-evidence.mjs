import {mkdir,readFile,writeFile,rename,unlink,stat} from 'node:fs/promises';
import {createReadStream} from 'node:fs';
import {basename,join} from 'node:path';
import {createHash,randomUUID} from 'node:crypto';
import {dataRoot} from './business.mjs';

const hash=bytes=>createHash('sha256').update(bytes).digest('hex');
const location=(tid,name)=>join(dataRoot,'evidence-versions',tid,name+'.json');
const readsLocation=(tid,action)=>join(dataRoot,'evidence-read-versions',tid,action+'.json');
const fileHashes=new Map();
const fingerprint=info=>['dev','ino','size','mtimeNs','ctimeNs'].map(key=>String(info[key])).join(':');
async function fileHash(path){
 const before=await stat(path,{bigint:true}),key=fingerprint(before),cached=fileHashes.get(path);
 if(cached?.key===key)return cached.value;
 const digest=createHash('sha256');
 for await(const chunk of createReadStream(path))digest.update(chunk);
 const after=await stat(path,{bigint:true});
 if(key!==fingerprint(after))throw new Error('依据文件读取期间发生变化');
 const value=digest.digest('hex');fileHashes.set(path,{key,value});if(fileHashes.size>256)fileHashes.delete(fileHashes.keys().next().value);return value;
}

// A snapshot binds both the source document and its parsed text, because either
// can change independently. Missing or invalid inputs must remain unbound.
export async function evidenceSourceNames(tid){
 const task=join(dataRoot,'workspace',tid),parse=join(task,'work/parse');
 try{
  const selected=JSON.parse(await readFile(join(parse,'sources.json'),'utf8'));
  const names=[selected.main,...(selected.supplements??[]).map(s=>s.file)];
  if(!names.length||names.some(n=>typeof n!=='string'||!n||basename(n)!==n||n==='.'||n==='..'))return null;
  return names;
 }catch(error){if(error.code==='ENOENT'||error instanceof SyntaxError||error instanceof TypeError)return null;throw error}
}
export async function evidenceSource(tid,name){
 const task=join(dataRoot,'workspace',tid),parse=join(task,'work/parse');
 try{
  const source=await fileHash(join(task,'sources',name));
  const parsed=await fileHash(join(parse,name,name+'.md'));
  const meta=JSON.parse(await readFile(join(parse,name,name+'.meta.json'),'utf8'));
  return meta.sha256===source?{source_sha256:source,parse_sha256:parsed}:null;
 }catch(error){if(error.code==='ENOENT'||error instanceof SyntaxError||error instanceof TypeError)return null;throw error}
}
export async function evidenceSources(tid){
 try{
  const names=await evidenceSourceNames(tid);if(!names)return null;
  const sources={};
  for(const name of names){
   const value=await evidenceSource(tid,name);if(!value)return null;sources[name]=value;
  }
  return sources;
 }catch(error){if(error.code==='ENOENT'||error instanceof SyntaxError||error instanceof TypeError)return null;throw error}
}
export async function evidenceReads(tid,action){
 if(typeof action!=='string'||!/^[a-zA-Z0-9_-]+$/.test(action))return {sources:{},invalid:true};
 try{
  const value=JSON.parse(await readFile(readsLocation(tid,action),'utf8'));
  return value&&value.sources&&typeof value.sources==='object'&&!Array.isArray(value.sources)&&typeof value.invalid==='boolean'?value:{sources:{},invalid:true};
 }catch(error){if(error.code==='ENOENT'||error instanceof SyntaxError)return {sources:{},invalid:true};throw error}
}
export async function recordEvidenceReads(tid,action,value){
 if(!/^[a-zA-Z0-9_-]+$/.test(action))throw new Error('解读执行标识无效');
 const path=readsLocation(tid,action);await mkdir(join(dataRoot,'evidence-read-versions',tid),{recursive:true});
 const temporary=path+'.'+randomUUID()+'.tmp';
 try{await writeFile(temporary,JSON.stringify(value));await rename(temporary,path)}finally{await unlink(temporary).catch(error=>{if(error.code!=='ENOENT')throw error})}
}

export function sourceLines(text){const lines=text.split('\n');if(lines.at(-1)==='')lines.pop();return lines.map(line=>line.replace(/\r$/,''))}

export async function sourceReadGaps(tid,action){
 const seen=await evidenceReads(tid,action),gaps=[];
 for(const [index,name] of (await evidenceSourceNames(tid)??[]).entries()){
  const file='work/parse/'+name+'/'+name+'.md',lines=sourceLines(await readFile(join(dataRoot,'workspace',tid,file),'utf8')),read=new Set(seen.coverage?.[name]??[]),missing=[];
  for(let n=1;n<=lines.length;n++)if(!read.has(n)){
   const last=missing.at(-1);if(last&&last.end===n-1)last.end=n;else missing.push({start:n,end:n});
  }
  if(missing.length)gaps.push({source:index+1,file_path:file,missing});
 }
 return gaps;
}

export async function evidenceVersion(tid,name){
 try{return JSON.parse(await readFile(location(tid,name),'utf8'))}catch(error){if(error.code==='ENOENT'||error instanceof SyntaxError)return null;throw error}
}
export async function analysisHash(path){try{return hash(await readFile(path))}catch(error){if(error.code==='ENOENT')return null;throw error}}
export async function recordEvidenceVersion(tid,name,value){
 const path=location(tid,name);await mkdir(join(dataRoot,'evidence-versions',tid),{recursive:true});
 if(!value){await unlink(path).catch(error=>{if(error.code!=='ENOENT')throw error});return}
 const temporary=path+'.'+randomUUID()+'.tmp';
 try{await writeFile(temporary,JSON.stringify(value));await rename(temporary,path)}finally{await unlink(temporary).catch(error=>{if(error.code!=='ENOENT')throw error})}
}
