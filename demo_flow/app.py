from __future__ import annotations

import hashlib
import csv
import io
import json
import re
import sqlite3
import threading
from typing import Literal
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response, RedirectResponse
from pydantic import BaseModel, Field

from tunnel_qa.data.parsers import parse_document
from tunnel_qa.retrieval.service import tokenize
from demo_flow.conditions import Conditions, compare, extract_facts, parse_conditions

ROOT = Path(__file__).resolve().parent
RUNTIME = ROOT.parent / 'outputs' / 'rockburst_flow'
RUNTIME.mkdir(parents=True, exist_ok=True)
DB = RUNTIME / 'demo.sqlite3'
SOURCE = Path('G:/zhuomian/毕设/铁路轨道/数据收集/岩爆全文问答Demo_20261117/运行数据/rockburst_demo.db')
LOCK = threading.RLock()
CATEGORIES = [
    ('01', '基础概念与综述', '岩爆的定义和主要表现是什么？'),
    ('02', '机理与影响因素', '高地应力和高地温对岩爆有什么影响？'),
    ('03', '判据与分级', '岩爆烈度分级有哪些方法和局限？'),
    ('04', '监测与预警', '微震监测有哪些岩爆前兆信息？'),
    ('05', '防治与处置', '资料记录了哪些岩爆防治措施？'),
    ('06', '工程案例', '桑珠岭隧道与巴玉隧道的条件有什么不同？'),
    ('07', '标准规范', '现有资料是否包含核验过的正式规范全文？'),
]
SOURCE_CATEGORY = {'RB0045': '01', 'RB1449': '02', 'RB0001': '03', 'RB1791': '04', 'RB2355': '05', 'RB1701': '06'}
TERMS = ['岩爆', '高地应力', '高地温', '微震监测', '声发射', '弹性应变能', '能量集中度', '锚杆', '卸压', '支护', '桑珠岭隧道', '巴玉隧道']


def connect():
    c = sqlite3.connect(DB, timeout=20)
    c.row_factory = sqlite3.Row
    return c


