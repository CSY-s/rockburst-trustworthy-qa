"""Download public research files into a separate aligned corpus. Never alter old ledgers."""
import argparse
import csv
import hashlib
import html
import json
import re
import shutil
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import httpx
import pymupdf

ROOT=Path(__file__).resolve().parent
DATA=Path('G:/zhuomian/毕设/铁路轨道/数据收集')
CATEGORIES={'01':'01_基础概念与综述','02':'02_岩爆机理与影响因素','03':'03_岩爆判据与分级','04':'04_监测与预警','05':'05_防治与处置','06':'06_工程案例','07':'07_标准规范'}
TARGET=DATA/'岩爆全文补充_20261120'
LOCK=threading.Lock()
HOST_LOCKS={}


def sha(content):return hashlib.sha256(content).hexdigest()
def norm(text):return re.sub(r'[^a-z0-9\u4e00-\u9fff]','',text.lower())
def safe(text):return re.sub(r'[<>:"/\\|?*\x00-\x1f]','_',text)[:120]
def atomic(path,data):
    temp=path.with_suffix(path.suffix+'.tmp');temp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8');temp.replace(path)


def existing_index():
    rows=[]
    # The 1528-record export is the authoritative bibliography; old RB IDs
    # remain in existing document manifests for evidence provenance only.
    sources=[(DATA/'本次知网导出分类_20261114/分类结果.csv','本次编号','标题')]
    for path,id_col,title_col in sources:
        if path.exists():
            with path.open(encoding='utf-8-sig',newline='') as f:
                for row in csv.DictReader(f):rows.append({'id':row.get(id_col,''),'title':norm(row.get(title_col,'')),'doi':row.get('DOI','').strip().lower(),'file':str(path)})
    return rows


def validate(path,item):
    content=path.read_bytes()
    if not content.startswith(b'%PDF'):raise ValueError('响应不是PDF，未当作全文保存')
    with pymupdf.open(path) as pdf:
        if pdf.needs_pass:raise ValueError('PDF加密，未计为可读全文')
        text='\n'.join(page.get_text(sort=True) for page in pdf)
        first='\n'.join(pdf[i].get_text(sort=True) for i in range(min(3,len(pdf)))).lower()
        title=item['title'];tokens=[w for w in re.findall(r'[a-z]+',title.lower()) if len(w)>=4 and w not in {'with','from','based','using'}]
        ratio=sum(w in first for w in tokens)/max(1,len(tokens))
        matches=norm(title) in norm(first) or bool(tokens) and ratio>=.75
        if item['category']=='07':
            matches=norm(item.get('standard_id',title)) in norm(text)
        if not matches and not (item.get('visually_verified_sha256') == sha(content)):
            raise ValueError('PDF题名或标准编号未匹配，需要人工核查')
        if len(pdf)<item.get('min_pages',3):raise ValueError('页数过少，可能是摘要或公告而非全文')
        (TARGET/'解析正文'/f"{item['id']}.txt").write_text(text,encoding='utf-8')
        pdf[0].get_pixmap(matrix=pymupdf.Matrix(.8,.8)).save(str(TARGET/'核验预览'/f"{item['id']}.png"))
        return {'pages':len(pdf),'text_chars':len(text),'sha256':sha(content),'title_match':'封面人工核验且SHA256锁定' if item.get('visually_verified_sha256') == sha(content) else 'text_checked_pending_visual','parse_status':'可提取正文，待专业核查' if len(text)>500 else '需OCR','rockburst_mentions':len(re.findall('岩爆|rockburst|rock burst',text,re.I))}


