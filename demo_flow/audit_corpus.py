"""Read-only preparation audit; raw documents and retrieval status are never rewritten."""
import hashlib
import html
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parent
OUT = ROOT.parent / 'outputs' / 'rockburst_preparation'
DB = ROOT.parent / 'outputs' / 'rockburst_flow' / 'demo.sqlite3'
OCR_ROOT = Path('G:/zhuomian/毕设/铁路轨道/数据收集/岩爆专项图谱与检索_20261117/OCR修复_v0.2')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect('file:' + DB.as_posix() + '?mode=ro', uri=True)
    conn.row_factory = sqlite3.Row
    docs = list(conn.execute('SELECT * FROM documents ORDER BY id'))
    results = []
    review_tasks = []
    for d in docs:
        if d['origin'] != '预置全文':
            continue
        path = Path(d['path'])
        chunks = list(conn.execute('SELECT * FROM chunks WHERE document_id=?', (d['id'],)))
        item = {'id':d['id'],'title':d['title'],'status':d['status'],'path':str(path),'exists':path.is_file(),
                'chunk_count':len(chunks),'chunk_characters':sum(len(x['text']) for x in chunks),'pages':[],
                'semantic_review':'not_completed','visual_review':[]}
        if not path.is_file():
            results.append(item)
            continue
        item['sha256'] = digest(path)
        item['checksum_matches'] = item['sha256'] == d['checksum']
        pdf = pymupdf.open(path)
        item['physical_pages'] = len(pdf)
        page_texts = []
        for i, page in enumerate(pdf, 1):
            text = page.get_text(sort=True)
            page_texts.append(text)
            compact = re.sub(r'\s+', '', text)
            cjk = len(re.findall(r'[\u4e00-\u9fff]', text))
            flags = []
            if len(compact) < 80:
                flags.append('low_embedded_text')
            if i == 1 and ('岩爆' not in text or cjk / max(len(compact), 1) < .15):
                flags.append('title_or_encoding_requires_check')
            if re.search(r'表\s*\d|Table\s*\d', text, re.I):
                flags.append('table_requires_layout_review')
            if re.search(r'参考文献|references', text, re.I):
                flags.append('references_boundary_requires_check')
            if '\ufffd' in text:
                flags.append('replacement_characters')
            item['pages'].append({'physical_page':i,'embedded_characters':len(text),'cjk_characters':cjk,
                                  'flags':flags,'text_sha256':hashlib.sha256(text.encode()).hexdigest()})
        item['out_of_range_chunks'] = [x['id'] for x in chunks if x['page'] is not None and not 1 <= x['page'] <= len(pdf)]
        item['chunks_without_page'] = sum(x['page'] is None for x in chunks)
        item['reference_like_chunks'] = [x['id'] for x in chunks if len(re.findall(r'\[\d+\].{0,120}(?:\[J\]|\[M\]|\[C\]|Journal)',x['text'],re.I)) >= 2]
        item['text_order_warning'] = '自动统计无法证明双栏顺序、表格列关系、数值及语义正确。'
        selected = {1}
        if d['id'] == 'RB1449':
            selected.update([3,8])
        if d['id'] == 'RB0001':
            selected.add(17)
        if d['id'] == 'RB1701':
            selected.add(7)
        for i in sorted(selected):
            if i <= len(pdf):
                name = f"{d['id']}_page{i}"
                pdf[i-1].get_pixmap(matrix=pymupdf.Matrix(1.2,1.2)).save(str(OUT/(name+'.png')))
                (OUT/(name+'.txt')).write_text(page_texts[i-1],encoding='utf-8')
                item['visual_review'].append({'physical_page':i,'image':name+'.png','status':'rendered_pending_inspection'})
        if d['id'] == 'RB1701':
            candidate = OCR_ROOT/'RB1701_OCR候选.txt'
            report = OCR_ROOT/'RB1701_OCR检查.json'
            if candidate.exists() and report.exists():
                meta = json.loads(report.read_text(encoding='utf-8'))
                ocr = candidate.read_text(encoding='utf-8')
                item['ocr_candidate'] = {'path':str(candidate),'sha256':digest(candidate),
                    'same_original':meta.get('original_sha256') == item['sha256'],
                    'page_markers':len(re.findall(r'\[第\d+页\]',ocr)), 'contains_title':d['title'] in ocr,
                    'status':'unreviewed_not_published','switched_to_retrieval':False}
                (OUT/'RB1701_OCR_candidate.txt').write_text(ocr,encoding='utf-8')
        item['disposition'] = 'quarantined_requires_ocr_review' if d['status'] != 'available' else 'demo_searchable_semantic_review_pending'
        for page in item['pages']:
            if page['flags']:
                review_tasks.append({'document_id':d['id'],'physical_page':page['physical_page'],'flags':page['flags'],
                                     'status':'pending','checks':['正文顺序','表格与单位','条件及否定','证据与PDF一致'],'notes':''})
        pdf.close()
        item['original_unchanged'] = digest(path) == item['sha256']
        results.append(item)
    conn.close()
    report = {'created_at':datetime.now(timezone.utc).isoformat(),'method':'只读数据库＋PDF逐页文本统计＋选页渲染；不自动认定专业语义正确',
              'documents':results,'summary':{'documents':len(results),'physical_pages':sum(x.get('physical_pages',0) for x in results),
                'chunks':sum(x['chunk_count'] for x in results),'available_documents':sum(x['status']=='available' for x in results),
                'review_tasks':len(review_tasks),'originals_unchanged':all(x.get('original_unchanged',False) for x in results)}}
    (OUT/'corpus-quality.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    (OUT/'manual-review-tasks.json').write_text(json.dumps({'scope':'自动风险线索，待人工复核，不等于确认错误','items':review_tasks},ensure_ascii=False,indent=2),encoding='utf-8')
    plan = json.loads((ROOT/'acceptance_plan.json').read_text(encoding='utf-8'))
    baseline = {'captured_at':report['created_at'],'acceptance_version':plan['version'],'documents':[{k:d.get(k) for k in ['id','sha256','status','chunk_count','physical_pages']} for d in results],
                'source_files':{p.name:digest(p) for p in [ROOT/'app.py',ROOT/'app.js',ROOT/'conditions.py',ROOT/'conditions.js',ROOT/'condition_eval_cases.json']},
                'previous_checks':{}}
    for name in ['verification.json','condition-evaluation.json']:
        f = ROOT.parent/'outputs'/'rockburst_flow'/name
        if f.exists():
            d = json.loads(f.read_text(encoding='utf-8'))
            baseline['previous_checks'][name] = {'passed':d['passed'],'failed':d['failed'],'note':'此前运行结果，不冒充本次重跑','sha256':digest(f)}
    (OUT/'baseline-manifest.json').write_text(json.dumps(baseline,ensure_ascii=False,indent=2),encoding='utf-8')
    e = html.escape
    parts = ['<!doctype html><meta charset="utf-8"><title>Demo准备与全文核查</title><style>body{font:16px/1.8 sans-serif;color:#18364a;max-width:1100px;margin:35px auto;padding:20px;background:#f4f7fa}article{background:white;border:1px solid #d5e1e9;padding:22px;margin:18px 0;border-radius:10px}table{width:100%;border-collapse:collapse}td,th{padding:10px;border:1px solid #ccdbe5;text-align:left}img{max-width:100%;max-height:700px}small{color:#617889}</style><h1>步骤1—2：验收场景与全文质量核查</h1><p>统计来源为当前Demo实际数据库和PDF原件；题录摘要不作为全文。</p>',
             '<h2>固定验收场景</h2><table><tr><th>顺序</th><th>任务</th><th>当前状态</th><th>验收要求</th></tr>']
    for s in plan['scenarios']:
        parts.append(f"<tr><td>{s['order']}</td><td>{e(s['task'])}</td><td>{e(s['current'])}</td><td>{e('；'.join(s['expected']))}</td></tr>")
    parts += ['</table><h2>实际语料</h2><p>'+e(json.dumps(report['summary'],ensure_ascii=False))+'</p>']
    for d in results:
        parts.append(f"<article><h2>{e(d['id'])} · {e(d['title'])}</h2><p>PDF {d.get('physical_pages',0)}页 / {d['chunk_count']}块 / 状态 {e(d['status'])}</p><p>原件哈希匹配：{d.get('checksum_matches')}；原件保持不变：{d.get('original_unchanged')}；越界页码块：{len(d.get('out_of_range_chunks',[]))}</p><p>{e(d.get('text_order_warning',''))}</p>")
        if 'ocr_candidate' in d:
            parts.append('<p>已发现同源7页OCR候选，尚未核对或切入检索。<a href="RB1701_OCR_candidate.txt">查看候选文本</a></p>')
        for view in d['visual_review']:
            parts.append(f"<details><summary>PDF物理第{view['physical_page']}页 · 原页检查</summary><img src=\"{e(view['image'])}\"></details>")
        parts.append('</article>')
    parts.append('<p>完整页级统计：<a href="corpus-quality.json">质量报告JSON</a>；<a href="manual-review-tasks.json">待核对任务</a>；<a href="baseline-manifest.json">基线快照</a>。</p>')
    (OUT/'preparation-report.html').write_text(''.join(parts),encoding='utf-8')
    print(json.dumps(report['summary'],ensure_ascii=False))


if __name__ == '__main__':
    main()
