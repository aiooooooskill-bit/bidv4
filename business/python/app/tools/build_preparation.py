from typing import Literal
from .. import runctx
from ..services import build_state


def build_preparation(stage: Literal['read', 'promises'] = 'read') -> str:
    """读取制作规划状态；承诺清单写完后传 promises 记录依据。指引由 validate_body 校验通过后自动记录。"""
    import json
    tid = runctx.current_run().task_id
    if stage != 'read':
        build_state.record_preparation(tid, stage, runctx.current_run().conversation_id)
    from ..services.bidder import status
    result = {**build_state.snapshot(tid),'bidder':status(tid)}
    from ..services import lots, lot_inputs
    if lots.metadata(tid):
        result['lot_inputs'] = lot_inputs.status(tid)
    return json.dumps(result, ensure_ascii=False)
