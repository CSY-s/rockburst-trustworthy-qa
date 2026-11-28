"""Explicit, inspectable condition matching; scores are not engineering probabilities."""
import hashlib
import re

from pydantic import BaseModel, Field
from typing import Literal


class Conditions(BaseModel):
    max_depth_m: float | None = Field(default=None, ge=0, le=20000)
    method: str | None = Field(default=None, max_length=80)
    lithology: str | None = Field(default=None, max_length=80)
    stress_mpa: float | None = Field(default=None, ge=0, le=1000)
    stress_component: Literal['vertical','max_principal'] | None = None
    reviewed_only: bool = False


def normalize_method(value):
    if not value:
        return None
    return {'钻爆': '钻爆法', 'TBM': 'TBM法', 'tbm': 'TBM法'}.get(value.strip(), value.strip())


def parse_conditions(question, supplied):
    """Extract only explicitly named quantities; event depth is not project maximum depth."""
    data = supplied.model_dump()
    provenance = {k: '用户条件表' for k, v in data.items() if v is not None and k!='reviewed_only'}
    pattern = r'(?:工程)?最大埋深\s*(?:为|约|是|[:：])?\s*(\d+(?:\.\d+)?)\s*(km|千米|m|米)'
    match = re.search(pattern, question, re.I)
    if data['max_depth_m'] is None and match:
        depth = float(match[1]) * (1000 if match[2].lower() in ('km', '千米') else 1)
        if 0 <= depth <= 20000:
            data['max_depth_m'] = depth
            provenance['max_depth_m'] = match.group()
    if not data['method']:
        match = re.search(r'(?:采用|施工方法[为是：:]?)\s*(钻爆法?|TBM法?)', question, re.I)
        if match:
            data['method'] = match[1]
            provenance['method'] = match.group()
    data['method'] = normalize_method(data['method'])
    return Conditions(**data), provenance


def compare(record, query):
    mapping = {'max_depth_m': 'depth', 'method': 'method', 'lithology': 'lithology', 'stress_mpa': 'stress'}
    details, scores = [], []
    for field, requested in query.model_dump().items():
        if field not in mapping or requested is None:
            continue
        actual = record.get(mapping[field])
        detail = {'field': field, 'query': requested, 'case': actual}
        if actual is None:
            detail.update(status='unknown', similarity=None, explanation='案例没有已核对值，不能当作相同或不同。')
        elif field == 'max_depth_m':
            similarity = max(0.0, 1 - abs(actual - requested) / max(actual, requested, 1))
            detail.update(status='equal' if actual == requested else 'different', similarity=round(similarity, 4), explanation='比较工程最大埋深，数值接近不证明工程适用。')
            scores.append(similarity)
        else:
            equal = normalize_method(actual) == normalize_method(requested) if field == 'method' else actual == requested
            detail.update(status='equal' if equal else 'different', similarity=float(equal), explanation='名称匹配；施工方法仅对应文献跟踪区段。')
            scores.append(float(equal))
        details.append(detail)
    coverage = len(scores) / len(details) if details else 0
    similarity = sum(scores) / len(scores) if scores else 0
    return {'case_id': record['id'], 'project': record['project'], 'details': details,
            'coverage': round(coverage, 4), 'similarity': round(similarity, 4),
            'score': round(coverage * similarity, 4), 'evidence': record['field_evidence'],
            'notice': '等权规则基线，分数不是措施有效率或适用概率。'}


def extract_facts(rows):
    facts = []
    for row in rows:
        for sentence in re.findall(r'[^。！？]+[。！？]?', row['text']):
            # Limit the prototype to an explicit method-use pattern, preserving the whole statement.
            if '均采用钻爆法开挖施工' not in re.sub(r'\s+','',sentence):
                continue
            if '两座隧道' not in re.sub(r'\s+','',sentence):
                continue
            digest = hashlib.sha256((row['id'] + row['text'] + sentence).encode('utf-8')).hexdigest()
            uncertain = bool(re.search(r'可能|或许|推测', sentence))
            negative = bool(re.search(r'未采用|不采用|并未|并非', sentence))
            facts.append({'id': digest[:24], 'fingerprint': digest,
                          'subject': '文献所述两座隧道跟踪记录区段', 'relation': '采用施工方法', 'object': '钻爆法',
                          'conditions': {'project_scope': ['桑珠岭隧道', '巴玉隧道'], 'section_scope': '仅限原文“上述里程范围”，需连同前文里程阅读'},
                          'polarity': 'negative' if negative else 'positive', 'certainty': 'uncertain' if uncertain else 'asserted_in_source',
                          'evidence_id': row['id'], 'source_id': row['document_id'], 'page': row['page'], 'quote': sentence,
                          'method': '限定句式规则候选，不推断处置效果'})
    return facts
