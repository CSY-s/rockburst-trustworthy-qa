"""Exercise the running demo, save a reproducible local report."""
import json
from pathlib import Path
import httpx

BASE = 'http://127.0.0.1:8770'


def main():
    results = []
    with httpx.Client(base_url=BASE, timeout=30, trust_env=False) as c:
        def check(name, condition, detail=None):
            results.append({'name': name, 'passed': bool(condition), 'detail': detail})

        check('首页可访问', c.get('/').status_code == 200)
        catalog = c.get('/api/catalog').raise_for_status().json()
        check('七个主题入口', len(catalog['categories']) == 7)
        for cat in catalog['categories']:
            data = c.post('/api/ask', json={'question': cat['question'], 'category': cat['id']}).raise_for_status().json()
            wanted = 'insufficient' if cat['id'] == '07' else 'evidence_found'
            check(cat['name'] + '示例', data['status'] == wanted, {'status': data['status'], 'sources': [x['document_id'] for x in data['evidence']], 'answer_id': data['answer_id']})
            for h in data['evidence']:
                check('原文引用存在:' + h['id'], bool(h['quote']) and h['quote'] in h['text'], None)
        answer = c.post('/api/ask', json={'question': '岩爆的定义和主要表现是什么？', 'category': '01'}).raise_for_status().json()
        check('定义问题首条为定义正文', '岩爆是高地应力' in answer['evidence'][0]['text'])
        check('原PDF可打开', c.get(answer['evidence'][0]['original_url'].split('#')[0]).status_code == 200)
        unknown = c.post('/api/ask', json={'question': '火星基地的香蕉种植记录', 'category': '01'}).raise_for_status().json()
        check('无关问题证据不足', unknown['status'] == 'insufficient')
        clarify = c.post('/api/ask', json={'question': '当前工程应该采用什么岩爆支护措施？'}).raise_for_status().json()
        check('当前工程问题提示补条件', clarify['status'] == 'clarification_required' and bool(clarify['gaps']))
        cases = c.get('/api/cases').raise_for_status().json()
        check('两个工程案例线索', len(cases['items']) == 2)
        check('最大埋深字段及来源', sorted(x['depth'] for x in cases['items']) == [1500, 2080] and all('depth' in x['field_evidence'] for x in cases['items']))
        check('埋深筛选', len(c.get('/api/cases', params={'min_depth': 1800}).json()['items']) == 1)
        check('工程筛选', len(c.get('/api/cases', params={'project': '巴玉'}).json()['items']) == 1)
        graph = c.get('/api/knowledge').raise_for_status().json()
        check('知识联系与证据', len(graph['nodes']) > 0 and len(graph['edges']) > 0)
        review = c.post('/api/reviews', json={'answer_id': answer['answer_id'], 'relevance': '待确认', 'support': '待确认', 'note': '自动流程验证记录；未进行专家语义判定。'}).raise_for_status().json()
        check('反馈持久化', any(x['id'] == review['review_id'] for x in c.get('/api/reviews').json()['items']))
        bad = c.post('/api/upload', files={'file': ('bad.exe', b'not an accepted document')}, data={'category': '01'})
        check('拒绝不支持的文件格式', bad.status_code == 400)
        # Valid upload is explicitly synthetic, removed after checking to avoid polluting the demo corpus.
        text = '【合成流程测试，不是工程证据】用于验证岩爆资料文件上传、解析、知识块保存和原文读取流程。不得用于科研结论。'
        uploaded = c.post('/api/upload', files={'file': ('合成上传检查.txt', text.encode('utf-8'))}, data={'category': '01'}).raise_for_status().json()
        sid = uploaded['id']
        doc = c.get('/api/documents/' + sid).raise_for_status().json()
        check('上传解析并可读取', text in doc['chunks'][0]['text'])
        dup = c.post('/api/upload', files={'file': ('同内容.txt', text.encode('utf-8'))}, data={'category': '01'}).raise_for_status().json()
        check('重复上传幂等', dup.get('duplicate') is True and dup['id'] == sid)
        from demo_flow.app import connect, RUNTIME
        with connect() as db:
            row = db.execute('SELECT path FROM documents WHERE id=?', (sid,)).fetchone()
            db.execute('DELETE FROM chunks WHERE document_id=?', (sid,))
            db.execute('DELETE FROM documents WHERE id=?', (sid,))
            if row:
                path = Path(row['path']).resolve()
                if path.is_relative_to(RUNTIME.resolve()):
                    path.unlink(missing_ok=True)

    report = {'scope': '功能与原文定位检查；不代表领域准确率', 'passed': sum(x['passed'] for x in results), 'failed': sum(not x['passed'] for x in results), 'checks': results}
    target = Path('outputs/rockburst_flow/verification.json')
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report['failed']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
