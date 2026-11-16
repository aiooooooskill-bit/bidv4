"""Evidence rules used by the shared ledger, material planning and Word review."""
from datetime import date
import json
import re
import unicodedata

from .outline_reconciliation import is_response_checklist

_CREDIT_SITE = re.compile(r'信用中国|creditchina\.gov\.cn', re.I)
_CREDIT_RECORD = re.compile(r'公共信用信息报告|查询结果|搜索结果|未查询到|没有找到|无相关(?:记录|结果)')
_DATE = re.compile(r'(20\d{2})[年./-](\d{1,2})[月./-](\d{1,2})(?:日)?')
_CONTRACT = re.compile(r'合同(?:书|复印件|原件|扫描件)|(?:签订|签署).{0,12}合同')


def generated_checklist(deliverables):
    return any(is_response_checklist(item['title']) and not item['template']
               for item in deliverables.values())


def _dates(text):
    for match in _DATE.finditer(text):
        try:
            yield date(*map(int, match.groups()))
        except ValueError:
            continue


def conditions(title, extracted, source):
    """Compile model-extracted proof conditions that are backed by the cited clauses."""
    extracted = re.sub(r'\s+', '', extracted)
    source = re.sub(r'\s+', '', source)
    if '信用中国' in title and '信用中国' in source and '截图' in source:
        return {'kind': 'credit_screenshot', 'label': '本投标主体的信用中国查询结果截图'}
    if not _CONTRACT.search(source):
        return {}
    cutoff_pattern = _DATE.pattern + r'(以后|之后|及以后|起|以来)'
    cutoff = re.search(cutoff_pattern, extracted)
    if not cutoff or cutoff[0] not in source:
        cutoff = re.search(cutoff_pattern, source)
    signed_after = next(_dates(cutoff[0]), None) if cutoff else None
    keyword_clause = re.search(r'关键字[（(]([^）)]*)', source)
    keywords = [word for word in ('法规', '案例') if word in (
        keyword_clause[1] if keyword_clause else extracted) and word in source]
    return {'kind': 'contract', 'label': '本投标主体的同类项目合同',
            'date_limit': signed_after.isoformat() if signed_after else '',
            'inclusive': bool(cutoff and cutoff[4] in ('及以后', '起', '以来')),
            'keywords': keywords, 'seal_required': '加盖公章' in source}


def proof_rules(entries):
    return [item['proof'] for item in entries.values() if item.get('proof')]


def _original_text(asset, source):
    from ..knowledge import store
    from .page_flow import file_hash

    md, _, metadata, _ = store.kb_parse_paths(asset['file_name'])
    if not source.is_file() or not md.is_file() or not metadata.is_file():
        return ''
    try:
        if json.loads(metadata.read_text())['sha256'] == file_hash(source):
            return unicodedata.normalize('NFKC', re.sub(r'\s+', '', md.read_text()))
    except (OSError, ValueError, KeyError):
        pass
    return ''


def mismatch(asset, proof, bidder_state):
    from ..knowledge import store

    if asset['company_id'] != bidder_state['company_id']:
        return '原件不属于当前投标主体'
    source = store.kb_files_dir() / asset['file_name']
    text = _original_text(asset, source)
    company = bidder_state['snapshot']['company']
    name = unicodedata.normalize('NFKC', re.sub(r'\s+', '', company['name']))
    if proof['kind'] == 'credit_screenshot':
        # The original may be a Word document, image or PDF; insertion preserves
        # Word content and images, and renders every PDF page in order.
        if (not text or name not in text
                or not _CREDIT_SITE.search(text) or not _CREDIT_RECORD.search(text)):
            return '原件无法证实为当前投标主体的信用中国查询结果或公共信用信息报告'
        return ''
    if (asset.get('doc_type') != 'contract_case' or not text or name not in text
            or '合同' not in text or any(word not in text for word in proof['keywords'])):
        return '原件无法证实为当前投标主体的同类项目合同'
    if proof['date_limit']:
        dates = {d for match in re.finditer(r'(?:合同签订|签订|签署|签约|落款)(?:日期|时间)?[：:]?[^0-9]{0,4}(20\d{2}[年./-]\d{1,2}[月./-]\d{1,2}日?)', text)
                 for d in _dates(match[1])}
        cutoff = date.fromisoformat(proof['date_limit'])
        if len(dates) != 1 or not any(d > cutoff or proof['inclusive'] and d == cutoff for d in dates):
            return f'无法证实合同签订日期满足 {proof["date_limit"]} 的要求'
    return ''


def embedded_evidence(bidder_state, proof, doc, path):
    from .. import db
    from ..knowledge import store
    from ..tools.docx_ops import content_receipt, original_usage, receipt_issues
    from .page_flow import file_hash

    errors, receipts = [], []
    for key, receipt in original_usage(doc).items():
        if not key.startswith('kb_'):
            continue
        item = db.kb_get_item(key)
        issue = mismatch(item, proof, bidder_state) if item and bidder_state['confirmed'] else '无法核对资料主体'
        if issue:
            errors.append(f'已插入的「{item["title"] if item else key}」：{issue}')
            continue
        source = store.kb_files_dir() / item['file_name']
        if file_hash(source) != receipt['sha256']:
            errors.append(f'「{item["title"]}」的原件版本无法核对')
            continue
        receipts.append(receipt)
    if not receipts:
        errors.append('未见可核验的' + proof['label'])
    else:
        actual = content_receipt(doc, list(doc.element.body), exact_text=True, path=path)
        errors.extend(receipt_issues(actual, receipts))
    return errors, receipts
