"""Reversible local management with append-only change history."""
import json
import uuid
from demo_flow.case_dossiers import compact
from datetime import datetime,timezone
from fastapi import HTTPException
from pydantic import BaseModel,Field

class DocumentEdit(BaseModel):
    title:str=Field(min_length=1,max_length=500)
    category:str
    secondary_categories:list[str]=Field(default_factory=list)
    source_url:str=Field(default='',max_length=2000)

class CaseEdit(BaseModel):
    name:str=Field(min_length=1,max_length=500)
    source_id:str
    scope:str=Field(min_length=1,max_length=3000)
    fields:dict
    record_type:str=Field(default='人工整理案例',max_length=100)

def setup(c):
    c.executescript('CREATE TABLE IF NOT EXISTS case_overrides(id TEXT PRIMARY KEY,payload TEXT,deleted INTEGER DEFAULT 0); CREATE TABLE IF NOT EXISTS management_events(id INTEGER PRIMARY KEY,object_id TEXT,action TEXT,payload TEXT,created_at TEXT);')

def log(c,sid,action,payload):c.execute('INSERT INTO management_events(object_id,action,payload,created_at) VALUES(?,?,?,?)',(sid,action,json.dumps(payload,ensure_ascii=False),datetime.now(timezone.utc).isoformat()))

def templates(database):
    import sqlite3
    from pathlib import Path
    base=json.loads(Path(__file__).with_name('case_specs.json').read_text(encoding='utf-8'))
    records={r['id']:r for r in base['items']}
    with sqlite3.connect(database) as c:
        setup(c)
        for sid,payload,deleted in c.execute('SELECT id,payload,deleted FROM case_overrides'):
            if deleted:records.pop(sid,None)
            else:records[sid]=json.loads(payload)
    base['items']=list(records.values());return base

