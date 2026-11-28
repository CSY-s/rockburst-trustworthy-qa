"""Local accounts, hashed passwords, revocable cookie sessions and server-side RBAC."""
from contextlib import contextmanager
import contextvars,hashlib,hmac,json,re,secrets,sqlite3,time
from pathlib import Path
from typing import Literal
from fastapi import HTTPException,Request
from fastapi.responses import FileResponse,JSONResponse,RedirectResponse
from pydantic import BaseModel,Field
ROOT=Path(__file__).resolve().parent
AUTH_DB=ROOT.parent/'outputs/rockburst_flow/auth.sqlite3'
BOOTSTRAP_FILE=AUTH_DB.parent/'bootstrap-admin.txt'
COOKIE='rockburst_session'
ACTOR=contextvars.ContextVar('rockburst_actor',default=None)
ROLE_HOMES={'reader':'/user','editor':'/editor','admin':'/system'}
ROLE_STEPS={'reader':[0,1,2,4,5],'editor':[0,1,2,3],'admin':[0,1,2,3,4,5]}
ROLES={'reader':'普通用户','editor':'资料管理员','admin':'系统管理员'}

@contextmanager
def connect():
    c=sqlite3.connect(AUTH_DB,timeout=20);c.row_factory=sqlite3.Row
    try:
        with c:yield c
    finally:c.close()

def initialize():
    AUTH_DB.parent.mkdir(parents=True,exist_ok=True)
    with connect() as c:c.executescript('CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,username TEXT UNIQUE NOT NULL,password_hash TEXT NOT NULL,role TEXT NOT NULL,active INTEGER NOT NULL DEFAULT 1,must_change INTEGER NOT NULL DEFAULT 1,created_at REAL NOT NULL); CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY,user_id INTEGER,csrf TEXT,expires REAL); CREATE TABLE IF NOT EXISTS login_attempts(bucket TEXT,created_at REAL); CREATE TABLE IF NOT EXISTS auth_audit(id INTEGER PRIMARY KEY,actor_id INTEGER,action TEXT,target_id INTEGER,created_at REAL);')

def password_hash(password):
    salt=secrets.token_hex(16);digest=hashlib.pbkdf2_hmac('sha256',password.encode(),salt.encode(),310000).hex();return 'pbkdf2$310000$'+salt+'$'+digest

def verify_password(password,encoded):
    try:
        _,iterations,salt,digest=encoded.split('$');actual=hashlib.pbkdf2_hmac('sha256',password.encode(),salt.encode(),int(iterations)).hex();return hmac.compare_digest(actual,digest)
    except (ValueError,TypeError):return False

def validate_password(password):
    if not 12<=len(password)<=128 or not password.strip():raise HTTPException(422,'密码长度需为12至128个字符')

def create_user(username,password,role,must_change=True):
    username=username.strip().lower()
    if not re.fullmatch(r'[a-z0-9_.-]{3,40}',username):raise HTTPException(422,'用户名需为3至40位英文字母、数字、点、横线或下划线')
    if role not in ROLES:raise HTTPException(422,'角色无效')
    validate_password(password)
    try:
        with connect() as c:return c.execute('INSERT INTO users(username,password_hash,role,must_change,created_at) VALUES(?,?,?,?,?)',(username,password_hash(password),role,int(must_change),time.time())).lastrowid
    except sqlite3.IntegrityError:raise HTTPException(409,'用户名已存在') from None

def session_user(request):
    token=request.cookies.get(COOKIE,'')
    if not token:return None
    digest=hashlib.sha256(token.encode()).hexdigest()
    with connect() as c:
        row=c.execute('SELECT u.id,u.username,u.role,u.must_change,s.csrf,s.token_hash FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=? AND s.expires>? AND u.active=1',(digest,time.time())).fetchone()
    return dict(row) if row else None

def profile(user):return {k:user[k] for k in ['id','username','role','must_change']}|{'role_name':ROLES[user['role']],'csrf_token':user['csrf'],'steps':ROLE_STEPS[user['role']],'home':ROLE_HOMES[user['role']],'workspace':ROLE_HOMES[user['role']]+'/workspace'}

