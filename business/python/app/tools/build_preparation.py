from typing import Literal
from .. import runctx
from ..services import build_state


def build_preparation(stage: Literal['read', 'promises', 'outline_correction'] = 'read',
                      correction: str | None = None) -> str:
    """读取实际要求、账本及制作上下文；承诺写完传promises登记；发现目录/账本漏项传outline_correction及具体correction，交回程序回修后继续。outline_correction在目录增量制作期间不可用。"""
    import json
    tid = runctx.current_run().task_id
    if stage == 'outline_correction':
        from .. import artifact_store, config
        from ..services.source_evidence import active
        record = active(tid, kinds=('guide', 'promises', 'body', 'build', 'revise'))
        if record.get('read_only') or not correction or not correction.strip():
            raise ValueError('目录回修需要本轮明确的章节、原文出处及修正事项；只读动作不能回修')
        if build_state.read(tid).get('directory_update'):
            raise ValueError('当前为目录增量制作，目录以用户保存的版本为准，程序目录回修无法保留人工节点，未登记。'
                             '写作指引缺少章节选材行或选错材料时，用 run_preparation_writer(stage="guide") 补齐或 return_guide_material 退回；'
                             '目录本身确有漏项或错误时继续完成其他章节，并在收尾汇报中点名，由用户在目录编辑器中修改。')
        record['outline_correction'] = correction.strip()
        root = config.data_dir() / 'actions' / tid
        for path in root.glob('*.json'):
            value = json.loads(path.read_text())
            if value.get('action_id') == record['action_id']:
                artifact_store._atomic_write(path, json.dumps({**value, 'outline_correction': correction.strip()}, ensure_ascii=False))
        return json.dumps({'outline_correction': correction.strip(),
                           'next': '已登记目录回修请求。立即结束本阶段，不再登记准备、提问、派正文或改目录；程序在阶段边界执行一次定向回修后继续。'}, ensure_ascii=False)
    if stage != 'read':
        build_state.record_preparation(tid, stage, runctx.current_run().conversation_id)
        return json.dumps({'stage': stage, 'recorded': True,
                           'status': build_state.snapshot(tid)['build_preparation'][stage],
                           'next': '承诺准备已记录，返回完成情况和真实待确认事项，结束本阶段；不再重复调用登记工具。'}, ensure_ascii=False)
    from ..services.bidder import status
    result = {**build_state.snapshot(tid),'bidder':status(tid)}
    from ..services import outline_contract, outline_reconciliation, lot_analysis
    published = outline_contract.published_ledger(tid)
    if published:
        result['source_deliverables'] = outline_reconciliation.source_context(
            published['deliverables'], lot_analysis.sources(tid))
    from .. import artifact_store, db
    from ..services import writing_plan
    from ..knowledge import materials_lib
    root = artifact_store.work_dir(tid)
    guide = root / 'body/写作指引.md'
    promises = root / 'body/关键事实与承诺.md'
    rows = writing_plan.read(tid) if guide.is_file() else []
    materials = {}
    for row in rows:
        key = row['材料']
        if key.startswith('kb_'):
            item = db.kb_get_item(key)
            if item:
                materials[key] = {'title': item['title'], 'file': item['file_name'],
                                  'read': 'read_company_asset(item_id="' + key + '")'}
        elif key.startswith('blk_'):
            block = db.mt_get_block(key)
            item = db.mt_get_file(block['file_id']) if block else None
            if item:
                materials[key] = {'title': block['title'], 'file': item['file_name'],
                                  'parse': str(materials_lib.mt_parse_paths(item['file_name'])[0]),
                                  'ranges': block.get('ranges')}
    company = result['bidder'].get('company_id')
    result['preparation_context'] = {
        **outline_reconciliation.project_requirements(tid),
        'sections': build_state.sections(tid),
        'guide': [{key: row[key] for key in writing_plan.COLUMNS} for row in rows],
        'materials': materials,
        'material_assessments': build_state.read(tid).get('guide_assessments', {}),
        'company_assets': [{'id': item['id'], 'title': item['title'], 'type': item.get('doc_type'),
                            'file': item['file_name'], 'review_status': item.get('review_status')}
                           for item in db.kb_list_items() if company and item['company_id'] == company],
        'existing_promises': promises.read_text() if promises.is_file() else '',
        'policy': '按 tender-body 的 references/preparation.md 执行：先读事实与匹配资料；人员匹配、默认承诺、无偏离及未知参数不弹窗，记录章节对应的实际Word批注待办。',
    }
    from ..services import lots, lot_inputs
    if lots.metadata(tid):
        result['lot_inputs'] = lot_inputs.status(tid)
    return json.dumps(result, ensure_ascii=False)
