"""Rebuild paragraph chunks locally, archive old evidence and back up SQLite first."""
import json,sqlite3
from datetime import datetime
from pathlib import Path
from demo_flow.paragraph_chunking import records,VERSION

def main():
    from demo_flow.app import DB,RUNTIME,connect,all_chunks
    stamp=datetime.now().strftime('%Y%m%d_%H%M%S');backup=RUNTIME/('before-paragraphs-'+stamp+'.sqlite3')
    source=sqlite3.connect(DB);target=sqlite3.connect(backup);source.backup(target);target.close();source.close()
    results=[]
    with connect() as c:
        c.execute('CREATE TABLE IF NOT EXISTS chunk_archive(id TEXT PRIMARY KEY,document_id TEXT,text TEXT,page INTEGER,location TEXT)')
        c.execute('INSERT OR IGNORE INTO chunk_archive SELECT * FROM chunks')
        for d in c.execute('SELECT * FROM documents').fetchall():
            if d['status']=='deleted':continue
            old=c.execute('SELECT count(*) FROM chunks WHERE document_id=?',(d['id'],)).fetchone()[0]
            row=c.execute('SELECT payload FROM document_metadata WHERE document_id=?',(d['id'],)).fetchone();meta=json.loads(row[0]) if row else {}
            if d['id']=='RB1701' or 'OCR' in meta.get('parse_status',''):
                results.append({'id':d['id'],'status':'待OCR，保留旧片段但不进入回答','old':old});continue
            path=Path(d['path'])
            if not path.is_file():raise RuntimeError('原件缺失，事务回滚：'+d['id'])
            parts=records(d['id'],path.name,path.read_bytes())
            if not parts:results.append({'id':d['id'],'status':'无可靠正文，未替换','old':old});continue
            c.execute('DELETE FROM chunks WHERE document_id=?',(d['id'],));c.executemany('INSERT INTO chunks VALUES(?,?,?,?,?)',parts)
            results.append({'id':d['id'],'status':'已重切','old':old,'new':len(parts),'overlong_sentences':sum(len(p[2])>1100 for p in parts)})
    from demo_flow.case_dossiers import build
    from demo_flow.management import templates
    cases=build(all_chunks(),templates(DB))
    report={'version':VERSION,'backup':str(backup),'documents':results,'case_evidence':[{'id':x['id'],'valid':x['evidence_valid'],'invalid_fields':[k for k,f in x['fields'].items() if f.get('status')=='evidence_invalid']} for x in cases['items']],'notice':'旧片段已归档，历史回答保留；云端沿用原授权片段和向量，不外发新切片。'}
    (RUNTIME/'paragraph-rechunk-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(report,ensure_ascii=False))
if __name__=='__main__':main()
