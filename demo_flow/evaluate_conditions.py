"""Run a frozen set of condition-workflow development cases against localhost."""
import json
from pathlib import Path

import httpx


def main():
    config = json.loads(Path(__file__).with_name('condition_eval_cases.json').read_text(encoding='utf-8'))
    results = []
    with httpx.Client(base_url='http://127.0.0.1:8770', timeout=30, trust_env=False) as client:
        for item in config['items']:
            checks = []
            actual = None
            if 'question' not in item:
                actual = client.post('/api/cases/match', json=item['conditions']).raise_for_status().json()
                best = actual['items'][0]
                if 'first' in item:
                    checks.append(best['project'] == item['first'])
                if 'coverage' in item:
                    checks.append(best['coverage'] == item['coverage'])
                if item.get('zero_score'):
                    checks.append(all(x['score'] == 0 for x in actual['items']))
                for state in ['unknown','different']:
                    if state in item:
                        checks.append(any(x['field'] == item[state] and x['status'] == state for x in best['details']))
            else:
                actual = client.post('/api/ask', json={k:v for k,v in item.items() if k in {'question','category','conditions'}}).raise_for_status().json()
                if 'parsed_depth' in item:
                    checks.append(actual['parsed_conditions']['max_depth_m'] == item['parsed_depth'])
                if 'status' in item:
                    checks.append(actual['status'] == item['status'])
                if 'no_gap_prefix' in item:
                    checks.append(not any(x.startswith(item['no_gap_prefix']) for x in actual['gaps']))
                checks.append(all(p['text'] in next(h['text'] for h in actual['evidence'] if h['id'] == p['evidence_id']) for p in actual['answer_points']))
            results.append({'id':item['id'],'passed':bool(checks) and all(checks),'actual':actual})
        facts = client.get('/api/facts').raise_for_status().json()['items']
        assert facts, '预置来源应产生限定陈述候选'
        fact = facts[0]
        wrong = client.post('/api/facts/'+fact['id']+'/review',json={'fingerprint':'outdated','decision':'accepted'})
        results.append({'id':'R01','passed':wrong.status_code == 409,'actual':'过期证据审核被拒绝'})
        # Exercise audit persistence without treating the automatic run as a human acceptance.
        pending = client.post('/api/facts/'+fact['id']+'/review',json={'fingerprint':fact['fingerprint'],'decision':fact['review_status'],'note':'自动回归，仅重复保存现有状态，不作专家判定'})
        results.append({'id':'R02','passed':pending.status_code == 200,'actual':'维持既有审核状态，不自动批准或撤销事实'})
        export = client.get('/api/reviews/export')
        results.append({'id':'R03','passed':export.status_code == 200 and export.content.startswith(b'\xef\xbb\xbf'),'actual':'反馈CSV可导出'})
    report = {'version':config['version'],'scope':config['scope'],'passed':sum(x['passed'] for x in results),'failed':sum(not x['passed'] for x in results),'results':results}
    target = Path('outputs/rockburst_flow/condition-evaluation.json')
    target.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k!='results'},ensure_ascii=False))
    if report['failed']:
        print([x['id'] for x in results if not x['passed']])
        raise SystemExit(1)


if __name__ == '__main__':
    main()
