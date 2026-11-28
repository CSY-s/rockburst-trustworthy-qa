"""Create the first administrator locally without a public default password."""
import secrets
from demo_flow import auth

def main():
    auth.initialize()
    with auth.connect() as c:
        if c.execute('SELECT count(*) FROM users').fetchone()[0]:print('已有账号，未覆盖；请使用管理员的账号管理页面。');return
    password=secrets.token_urlsafe(18);auth.create_user('admin',password,'admin')
    auth.BOOTSTRAP_FILE.write_text('本机首次登录凭据，请勿分享或提交版本库。\n地址：http://127.0.0.1:8770/login\n账号：admin\n临时密码：'+password+'\n首次登录必须改密；改密后本文件自动删除。\n',encoding='utf-8')
    print('首次管理员已创建；临时凭据保存在 outputs/rockburst_flow/bootstrap-admin.txt，未输出密码。')
if __name__=='__main__':main()
