"""Read-only processing dashboard, separated from business UI."""
import json
from pathlib import Path
from fastapi import APIRouter,HTTPException
from fastapi.responses import FileResponse
router=APIRouter()
ROOT=Path(__file__).parent
REPORTS={'role-portals-browser-verification.json','auth-verification.json','auth-browser-verification.json','verification.json','ontology-verification.json','condition-evaluation.json','expanded-demo-verification.json','workbench-verification.json','paragraph-rechunk-report.json','management-verification.json','component-verification.json'}
@router.get('/admin')
def page(): return FileResponse(ROOT/'admin.html')
@router.get('/api/admin/overview')
def overview():
 from demo_flow.app import connect,catalog,RUNTIME
 from demo_flow.bailian import authorized_chunks
 from demo_flow.app import all_chunks
 with connect() as c:
  tables={r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
  counts={t:c.execute('SELECT count(*) FROM "'+t+'"').fetchone()[0] for t in sorted(tables) if t in {'documents','chunks','answers','reviews','case_dossiers','case_reviews','fact_reviews','ontology_snapshots','document_metadata'}}
  docs=[]
  for row in c.execute('SELECT d.*,count(ch.id) chunk_count FROM documents d LEFT JOIN chunks ch ON ch.document_id=d.id GROUP BY d.id'):
   d=dict(row);d['original_exists']=Path(d.pop('path')).is_file();d.pop('checksum',None)
   m=c.execute('SELECT payload FROM document_metadata WHERE document_id=?',(d['id'],)).fetchone() if 'document_metadata' in tables else None
   meta=json.loads(m[0]) if m else {};d['metadata']={k:meta.get(k) for k in ['previous_ids','alignment_method','parse_status','pages','doi','year','duplicate_of','attempts']};docs.append(d)
  versions=[]
  if 'ontology_snapshots' in tables:
   for r in c.execute('SELECT version,schema_version FROM ontology_snapshots ORDER BY rowid DESC LIMIT 30'):versions.append(dict(r))
 from demo_flow.app import cloud_compatible_chunks
 authorized=authorized_chunks(cloud_compatible_chunks());sources=sorted({h['document_id'] for h in authorized})
 reports=[{'name':name,'exists':(RUNTIME/name).is_file()} for name in sorted(REPORTS)]
 return {'counts':counts,'documents':docs,'versions':versions,'authorized_sources':sources,'authorized_chunks':len(authorized),'reports':reports,'cloud':catalog()['cloud'],'notice':'只读处理看板；状态来自已保存记录，不代表实时任务进度。未记录的下载、去重或重排历史不会补造。'}
@router.get('/api/admin/reports/{name}')
def report(name:str):
 from demo_flow.app import RUNTIME
 if name not in REPORTS or not (RUNTIME/name).is_file():raise HTTPException(404,'没有此报告')
 return json.loads((RUNTIME/name).read_text(encoding='utf-8-sig'))
