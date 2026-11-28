"""Record the assistant's actual inspected pages and freeze authorized text keys locally."""
import json
from pathlib import Path
from demo_flow import bailian
from demo_flow.app import all_chunks, usable

out=Path('outputs/rockburst_preparation')
p=out/'corpus-quality.json'
report=json.loads(p.read_text(encoding='utf-8'))
notes={('RB1701',1):'原页题名清晰；旧文本编码乱码。OCR候选题名可读，但摘要已有“深理”等识别错误，不能整篇自动发布。',
       ('RB1701',7):'左栏含措施和结论，右栏主要为参考文献；必须核对跨栏顺序、尺寸及应力数字。',
       ('RB1449',3):'目视确认工程概况中的最大埋深1500m与约2080m；页下方图中数字不得与正文串读。',
       ('RB1449',8):'目视确认跟踪记录区段、钻爆法及锚喷支护；范围是指定里程，不能推广全工程。',
       ('RB0001',1):'这是封面与推荐文章页，推荐题名不作为本文正文证据；已加入检索排除规则。',
       ('RB0001',17):'含强度应力比表格及运动特征讨论；表格行列、分级条件需单独核对。'}
for d in report['documents']:
    for page in d['visual_review']:
        page['status']='assistant_visually_inspected_not_expert_validated'
        page['notes']=notes.get((d['id'],page['physical_page']),'目视确认首页题名及排版；未完成正文逐句或领域结论审核。')
report['summary']['visual_pages_inspected']=sum(len(d['visual_review']) for d in report['documents'])
p.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
html=out/'preparation-report.html'
s=html.read_text(encoding='utf-8').split('<h2>选页目视检查结果（助手初核）</h2>')[0]
s+='<h2>选页目视检查结果（助手初核）</h2>'
import html as html_module
for (sid,page),note in notes.items():
    s+=f'<p><b>{sid} PDF第{page}页：</b>{html_module.escape(note)}</p>'
html.write_text(s,encoding='utf-8')
setup=bailian.OUT/'cloud-setup.json'
if setup.exists():
    info=json.loads(setup.read_text(encoding='utf-8'))
    if info.get('ready'):
        allowed={'RB0045','RB1449','RB0001','RB1791','RB2355'}
        rows=[h for h in all_chunks() if h['document_id'] in allowed and h['status']=='available' and usable(h['text'])]
        with bailian.cache() as cache:
            assert all(cache.execute('SELECT 1 FROM vectors WHERE key=?',(bailian.cache_key(h['text']),)).fetchone() for h in rows)
        info.update(authorized_sources=sorted(allowed),authorized_text_keys=[bailian.cache_key(h['text']) for h in rows],authorized_usable_chunks=len(rows),consent='用户已明确授权仅当前5篇可用全文及后续提问；其他上传文件不外发')
        setup.write_text(json.dumps(info,ensure_ascii=False,indent=2),encoding='utf-8')
        print('已冻结授权全文键；可用于云端检索的块数',len(rows))
print('选页目视检查已记录：',report['summary']['visual_pages_inspected'])