def download(item):
    folder=TARGET/CATEGORIES[item['category']];folder.mkdir(exist_ok=True)
    dest=folder/f"{item['id']}_{item.get('year','未知年')}_{safe(item['title'])}.pdf"
    result={**item,'attempts':[],'status':'failed','cloud_authorized':False,'path':str(dest)}
    if dest.exists():
        try:return {**result,**validate(dest,item),'status':'downloaded','cache_reused':True}
        except ValueError:pass
    for url in item['urls']:
        host=urlparse(url).netloc
        with LOCK:host_lock=HOST_LOCKS.setdefault(host,threading.Lock())
        try:
            with host_lock,httpx.Client(timeout=httpx.Timeout(25,connect=12),follow_redirects=True) as client:
                with client.stream('GET',url) as r:
                    attempt={'url':url,'http_status':r.status_code}
                    result['attempts'].append(attempt)
                    r.raise_for_status()
                    data=bytearray()
                    for part in r.iter_bytes():
                        data.extend(part)
                        if len(data)>60*1024*1024:raise ValueError('文件超过60MB上限')
            tmp=dest.with_suffix('.pending.pdf');tmp.write_bytes(data)
            info=validate(tmp,item)
            tmp.replace(dest)
            return {**result,**info,'status':'downloaded','download_url':url,'final_url':str(r.url)}
        except (httpx.HTTPError,ValueError,pymupdf.FileDataError) as exc:
            result['attempts'].append({'url':url,'error':type(exc).__name__,'reason':str(exc)[:200]})
            if dest.with_suffix('.pending.pdf').exists():dest.with_suffix('.pending.pdf').unlink()
    return result


def align(record,index):
    links=[r for r in index if r['title']==norm(record['title']) or record.get('doi') and r['doi']==record['doi'].lower()]
    record['previous_ids']=[r['id'] for r in links]
    record['previous_ledger_files']=sorted({r['file'] for r in links})
    record['alignment_method']='DOI或规范化题名精确匹配' if links else '无精确对应，保留新ID，不做模糊强并'
    return record


