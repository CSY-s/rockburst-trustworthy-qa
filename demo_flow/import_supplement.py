"""Idempotent local import; never expand cloud authorization."""
import hashlib
import json
from pathlib import Path
import pymupdf

CORPUS=Path('G:/zhuomian/毕设/铁路轨道/数据收集/岩爆全文补充_20261120')

def ingest(connection):
    manifest=CORPUS/'00_资料台账/下载与对齐清单.json'
    if not manifest.exists(): return
    connection.execute('CREATE TABLE IF NOT EXISTS document_metadata(document_id TEXT PRIMARY KEY,payload TEXT)')
    for item in json.loads(manifest.read_text(encoding='utf-8'))['records']:
        if item['status'] not in ('downloaded','existing_copy') or item.get('duplicate_of'): continue
        path=Path(item['path'])
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=item['sha256']: continue
        old=connection.execute('SELECT id FROM documents WHERE checksum=?',(item['sha256'],)).fetchone()
        sid=old['id'] if old else item['id']
        if old and connection.execute('SELECT 1 FROM document_metadata WHERE document_id=?',(sid,)).fetchone():continue
        connection.execute('INSERT OR REPLACE INTO document_metadata VALUES(?,?)',(sid,json.dumps(item,ensure_ascii=False)))
        if old: continue
        status='needs_review' if item['category']=='07' or 'OCR' in item.get('parse_status','') else 'available'
        connection.execute('INSERT INTO documents VALUES(?,?,?,?,?,?,?)',(sid,item['title'],item['category'],str(path),status,item['sha256'],'专题全文补充（本地）'))
        from demo_flow.paragraph_chunking import records
        connection.executemany('INSERT INTO chunks VALUES(?,?,?,?,?)',records(sid,path.name,path.read_bytes()))