def allowed(method,path,role):
    for prefix,required in [('/user','reader'),('/editor','editor'),('/system','admin')]:
        if path in [prefix,prefix+'/workspace']:return role==required and method=='GET'
    if path in ['/api/feedback-inbox'] or re.fullmatch(r'/api/(?:facts|case-records)/[^/]+/review',path):return role=='admin'
    if path in ['/api/reviews','/api/reviews/export']:return role=='admin'
    if path=='/api/my-feedback':return role=='reader' and method in ['GET','POST']
    if path=='/api/answers':return method=='GET' and role in ['reader','admin']
    if path.startswith('/api/auth/users') or path=='/accounts' or path=='/admin' or path.startswith('/api/admin') or path in ['/docs','/redoc','/openapi.json']:return role=='admin'
    if path.startswith('/api/auth/'):return path in ['/api/auth/me','/api/auth/logout','/api/auth/password']
    if path=='/api/portal-summary':return method=='GET'
    if path.startswith('/preparation/'):return role=='admin'
    if method=='GET':
        if path.startswith(('/api/ontology','/api/facts')) or path=='/api/knowledge' or path=='/api/case-acquisition':return role in ['editor','admin']
        if path=='/api/management/deleted':return role in ['editor','admin']
        return path=='/' or path in ['/api/catalog','/api/library-search','/api/cases'] or bool(re.fullmatch(r'/api/(?:documents|case-records)/[^/]+(?:/original)?',path)) or path=='/api/case-records'
    if method=='POST' and path=='/api/cases/match':return True
    if method=='POST' and path=='/api/ask':return role in ['reader','admin']
    if role not in ['editor','admin']:return False
    return path in ['/api/upload','/api/upload/suggest-category','/api/case-records'] or bool(re.fullmatch(r'/api/(?:documents|case-records)/[^/]+(?:/restore)?',path))

class PersonalFeedback(BaseModel):
    answer_id:int
    rating:Literal['有帮助','部分帮助','没帮助']
    comment:str=Field(default='',max_length=2000)

class Login(BaseModel):
    username:str=Field(min_length=1,max_length=40)
    password:str=Field(min_length=1,max_length=128)
class PasswordChange(BaseModel):
    old_password:str=Field(max_length=128)
    new_password:str=Field(min_length=12,max_length=128)
class NewUser(BaseModel):
    username:str
    password:str=Field(min_length=12,max_length=128)
    role:Literal['reader','editor','admin']='reader'
class UserEdit(BaseModel):
    role:Literal['reader','editor','admin']|None=None
    active:bool|None=None
    new_password:str|None=Field(default=None,min_length=12,max_length=128)

