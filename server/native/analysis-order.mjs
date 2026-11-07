import {analysisCategories} from '../../shared/analysis-progress.js';

/** Content priority is stable across writes, polling and restarts. */
export async function orderAnalysisFiles(files){
 const order=analysisCategories.flatMap(c=>c.paths).map(name=>'analysis/'+name);
 return [...files].sort((a,b)=>{const x=order.indexOf(a.path),y=order.indexOf(b.path);return (x<0?order.length:x)-(y<0?order.length:y)});
}
