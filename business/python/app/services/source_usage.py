"""Track explicitly adopted text references and injected files per section; browsing has no side effects."""
from pathlib import Path
from .. import artifact_store
from . import build_state, page_flow


def access(tid, path):
    path = Path(path).resolve()
    sources = artifact_store.sources_dir(tid).resolve()
    parsed = (artifact_store.work_dir(tid) / 'parse').resolve()
    name = None
    if path.parent == sources:
        name = path.name
    elif path.is_relative_to(parsed) and len(path.relative_to(parsed).parts) >= 2:
        name = path.relative_to(parsed).parts[0]
    if name and (sources / name).is_file():
        return {'name': name, 'sha256': page_flow.file_hash(sources / name)}


def current(tid, names):
    sources = artifact_store.sources_dir(tid)
    return {name: page_flow.file_hash(sources / name) if (sources / name).is_file() else None for name in names}


def capture(tid, names):
    result = []
    for name in dict.fromkeys(names):
        if not name or name in ('.', '..') or '/' in name or '\\' in name:
            raise ValueError('采用来源须使用sources内的原文件名，不带路径')
        source = access(tid, artifact_store.sources_dir(tid) / name)
        if source is None:
            raise ValueError('采用来源不存在或不属于当前项目：' + name)
        result.append(source)
    return result


def record_use(tid, value, path, sources, replace=False):
    dependencies = value.setdefault('source_dependencies', {})
    merged = {} if replace else dict(dependencies.get(path, {}))
    for source in sources:
        name, sha = source['name'], source['sha256']
        if name in merged and merged[name] != sha:
            raise ValueError('局部修订仍保留旧参考来源，请完整重建本章后重新校验')
        merged[name] = sha
    if merged:
        dependencies[path] = merged
    else:
        dependencies.pop(path, None)
    validate(tid, value, path)


def validate(tid, value, path):
    used = value.get('source_dependencies', {}).get(path, {})
    if current(tid, used) != used:
        raise ValueError('制作期间已采用参考来源发生变化，请重新核对')


def basis(tid, paths, stored=None):
    dependencies = (build_state.read(tid) if stored is None else stored).get('source_dependencies', {})
    return {path: current(tid, dependencies[path]) for path in paths if path in dependencies}