def initialize():
    with connect() as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS documents(id TEXT PRIMARY KEY,title TEXT,category TEXT,path TEXT,status TEXT,checksum TEXT UNIQUE,origin TEXT);
        CREATE TABLE IF NOT EXISTS document_topics(document_id TEXT,category TEXT,PRIMARY KEY(document_id,category));
        CREATE TABLE IF NOT EXISTS chunks(id TEXT PRIMARY KEY,document_id TEXT,text TEXT,page INTEGER,location TEXT);
        CREATE TABLE IF NOT EXISTS answers(id INTEGER PRIMARY KEY,question TEXT,payload TEXT,created_at TEXT);
        CREATE TABLE IF NOT EXISTS reviews(id INTEGER PRIMARY KEY,answer_id INTEGER,payload TEXT,created_at TEXT);
        CREATE TABLE IF NOT EXISTS fact_reviews(id INTEGER PRIMARY KEY,fact_id TEXT,fingerprint TEXT,decision TEXT,note TEXT,created_at TEXT);
        CREATE TABLE IF NOT EXISTS case_dossiers(id TEXT,version TEXT,payload TEXT,PRIMARY KEY(id,version));
        CREATE TABLE IF NOT EXISTS case_reviews(id INTEGER PRIMARY KEY,case_id TEXT,version TEXT,decision TEXT,note TEXT,created_at TEXT);
        ''')
        if not c.execute('SELECT count(*) FROM documents').fetchone()[0] and SOURCE.exists():
            src = sqlite3.connect('file:' + SOURCE.as_posix() + '?mode=ro', uri=True)
            src.row_factory = sqlite3.Row
            try:
                for d in src.execute("SELECT * FROM source_documents WHERE status='published' AND security_level IN ('internal','public')"):
                    status = 'needs_review' if d['source_id'] == 'RB1701' else 'available'
                    c.execute('INSERT INTO documents VALUES(?,?,?,?,?,?,?)', (d['source_id'], d['title'], SOURCE_CATEGORY.get(d['source_id'], '01'), d['storage_uri'], status, d['checksum'], '预置全文'))
                    for x in src.execute("SELECT * FROM chunks WHERE document_id=? AND processing_version=? AND security_level IN ('internal','public')", (d['id'], d['processing_version'])):
                        c.execute('INSERT INTO chunks VALUES(?,?,?,?,?)', (x['id'], d['source_id'], x['text'], x['page_number'], x['content_location']))
            finally:
                src.close()

    from demo_flow.import_supplement import ingest
    with connect() as c:
        ingest(c)

initialize()
app = FastAPI(title='岩爆知识与证据 · 流程 Demo')


def all_chunks(category=None):
    with connect() as c:
        query = 'SELECT c.*,d.title,d.category,d.status FROM chunks c JOIN documents d ON d.id=c.document_id'
        if category == '06':
            query += " WHERE d.category='06' OR d.id='RB1449' OR EXISTS(SELECT 1 FROM document_topics t WHERE t.document_id=d.id AND t.category='06')"
            params = ()
        else:
            query += ' WHERE (d.category=? OR EXISTS(SELECT 1 FROM document_topics t WHERE t.document_id=d.id AND t.category=?))' if category else ''
            params = (category,category) if category else ()
        rows = c.execute(query, params).fetchall()
        return [dict(x) for x in rows if x['status']!='deleted']


def usable(text):
    # Reference lists can carry deceptively relevant paper titles.
    refs = len(re.findall(r'\[\d+\].{0,120}(?:\[J\]|\[M\]|\[C\]|Journal|[（(]in Chinese)', text, re.I))
    return refs < 2 and not re.match(r'^\s*(参考文献|references)', text, re.I) and not re.search(r'您可能感兴趣|您可能感兴趣的其他文章|Articles you may be interested',text,re.I)


def hit_view(x):
    return {**x, 'original_url': f"/api/documents/{x['document_id']}/original#page={x['page'] or 1}"}


@app.get('/')
def home():
    from demo_flow.auth import ACTOR,ROLE_HOMES
    actor=ACTOR.get()
    return RedirectResponse(ROLE_HOMES[actor['role']],status_code=303) if actor else RedirectResponse('/login',status_code=303)


@app.get('/app.js')
def javascript():
    return FileResponse(ROOT / 'app.js', media_type='application/javascript')


@app.get('/conditions.js')
def condition_javascript():
    return FileResponse(ROOT / 'conditions.js', media_type='application/javascript')


@app.get('/case-dossiers.js')
def case_javascript():
    return FileResponse(ROOT / 'case_dossiers.js', media_type='application/javascript')


@app.get('/preparation/{filename}')
def preparation_file(filename: str):
    directory = RUNTIME.parent / 'rockburst_preparation'
    path = (directory / filename).resolve()
    if path.parent != directory.resolve() or path.suffix not in {'.html','.json','.png','.txt'} or not path.is_file():
        raise HTTPException(404,'准备报告不存在')
    return FileResponse(path)


@app.get('/api/catalog')
def catalog():
    with connect() as c:
        docs = [dict(x) for x in c.execute("SELECT id,title,category,status,origin FROM documents WHERE status!='deleted'")]
        metadata={x['document_id']:json.loads(x['payload']) for x in c.execute('SELECT * FROM document_metadata')}
        for doc in docs:
            doc['metadata']=metadata.get(doc['id'],{})
            doc['secondary_categories']=[x[0] for x in c.execute('SELECT category FROM document_topics WHERE document_id=? ORDER BY category',(doc['id'],))]
        counts = {k: sum(d['category'] == k for d in docs) for k, _, _ in CATEGORIES}
        from demo_flow.bailian import readiness
        from demo_flow.auth import ACTOR
        actor=ACTOR.get();where=' WHERE owner_id=?' if actor and actor['role']=='reader' else '';params=(actor['id'],) if where else ()
        return {'cloud':readiness(), 'categories': [dict(id=k, name=n, question=q, count=counts[k]) for k, n, q in CATEGORIES], 'documents': docs,
                'stats': dict(documents=len(docs), chunks=c.execute('SELECT count(*) FROM chunks').fetchone()[0], answers=c.execute('SELECT count(*) FROM answers'+where,params).fetchone()[0], reviews=c.execute('SELECT count(*) FROM '+('user_feedback' if actor and actor['role']=='reader' else 'reviews')+where,params).fetchone()[0]),
                'mode': '本地原文摘录 · 不调用外部模型'}


@app.get('/api/documents/{document_id}')
def document(document_id: str,chunk_id: str | None = None):
    rows = [hit_view(x) for x in all_chunks() if x['document_id'] == document_id]
    if chunk_id:
        rows=[r for r in rows if r['id']==chunk_id]
        if not rows:
            with connect() as c:
                exists=c.execute("SELECT 1 FROM sqlite_master WHERE name='chunk_archive'").fetchone()
                archived=c.execute('SELECT a.*,d.title,d.category,d.status FROM chunk_archive a JOIN documents d ON d.id=a.document_id WHERE a.id=? AND a.document_id=?',(chunk_id,document_id)).fetchone() if exists else None
                if archived and archived['status']!='deleted':rows=[hit_view(dict(archived))]
    with connect() as c:
        doc=c.execute('SELECT * FROM documents WHERE id=?',(document_id,)).fetchone()
    if not doc:
        raise HTTPException(404, '资料不存在')
    return {'chunks': rows, 'document':dict(doc)}


@app.get('/api/documents/{document_id}/original')
def original(document_id: str):
    with connect() as c:
        d = c.execute('SELECT * FROM documents WHERE id=?', (document_id,)).fetchone()
    if d and d['status']=='deleted':
        raise HTTPException(410,'来源资料已删除，历史回答仅保留快照')
    if not d or not Path(d['path']).is_file():
        raise HTTPException(404, '原件不存在')
    path = Path(d['path']).resolve()
    from demo_flow.import_supplement import CORPUS
    allowed = [RUNTIME.resolve(), (SOURCE.parent / 'storage').resolve(), CORPUS.resolve()]
    if not any(path.is_relative_to(root) for root in allowed):
        raise HTTPException(403, '非受管原件')
    return FileResponse(path, content_disposition_type='inline')


@app.post('/api/upload')
async def upload(file: UploadFile = File(...), category: str = Form(...), secondary_categories: list[str] = Form(default=[])):
    if category not in {x[0] for x in CATEGORIES}:
        raise HTTPException(422, '请选择有效的资料主类别')
    if any(tag not in {x[0] for x in CATEGORIES} for tag in secondary_categories) or category in secondary_categories:
        raise HTTPException(422,'副类别必须有效，且不能与主类别重复')
    secondary_categories=sorted(set(secondary_categories))
    content = await file.read(20 * 1024 * 1024 + 1)
    if not content or len(content) > 20 * 1024 * 1024:
        raise HTTPException(400, '请选择不超过20MB的非空文件')
    checksum = hashlib.sha256(content).hexdigest()
    with LOCK, connect() as c:
        old = c.execute('SELECT id FROM documents WHERE checksum=?', (checksum,)).fetchone()
        if old:
            return {'id': old['id'], 'duplicate': True, 'steps': ['文件已存在，沿用原记录']}
        try:
            text, _ = parse_document(file.filename or '', content)
        except Exception:
            raise HTTPException(400, '解析失败：检查格式或文件内容；支持PDF、DOCX、XLSX、CSV、TXT、MD、HTML、JSON')
        if len(re.findall(r'[\u4e00-\u9fffA-Za-z]', text)) < 30:
            raise HTTPException(400, '可用正文过少，扫描件请先OCR并核对')
        if category == '07':
            status = 'needs_review'
        else:
            status = 'available'
        sid = 'UP' + checksum[:12]
        path = RUNTIME / (sid + Path(file.filename or '').suffix.lower())
        path.write_bytes(content)
        c.execute('INSERT INTO documents VALUES(?,?,?,?,?,?,?)', (sid, Path(file.filename or '').name, category, str(path), status, checksum, '用户上传（来源待核验）'))
        c.executemany('INSERT INTO document_topics VALUES(?,?)',[(sid,tag) for tag in secondary_categories])
        from demo_flow.paragraph_chunking import records
        parts=records(sid,file.filename or '',content)
        c.executemany('INSERT INTO chunks VALUES(?,?,?,?,?)',parts)
        ordinal=len(parts)
    return {'id': sid, 'status': status, 'steps': ['文件保存', '正文解析', f'生成{ordinal}个知识块', '可检索；知识事实与资料来源待复核']}


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    category: str | None = None
    conditions: Conditions = Field(default_factory=Conditions)
    mode: Literal['local','cloud'] = 'local'


def retrieve(question, category=None):
    terms = set(tokenize(question))
    bilingual={'岩爆':'rockburst','定义':'definition','机理':'mechanism','应力':'stress','地温':'temperature','分级':'classification intensity','判据':'criterion criteria','微震':'microseismic','监测':'monitoring','前兆':'precursor precursors','预警':'warning','支护':'support','防治':'prevention control','卸压':'relief','案例':'case','锦屏':'jinping','秦岭':'qinling'}
    for chinese,english in bilingual.items():
        if chinese in question: terms.update(tokenize(english))
    rows = []
    for x in all_chunks(category):
        if x['status'] != 'available' or not usable(x['text']):
            continue
        tokens = set(tokenize(x['text']))
        overlap = terms & tokens
        meaningful = {t for t in overlap if len(t) >= 2 and t not in {'岩爆', '什么', '哪些', '如何', '资料', '主要', '是否', '方法', '采用', '有哪些', '是什么', 'rockburst'}}
        if not meaningful:
            continue
        score = sum(2 if len(t) > 2 else 1 for t in meaningful) / (1 + len(x['text']) / 1200)
        if '定义' in question:
            score += 20 if '岩爆的定义' in x['text'] or '岩爆是高地应力' in x['text'] else 0
            if '震级相对强弱的定义' in x['text']:
                score -= 15
        sentences = list(re.finditer(r'[^。！？\n]+[。！？]?', x['text']))
        best = max(sentences, key=lambda s: len(set(tokenize(s.group())) & terms)) if sentences else None
        quote = x['text'][best.start():min(len(x['text']), best.end(), best.start() + 650)] if best else x['text'][:650]
        x.update(score=round(score, 3), quote=quote)
        rows.append(hit_view(x))
    return sorted(rows, key=lambda x: (-x['score'], x['id']))[:5]


@app.post('/api/ask')
def ask(payload: Question):
    question = payload.question.strip()
    if not question:
        raise HTTPException(422, '问题不能为空')
    if payload.category and payload.category not in {x[0] for x in CATEGORIES}:
        raise HTTPException(422, '分类无效')
    hits = retrieve(question, payload.category)
    cloud_trace = {}
    cloud_warning = None
    if payload.mode == 'cloud' and payload.category != '07':
        from demo_flow import bailian
        try:
            if not bailian.readiness()['ready']:
                raise bailian.CloudError('云端索引尚未准备成功')
            visible = [hit_view(x) for x in cloud_compatible_chunks(payload.category) if x['status']=='available' and usable(x['text'])]
            authorized = bailian.authorized_chunks(visible)
            allowed_ids = {h['id'] for h in authorized}
            hits, cloud_trace = bailian.retrieve(question, authorized, [h for h in hits if h['id'] in allowed_ids])
        except bailian.CloudError as exc:
            cloud_warning = str(exc)
    conditions, provenance = parse_conditions(question, payload.conditions)
    ranked_cases = match_cases(conditions)['items'] if any(getattr(conditions,k) is not None for k in ['max_depth_m','method','lithology','stress_mpa']) and payload.category in (None, '02', '05', '06') else []
    selected_case = ranked_cases[0] if ranked_cases else None
    # Preserve category scope. Case evidence can supplement text retrieval only inside the same visible scope.
    if selected_case and selected_case['coverage'] > 0:
        visible = {x['id'] for x in all_chunks(payload.category)}
        supplements = [h for h in selected_case['evidence'].values() if h['id'] in visible]
        for h in reversed(supplements):
            h = {**h, 'quote': h['text'][:650], 'retrieval_reason': '条件案例通道：工程最大埋深／记录区段施工方法'}
            hits = [h] + [x for x in hits if x['id'] != h['id']]
        hits = hits[:5]
    gaps = []
    status = 'evidence_found' if hits else 'insufficient'
    if any(w in question for w in ['当前工程', '我这个工程', '我们工程', '现场应该']):
        gaps = [name for field,name in [('lithology','当前工程岩性'),('stress_mpa','当前工程应力')] if getattr(conditions,field) is None]
        gaps += ['施工阶段、现场监测及既有支护情况；当前历史案例的措施效果尚未核对']
        status = 'clarification_required'
    if selected_case:
        gaps += [f"案例缺少条件：{item['field']}" for item in selected_case['details'] if item['status'] in ('unknown','incomparable')]
    if payload.category == '07':
        hits = []
        status = 'insufficient'
        gaps = ['正式规范身份、版本和有效性尚未人工核验；论文转述不等于规范原件']
    response = {'question': question, 'category': payload.category, 'status': status, 'evidence': hits,
                'conclusion': '以下是检索到的原文摘录，请结合完整段落核对。' if hits else '当前查询范围内没有足够的可用证据。',
                'conditions': ['仅限所引资料及其工程背景；片段中的数值不自动转换为通用阈值。'],
                'gaps': gaps, 'conflict_status': '未自动判定：请复核不同来源的条件和结论', 'mode': '原文摘录，未运行生成模型'}
    response.update(parsed_conditions=conditions.model_dump(), condition_provenance=provenance, case_matches=ranked_cases,
                    answer_points=[{'text': h.get('quote', h['text'][:650]), 'evidence_id': h['id'], 'source_id': h['document_id']} for h in hits[:3]],
                    workflow=['问题与条件解析','文本召回','条件案例匹配' if ranked_cases else '无可用案例条件','证据与缺口检查','连续原文要点','保存溯源快照'])
    response['evidence_snapshot'] = [{'chunk_id': h['id'], 'source_id': h['document_id'], 'page': h['page'],
                                      'text_sha256': hashlib.sha256(h['text'].encode('utf-8')).hexdigest()} for h in hits]
    if selected_case and selected_case.get('review_status')!='accepted':
        response['conditions'].append('匹配案例尚未经审核保留，仅作为待核查参考，不视为已验证工程建议。')
    hit_ids = {h['id'] for h in hits}
    response['reviewed_facts'] = [f for f in facts()['items'] if f['review_status'] == 'accepted' and f['evidence_id'] in hit_ids]
    response['cloud_trace'] = cloud_trace
    response['requested_mode'] = payload.mode
    if payload.mode == 'cloud' and hits and not cloud_warning and status == 'evidence_found':
        from demo_flow import bailian
        try:
            safe_hits=bailian.authorized_chunks(hits)
            if len(safe_hits)!=len(hits):
                raise bailian.CloudError('引用包含未授权外发内容，保留本地摘录')
            generated,usage=bailian.chat(question+'\n已知条件：'+json.dumps(conditions.model_dump(),ensure_ascii=False),safe_hits)
            response['answer_points']=[{**p,'evidence_id':p['evidence_ids'][0],
                'source_id':next(h['document_id'] for h in hits if h['id']==p['evidence_ids'][0])} for p in generated['answer_points']]
            response['conditions']+=generated['conditions']
            response['conditions'].append('生成回答只反映所引文献的报告；定义分界、时间范围、数值及监测判据不视为统一工程标准。')
            if any(h['document_id']=='RB1791' for h in hits):
                response['conditions'].append('RB1791以锦屏二级水电站隧洞为研究对象，监测指标及判据须结合该文工程背景理解，不直接用于当前工程预警。')
            response['gaps']+=generated['gaps']
            response['mode']='百炼生成式RAG · '+bailian.CHAT
            response['conclusion']='以下为模型依据所列证据生成的回答，引用ID已校验，语义支持仍需复核。'
            response['cloud_trace']['generation_usage']=usage
            response['workflow'].insert(-1,'百炼模型生成与引用ID检查')
        except bailian.CloudError as exc:
            cloud_warning=str(exc)
    if cloud_warning:
        response['cloud_warning']=cloud_warning
        response['mode']='云端调用未完成，已降级本地原文摘录'
    with LOCK, connect() as c:
        cursor = c.execute('INSERT INTO answers(question,payload,created_at) VALUES(?,?,?)', (question, json.dumps(response, ensure_ascii=False), datetime.now(timezone.utc).isoformat()))
        response['answer_id'] = cursor.lastrowid
        from demo_flow.auth import ACTOR
        actor=ACTOR.get()
        if actor:c.execute('UPDATE answers SET owner_id=? WHERE id=?',(actor['id'],cursor.lastrowid))
    return response


@app.get('/api/knowledge')
def knowledge(category: str | None = None):
    rows = [x for x in all_chunks(category) if x['status'] == 'available' and usable(x['text'])]
    nodes = []
    edges = []
    for term in TERMS:
        matches = [hit_view(x) for x in rows if term in x['text']]
        if matches:
            nodes.append({'id': term, 'count': len(matches), 'evidence': matches[:3]})
    for i, a in enumerate(nodes):
        for b in nodes[i + 1:]:
            together = next((x for x in rows if any(a['id'] in s and b['id'] in s for s in re.split(r'[。！？]', x['text']))), None)
            if together:
                edges.append({'source': a['id'], 'target': b['id'], 'relation': '同句提及', 'evidence': hit_view(together)})
    return {'nodes': nodes, 'edges': edges, 'notice': '同句提及仅用于发现原文联系，不代表因果或适用关系。'}


@app.get('/api/cases')
def cases(project: str = '', min_depth: float | None = None, max_depth: float | None = None, method: str = ''):
    records = []
    for name in ['桑珠岭隧道', '巴玉隧道']:
        evidence = next((x for x in all_chunks() if x['document_id'] == 'RB1449' and name in re.sub(r'\s+','',x['text']) and x['status']=='available'), None)
        if evidence:
            depth_evidence = next((x for x in all_chunks() if x['document_id'] == 'RB1449' and '桑珠岭隧道全长16.449' in re.sub(r'\s+','',x['text']) and '2080' in re.sub(r'\s+','',x['text'])), None)
            method_evidence = next((x for x in all_chunks() if x['document_id'] == 'RB1449' and '均采用钻爆法开挖施工' in re.sub(r'\s+','',x['text'])), None)
            depth = (1500 if name == '桑珠岭隧道' else 2080) if depth_evidence else None
            records.append({'id': name, 'project': name, 'kind': '工程背景记录（非单次事件）', 'lithology': None, 'depth': depth, 'stress': None,
                            'method': '钻爆法' if method_evidence else None,
                            'method_scope': '文献第4节列明的岩爆跟踪记录区段，不扩展为全隧道',
                            'measures': '记录区段采用锚喷支护；具体参数请看原文' if method_evidence else None, 'effect': None,
                            'status': '助手原文初核，待领域复核', 'evidence': hit_view(evidence),
                            'field_evidence': {k: hit_view(v) for k,v in [('depth', depth_evidence), ('method', method_evidence)] if v},
                            'missing': ['岩性和应力尚未逐字段核对', '未建立措施与效果的可比评价记录']})
    filtered = [x for x in records if project in x['project'] and (min_depth is None or x['depth'] is not None and x['depth'] >= min_depth)
                and (max_depth is None or x['depth'] is not None and x['depth'] <= max_depth) and (not method or method == x['method'])]
    return {'items': filtered, 'notice': '埋深为文献报告的工程最大埋深，并非某次岩爆事件深度；空字段不参加数值比较。'}


@app.get('/api/case-records')
def case_records(project: str = '', has_observed_effect: bool = False):
    from demo_flow.case_dossiers import build
    from demo_flow.management import templates
    result=build(all_chunks(),templates(DB))
    with connect() as c:
        reviews={(x['case_id'],x['version']):dict(x) for x in c.execute('SELECT * FROM case_reviews ORDER BY id')}
    for record in result['items']:
        review=reviews.get((record['id'],record['version']))
        record['review_status']=review['decision'] if review and record['evidence_valid'] else 'pending'
    result['items']=[r for r in result['items'] if project in r['name'] and (not has_observed_effect or r['fields']['effect']['value'] is not None)]
    return result


@app.get('/api/case-records/{case_id}')
def case_record(case_id: str):
    record=next((x for x in case_records()['items'] if x['id']==case_id),None)
    if not record:raise HTTPException(404,'案例不存在')
    return record


class CaseReview(BaseModel):
    version: str
    decision: Literal['accepted','rejected','pending']
    note: str = Field(default='',max_length=2000)


@app.post('/api/case-records/{case_id}/review')
def case_record_review(case_id: str,payload: CaseReview):
    record=case_record(case_id)
    if payload.version!=record['version'] or not record['evidence_valid']:
        raise HTTPException(409,'案例证据版本变化或字段证据无效，请重新核对')
    with LOCK,connect() as c:
        cursor=c.execute('INSERT INTO case_reviews(case_id,version,decision,note,created_at) VALUES(?,?,?,?,?)',
                  (case_id,payload.version,payload.decision,payload.note,datetime.now(timezone.utc).isoformat()))
        from demo_flow.auth import ACTOR
        actor=ACTOR.get()
        if actor:c.execute('UPDATE case_reviews SET reviewer_id=? WHERE id=?',(actor['id'],cursor.lastrowid))
    return {'saved':True,'decision':payload.decision,'note':'仅记录此版本的审核意见，不把缺失效果补为有效'}


@app.get('/api/case-acquisition')
def case_acquisition():
    return json.loads((ROOT/'case_acquisition.json').read_text(encoding='utf-8'))


@app.post('/api/cases/match')
def match_cases(payload: Conditions):
    from demo_flow.case_matching import match
    return match(case_records()['items'],payload,all_chunks())


@app.get('/api/facts')
def facts():
    candidates = extract_facts([x for x in all_chunks() if x['status'] == 'available' and usable(x['text'])])
    with connect() as c:
        reviews = {x['fact_id']: dict(x) for x in c.execute('SELECT * FROM fact_reviews ORDER BY id')}
    for fact in candidates:
        review = reviews.get(fact['id'])
        fact['review_status'] = review['decision'] if review and review['fingerprint'] == fact['fingerprint'] else 'pending'
        fact['original_url'] = f"/api/documents/{fact['source_id']}/original#page={fact['page'] or 1}"
    return {'items': candidates, 'notice': '候选保留条件与原文，人工通过表示保留该原文陈述，不证明工程效果。'}


class FactReview(BaseModel):
    fingerprint: str
    decision: str
    note: str = Field(default='', max_length=2000)


@app.post('/api/facts/{fact_id}/review')
def fact_review(fact_id: str, payload: FactReview):
    fact = next((x for x in facts()['items'] if x['id'] == fact_id), None)
    if not fact:
        raise HTTPException(404, '候选不存在')
    if fact['fingerprint'] != payload.fingerprint:
        raise HTTPException(409, '证据版本变化，请重新查看')
    if payload.decision not in {'accepted','rejected','pending'}:
        raise HTTPException(422, '审核状态无效')
    with LOCK, connect() as c:
        cursor=c.execute('INSERT INTO fact_reviews(fact_id,fingerprint,decision,note,created_at) VALUES(?,?,?,?,?)',
                  (fact_id,payload.fingerprint,payload.decision,payload.note,datetime.now(timezone.utc).isoformat()))
        from demo_flow.auth import ACTOR
        actor=ACTOR.get()
        if actor:c.execute('UPDATE fact_reviews SET reviewer_id=? WHERE id=?',(actor['id'],cursor.lastrowid))
    return {'saved': True, 'decision': payload.decision}


class Review(BaseModel):
    answer_id: int
    relevance: str
    support: str
    note: str = Field(default='', max_length=2000)


@app.get('/api/answers')
def answers():
    with connect() as c:
        from demo_flow.auth import ACTOR
        actor=ACTOR.get();where=' WHERE owner_id=?' if actor and actor['role']=='reader' else '';params=(actor['id'],) if where else ()
        return {'items': [{'id': x['id'], **json.loads(x['payload'])} for x in c.execute('SELECT * FROM answers'+where+' ORDER BY id DESC LIMIT 100',params)]}


@app.post('/api/reviews')
def review(payload: Review):
    if payload.relevance not in {'相关', '部分相关', '不相关', '待确认'} or payload.support not in {'支持', '部分支持', '不支持', '待确认'}:
        raise HTTPException(422, '核对标签无效')
    with LOCK, connect() as c:
        if not c.execute('SELECT id FROM answers WHERE id=?', (payload.answer_id,)).fetchone():
            raise HTTPException(404, '问答记录不存在')
        from demo_flow.auth import ACTOR
        actor=ACTOR.get()
        if actor and actor['role']=='reader' and not c.execute('SELECT 1 FROM answers WHERE id=? AND owner_id=?',(payload.answer_id,actor['id'])).fetchone():
            raise HTTPException(403,'只能复核自己的问答记录')
        cursor = c.execute('INSERT INTO reviews(answer_id,payload,created_at) VALUES(?,?,?)', (payload.answer_id, payload.model_dump_json(), datetime.now(timezone.utc).isoformat()))
        if actor:c.execute('UPDATE reviews SET owner_id=? WHERE id=?',(actor['id'],cursor.lastrowid))
    return {'saved': True, 'review_id': cursor.lastrowid}


@app.get('/api/reviews')
def reviews():
    with connect() as c:
        from demo_flow.auth import ACTOR
        actor=ACTOR.get();where=' WHERE owner_id=?' if actor and actor['role']=='reader' else '';params=(actor['id'],) if where else ()
        return {'items': [dict(x) for x in c.execute('SELECT * FROM reviews'+where+' ORDER BY id DESC',params)]}


@app.get('/api/reviews/export')
def export_reviews():
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['记录ID','问答ID','证据相关性','支持程度','说明','时间'])
    for item in reviews()['items']:
        data = json.loads(item['payload'])
        cells = [item['id'],item['answer_id'],data['relevance'],data['support'],data['note'],item['created_at']]
        writer.writerow(["'" + v if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@')) else v for v in cells])
    return Response(content=('\ufeff' + output.getvalue()).encode('utf-8'), media_type='text/csv; charset=utf-8',
                    headers={'Content-Disposition': 'attachment; filename="rockburst-reviews.csv"'})


# Preserve dossier versions independently of mutable live evidence.
from demo_flow.case_dossiers import persist as persist_case_dossiers
persist_case_dossiers(DB,all_chunks())


@app.get('/corpus.js')
def corpus_script():
    return FileResponse(ROOT/'corpus.js',media_type='application/javascript')


@app.get('/api/ontology')
def ontology_schema():
    from demo_flow.ontology import schema
    return schema()


@app.get('/api/ontology/graph')
def ontology_graph():
    from demo_flow.ontology import persist
    return persist(DB,all_chunks())


@app.get('/api/ontology/export')
def ontology_export():
    data={'schema':ontology_schema(),'graph':ontology_graph()}
    return Response(json.dumps(data,ensure_ascii=False,indent=2),media_type='application/json',headers={'Content-Disposition':'attachment; filename="rockburst-ontology-v0.1.json"'})


@app.get('/ontology.js')
def ontology_script():
    return FileResponse(ROOT/'ontology.js',media_type='application/javascript')


@app.get('/api/ontology/export.ttl')
def ontology_turtle():
    from demo_flow.ontology import turtle
    return Response(turtle(ontology_graph()),media_type='text/turtle',headers={'Content-Disposition':'attachment; filename="rockburst-ontology-v0.1.ttl"'})


@app.get('/workbench.js')
def workbench_script():
    return FileResponse(ROOT/'workbench.js',media_type='application/javascript')


@app.get('/workbench.css')
def workbench_style():
    return FileResponse(ROOT/'workbench.css',media_type='text/css')


@app.post('/api/upload/suggest-category')
async def suggest_upload_category(file: UploadFile = File(...)):
    content=await file.read(20*1024*1024+1)
    if not content or len(content)>20*1024*1024:
        raise HTTPException(400,'请选择不超过20MB的非空文件')
    try:
        text,_=parse_document(file.filename or '',content)
    except Exception:
        raise HTTPException(400,'无法解析该文件，请手动选择类别或检查格式')
    rules={
        '01':['综述','研究进展','review','overview','定义'],
        '02':['机理','影响因素','mechanism','mechanisms','influencing factors'],
        '03':['判据','分级','criterion','criteria','classification','prediction model'],
        '04':['微震','预警','监测','microseismic','monitoring','early warning'],
        '05':['防治','处置','卸压','支护','prevention','control','pressure relief'],
        '06':['案例','工程实践','case study','field study','工程实例'],
        '07':['规范','规程','技术指南','technical guideline','specification','standard']}
    import unicodedata
    title=unicodedata.normalize('NFKC',Path(file.filename or '').stem).lower()
    body=unicodedata.normalize('NFKC',text[:18000]).lower()
    candidates=[]
    for key,words in rules.items():
        title_hits=[w for w in words if w in title]
        body_hits=[w for w in words if w in body]
        score=4*len(title_hits)+len(body_hits)
        if score:
            candidates.append({'id':key,'name':next(n for k,n,_ in CATEGORIES if k==key),'score':score,'title_hits':title_hits,'body_hits':body_hits})
    candidates.sort(key=lambda x:(-x['score'],x['id']))
    ambiguous=len(candidates)>1 and candidates[0]['score']==candidates[1]['score']
    return {'suggestion':candidates[0]['id'] if candidates and not ambiguous else None,'secondary_suggestions':[x['id'] for x in candidates[1:4]] if candidates and not ambiguous else [],'candidates':candidates[:4],
            'needs_confirmation':True,'text_available':len(text.strip())>=30,'method':'本地关键词规则；文件名权重4，正文权重1，不是模型置信概率',
            'notice':'结果仅供参考，请确认主类别；并列或未命中时请手动选择。此操作不保存文件、不入库、不调用云端。'}


from demo_flow.management import install as install_management
install_management(app,connect,all_chunks,CATEGORIES)

@app.get('/management.js')
def management_script():
    return FileResponse(ROOT/'management.js',media_type='application/javascript')


@app.get('/api/library-search')
def library_search(q:str='',scope:Literal['all','title','body']='all'):
    import unicodedata
    q=unicodedata.normalize('NFKC',q).strip()
    if len(q)>300:raise HTTPException(422,'关键词请限制在300字符内')
    terms=list(dict.fromkeys(q.lower().split()))
    docs=catalog()['documents']; grouped={}
    if scope!='title' and terms:
        for row in all_chunks():
            if row['status']=='available':grouped.setdefault(row['document_id'],[]).append(row)
    items=[]
    for doc in docs:
        title=unicodedata.normalize('NFKC',doc['title']+' '+doc['id']).lower()
        title_hits=[t for t in terms if t in title] if scope!='body' else []
        body_hits=set();snippets=[]
        for row in grouped.get(doc['id'],[]):
            text=unicodedata.normalize('NFKC',row['text']).lower();hits=[t for t in terms if t in text]
            if hits:
                body_hits.update(hits)
                start=max(0,min(text.find(t) for t in hits)-65)
                snippets.append({'chunk_id':row['id'],'page':row['page'],'text':row['text'][start:start+240],'terms':hits,'original_url':hit_view(row)['original_url']})
        matched=set(title_hits)|body_hits
        if all(t in matched for t in terms):
            snippets.sort(key=lambda x:-len(x['terms']))
            items.append({'id':doc['id'],'title_hits':title_hits,'body_hits':sorted(body_hits),'snippets':snippets[:2],'score':len(title_hits)*3+len(body_hits)})
    items.sort(key=lambda x:(-x['score'],x['id']))
    return {'items':items,'total':len(items),'terms':terms,'scope':scope,'notice':'本地字面关键词匹配；空格分隔多个词，要求全部命中同一份资料。全文仅搜索可用正文，扫描件与乱码内容不参与；不调用云端。'}


def cloud_compatible_chunks(category=None):
    # Keep the authorized old five-paper index usable without external re-indexing.
    with connect() as c:
        exists=c.execute("SELECT 1 FROM sqlite_master WHERE name='chunk_archive'").fetchone()
        if not exists:return all_chunks(category)
        rows=[dict(x) for x in c.execute("SELECT a.*,d.title,d.category,d.status FROM chunk_archive a JOIN documents d ON d.id=a.document_id WHERE d.status='available'")]
        if category:rows=[x for x in rows if x['category']==category or category=='06' and x['document_id']=='RB1449' or c.execute('SELECT 1 FROM document_topics WHERE document_id=? AND category=?',(x['document_id'],category)).fetchone()]
        return rows


@app.get('/case-workbench.js')
def case_workbench_script():
    return FileResponse(ROOT/'case_workbench.js',media_type='application/javascript')


@app.get('/components.js')
def component_script():
    return FileResponse(ROOT/'components.js',media_type='application/javascript')


from demo_flow.admin import router as processing_router
app.include_router(processing_router)


@app.get('/case-matching-ui.js')
def case_matching_ui_script():
    return FileResponse(ROOT/'case_matching_ui.js',media_type='application/javascript')


from demo_flow.auth import install as install_auth
install_auth(app,connect)
