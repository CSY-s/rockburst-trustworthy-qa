"""Versioned application ontology with typed assertions and grounded evidence checks."""
import unicodedata
import hashlib
import json
import math
import re
from pathlib import Path

SCHEMA_PATH=Path(__file__).with_name('rockburst_ontology.json')

def schema(): return json.loads(SCHEMA_PATH.read_text(encoding='utf-8'))
def compact(value): return re.sub(r'\s+','',unicodedata.normalize('NFKC',value))
def fingerprint(value): return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True).encode()).hexdigest()

def validate_assertion(item, entities, chunks):
    spec=schema(); errors=[]
    relation=next((r for r in spec['relations'] if r['id']==item.get('relation')),None)
    source=entities.get(item.get('subject')); target=entities.get(item.get('object'))
    if not relation: errors.append('未知关系')
    if not source or not target: errors.append('主语或宾语实体不存在')
    if relation and source and target:
        if source.get('type')!=relation['domain'] or target.get('type')!=relation['range']: errors.append('关系主语／宾语类型不符合本体约束')
    if not isinstance(item.get('scope'),str) or not item['scope'].strip(): errors.append('缺少工程或区段适用范围')
    for key in ['polarity','certainty','review_status']:
        if item.get(key) not in spec['enums'][key]: errors.append('无效枚举：'+key)
    evidence=item.get('evidence',{}); row=chunks.get(evidence.get('chunk_id'))
    if not row or row.get('status')!='available': errors.append('原文证据不存在或不可用')
    else:
        if evidence.get('source_id')!=row['document_id'] or evidence.get('page')!=row['page']: errors.append('来源或页码不匹配')
        if not evidence.get('quote') or compact(evidence['quote']) not in compact(row['text']): errors.append('引文不在证据片段中')
        if evidence.get('text_sha256')!=hashlib.sha256(row['text'].encode()).hexdigest(): errors.append('证据指纹不匹配')
    if target and target.get('type') in ['DepthObservation','StressObservation']:
        attributes=target.get('attributes',{}); value=attributes.get('value')
        if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value<0: errors.append('数值必须是有限非负数')
        if attributes.get('unit')!=('m' if target['type']=='DepthObservation' else 'MPa'): errors.append('数值单位不符合约束')
        kind='depth_kind' if target['type']=='DepthObservation' else 'stress_component'
        if attributes.get(kind) not in spec['enums'][kind]: errors.append('缺少测量口径：'+kind)
    if target and target.get('type')=='OutcomeObservation' and target.get('attributes',{}).get('effect_kind') not in spec['enums']['effect_kind']: errors.append('效果必须区分现场观测、模拟与预期')
    return errors

