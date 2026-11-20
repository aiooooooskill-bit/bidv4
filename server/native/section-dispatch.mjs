// File validity, the requested operation and this action's completion are distinct.
export function validationActions(record){
 return [record.action_id,...(record.continued_action_ids??[])];
}
export function sectionOperation(record,section){
 if(!section||section.generated_checklist)return 'blocked';
 const selected=record.section_paths.includes(section.path);
 const reselect=record.kind==='build'&&!record.directory_update_version&&section.reselect;
 if(!selected&&!reselect)return 'outside';
 const current=section.status==='ready';
 if(current&&validationActions(record).some(id=>section.validated_action_ids?.includes(id)))return 'reuse';
 if(record.kind==='revise')return record.read_only?'inspect':'revise';
 if(record.kind==='body'&&!record.resume_of)return 'generate';
 const forced=Boolean(record.directory_update_version&&selected||reselect);
 if(current&&!forced){
  // A resumed explicit generation still owes chapters not completed by its chain.
  return record.kind==='body'?'generate':'reuse';
 }
 if(forced||['missing','draft'].includes(section.status))return 'generate';
 if(section.status==='unverified')return 'validate';
 return 'blocked';
}
