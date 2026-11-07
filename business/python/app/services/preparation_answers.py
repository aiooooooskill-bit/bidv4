"""Persist authentic single-project replies for isolated chapter writers."""
from .. import artifact_store
from . import build_state, lots, page_flow


def receive(tid, questions, batches, session_id):
    if lots.metadata(tid):
        raise ValueError('多包答复须通过本包输入契约接收')
    if build_state.snapshot(tid)['build_preparation']['guide'] != 'ready':
        return
    path = artifact_store.work_dir(tid) / 'body/关键事实与承诺.md'
    labels = {(q['callId'], item['id']): item['question'] for q in questions for item in q['questions']}
    with artifact_store.write_lock():
        content = path.read_text() if path.is_file() else '# 关键事实与承诺\n'
        for batch in batches:
            marker = '<!-- native-answer:' + page_flow.digest(batch) + ' -->'
            if marker in content:
                continue
            lines = [marker, '## 页面原生答复', '',
                     '以下为本轮用户实际答复，对应事项以此为准；前文未确认事项仅在已有对应答复时解除，其他缺口保留。', '']
            for answer in batch['answers']:
                question = labels[(batch['callId'], answer['id'])]
                reply = answer.get('custom') or '；'.join(answer['selected'])
                # Quote literal user data; neither infer fields nor substitute defaults.
                lines += ['### ' + question.replace('\n', ' '), '',
                          *('> ' + line for line in reply.splitlines()), '']
            content += '\n' + '\n'.join(lines)
        artifact_store._atomic_write(path, content)
    build_state.record_preparation(tid, 'promises', session_id)
