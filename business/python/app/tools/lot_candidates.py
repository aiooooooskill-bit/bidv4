"""Return model-identified project structure for user selection."""
from typing import Literal
from pydantic import BaseModel, Field
from .. import artifact_store, runctx
from ..services import page_flow


class LotCandidate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    evidence: str = Field(min_length=1)


def identify_lots(kind: Literal['none', 'single', 'multiple', 'uncertain'], lots: list[LotCandidate]) -> str:
    """根据原文识别项目的标项（包、标段），与响应文件分册区分；返回名称和原文依据。无标项传 none 和空数组；单标项传 single；多个传 multiple；不能确定传 uncertain。应在写完 structure.md 后调用，分册不是标项。"""
    import json
    tid = runctx.current_run().task_id
    from ..services.lots import metadata
    if metadata(tid):
        raise ValueError('包内不重新分包，请仅解读当前包')
    lots = [LotCandidate.model_validate(item) for item in lots]
    names = [item.name.strip() for item in lots]
    if any(not name for name in names) or len(set(names)) != len(names):
        raise ValueError('标项名称不能为空或重复')
    if (kind == 'none' and names) or (kind == 'single' and len(names) != 1) or (kind == 'multiple' and len(names) < 2):
        raise ValueError('标项数量与识别类型不一致')
    path = artifact_store.work_dir(tid) / 'analysis/structure.md'
    if not path.is_file():
        raise ValueError('请先写完 work/analysis/structure.md，再识别标项')
    from ..services.source_evidence import active, validate_markdown
    record=active(tid,runctx.current_run().conversation_id)
    validate_markdown(tid,path.read_text(),'analysis',record['action_id'],path='analysis/structure.md')
    from ..services.lots import candidate_description
    value = {'kind': kind, 'lots': [dict(name=item.name,evidence=candidate_description(tid,item.evidence)) for item in lots],
             'source_version': page_flow.analysis_source_version(tid), 'structure_hash': page_flow.file_hash(path)}
    artifact_store._atomic_write(artifact_store.meta_dir(tid) / 'lot-candidates.json', json.dumps(value, ensure_ascii=False))
    return '标项识别结果已记录，页面将根据识别情况展示。'