def install(app,connect,all_chunks,categories):
    valid={x[0] for x in categories}
    with connect() as c:setup(c)
    @app.patch('/api/documents/{sid}')
    def edit_document(sid:str,payload:DocumentEdit):
        if not payload.title.strip() or payload.category not in valid or any(x not in valid or x==payload.category for x in payload.secondary_categories):raise HTTPException(422,'题名、主类别或副类别无效')
        if payload.source_url and not payload.source_url.startswith(('https://','http://')):raise HTTPException(422,'来源链接须为http或https地址')
        with connect() as c:
            old=c.execute('SELECT * FROM documents WHERE id=?',(sid,)).fetchone()
            if not old or old['status']=='deleted':raise HTTPException(404,'资料不存在或已删除')
            status='needs_review' if payload.category=='07' else old['status']
            c.execute('UPDATE documents SET title=?,category=?,status=? WHERE id=?',(payload.title.strip(),payload.category,status,sid))
            c.execute('DELETE FROM document_topics WHERE document_id=?',(sid,));c.executemany('INSERT INTO document_topics VALUES(?,?)',[(sid,x) for x in sorted(set(payload.secondary_categories))])
            row=c.execute('SELECT payload FROM document_metadata WHERE document_id=?',(sid,)).fetchone();meta=json.loads(row[0]) if row else {};meta['source_url']=payload.source_url;meta['landing_url']=payload.source_url
            c.execute('INSERT OR REPLACE INTO document_metadata VALUES(?,?)',(sid,json.dumps(meta,ensure_ascii=False)));log(c,sid,'edit_document',{'before':dict(old),'after':payload.model_dump()})
        return {'saved':True}
    @app.delete('/api/documents/{sid}')
    def delete_document(sid:str):
        with connect() as c:
            old=c.execute('SELECT * FROM documents WHERE id=?',(sid,)).fetchone()
            if not old:raise HTTPException(404,'资料不存在')
            if old['status']!='deleted':log(c,sid,'delete_document',dict(old));c.execute("UPDATE documents SET status='deleted' WHERE id=?",(sid,))
        return {'deleted':True,'note':'已移出检索；原件和历史快照保留，关联字段将标记证据失效'}
    @app.post('/api/documents/{sid}/restore')
    def restore_document(sid:str):
        with connect() as c:
            event=c.execute("SELECT payload FROM management_events WHERE object_id=? AND action='delete_document' ORDER BY id DESC LIMIT 1",(sid,)).fetchone()
            if not event:raise HTTPException(404,'没有可恢复记录')
            c.execute("UPDATE documents SET status=? WHERE id=? AND status='deleted'",(json.loads(event[0])['status'],sid));log(c,sid,'restore_document',{})
        return {'restored':True}
    def save_case(sid,payload):
        from demo_flow.app import DB
        source=next((x for x in all_chunks() if x['document_id']==payload.source_id and x['status']=='available'),None)
        if not source:raise HTTPException(422,'请选择有可用正文的来源资料')
        from demo_flow.management import templates
        base=templates(DB);seed=next((x for x in base['items'] if x['id']==sid),None)
        fields=payload.fields
        if not isinstance(fields.get('project'),dict) or not fields['project'].get('value'):raise HTTPException(422,'请填写工程名称字段')
        for key,f in fields.items():
            if not isinstance(f,dict) or not isinstance(f.get('label'),str) or len(str(f.get('value','')))>5000:raise HTTPException(422,'案例字段格式无效')
            if f.get('value') is not None:
                if key in ['max_depth','construction_depth','vertical_stress','max_principal_stress']:
                    import math
                    value=f['value'];unit='m' if 'depth' in key else 'MPa'
                    if isinstance(value,bool) or not isinstance(value,(float,int)) or not math.isfinite(value) or value<0 or f.get('unit')!=unit:raise HTTPException(422,'数值或单位无效：'+key)
                row=next((x for x in all_chunks() if x['id']==f.get('chunk_id') and x['document_id']==payload.source_id),None)
                if not row or not f.get('quote') or compact(str(f['quote'])) not in compact(row['text']):raise HTTPException(422,'已填字段必须绑定该资料中真实的原文引文：'+key)
        for key,label in [('effect','观测效果'),('event_date','事件日期')]:fields.setdefault(key,{'label':label,'value':None})
        record={**payload.model_dump(),'id':sid,'fields':fields}
        with connect() as c:
            c.execute('INSERT OR REPLACE INTO case_overrides VALUES(?,?,0)',(sid,json.dumps(record,ensure_ascii=False)));log(c,sid,'save_case',{'before':seed,'after':record})
        return {'id':sid,'saved':True,'note':'新版本重新待审核'}
    @app.post('/api/case-records')
    def create_case(payload:CaseEdit):return save_case('CASE-USER-'+uuid.uuid4().hex[:12],payload)
    @app.put('/api/case-records/{sid}')
    def update_case(sid:str,payload:CaseEdit):
        from demo_flow.app import DB
        if not any(x['id']==sid for x in templates(DB)['items']):raise HTTPException(404,'案例不存在')
        return save_case(sid,payload)
    @app.delete('/api/case-records/{sid}')
    def delete_case(sid:str):
        from demo_flow.app import DB
        record=next((x for x in templates(DB)['items'] if x['id']==sid),None)
        if not record:raise HTTPException(404,'案例不存在')
        with connect() as c:c.execute('INSERT OR REPLACE INTO case_overrides VALUES(?,?,1)',(sid,json.dumps(record,ensure_ascii=False)));log(c,sid,'delete_case',record)
        return {'deleted':True}
    @app.post('/api/case-records/{sid}/restore')
    def restore_case(sid:str):
        with connect() as c:
            if not c.execute('SELECT 1 FROM case_overrides WHERE id=? AND deleted=1',(sid,)).fetchone():raise HTTPException(404,'没有可恢复案例')
            c.execute('UPDATE case_overrides SET deleted=0 WHERE id=?',(sid,));log(c,sid,'restore_case',{})
        return {'restored':True}
    @app.get('/api/management/deleted')
    def deleted_items():
        with connect() as c:return {'documents':[dict(r) for r in c.execute("SELECT id,title FROM documents WHERE status='deleted'")],'cases':[{'id':r['id'],'name':json.loads(r['payload'])['name']} for r in c.execute('SELECT * FROM case_overrides WHERE deleted=1')]}
