"""Exercise lifecycle in an isolated SQLite copy; do not modify real records."""
import json,sqlite3
from pathlib import Path
from fastapi.testclient import TestClient
import demo_flow.app as module
from demo_flow.ontology import persist

def main():
    original=module.DB;temp=module.RUNTIME/'management-test.sqlite3'
    with sqlite3.connect(original) as source,sqlite3.connect(temp) as target:source.backup(target)
    source.close();target.close()
    module.DB=temp;checks=[]
    def check(name,value):checks.append({'name':name,'passed':bool(value)});assert value,name
    try:
        with TestClient(module.app) as c:
            doc=next(d for d in c.get('/api/catalog').json()['documents'] if d['id']=='RB2355')
            edit={'title':doc['title']+'（测试）','category':doc['category'],'secondary_categories':['04'],'source_url':'https://example.org/source'}
            check('修改资料',c.patch('/api/documents/RB2355',json=edit).status_code==200)
            check('保存分类及来源',next(d for d in c.get('/api/catalog').json()['documents'] if d['id']=='RB2355')['secondary_categories']==['04'])
            case=c.get('/api/case-records/CASE-JP-EAST-2008').json()
            payload={k:case[k] for k in ['name','source_id','scope','record_type','fields']}
            created=c.post('/api/case-records',json=payload);check('新增有证据案例',created.status_code==200);sid=created.json()['id']
            payload['name']+='（修订）';check('修改案例',c.put('/api/case-records/'+sid,json=payload).status_code==200)
            check('新版本待审',c.get('/api/case-records/'+sid).json()['review_status']=='pending')
            bad=json.loads(json.dumps(payload));bad['fields']['project']['quote']='不存在的伪造引文';check('拒绝伪造案例证据',c.put('/api/case-records/'+sid,json=bad).status_code==422)
            check('删除案例',c.delete('/api/case-records/'+sid).status_code==200 and c.get('/api/case-records/'+sid).status_code==404)
            check('恢复案例',c.post('/api/case-records/'+sid+'/restore').status_code==200 and c.get('/api/case-records/'+sid).status_code==200)
            check('删除资料',c.delete('/api/documents/RB2355').status_code==200)
            check('退出检索',all(x['document_id']!='RB2355' for x in module.all_chunks()))
            check('原件失效返回410',c.get('/api/documents/RB2355/original').status_code==410)
            check('关联案例证据失效',not c.get('/api/case-records/CASE-JP-EAST-2008').json()['evidence_valid'])
            check('失效本体事实移除',all(a['evidence']['source_id']!='RB2355' for a in persist(temp,module.all_chunks())['assertions']))
            check('恢复资料',c.post('/api/documents/RB2355/restore').status_code==200 and c.get('/api/case-records/CASE-JP-EAST-2008').json()['evidence_valid'])
            before=case['version'];c.delete('/api/case-records/CASE-JP-EAST-2008');check('本体同步案例删除',all(e['id'].split(':')[0]!='CASE-JP-EAST-2008' for e in persist(temp,module.all_chunks())['entities']))
        Path(module.RUNTIME/'management-verification.json').write_text(json.dumps(checks,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(checks,ensure_ascii=False))
    finally:
        module.DB=original
        import gc
        gc.collect()
        temp.unlink(missing_ok=True)
if __name__=='__main__':main()
