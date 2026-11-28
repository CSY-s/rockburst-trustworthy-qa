"""Explicit small probes, then index the currently usable corpus. No credentials are written."""
import json
import hashlib
from demo_flow import bailian
from demo_flow.app import all_chunks, usable, cloud_compatible_chunks


def main():
    report={'ready':False,'probes':[],'model_config':bailian.model_config()}
    texts=['岩爆是岩体能量急剧释放引起的破坏。','香蕉是一种水果。']
    try:
        vectors,usage=bailian.embed(texts)
        report['probes'].append({'component':'embedding','ok':True,'dimensions':len(vectors[0]),'usage':usage})
        ranked,usage=bailian.rerank('岩爆是什么？',texts)
        report['probes'].append({'component':'rerank','ok':True,'first_index':ranked[0]['index'],'usage':usage})
        result,usage=bailian.chat('岩爆是什么？',[{'id':'probe1','document_id':'SYNTHETIC','location':'合成接口测试，不是论文','text':texts[0]}])
        report['probes'].append({'component':'generation','ok':True,'valid_points':len(result['answer_points']),'usage':usage})
        allowed={'RB0045','RB1449','RB0001','RB1791','RB2355'}
        chunks=bailian.authorized_chunks(cloud_compatible_chunks()) if (bailian.OUT/'cloud-setup.json').exists() else [h for h in all_chunks() if h['document_id'] in allowed and h['status']=='available' and usable(h['text'])]
        if not chunks:raise bailian.CloudError('没有有效的已授权语料，未自动扩大授权范围')
        report['index']=bailian.index_chunks(chunks)
        report['authorized_sources']=sorted({h['document_id'] for h in chunks})
        report['authorized_content_hashes']=[hashlib.sha256(h['text'].encode()).hexdigest() for h in chunks]
        report['authorized_text_keys']=[bailian.cache_key(h['text']) for h in chunks]
        report['ready']=True
    except bailian.CloudError as exc:
        report['error']=str(exc)
    bailian.OUT.mkdir(parents=True,exist_ok=True)
    output=bailian.OUT/('cloud-setup.json' if report['ready'] else 'cloud-setup-failed.json')
    output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False),flush=True)
    if not report['ready']:raise SystemExit(1)


if __name__=='__main__':main()
