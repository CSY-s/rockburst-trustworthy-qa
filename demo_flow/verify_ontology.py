"""Ontology integrity and evidence rejection checks; no cloud calls."""
import copy
import json
from pathlib import Path
from demo_flow.app import all_chunks,DB
from demo_flow.ontology import schema,persist,validate_assertion

def main():
    rows=all_chunks(); chunks={r['id']:r for r in rows}; data=persist(DB,rows); entities={e['id']:e for e in data['entities']}; checks=[]
    def check(name,value): checks.append({'name':name,'passed':bool(value)})
    check('关系定义引用合法类型',all(r[k] in {c['id'] for c in schema()['classes']} for r in schema()['relations'] for k in ['domain','range']))
    check('真实案例生成候选且没有校验失败',len(data['assertions'])>=8 and not data['rejected'])
    check('每条候选均通过原文及类型校验',all(not validate_assertion(a,entities,chunks) for a in data['assertions']))
    a=copy.deepcopy(data['assertions'][0]);a['evidence']['quote']='不存在的引文';check('拒绝伪造引文',bool(validate_assertion(a,entities,chunks)))
    a=copy.deepcopy(data['assertions'][0]);a['evidence']['text_sha256']='stale';check('拒绝过期证据',bool(validate_assertion(a,entities,chunks)))
    a=copy.deepcopy(data['assertions'][0]);a['relation']='hasEvent';check('拒绝关系类型错配',bool(validate_assertion(a,entities,chunks)))
    a=copy.deepcopy(data['assertions'][0]);a['scope']='';check('拒绝无范围事实',bool(validate_assertion(a,entities,chunks)))
    a=next(a for a in data['assertions'] if entities[a['object']]['type']=='DepthObservation');bad=copy.deepcopy(entities);bad[a['object']]['attributes']['unit']='MPa';check('拒绝埋深单位混用',bool(validate_assertion(a,bad,chunks)))
    bad=copy.deepcopy(entities);bad[a['object']]['attributes']['value']=float('nan');check('拒绝非有限数值',bool(validate_assertion(a,bad,chunks)))
    check('未补造措施效果和单次事件',all(e['type'] not in ['OutcomeObservation','RockburstEvent'] for e in data['entities']))
    check('不同测量口径保持独立',{'project_max','construction_section'}<={e['attributes'].get('depth_kind') for e in data['entities']} and {'vertical','max_principal'}<={e['attributes'].get('stress_component') for e in data['entities']})
    check('重复生成版本一致',persist(DB,rows)['snapshot_version']==data['snapshot_version'])
    report={'scope':'应用本体结构与证据一致性，非领域准确率','entities':len(data['entities']),'assertions':len(data['assertions']),'checks':checks,'coverage':data['coverage']}
    Path('outputs/rockburst_flow/ontology-verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(report,ensure_ascii=False));assert all(x['passed'] for x in checks)
if __name__=='__main__':main()
