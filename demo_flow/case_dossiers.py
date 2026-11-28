"""Build auditable dossiers from explicit field anchors; do not infer missing effects."""
import unicodedata
import hashlib
import json
import re
import sqlite3
from pathlib import Path

ROOT=Path(__file__).resolve().parent


def compact(text):
    return re.sub(r'\s+','',unicodedata.normalize('NFKC',text))


def build(chunks,spec=None):
    if spec is None:spec=json.loads((ROOT/'case_specs.json').read_text(encoding='utf-8'))
    mapping={x['id']:x for x in chunks if x['status']=='available'}
    records=[]
    for template in spec['items']:
        record=json.loads(json.dumps(template))
        valid=True
        for field in record['fields'].values():
            if field['value'] is None:
                field['status']='not_reported_or_unverified'
                continue
            source=mapping.get(field['chunk_id'])
            if not source or compact(field['quote']) not in compact(source['text']):
                source=next((x for x in mapping.values() if x['document_id']==record['source_id'] and compact(field['quote']) in compact(x['text'])),None)
                if source:field['chunk_id']=source['id']
            if not source or source['document_id']!=record['source_id'] or compact(field['quote']) not in compact(source['text']):
                field['status']='evidence_invalid';valid=False
                continue
            field['status']='assistant_checked_pending_domain_review'
            field['evidence']={'chunk_id':source['id'],'source_id':source['document_id'],'page':source['page'],'location':source['location'],
                               'text_sha256':hashlib.sha256(source['text'].encode()).hexdigest(),
                               'original_url':f"/api/documents/{source['document_id']}/original#page={source['page'] or 1}"}
        record['evidence_valid']=valid
        record['review_status']='pending'
        record['version']=hashlib.sha256(json.dumps(record,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
        record['missing_fields']=[key for key,f in record['fields'].items() if f['value'] is None]
        record['complete_effect_case']=False
        records.append(record)
    return {'version':spec['version'],'items':records,'notice':spec['note']}


def persist(database,chunks):
    result=build(chunks)
    with sqlite3.connect(database) as conn:
        conn.execute('CREATE TABLE IF NOT EXISTS case_dossiers(id TEXT,version TEXT,payload TEXT, PRIMARY KEY(id,version))')
        for record in result['items']:
            if record['evidence_valid']:
                conn.execute('INSERT OR IGNORE INTO case_dossiers VALUES(?,?,?)',(record['id'],record['version'],json.dumps(record,ensure_ascii=False)))
    return result
