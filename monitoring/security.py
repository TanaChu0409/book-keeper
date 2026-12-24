"""Security checks exclusively on random synthetic local Compose resources."""
import base64
import hashlib
import hmac
import json
import os
import subprocess
from urllib.error import HTTPError
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen
from uuid import uuid4

from verify import compose, eventually, http, port


def run():
    project = "bookkeeper-security-" + uuid4().hex[:16]
    key = uuid4().hex + uuid4().hex
    grafana_password = uuid4().hex + uuid4().hex
    env = dict(os.environ, BOOKKEEPER_MONITOR_JWT_KEY=key,
               BOOKKEEPER_MONITOR_GRAFANA_PASSWORD=grafana_password,
               NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")
    os.environ.update(NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")
    private = [key, grafana_password]
    try:
        compose(project, env, "up", "-d", timeout=360)
        api = port(project, env, "api", 8080)
        grafana = port(project, env, "grafana", 3000)
        aspire = port(project, env, "aspire", 18888)
        eventually("security API ready", lambda: http(api + "/health/ready")[0] == 200)

        def ask(method, path, status, token=None, payload=None, forbidden=()):
            headers = {"Accept":"application/json"}
            if token:
                headers["Authorization"] = "Bearer " + token
            body = None
            if payload is not None:
                body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                headers["Content-Type"] = "application/json"
            try:
                with urlopen(Request(api+path, method=method, headers=headers, data=body), timeout=10) as response:
                    code, raw = response.status, response.read()
            except HTTPError as error:
                with error:
                    code, raw = error.code, error.read()
            if code != status:
                raise AssertionError(f"{method} security route: expected {status}, got {code}; body withheld")
            if any(str(marker).encode() in raw for marker in forbidden if marker):
                raise AssertionError("Unexpected private sentinel in response; body withheld")
            if code == 200 and raw:
                return json.loads(raw)
            return None

        def register():
            ident = uuid4().hex
            password = "Test1!" + ident
            email = f"security-{ident}@example.test"
            tokens = ask("POST","/api/auth/register",200,payload={"email":email,"name":"Synthetic member",
                         "password":password,"confirmPassword":password})
            private.extend([password,tokens["accessToken"],tokens["refreshToken"]])
            return tokens["accessToken"], email, password, ident

        a, b = register(), register()
        def label(user, income):
            name = "Private-label-" + user[3] + str(income)
            private.append(name)
            return ask("POST","/api/labels",200,user[0],{"name":name,"isIncome":income})
        al, ai, bl, bi = label(a,False),label(a,True),label(b,False),label(b,True)
        def expense(user, label_id):
            name = "Private-expense-" + user[3]
            private.append(name)
            return {"paymentName":name,"amount":42,"paymentDateOnUtc":"2026-01-15","labelId":label_id}
        def income(user,label_id):
            name = "Private-income-" + user[3]
            private.append(name)
            return {"incomeName":name,"amount":84,"incomeDateOnUtc":"2026-01-15","labelId":label_id}
        ae, be = expense(a,al),expense(b,bl)
        ain, bincome = income(a,ai),income(b,bi)
        eid = ask("POST","/api/expenditures",200,a[0],ae)
        bid = ask("POST","/api/expenditures",200,b[0],be)
        iid = ask("POST","/api/incomes",200,a[0],ain)
        jid = ask("POST","/api/incomes",200,b[0],bincome)
        compose(project, env, "exec", "-T", "postgres", "psql", "-U", "bookkeeper_smoke",
                "-d", "bookkeeper_smoke", "-v", "ON_ERROR_STOP=1", "-c",
                """INSERT INTO bookkeeper.statistics_of_dates
                (id,date_on_utc,total_expend_amount,total_income_amount,sum_amount,user_id)
                SELECT md5(user_id || payment_date_on_utc::text),payment_date_on_utc,sum(amount),0,-sum(amount),user_id
                FROM bookkeeper.expenditures GROUP BY user_id,payment_date_on_utc""")
        for user in (a,b):
            data=ask("GET","/api/statistics/daily?date=2026-01-15",200,user[0])["items"]
            if len(data)!=1 or data[0]["totalExpendAmount"]!=42:
                raise AssertionError("Statistics isolation failed")
        user_id = ask("GET","/api/users/me",200,a[0])["id"]

        routes = [("GET","/api/users/me",None),("GET",f"/api/users/{user_id}",None)]
        for noun, identifier, data in (("expenditures",eid,ae),("incomes",iid,ain),
                                       ("labels",al,{"name":"synthetic","isIncome":False})):
            base = "/api/" + noun
            routes.extend([("GET",base,None),("GET",base+"/"+identifier,None),
                           ("POST",base,data),("PUT",base+"/"+identifier,data),
                           ("DELETE",base+"/"+identifier,None)])
        routes.extend(("GET",path,None) for path in [
            "/api/labels/incomes","/api/labels/expenditures","/api/statistics/daily",
            "/api/statistics/weekly?year=2026&month=1","/api/statistics/monthly?year=2026",
            "/api/statistics/yearly?year=2026"])
        # Synthetic expired token signed with the local test-only key; valid signature does not excuse expiration.
        head, claims, signature = a[0].split(".")
        decoded = json.loads(base64.urlsafe_b64decode(claims+"="*(-len(claims)%4)))
        decoded["exp"] = 1
        encoded = base64.urlsafe_b64encode(json.dumps(decoded).encode()).decode().rstrip("=")
        expired_sig = base64.urlsafe_b64encode(hmac.new(key.encode(),f"{head}.{encoded}".encode(),hashlib.sha256).digest()).decode().rstrip("=")
        expired = f"{head}.{encoded}.{expired_sig}"
        altered = head+"."+claims+"."+("A" if signature[0]!="A" else "B")+signature[1:]
        for method,path,payload in routes:
            for token in (None, altered, expired):
                ask(method,path,401,token,payload,private)
        ask("GET",f"/api/users/{user_id}",403,b[0],forbidden=private)
        print(f"PASS: {len(routes)} protected routes reject anonymous, tampered and expired JWT; member cannot use admin route.",flush=True)

        for owner, other, own_e, foreign_e, own_i, foreign_i, own_l, foreign_l, own_il, foreign_il, own_exp, own_inc in [
            (a,b,eid,bid,iid,jid,al,bl,ai,bi,ae,ain),
            (b,a,bid,eid,jid,iid,bl,al,bi,ai,be,bincome)]:
            token=owner[0]
            for noun, own, foreign, data in (("expenditures",own_e,foreign_e,own_exp),
                                             ("incomes",own_i,foreign_i,own_inc),
                                             ("labels",own_l,foreign_l,{"name":"attempt","isIncome":False})):
                path="/api/"+noun
                ask("GET",path+"/"+own,200,token)
                ask("GET",path+"/"+foreign,404,token,forbidden=private)
                ask("PUT",path+"/"+foreign,404,token,data,private)
                ask("DELETE",path+"/"+foreign,404,token,forbidden=private)
                items=ask("GET",path,200,token)["items"]
                identifiers={item["id"] for item in items}
                expected={own_l,own_il} if noun=="labels" else {own}
                if identifiers!=expected:
                    raise AssertionError("Unexpected cross-tenant list contents")
            for kind, own, foreign in (("expenditures",own_l,foreign_l),("incomes",own_il,foreign_il)):
                labels=ask("GET","/api/labels/"+kind,200,token)["items"]
                if {row["id"] for row in labels}!={own}:
                    raise AssertionError("Filtered label endpoint leaked another tenant")
            ask("POST","/api/expenditures",404,token,{**own_exp,"labelId":foreign_l},private)
            ask("PUT","/api/expenditures/"+own_e,404,token,{**own_exp,"labelId":foreign_l},private)
            ask("POST","/api/incomes",404,token,{**own_inc,"labelId":foreign_il},private)
            ask("PUT","/api/incomes/"+own_i,404,token,{**own_inc,"labelId":foreign_il},private)
        print("PASS: two-way tenant ownership on expense/income/label read/update/delete/list and foreign label association; filtered labels isolated.",flush=True)

        # Negative input and safe positive control: SQL-like strings must not alter query semantics.
        injection="' OR '1'='1"
        ask("GET","/api/expenditures/"+quote(injection,safe=""),404,a[0],forbidden=private)
        marker_id=ask("POST","/api/labels",200,a[0],{"name":injection,"isIncome":False})
        if ask("GET","/api/labels/"+marker_id,200,a[0])["name"]!=injection:
            raise AssertionError("SQL-like literal not safely stored")
        ask("GET","/api/labels/"+marker_id,404,b[0])
        ask("POST","/api/expenditures",400,a[0],{**ae,"amount":-1},private)
        ask("POST","/api/expenditures",400,a[0],{**ae,"paymentName":"x"*501},private)
        ask("POST","/api/expenditures",400,a[0],b"{broken",private)
        ask("POST","/api/auth/login",401,payload={"email":a[1],"password":"Wrong1!"+uuid4().hex},forbidden=private)
        # Verify attempted cross-tenant and invalid writes did not alter either owner's records.
        for user,e,i,exp,inc in ((a,eid,iid,ae,ain),(b,bid,jid,be,bincome)):
            row=ask("GET","/api/expenditures/"+e,200,user[0])
            row_i=ask("GET","/api/incomes/"+i,200,user[0])
            if row["paymentName"]!=exp["paymentName"] or row["amount"]!=42 or row_i["incomeName"]!=inc["incomeName"] or row_i["amount"]!=84:
                raise AssertionError("Unauthorized or invalid mutation changed original record")
            if len(ask("GET","/api/expenditures",200,user[0])["items"])!=1:
                raise AssertionError("Invalid expense insertion persisted")
        print("PASS: malformed JSON, negative/oversized expense, invalid login and SQL-like literal/lookup; original records intact.",flush=True)

        missing_key = compose(project, env, "run", "--rm", "--no-deps", "-e", "Jwt__Key=", "api",
                              check=False, timeout=35)
        if missing_key.returncode == 0 or "Configure a JWT signing key" not in missing_key.stdout:
            raise AssertionError("API did not fail closed without signing key")
        print("PASS: fresh API process refuses missing signing key.",flush=True)

        # Actual isolated runtime security, no production credentials.
        for service in ("postgres","api","collector","aspire","blackbox","prometheus","alertmanager","alert-receiver","grafana"):
            cid=compose(project,env,"ps","-q",service).stdout.strip()
            info=json.loads(subprocess.run(["docker","inspect","--format","{{json .HostConfig}}",cid],
                                         capture_output=True,text=True,check=True,timeout=15).stdout)
            if info["Privileged"] or "no-new-privileges:true" not in info["SecurityOpt"]:
                raise AssertionError("Unexpected privileged runtime")
            for targets in (info.get("PortBindings") or {}).values():
                if service not in {"api","grafana","aspire"} or any(t["HostIp"]!="127.0.0.1" for t in targets):
                    raise AssertionError("Unexpected public or internal service binding")
        eventually("Grafana auth gate",lambda:http(grafana+"/api/dashboards/uid/bookkeeper-monitoring")[0]==401)
        def aspire_auth_required():
            try:
                with urlopen(aspire + "/", timeout=5) as response:
                    return urlparse(response.geturl()).path.rstrip("/") == "/login"
            except HTTPError as error:
                return error.code in (401,403)
        eventually("Aspire frontend requires browser-token login", aspire_auth_required)
        # Logs are read locally for sentinels, never dumped. Existing OTLP harness separately checks all signals.
        logs=compose(project,env,"logs","--no-color","api").stdout
        if any(value in logs for value in private):
            raise AssertionError("Unexpected private synthetic sentinel in API logs; contents withheld")
        print("PASS: actual container privilege and loopback bindings, Grafana/Aspire anonymous rejection, no private synthetic tokens/passwords/payment/label names in API logs.",flush=True)
    finally:
        compose(project,env,"down","--volumes","--timeout","10")


if __name__=="__main__":
    run()
