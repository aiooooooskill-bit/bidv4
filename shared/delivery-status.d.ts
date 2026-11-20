import type {Flow,Execution} from '../src/api';
export function deliveryReady(flow:Flow):boolean;
export function generationReady(flow:Flow):boolean;
export function buildSectionPaths(flow:Flow):string[];
export function manualDirectoryCurrent(flow:Flow,action?:Pick<Execution,'created_at'>):boolean;
export function actionSatisfied(flow:Flow,action:Pick<Execution,'kind'|'sections'|'created_at'> & Partial<Pick<Execution,'action_id'|'continued_action_ids'>>):boolean;
export const actionNames:Record<string,string>;
