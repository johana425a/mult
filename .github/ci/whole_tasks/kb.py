"""Knowledge bases end to end: create, wait, list, ask, add, reindex, delete, with faults."""
import asyncio, io, json, sys, time, uuid, urllib.request, urllib.parse
import files as F
from drive import turn, http, API, SLOWER
from chat import control, seen
op=urllib.request.build_opener(urllib.request.ProxyHandler({}))
def post(path, fields, files):
    b=uuid.uuid4().hex; out=b""
    for k,v in fields.items(): out+=f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
    for n,d in files: out+=f'--{b}\r\nContent-Disposition: form-data; name="files"; filename="{n}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode()+d+b"\r\n"
    out+=f"--{b}--\r\n".encode()
    try: return json.loads(op.open(urllib.request.Request(API+path,data=out,headers={"Content-Type":f"multipart/form-data; boundary={b}"}),timeout=60*SLOWER).read())
    except urllib.error.HTTPError as e: return {"HTTP":e.code,"body":e.read().decode()[:600]}
q=urllib.parse.quote
def wait(name, limit=60):
    t=time.time(); last=None
    while time.time()-t<limit*SLOWER:
        p=http("GET",f"/api/knowledge-bases/{q(name)}/progress"); s=json.dumps(p,ensure_ascii=False)
        if s!=last: last=s
        st=str(p.get("status") or p.get("stage") or "")
        if st in ("completed","error","failed","ready","cancelled","idle"): break
        time.sleep(.3)
    k=[x for x in http("GET","/api/knowledge-bases") if x["name"]==name]
    print(f"   progress {time.time()-t:.1f}s: {last[:600]}"); print("   listed:", json.dumps(k,ensure_ascii=False)[:900]); return k
async def ask(name, content="查一下知识库：什么是米氏常数", kind="chat"):
    n=len(seen(10**7)); control(script=[{"text":"","calls":[["invoke_surface_tool",{"name":"rag","arguments":{"query":"米氏常数","kb_name":name}}]]}])
    r=await turn(content, knowledge_bases=[name]); control(script=[])
    print("   ask:", (r.get("done") or {}).get("status"), r["text"][:120], [str(t)[:400] for t in r["tools"]], "errors", [e[:300] for e in r["errors"]]); return r
async def main():
    only=sys.argv[1:]
    def go(n): return not only or n in only
    text="米氏常数 Km 是酶促反应速度达到最大反应速度一半时的底物浓度。\n\n"*3
    if go("basic"):
        print("## basic"); print(json.dumps(post("/api/knowledge-bases",{"name":"生化笔记"},[("讲义.md",text.encode()),("讲义.docx",F.docx()),("课件.pptx",F.pptx()),("课本.pdf",F.pdf(3))]),ensure_ascii=False)[:500]); wait("生化笔记"); await ask("生化笔记")
        print("   files:", json.dumps(http("GET",f"/api/knowledge-bases/{q('生化笔记')}/files"),ensure_ascii=False)[:500])
    if go("bad"):
        print("## one bad file"); print(json.dumps(post("/api/knowledge-bases",{"name":"坏文件"},[("好.md",text.encode()),("坏.pdf",b"%PDF-1.4 broken"),("空.txt",b"")]),ensure_ascii=False)[:500]); wait("坏文件"); await ask("坏文件")
        print("## all bad"); print(json.dumps(post("/api/knowledge-bases",{"name":"全坏"},[("坏.pdf",b"%PDF-1.4 broken")]),ensure_ascii=False)[:500]); wait("全坏"); await ask("全坏")
    if go("scan"):
        print("## scan"); print(json.dumps(post("/api/knowledge-bases",{"name":"扫描件"},[("扫描.pdf",F.scanned())]),ensure_ascii=False)[:500]); wait("扫描件"); await ask("扫描件")
    if go("empty"):
        print("## empty"); print(json.dumps(post("/api/knowledge-bases",{"name":"空库"},[]),ensure_ascii=False)[:500]); wait("空库",5); await ask("空库")
        print("   add:", json.dumps(post(f"/api/knowledge-bases/{q('空库')}/upload",{},[("讲义.md",text.encode())]),ensure_ascii=False)[:400]); time.sleep(.5); wait("空库"); await ask("空库")
    if go("embed"):
        for f,left in (("429",2),("500",2),("401",99),("500",99)):
            nm=f"嵌入{f}-{left}"; print("##",nm); control(embed_fault=f,embed_left=left); print(json.dumps(post("/api/knowledge-bases",{"name":nm},[("讲义.md",text.encode())]),ensure_ascii=False)[:300]); wait(nm); control(embed_left=0); await ask(nm)
            if left>9: print("   retry:", json.dumps(http("POST",f"/api/knowledge-bases/{q(nm)}/retry"),ensure_ascii=False)[:300]); time.sleep(.5); wait(nm); await ask(nm)
    if go("askfault"):
        print("## embedding down while asking"); control(embed_fault="500",embed_left=99); await ask("生化笔记"); control(embed_left=0)
    if go("dup"):
        print("## same name"); print(json.dumps(post("/api/knowledge-bases",{"name":"生化笔记"},[("讲义.md",text.encode())]),ensure_ascii=False)[:500])
        print("## same file"); print(json.dumps(post(f"/api/knowledge-bases/{q('生化笔记')}/upload",{},[("讲义.md",text.encode())]),ensure_ascii=False)[:500]); time.sleep(.5); wait("生化笔记")
        for nm in ("a/b","  ","con","很长"*80,"名字:冒号"): print("  name",repr(nm[:12]), json.dumps(post("/api/knowledge-bases",{"name":nm},[("讲义.md",text.encode())]),ensure_ascii=False)[:300])
    if go("del"):
        print("## delete", json.dumps(http("DELETE",f"/api/knowledge-bases/{q('生化笔记')}"),ensure_ascii=False)[:300]); await ask("生化笔记")
asyncio.run(main())
