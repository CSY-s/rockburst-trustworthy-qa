"""Isolated local browser-test server; never creates real accounts."""
import gc,json,secrets,sqlite3
import uvicorn
from demo_flow import auth
import demo_flow.app as module

def main():
    runtime=module.RUNTIME;business=runtime/'auth-browser-business.sqlite3';accounts=runtime/'auth-browser-accounts.sqlite3';fixture=runtime/'auth-browser-fixture.json'
    accounts.unlink(missing_ok=True);source=sqlite3.connect(module.DB);target=sqlite3.connect(business);source.backup(target);source.close();target.close();module.DB=business;auth.AUTH_DB=accounts;auth.BOOTSTRAP_FILE=runtime/'unused-browser-bootstrap.txt';auth.initialize();password=secrets.token_urlsafe(18);new_password=secrets.token_urlsafe(18)
    for role in ['reader','editor','admin']:auth.create_user('browser-'+role,password,role,False)
    auth.create_user('browser-first',password,'reader',True)
    fixture.write_text(json.dumps({'password':password,'new_password':new_password}),encoding='utf-8')
    try:uvicorn.run(module.app,host='127.0.0.1',port=8771)
    finally:
        gc.collect()
        for p in [business,accounts,fixture]:p.unlink(missing_ok=True)
if __name__=='__main__':main()
