import asyncio, json, os, sys, time, urllib.request
import websockets
API="http://127.0.0.1:8011"
SLOWER=float(os.environ.get("SLOWER", 1))
def http(method, path, body=None):
    req=urllib.request.Request(API+path, method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type":"application/json"})
    op=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with op.open(req, timeout=110*SLOWER) as r: return json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return {"HTTP": e.code, "body": e.read().decode()[:400]}
async def turn(content, session=None, **kw):
    msg={"type":"start_turn","protocol_version":"2.0","content":content,"language":"zh",**kw}
    if session: msg["session_id"]=session
    out={"events":[], "text":"", "cards":[], "tools":[], "errors":[], "session":session, "progress":[]}
    async with websockets.connect("ws://127.0.0.1:8011/ws"+(("?dt_workspace="+kw["workspace_id"]) if kw.get("workspace_id") else ""), max_size=None, proxy=None) as ws:
        await ws.send(json.dumps(msg)); t0=time.time()
        while time.time()-t0<60*SLOWER:
            try: ev=json.loads(await asyncio.wait_for(ws.recv(), 30*SLOWER))
            except asyncio.TimeoutError: out["errors"].append("TIMEOUT"); break
            out["events"].append(ev); ty=ev.get("type"); md=ev.get("metadata") or {}
            if ev.get("session_id"): out["session"]=ev["session_id"]
            if ty=="content": out["text"]+=ev.get("content") or ""
            if ty=="tool_call": out["tools"].append(ev.get("content"))
            if ty=="progress" and (md.get("trace_kind")=="warning"): out["progress"].append(ev.get("content"))
            if ty=="tool_result":
                tm=md.get("tool_metadata") or md
                for k in ("mastery_question","mastery_explain","mastery_reteach","mastery_practice","mastery_micro_drill"):
                    if k in tm: out["cards"].append((k,tm[k]))
                out["tools"].append("-> "+str(ev.get("content"))[:220])
            if ty=="error" or ty=="protocol_error" or ev.get("error_code"): out["errors"].append(json.dumps(ev,ensure_ascii=False)[:500])
            if ty=="done": out["done"]=md; break
            if ty in ("command_rejected","rejected","turn_rejected"): break
    return out
WSV1=False
def show(label,o):
    print("\n=== ",label); print("text:",o["text"][:300].replace("\n"," | ")); print("tools:",*o["tools"],sep="\n   "); print("cards:",[(k,json.dumps(v,ensure_ascii=False)[:260]) for k,v in o["cards"]]); 
    if o["errors"]: print("ERRORS:",o["errors"])
    if o["progress"]: print("WARN:",o["progress"])
    