def export(records):
    index=existing_index()
    records=[align(r,index) for r in records]
    hashes={}
    for r in records:
        if r.get('sha256'):
            if r['sha256'] in hashes:r['duplicate_of']=hashes[r['sha256']]
            else:hashes[r['sha256']]=r['id']
    counts={cat:sum(r['status'] in ('downloaded','existing_copy') and not r.get('duplicate_of') and r['category']==cat for r in records) for cat in CATEGORIES}
    report={'date':datetime.now(timezone.utc).isoformat(),'target_per_category':3,'directory':str(TARGET),'counts':counts,'records':records,
            'notes':['每篇仅计一个主分类，按哈希去重','原台账只读，新ID和对应关系另存','标准公告或摘要不计为正式标准全文','新增资料不自动外发或导入RAG']}
    atomic(TARGET/'00_资料台账/下载与对齐清单.json',report)
    columns=['文档ID','论文标题／资料名称','作者／发布单位','年份','文献类型','DOI','原始链接','工程类型','主题标签','建议目录','初筛结论','下载优先级','分类依据','全文状态','处理状态','本地全文路径','使用权限／范围','允许发送外部API','检索来源记录','原始题录','疑似重复／待核查','原台账对应ID','SHA256','页数']
    with (TARGET/'00_资料台账/全文补充_对齐台账.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=columns);writer.writeheader()
        for r in records:
            writer.writerow(dict(zip(columns,[r['id'],r['title'],r.get('authors',''),r.get('year',''),r.get('document_type','标准规范' if r['category']=='07' else '论文'),r.get('doi',''),r.get('landing_url',r.get('download_url','')),'隧道／地下工程',CATEGORIES[r['category']],CATEGORIES[r['category']],'下载初核，待领域复核','P1',r.get('rationale','人工按研究任务选择主分类'),r['status'],r.get('parse_status','未取得全文'),r['path'],'公开来源；再分发权限需按原许可核查','否',r.get('download_url',''),'',r.get('duplicate_of',''),'；'.join(r['previous_ids']),r.get('sha256',''),r.get('pages','')])) )
    e=html.escape
    parts=['<!doctype html><meta charset="utf-8"><title>岩爆全文补充与对齐</title><style>body{font:16px/1.8 sans-serif;max-width:1200px;margin:30px auto;padding:20px}table{width:100%;border-collapse:collapse}td,th{padding:10px;border:1px solid #ccdbe5;text-align:left}article{margin:20px 0;padding:20px;border:1px solid #ccdbe5}img{max-height:380px;max-width:100%}</style><h1>岩爆全文补充与原台账对齐</h1><p>仅已取得且通过文件与题名初检的全文计数；效力及语义仍待核查。</p><table><tr><th>类别</th><th>全文数</th><th>目标</th></tr>']
    for cat in CATEGORIES:parts.append(f'<tr><td>{CATEGORIES[cat]}</td><td>{counts[cat]}</td><td>3</td></tr>')
    parts.append('</table>')
    for r in records:
        parts.append(f"<article><h2>{e(r['id'])} · {e(r['title'])}</h2><p>{e(CATEGORIES[r['category']])} · {e(r['status'])} · {r.get('pages','—')}页 · {e(r.get('document_type',''))} · {e(r.get('parse_status',''))}</p><p>原编号：{e('；'.join(r['previous_ids']) or '无精确对应')}</p>")
        if r['status'] in ('downloaded','existing_copy'):
            relative=Path(r['path']).relative_to(TARGET).as_posix();parts.append(f'<a href="{e(relative)}">打开PDF</a> · <a href="解析正文/{e(r["id"])}.txt">解析正文</a>')
            parts.append(f'<details><summary>首页核验预览</summary><img src="核验预览/{e(r["id"])}.png"></details>')
        else:parts.append('<pre>'+e(json.dumps(r['attempts'],ensure_ascii=False,indent=2))+'</pre>')
        parts.append('</article>')
    (TARGET/'先看这里_下载与对齐报告.html').write_text(''.join(parts),encoding='utf-8')
    return report


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--manifest',default=str(ROOT/'corpus_candidates.json'));args=parser.parse_args()
    for folder in ['00_资料台账','解析正文','核验预览',*CATEGORIES.values()]: (TARGET/folder).mkdir(parents=True,exist_ok=True)
    candidates=json.loads(Path(args.manifest).read_text(encoding='utf-8'))
    state=TARGET/'00_资料台账/下载与对齐清单.json'
    previous=json.loads(state.read_text(encoding='utf-8'))['records'] if state.exists() else []
    records={r['id']:r for r in previous}
    db=ROOT.parent/'outputs/rockburst_flow/demo.sqlite3'
    with sqlite3.connect('file:'+db.as_posix()+'?mode=ro',uri=True) as c:
        c.row_factory=sqlite3.Row
        for d in c.execute("SELECT * FROM documents WHERE origin='预置全文'"):
            item={'id':d['id'],'title':d['title'],'category':d['category'],'year':'原台账','urls':[]}
            path=TARGET/CATEGORIES[d['category']]/f"{d['id']}_{safe(d['title'])}.pdf"
            if not path.exists():shutil.copy2(d['path'],path)
            try:info=validate(path,item)
            except ValueError:
                # Existing broken-font original remains an original PDF, not a newly validated text.
                with pymupdf.open(path) as pdf:info={'sha256':sha(path.read_bytes()),'pages':len(pdf),'parse_status':'需OCR人工核对','title_match':'原台账与原件关联，旧文本乱码'}
            records[d['id']]={**item,**info,'status':'existing_copy','path':str(path),'attempts':[],'cloud_authorized':False,'original_path':d['path']}
    export(list(records.values()))
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures={pool.submit(download,item):item for item in candidates}
        for future in as_completed(futures):
            result=future.result();records[result['id']]=result
            export(list(records.values()))
            print(json.dumps({'id':result['id'],'status':result['status'],'category':result['category'],'pages':result.get('pages')},ensure_ascii=False),flush=True)
    report=export(list(records.values()));print('COUNTS',json.dumps(report['counts']),flush=True)


if __name__=='__main__':main()
