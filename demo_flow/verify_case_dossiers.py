"""Verify real evidence anchors and case boundaries; do not invent missing outcome labels."""
import json
from pathlib import Path
import httpx


def main():
    checks=[]
    def check(name,value):checks.append({'name':name,'passed':bool(value)})
    with httpx.Client(base_url='http://127.0.0.1:8770',timeout=20,trust_env=False) as client:
        result=client.get('/api/case-records').raise_for_status().json()
        check('两份区段或转述档案',len(result['items'])==2)
        for record in result['items']:
            check(record['id']+'字段证据有效',record['evidence_valid'])
            check(record['id']+'不虚构效果',record['fields']['effect']['value'] is None and not record['complete_effect_case'])
            for field in record['fields'].values():
                if field['value'] is None:continue
                source=client.get('/api/documents/'+field['evidence']['source_id']).raise_for_status().json()
                chunk=next(c for c in source['chunks'] if c['id']==field['evidence']['chunk_id'])
                compact=lambda text:''.join(text.split())
                check(record['id']+'/'+field['label']+'可回到原文',compact(field['quote']) in compact(chunk['text']))
        east=next(x for x in result['items'] if x['id']=='CASE-JP-EAST-2008')
        check('工程最大埋深与施工区段埋深分开',east['fields']['max_depth']['value']==2375 and east['fields']['construction_depth']['value']==2000)
        check('垂直分量不冒充最大主应力',east['fields']['vertical_stress']['measurement_type'].startswith('垂直分量'))
        check('有观测效果筛选不返回空效果',not client.get('/api/case-records',params={'has_observed_effect':'true'}).json()['items'])
        check('工程名筛选',len(client.get('/api/case-records',params={'project':'锦屏'}).json()['items'])==1)
        stale=client.post('/api/case-records/'+east['id']+'/review',json={'version':'outdated','decision':'accepted'})
        check('过期版本不能审核',stale.status_code==409)
        saved=client.post('/api/case-records/'+east['id']+'/review',json={'version':east['version'],'decision':east['review_status'],'note':'自动流程检查，只维持原状态，不作领域判断'})
        check('审核状态可持久保存',saved.status_code==200 and client.get('/api/case-records/'+east['id']).json()['review_status']==east['review_status'])
        queue=client.get('/api/case-acquisition').json()
        check('四条获取线索不冒充已下载全文',len(queue['items'])==4 and queue['new_fulltexts_downloaded']==0)
    report={'scope':'案例字段锚点及流程检查，不代表工程效果验证','passed':sum(x['passed'] for x in checks),'failed':sum(not x['passed'] for x in checks),'checks':checks}
    path=Path('outputs/case_preparation/case-verification.json');path.parent.mkdir(exist_ok=True,parents=True);path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k!='checks'},ensure_ascii=False))
    if report['failed']:raise SystemExit(1)


if __name__=='__main__':main()
