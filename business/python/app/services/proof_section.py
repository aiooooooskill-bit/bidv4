"""Copy approved proof originals and their gap comments from the shared plan."""

from .. import artifact_store, db
from ..tools import docx_ops
from ..tools.validate_body import validate_body, validate_docx_file
from . import build_state, delivery_materials, section_revalidation, section_write, source_evidence, writing_plan


def write(tid, session, path):
    action = source_evidence.active(tid, session, kinds=('build', 'body'))
    sections = build_state.sections(tid)
    section = next((item for item in sections if item['path'] == path), None)
    reselect = path in build_state.read(tid).get('reselect_sections', {})
    if not section or path not in action['section_paths'] and not (action['kind'] == 'build' and reselect):
        raise ValueError('本章不在本轮制作范围')
    entries = build_state.section_deliverables(tid, [section])[path]
    rows = writing_plan.for_section(tid, path)
    if (not delivery_materials.proof_rules(entries)
            or not all(row['用途'] == '原件证明' for row in rows)):
        return {'handled': False}
    target = artifact_store.work_dir(tid) / path
    if target.is_file() and not reselect:
        # Existing drafts may contain edits. Preserve them and let the writer continue.
        return {'handled': False}

    def checked(result):
        if not result.startswith(('[已创建]', '[已重建]', '[已插图]', '[已加批注]')):
            raise ValueError(result.splitlines()[0])

    def assemble():
        checked(docx_ops.docx_section_create(path, section['display_title'], replace=reselect))
        for row in rows:
            if row['材料'] != '—':
                original = db.kb_get_item(row['材料'])
                if not original:
                    raise ValueError('台账选定的原件已删除')
                checked(docx_ops.docx_image_insert(path, 'knowledge/files/' + original['file_name']))
            if row['缺口'] != '—':
                checked(docx_ops.docx_comment_add(path, row['缺口'], 'P1'))
        staged = section_write.destination(target)
        issues, _, _ = validate_docx_file(staged, section_title=section['display_title'], task_id=tid, section_path=path)
        if issues:
            raise ValueError('；'.join(issues))
        return '已按台账制作' + path

    section_write.execute(tid, path, session, [], reselect, assemble, 'proof_section')
    proof = section_revalidation.capture(tid, session, path)
    result = validate_body(path)
    if not result.startswith('[校验通过]'):
        raise ValueError(result)
    section_revalidation.accept(tid, session, path, proof)
    return {'handled': True}
