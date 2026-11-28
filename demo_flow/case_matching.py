"""Match current case versions using evidence-valid, comparable condition fields."""
import math
import re

def normalize(value):return re.sub(r'\s+','',str(value)).lower().replace('tbm法','tbm').replace('钻爆','钻爆')
def method(value):
    text=normalize(value)
    drill='钻爆' in text or 'drill' in text or 'blast' in text
    tbm='tbm' in text
    return 'mixed' if drill and tbm else 'drill' if drill else 'tbm' if tbm else text

def numeric(f,unit):
    value=f.get('value')
    return value if isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value) and value>=0 and f.get('unit')==unit else None

def match(records,query,rows):
    inputs=query.model_dump();requested={k:v for k,v in inputs.items() if k in ['max_depth_m','method','lithology','stress_mpa'] and v is not None and v!=''}
    if not requested:return {'conditions':inputs,'items':[],'excluded':[],'method':'请至少填写一项已知工程条件'}
    mapping={r['id']:r for r in rows};items=[];excluded=[]
    for record in records:
        reason='已驳回' if record['review_status']=='rejected' else '证据失效' if not record['evidence_valid'] else '尚未审核通过' if inputs.get('reviewed_only') and record['review_status']!='accepted' else None
        if reason:excluded.append({'case_id':record['id'],'name':record['name'],'reason':reason});continue
        fields=record['fields'];details=[];evidence={};scores=[]
        for key,value in requested.items():
            fieldkey={'max_depth_m':'max_depth','method':'method','lithology':'lithology','stress_mpa':'vertical_stress' if inputs.get('stress_component')=='vertical' else 'max_principal_stress' if inputs.get('stress_component')=='max_principal' else ''}[key]
            f=fields.get(fieldkey,{})
            actual=f.get('value');detail={'field':key,'query':value,'case':actual,'status':'unknown','similarity':None,'explanation':'该案例缺少有有效原文依据的对应字段。','evidence':None}
            if key=='stress_mpa' and not inputs.get('stress_component'):
                detail.update(status='incomparable',explanation='未指定垂直应力或最大主应力，不混用不同应力分量。')
            elif actual is not None and f.get('status')=='assistant_checked_pending_domain_review' and f.get('evidence'):
                row=mapping.get(f['evidence']['chunk_id'])
                if row:
                    hit={**row,'original_url':f['evidence']['original_url'],'quote':f['quote']};detail['evidence']=hit;evidence[key]=hit
                    if key in ['max_depth_m','stress_mpa']:
                        actual=numeric(f,'m' if key=='max_depth_m' else 'MPa')
                        if actual is None:detail.update(status='incomparable',explanation='数值或单位不可比，未参与评分。')
                        else:
                            similarity=max(0,1-abs(actual-value)/max(actual,value,1));scores.append(similarity)
                            detail.update(case=actual,status='equal' if actual==value else 'different',similarity=round(similarity,4),explanation='同口径数值相对差异；测点、施工阶段和背景仍需原文核查。')
                    elif key=='method':
                        a,b=method(actual),method(value)
                        if 'mixed' in (a,b):detail.update(status='incomparable',explanation='存在组合工法，未核对同一区段，不能视为与单一工法一致。')
                        else:
                            equal=a==b;scores.append(float(equal));detail.update(status='equal' if equal else 'different',similarity=float(equal),explanation='工法名称比较，仅限记录的工程或区段范围。')
                    else:
                        a,b=normalize(actual),normalize(value)
                        if a==b:scores.append(1.);detail.update(status='equal',similarity=1.,explanation='岩性描述一致；未推导其他岩石性质。')
                        elif a in b or b in a:detail.update(status='incomparable',explanation='原文为混合或带限定的岩性描述，不能仅凭包含词认定相同。')
                        else:scores.append(0.);detail.update(status='different',similarity=0.,explanation='岩性名称不同；当前仅为文字规则比较。')
            details.append(detail)
        coverage=len(scores)/len(requested);similarity=sum(scores)/len(scores) if scores else 0
        items.append({'case_id':record['id'],'case_version':record['version'],'project':fields['project']['value'],'case_name':record['name'],'record_type':record['record_type'],'source_id':record['source_id'],'scope':record['scope'],'review_status':record['review_status'],'details':details,'coverage':round(coverage,4),'similarity':round(similarity,4),'score':round(coverage*similarity,4),'evidence':evidence,'notice':'当前案例档案版本；待审核记录仅供候选比较，分数不是措施成功率或工程适用概率。'})
    items.sort(key=lambda x:(-x['score'],-x['coverage'],x['case_id']))
    return {'conditions':inputs,'items':items,'excluded':excluded,'method':'统一案例档案实时读取；等权规则比较，有效且同口径字段参与评分，未知与不可比字段降低覆盖率'}
