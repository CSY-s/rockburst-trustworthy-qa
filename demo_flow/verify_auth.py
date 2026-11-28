"""Authentication, role checks and history isolation in temporary databases."""
import gc,json,secrets,sqlite3
from fastapi.testclient import TestClient
import demo_flow.app as module
from demo_flow import auth

def main():
    old_db,old_auth,old_bootstrap=module.DB,auth.AUTH_DB,auth.BOOTSTRAP_FILE
    data=module.RUNTIME/'auth-business-test.sqlite3';accounts=module.RUNTIME/'auth-accounts-test.sqlite3'
    accounts.unlink(missing_ok=True)
    src=sqlite3.connect(old_db);dst=sqlite3.connect(data);src.backup(dst);src.close();dst.close();module.DB=data;auth.AUTH_DB=accounts;auth.BOOTSTRAP_FILE=module.RUNTIME/'unused-auth-test-bootstrap.txt';auth.initialize()
    password=secrets.token_urlsafe(18);newpassword=secrets.token_urlsafe(18)
    admin_id=auth.create_user('testadmin',password,'admin',False);r1=auth.create_user('readerone',password,'reader',False);r2=auth.create_user('readertwo',password,'reader',False);editor_id=auth.create_user('testeditor',password,'editor',False)
    checks=[]
    def check(name,value):checks.append({'name':name,'passed':bool(value)});assert value,name
    def login(c,name,pw=password):
        r=c.post('/api/auth/login',json={'username':name,'password':pw});r.raise_for_status();assert 'httponly' in r.headers.get('set-cookie','').lower();me=c.get('/api/auth/me').json();return {'X-CSRF-Token':me['csrf_token']}
    try:
        with TestClient(module.app) as a,TestClient(module.app) as b,TestClient(module.app) as editor,TestClient(module.app) as admin:
            check('未登录页面跳转',a.get('/',follow_redirects=False).status_code==303)
            check('未登录接口拒绝',a.get('/api/catalog').status_code==401)
            h=login(a,'readerone');hb=login(b,'readertwo');he=login(editor,'testeditor');ha=login(admin,'testadmin')
            check('Cookie为HttpOnly', 'httponly' in a.cookies.get('rockburst_session','').lower() or bool(a.cookies.get('rockburst_session')))
            check('普通用户独立首页',a.get('/user').status_code==200 and a.get('/editor').status_code==403 and a.get('/system').status_code==403)
            check('资料管理员独立首页',editor.get('/editor').status_code==200 and editor.get('/user').status_code==403 and editor.get('/system').status_code==403)
            check('系统管理员独立首页',admin.get('/system').status_code==200 and admin.get('/user').status_code==403)
            check('登录后根路径按角色跳转',a.get('/',follow_redirects=False).headers['location']=='/user')
            check('工作区页面防跨角色访问',a.get('/user/workspace').status_code==200 and a.get('/system/workspace').status_code==403 and editor.get('/editor/workspace').status_code==200)
            check('普通用户读资料',a.get('/api/catalog').status_code==200)
            check('普通用户不能看知识维护',a.get('/api/ontology').status_code==403)
            check('普通用户不能看后台与账号',a.get('/admin').status_code==403 and a.get('/accounts').status_code==403)
            check('普通用户不能修改资料',a.patch('/api/documents/RB2355',json={'title':'测试','category':'05'},headers=h).status_code==403)
            check('普通用户不能上传',a.post('/api/upload',files={'file':('x.txt',b'test')},data={'category':'01'},headers=h).status_code==403)
            check('缺少CSRF拒绝',a.post('/api/ask',json={'question':'岩爆是什么？'}).status_code==403)
            check('跨站请求拒绝',a.post('/api/ask',json={'question':'岩爆是什么？'},headers={**h,'Origin':'https://invalid.example'}).status_code==403)
            answer=a.post('/api/ask',json={'question':'岩爆的定义和主要表现是什么？','mode':'local'},headers=h);answer.raise_for_status();aid=answer.json()['answer_id']
            check('本人历史可见',any(x['id']==aid for x in a.get('/api/answers').json()['items']))
            check('他人历史隔离',not any(x['id']==aid for x in b.get('/api/answers').json()['items']))
            feedback={'answer_id':aid,'rating':'部分帮助','comment':'隔离测试，非审核'}
            check('不能复核他人问答',b.post('/api/my-feedback',json=feedback,headers=hb).status_code==403)
            for path in ['/api/reviews','/api/case-records/CASE-JP-EAST-2008/review','/api/facts/example/review']:
                check('普通用户不能审核:'+path,a.post(path,json={},headers=h).status_code==403)
                check('资料管理员不能审核:'+path,editor.post(path,json={},headers=he).status_code==403)
            check('普通用户不能读取审核结果列表',a.get('/api/reviews').status_code==403)
            check('资料管理员不进入回答审核',editor.get('/api/answers').status_code==403 and editor.post('/api/ask',json={'question':'test'},headers=he).status_code==403)
            check('本人反馈可保存',a.post('/api/my-feedback',json=feedback,headers=h).status_code==200)
            check('反馈隔离',not any(x['answer_id']==aid for x in b.get('/api/my-feedback').json()['items']))
            check('系统管理员能查看用户反馈',any(x['answer_id']==aid for x in admin.get('/api/feedback-inbox').json()['items']))
            case=admin.get('/api/case-records/CASE-JP-EAST-2008').json()
            check('系统管理员可审核案例',admin.post('/api/case-records/CASE-JP-EAST-2008/review',json={'version':case['version'],'decision':'accepted','note':'隔离权限验证，非专业审核'},headers=ha).status_code==200)
            with module.connect() as c:check('记录真实审核管理员',c.execute('SELECT reviewer_id FROM case_reviews ORDER BY id DESC LIMIT 1').fetchone()[0]==admin_id)
            check('资料管理员可维护知识',editor.get('/api/ontology').status_code==200 and editor.patch('/api/documents/RB2355',json={'title':'隔离测试题名','category':'05'},headers=he).status_code==200)
            check('资料管理员不能管账号或后台',editor.get('/api/auth/users').status_code==403 and editor.get('/api/admin/overview').status_code==403)
            check('系统管理员可访问账号和后台',admin.get('/api/auth/users').status_code==200 and admin.get('/api/admin/overview').status_code==200)
            check('用户列表不包含密码哈希',all('password_hash' not in x for x in admin.get('/api/auth/users').json()['items']))
            created=admin.post('/api/auth/users',json={'username':'newmember','password':password,'role':'reader'},headers=ha);check('管理员创建账号',created.status_code==200)
            check('禁止自行提权',a.post('/api/auth/users',json={'username':'hack','password':password,'role':'admin'},headers=h).status_code==403)
            check('不能停用当前管理员',admin.patch('/api/auth/users/'+str(admin_id),json={'active':False},headers=ha).status_code==422)
            admin.patch('/api/auth/users/'+str(r2),json={'active':False},headers=ha);check('停用立即撤销会话',b.get('/api/auth/me').status_code==401)
            admin.patch('/api/auth/users/'+str(editor_id),json={'role':'reader'},headers=ha);check('角色变更撤销旧会话',editor.get('/api/auth/me').status_code==401);login(editor,'testeditor');check('新角色权限生效',editor.get('/api/ontology').status_code==403)
            with TestClient(module.app) as fresh:
                hf=login(fresh,'newmember');check('首次登录必须改密',fresh.get('/api/catalog').status_code==403)
                changed=fresh.post('/api/auth/password',json={'old_password':password,'new_password':newpassword},headers=hf);check('改密撤销会话',changed.status_code==200 and fresh.get('/api/auth/me').status_code==401)
                login(fresh,'newmember',newpassword);check('改密后可进入',fresh.get('/api/catalog').status_code==200)
            admin.patch('/api/auth/users/'+str(r1),json={'new_password':newpassword},headers=ha);check('重置密码撤销会话',a.get('/api/auth/me').status_code==401)
            check('旧密码不能登录',a.post('/api/auth/login',json={'username':'readerone','password':password}).status_code==401)
            h=login(a,'readerone',newpassword);check('重置后需改密',a.get('/api/catalog').status_code==403)
            check('退出撤销会话',admin.post('/api/auth/logout',headers=ha).status_code==200 and admin.get('/api/auth/me').status_code==401)
            with auth.connect() as c:
                stored=c.execute('SELECT password_hash FROM users WHERE id=?',(r1,)).fetchone()[0];check('密码哈希保存',stored.startswith('pbkdf2$') and newpassword not in stored)
            for _ in range(10):a.post('/api/auth/login',json={'username':'unknown','password':password})
            check('登录失败限流',a.post('/api/auth/login',json={'username':'unknown','password':password}).status_code==429)
        (module.RUNTIME/'auth-verification.json').write_text(json.dumps(checks,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(checks,ensure_ascii=False))
    finally:
        module.DB=old_db;auth.AUTH_DB=old_auth;auth.BOOTSTRAP_FILE=old_bootstrap;gc.collect();data.unlink(missing_ok=True);accounts.unlink(missing_ok=True)
if __name__=='__main__':main()