def build(rows,templates=None):
    from demo_flow.case_dossiers import build as build_cases
    entities={}; assertions=[]; chunks={x['id']:x for x in rows}; rejected=[]
    mappings={'lithology':('hasLithology','Lithology',{}),'method':('usesMethod','ConstructionMethod',{}),'max_depth':('hasDepth','DepthObservation',{'depth_kind':'project_max'}),'construction_depth':('hasDepth','DepthObservation',{'depth_kind':'construction_section'}),'vertical_stress':('hasStress','StressObservation',{'stress_component':'vertical'}),'max_principal_stress':('hasStress','StressObservation',{'stress_component':'max_principal'})}
    for case in build_cases(rows,templates)['items']:
        project=case['fields']['project']
        if project.get('status')!='assistant_checked_pending_domain_review': continue
        pid=case['id']+':project'; entities[pid]={'id':pid,'type':'Project','label':project['value'],'attributes':{'case_id':case['id']}}
        for field,(rel,kind,extra) in mappings.items():
            f=case['fields'].get(field)
            if not f or f.get('value') is None or f.get('status')!='assistant_checked_pending_domain_review': continue
            eid=case['id']+':'+field
            entities[eid]={'id':eid,'type':kind,'label':str(f['value']),'attributes':{'value':f['value'],'unit':f.get('unit'),**extra}}
            evidence={**f['evidence'],'quote':f['quote']}
            assertion={'id':case['id']+':'+rel+':'+field,'subject':pid,'relation':rel,'object':eid,'scope':case['scope'],'polarity':'positive','certainty':'asserted_in_source','review_status':'pending','evidence':evidence,'ontology_version':schema()['version'],'mapping_method':'已有案例字段映射，非自动全文抽取'}
            errors=validate_assertion(assertion,entities,chunks)
            if errors: rejected.append({'id':assertion['id'],'errors':errors})
            else: assertions.append(assertion)
    used={a[k] for a in assertions for k in ['subject','object']}; entities={k:v for k,v in entities.items() if k in used}
    coverage=[{'id':c['id'],'label':c['label'],'instances':sum(e['type']==c['id'] for e in entities.values())} for c in schema()['classes']]
    result={'ontology_version':schema()['version'],'entities':list(entities.values()),'assertions':assertions,'coverage':coverage,'rejected':rejected,'notice':'候选映射经过结构与引文校验，尚未经领域专家审核；无实例的类型仅表示本体设计范围，不表示语料没有相关知识。'}
    result['snapshot_version']=fingerprint(result); return result

def persist(database,rows):
    import sqlite3
    from demo_flow.management import templates
    result=build(rows,templates(database))
    with sqlite3.connect(database) as c:
        c.execute('CREATE TABLE IF NOT EXISTS ontology_snapshots(version TEXT PRIMARY KEY,schema_version TEXT,payload TEXT)')
        c.execute('INSERT OR IGNORE INTO ontology_snapshots VALUES(?,?,?)',(result['snapshot_version'],result['ontology_version'],json.dumps(result,ensure_ascii=False)))
    return result


def turtle(graph):
    """OWL vocabulary plus reified candidate statements; no accepted facts inferred."""
    from urllib.parse import quote
    spec=schema()
    def literal(value): return json.dumps(str(value),ensure_ascii=False)
    def iri(value): return '<https://example.org/rockburst-demo/instance/'+quote(value,safe='')+'>'
    lines=['@prefix rb: <https://example.org/rockburst-demo/ontology#> .','@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .','@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .','@prefix owl: <http://www.w3.org/2002/07/owl#> .','rb:ontology a owl:Ontology ; owl:versionInfo '+literal(spec['version'])+' .']
    for c in spec['classes']:
        lines.append('rb:'+c['id']+' a owl:Class ; rdfs:label '+literal(c['label'])+' ; rdfs:comment '+literal(c['definition'])+' .')
    for r in spec['relations']:
        lines.append('rb:'+r['id']+' a owl:ObjectProperty ; rdfs:domain rb:'+r['domain']+' ; rdfs:range rb:'+r['range']+' ; rdfs:label '+literal(r['label'])+' .')
    for key in ['scope','polarity','certainty','review_status','evidence','attributes','snapshot_version']:
        lines.append('rb:'+key+' a owl:AnnotationProperty .')
    for e in graph['entities']:
        lines.append(iri(e['id'])+' a rb:'+e['type']+' ; rdfs:label '+literal(e['label'])+' ; rb:attributes '+literal(json.dumps(e['attributes'],ensure_ascii=False))+' .')
    for a in graph['assertions']:
        lines.append(iri(a['id'])+' a rdf:Statement ; rdf:subject '+iri(a['subject'])+' ; rdf:predicate rb:'+a['relation']+' ; rdf:object '+iri(a['object'])+' ; '+' ; '.join('rb:'+k+' '+literal(json.dumps(a[k],ensure_ascii=False) if isinstance(a[k],dict) else a[k]) for k in ['scope','polarity','certainty','review_status','evidence'])+' ; rb:snapshot_version '+literal(graph['snapshot_version'])+' .')
    return '\n'.join(lines)+'\n'
