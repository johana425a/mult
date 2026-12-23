"""A whole book with the simulated model: create, confirm, compile, change, export."""
import json, sys, time
from drive import http, SLOWER
from chat import control, seen
W="ws_270fa4f1ffff5cfd938eb090972a208c"
J=lambda x,n=600: json.dumps(x,ensure_ascii=False)[:n]
def src(path): return {"kind":"workspace_file","source_id":path,"label":path.split("/")[-1],"metadata":{"workspace_id":W,"path":path}}
def new(intent, **kw):
    t=time.time(); r=http("POST","/api/books",{"user_intent":intent,"language":"zh","source_mode":kw.pop("source_mode","general"),**kw}); print(f"create {time.time()-t:.1f}s", J(r,300)); return r
def step(name, path, body):
    t=time.time(); r=http("POST","/api/books/"+path,body); print(f"{name} {time.time()-t:.1f}s", J(r,260)); return r
def book(id): return http("GET",f"/api/books/{id}")
def rev(id): return book(id)["book"]["revision"]
def compiled(id, limit=100):
    t=time.time()
    while time.time()-t<limit*SLOWER:
        b=book(id); st=[p["status"] for p in b["pages"]]
        if b["pages"] and all(s in("ready","error","partial") for s in st): break
        time.sleep(1)
    print(f"compiled {time.time()-t:.1f}s", st); return b
def show(b):
    for p in b["pages"]:
        print("PAGE",p["title"],p["status"],p.get("error"))
        for x in p["blocks"]: print("   ",x["type"],x["status"],(x.get("error") or "")[:140],J(x.get("payload"),170), J((x.get("metadata") or {}).get("failure"),100))
def make(intent, **kw):
    r=new(intent,**kw); id=(r.get("book") or {}).get("id")
    if not id: return None
    step("proposal","confirm-proposal",{"book_id":id,"expected_revision":rev(id)}); step("spine","confirm-spine",{"book_id":id,"expected_revision":rev(id)})
    return id
if __name__=="__main__":
    n=len(seen(10**7)); control(book=1)
    id=make("用我的讲义写一本酶学入门", source_mode="materials", source_refs=[src("讲义/笔记.md"),src("讲义/糖代谢.docx"),src("讲义/课本.pdf")])
    if id:
        b=compiled(id); show(b); print(id)
        import os; os.system(f"python bookinfo.py {id}")
        qs=seen(10**7)[n:]; print("requests",len(qs),[sum(len(m["content"]) if isinstance(m["content"],str) else 0 for m in q["messages"]) for q in qs][:12])
