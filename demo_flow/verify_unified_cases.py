"""Verify live case matching in an isolated database copy."""
import gc,json,sqlite3
from fastapi.testclient import TestClient
import demo_flow.app as module

def main():
    original=module.DB;temp=module.RUNTIME/'unified-cases-test.sqlite3'
    source=sqlite3.connect(original);target=sqlite3.connect(temp);source.backup(target);source.close();target.close();module.DB=temp;checks=[]
    def check(name,value):checks.append({'name':name,'passed':bool(value)});assert value,name
    try:
        with TestClient(module.app) as c:
            records=c.get('/api/case-records').json()['items'];check('统一档案包含原两条背景',{'CASE-BG-SZL','CASE-BG-BY'}<={x['id'] for x in records})
            result=c.post('/api/cases/match',json={'max_depth_m':2000,'method':'钻爆法'}).json();check('匹配覆盖当前有效档案',len(result['items'])>=4)
            old=c.get('/api/case-records/CASE-JP-EAST-2008').json();payload={k:old[k] for k in ['name','source_id','scope','record_type','fields']}
            created=c.post('/api/case-records',json=payload);created.raise_for_status();sid=created.json()['id']
            query={'max_depth_m':2000};result=c.post('/api/cases/match',json=query).json();check('新增自动参与',any(x['case_id']==sid for x in result['items']))
            payload['name']='测试修订档案';saved=c.put('/api/case-records/'+sid,json=payload);saved.raise_for_status();result=c.post('/api/cases/match',json=query).json();check('修改立即同步',any(x['case_id']==sid and x['case_name']==payload['name'] for x in result['items']))
            c.delete('/api/case-records/'+sid);check('删除退出匹配',all(x['case_id']!=sid for x in c.post('/api/cases/match',json=query).json()['items']))
            c.post('/api/case-records/'+sid+'/restore');record=c.get('/api/case-records/'+sid).json();check('恢复重新参与',any(x['case_id']==sid for x in c.post('/api/cases/match',json=query).json()['items']))
            c.post('/api/case-records/'+sid+'/review',json={'version':record['version'],'decision':'accepted','note':'合成流程验证，非专家判定'})
            result=c.post('/api/cases/match',json={**query,'reviewed_only':True}).json();check('审核筛选生效',any(x['case_id']==sid for x in result['items']) and all(x['review_status']=='accepted' for x in result['items']))
            c.post('/api/case-records/'+sid+'/review',json={'version':record['version'],'decision':'rejected','note':'测试排除'});result=c.post('/api/cases/match',json=query).json();check('驳回排除并说明原因',any(x['case_id']==sid and x['reason']=='已驳回' for x in result['excluded']))
            result=c.post('/api/cases/match',json={'stress_mpa':38.02}).json();check('未指定应力分量不评分',all(x['coverage']==0 and x['details'][0]['status']=='incomparable' for x in result['items']))
            result=c.post('/api/cases/match',json={'stress_mpa':38.02,'stress_component':'vertical'}).json();jp=next(x for x in result['items'] if x['case_id']=='CASE-JP-EAST-2008');check('垂直应力正确比较',jp['coverage']==1 and jp['details'][0]['status']=='equal')
            result=c.post('/api/cases/match',json={'method':'钻爆法'}).json();nj=next(x for x in result['items'] if x['case_id']=='CASE-NJ-REVIEW-2022');check('组合工法不误判相同',nj['details'][0]['status']=='incomparable' and nj['coverage']==0)
            c.delete('/api/documents/RB2355');result=c.post('/api/cases/match',json=query).json();check('删除来源同步失效',any(x['case_id']=='CASE-JP-EAST-2008' and x['reason']=='证据失效' for x in result['excluded']))
            check('空条件不制造排名',not c.post('/api/cases/match',json={}).json()['items'])
        (module.RUNTIME/'unified-case-verification.json').write_text(json.dumps(checks,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(checks,ensure_ascii=False))
    finally:module.DB=original;gc.collect();temp.unlink(missing_ok=True)
if __name__=='__main__':main()
