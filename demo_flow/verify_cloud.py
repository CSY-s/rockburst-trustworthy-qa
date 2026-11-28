"""Two small authorized real-corpus RAG requests, not a semantic benchmark."""
import json
import time
from pathlib import Path
import httpx


def main():
    report={'scope':'两题真实接口联调，非领域准确率评测','checks':[]}
    with httpx.Client(base_url='http://127.0.0.1:8770',timeout=150,trust_env=False) as client:
        for category,question in [('01','岩爆的定义和主要表现是什么？'),('04','微震监测中有哪些岩爆前兆信息？')]:
            start=time.monotonic()
            data=client.post('/api/ask',json={'question':question,'category':category,'mode':'cloud'}).raise_for_status().json()
            allowed={x['id'] for x in data['evidence']}
            passed=data['mode'].startswith('百炼生成式RAG') and bool(data['answer_points']) and all(p['evidence_id'] in allowed for p in data['answer_points'])
            report['checks'].append({'question':question,'passed':passed,'seconds':round(time.monotonic()-start,2),'response':data})
            print(json.dumps({'category':category,'passed':passed,'mode':data['mode'],'warning':data.get('cloud_warning'),'evidence':len(data['evidence']),'points':len(data['answer_points'])},ensure_ascii=False),flush=True)
    report.update(passed=sum(x['passed'] for x in report['checks']),failed=sum(not x['passed'] for x in report['checks']))
    Path('outputs/rockburst_flow/cloud-verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    if report['failed']:raise SystemExit(1)


if __name__=='__main__':main()