def install(app,data_connect):
    initialize()
    with data_connect() as c:
        c.execute('CREATE TABLE IF NOT EXISTS user_feedback(id INTEGER PRIMARY KEY,answer_id INTEGER,owner_id INTEGER,rating TEXT,comment TEXT,created_at TEXT)')
        for table in ['case_reviews','fact_reviews']:
            if 'reviewer_id' not in {r[1] for r in c.execute('PRAGMA table_info('+table+')')}:c.execute('ALTER TABLE '+table+' ADD COLUMN reviewer_id INTEGER')
        for table in ['answers','reviews']:
            if 'owner_id' not in {r[1] for r in c.execute('PRAGMA table_info('+table+')')}:c.execute('ALTER TABLE '+table+' ADD COLUMN owner_id INTEGER')
    @app.middleware('http')
    async def guard(request:Request,call_next):
        path=request.url.path
        public=path in ['/login','/api/auth/login','/favicon.ico','/auth-ui.js'] or path.endswith(('.js','.css')) and not path.startswith('/api/')
        if public:
            if path=='/api/auth/login':
                origin=request.headers.get('origin')
                if origin and origin!=str(request.base_url).rstrip('/'):return JSONResponse({'detail':'来源校验失败'},status_code=403)
            response=await call_next(request)
        else:
            user=session_user(request)
            if not user:return JSONResponse({'detail':'请先登录'},status_code=401) if path.startswith('/api/') else RedirectResponse('/login',status_code=303)
            if user['must_change'] and path not in ['/api/auth/me','/api/auth/password','/api/auth/logout']:
                return JSONResponse({'detail':'首次登录需先修改密码','code':'PASSWORD_CHANGE_REQUIRED'},status_code=403) if path.startswith('/api/') else RedirectResponse('/login',status_code=303)
            if not allowed(request.method,path,user['role']):return JSONResponse({'detail':'当前角色没有此操作权限'},status_code=403)
            if request.method not in ['GET','HEAD','OPTIONS']:
                origin=request.headers.get('origin')
                if origin and origin!=str(request.base_url).rstrip('/'):return JSONResponse({'detail':'来源校验失败'},status_code=403)
                if not hmac.compare_digest(request.headers.get('x-csrf-token',''),user['csrf']):return JSONResponse({'detail':'会话校验失败，请刷新页面'},status_code=403)
            request.state.user=user;token=ACTOR.set(user)
            try:response=await call_next(request)
            finally:ACTOR.reset(token)
        response.headers['X-Content-Type-Options']='nosniff';response.headers['X-Frame-Options']='DENY'
        if path=='/login' or path.startswith('/api/') or path in ['/','/admin','/accounts','/user','/editor','/system','/user/workspace','/editor/workspace','/system/workspace']:response.headers['Cache-Control']='no-store'
        return response
    @app.get('/login')
    def login_page():return FileResponse(ROOT/'login.html')
    @app.get('/auth-ui.js')
    def auth_script():return FileResponse(ROOT/'auth_ui.js',media_type='application/javascript')
    @app.post('/api/auth/login')
    def login(payload:Login,request:Request):
        username=payload.username.strip().lower();address=request.client.host if request.client else 'local';now=time.time();bucket=hashlib.sha256((address+'|'+username).encode()).hexdigest();ipbucket=hashlib.sha256(('ip|'+address).encode()).hexdigest()
        with connect() as c:
            c.execute('DELETE FROM login_attempts WHERE created_at<?',(now-900,))
            if c.execute('SELECT count(*) FROM login_attempts WHERE bucket=?',(bucket,)).fetchone()[0]>=10 or c.execute('SELECT count(*) FROM login_attempts WHERE bucket=?',(ipbucket,)).fetchone()[0]>=50:raise HTTPException(429,'登录失败次数过多，请15分钟后重试')
            user=c.execute('SELECT * FROM users WHERE username=?',(username,)).fetchone()
            # Perform a hash even for unknown users.
            encoded=user['password_hash'] if user else 'pbkdf2$310000$dummy$'+('0'*64)
            valid=verify_password(payload.password,encoded)
            if not user or not valid or not user['active']:
                c.executemany('INSERT INTO login_attempts VALUES(?,?)',[(bucket,now),(ipbucket,now)]);return JSONResponse({'detail':'账号或密码错误，或账号已停用'},status_code=401)
            c.execute('DELETE FROM login_attempts WHERE bucket=?',(bucket,));c.execute('DELETE FROM sessions WHERE expires<?',(now,))
            token=secrets.token_urlsafe(32);csrf=secrets.token_urlsafe(32);digest=hashlib.sha256(token.encode()).hexdigest()
            c.execute('INSERT INTO sessions VALUES(?,?,?,?)',(digest,user['id'],csrf,now+8*3600));c.execute('INSERT INTO auth_audit(actor_id,action,target_id,created_at) VALUES(?,?,?,?)',(user['id'],'login',user['id'],now))
        response=JSONResponse({'must_change':bool(user['must_change'])});response.set_cookie(COOKIE,token,max_age=8*3600,httponly=True,samesite='strict',secure=request.url.scheme=='https',path='/');return response
    @app.get('/api/auth/me')
    def me(request:Request):return profile(request.state.user)
    @app.post('/api/auth/logout')
    def logout(request:Request):
        with connect() as c:c.execute('DELETE FROM sessions WHERE token_hash=?',(request.state.user['token_hash'],))
        response=JSONResponse({'logged_out':True});response.delete_cookie(COOKIE,path='/');return response
    @app.post('/api/auth/password')
    def change_password(payload:PasswordChange,request:Request):
        validate_password(payload.new_password);uid=request.state.user['id']
        with connect() as c:
            row=c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone()
            if not verify_password(payload.old_password,row['password_hash']):raise HTTPException(400,'当前密码不正确')
            if payload.old_password==payload.new_password:raise HTTPException(422,'新密码不能与当前密码相同')
            c.execute('UPDATE users SET password_hash=?,must_change=0 WHERE id=?',(password_hash(payload.new_password),uid));c.execute('DELETE FROM sessions WHERE user_id=?',(uid,));c.execute('INSERT INTO auth_audit(actor_id,action,target_id,created_at) VALUES(?,?,?,?)',(uid,'change_password',uid,time.time()))
        if request.state.user['username']=='admin' and BOOTSTRAP_FILE.exists():BOOTSTRAP_FILE.unlink()
        response=JSONResponse({'saved':True,'login_required':True});response.delete_cookie(COOKIE,path='/');return response
    @app.get('/accounts')
    def account_page():return FileResponse(ROOT/'accounts.html')
    @app.get('/api/auth/users')
    def users():
        with connect() as c:return {'items':[dict(r) for r in c.execute('SELECT id,username,role,active,must_change,created_at FROM users ORDER BY id')],'roles':ROLES}
    @app.post('/api/auth/users')
    def add_user(payload:NewUser,request:Request):
        uid=create_user(payload.username,payload.password,payload.role)
        with connect() as c:c.execute('INSERT INTO auth_audit(actor_id,action,target_id,created_at) VALUES(?,?,?,?)',(request.state.user['id'],'create_user',uid,time.time()))
        return {'id':uid,'created':True}
    @app.patch('/api/auth/users/{uid}')
    def update_user(uid:int,payload:UserEdit,request:Request):
        if uid==request.state.user['id']:raise HTTPException(422,'请通过修改密码入口维护自己的密码；不能在此停用或降级当前账号')
        if payload.new_password:validate_password(payload.new_password)
        with connect() as c:
            c.execute('BEGIN IMMEDIATE');old=c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone()
            if not old:raise HTTPException(404,'账号不存在')
            role=payload.role or old['role'];active=int(payload.active) if payload.active is not None else old['active']
            if old['role']=='admin' and old['active'] and (role!='admin' or not active) and c.execute("SELECT count(*) FROM users WHERE role='admin' AND active=1").fetchone()[0]<=1:raise HTTPException(409,'不能停用最后一个有效管理员')
            c.execute('UPDATE users SET role=?,active=? WHERE id=?',(role,active,uid))
            if payload.new_password:c.execute('UPDATE users SET password_hash=?,must_change=1 WHERE id=?',(password_hash(payload.new_password),uid))
            c.execute('DELETE FROM sessions WHERE user_id=?',(uid,));c.execute('INSERT INTO auth_audit(actor_id,action,target_id,created_at) VALUES(?,?,?,?)',(request.state.user['id'],'update_user',uid,time.time()))
        return {'saved':True}

    @app.get('/user')
    def reader_home():return FileResponse(ROOT/'reader_home.html')
    @app.get('/editor')
    def editor_home():return FileResponse(ROOT/'editor_home.html')
    @app.get('/system')
    def system_home():return FileResponse(ROOT/'admin_home.html')
    @app.get('/user/workspace')
    @app.get('/editor/workspace')
    @app.get('/system/workspace')
    def role_workspace():return FileResponse(ROOT/'index.html')
    @app.get('/portal.js')
    def portal_script():return FileResponse(ROOT/'portal.js',media_type='application/javascript')
    @app.get('/api/portal-summary')
    def portal_summary(request:Request):
        from demo_flow.app import catalog,case_records
        role=request.state.user['role'];uid=request.state.user['id'];docs=catalog()['documents'];cases=case_records()['items']
        data={'documents':len(docs),'cases':len(cases),'available_documents':sum(x['status']=='available' for x in docs)}
        with data_connect() as c:
            if role=='reader':data.update(my_answers=c.execute('SELECT count(*) FROM answers WHERE owner_id=?',(uid,)).fetchone()[0],my_feedback=c.execute('SELECT count(*) FROM user_feedback WHERE owner_id=?',(uid,)).fetchone()[0])
            elif role=='editor':data.update(documents_pending=sum(x['status']!='available' for x in docs),cases_pending=sum(x['review_status']=='pending' for x in cases))
            else:
                data.update(cases_pending=sum(x['review_status']=='pending' for x in cases),feedback=c.execute('SELECT count(*) FROM user_feedback').fetchone()[0])
        if role=='admin':
            with connect() as c:data['users']=c.execute('SELECT count(*) FROM users WHERE active=1').fetchone()[0]
        return data
    @app.get('/api/my-feedback')
    def my_feedback(request:Request):
        with data_connect() as c:return {'items':[dict(x) for x in c.execute('SELECT * FROM user_feedback WHERE owner_id=? ORDER BY id DESC',(request.state.user['id'],))]}
    @app.post('/api/my-feedback')
    def add_feedback(payload:PersonalFeedback,request:Request):
        from datetime import datetime,timezone
        uid=request.state.user['id']
        with data_connect() as c:
            if not c.execute('SELECT 1 FROM answers WHERE id=? AND owner_id=?',(payload.answer_id,uid)).fetchone():raise HTTPException(403,'只能反馈自己的问答记录')
            cursor=c.execute('INSERT INTO user_feedback(answer_id,owner_id,rating,comment,created_at) VALUES(?,?,?,?,?)',(payload.answer_id,uid,payload.rating,payload.comment,datetime.now(timezone.utc).isoformat()))
        return {'saved':True,'feedback_id':cursor.lastrowid,'notice':'仅保存使用反馈，不修改知识审核状态'}
    @app.get('/api/feedback-inbox')
    def feedback_inbox():
        with data_connect() as c:return {'items':[dict(x) for x in c.execute('SELECT f.*,a.question FROM user_feedback f LEFT JOIN answers a ON a.id=f.answer_id ORDER BY f.id DESC LIMIT 200')]}
