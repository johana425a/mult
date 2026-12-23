import asyncio, json, sys, time
from drive import turn, http
from chat import control, seen
CASES={ "plain":{}, "nolabel":{"dec":"nolabel","outline":"nolabel","report":"nolabel","block":"nolabel","rephrase":"nolabel"}, "native":{"block":"native"}, "notool":{"block":"notool"},
 "nonumber":{"report":"nonumber"}, "nohead":{"report":"nohead"}, "h1":{"report":"h1"}, "plainhead":{"report":"plainhead"}, "bare":{"report":"bare"}, "single":{"report":"single"}, "bold":{"report":"bold"}, "fence":{"report":"fence","dec":"fence","outline":"fence"},
 "length":{"report":"length"}, "badsec":{"bad":"3"}, "badlen":{"bad":"3","badmode":"length"}, "bad500":{"bad":"3","badmode":"status500"}, "once429":{"bad":"3","badmode":"once429"}, "once500":{"bad":"3","badmode":"once500"}, "bad429":{"bad":"3","badmode":"status429"}, "badintro":{"bad":"1"}, "badend":{"bad":"5"}, "outempty":{"outline":"empty","dec":"empty"}, "think":{"outline":"thinkonly","dec":"thinkonly"}, "blockempty":{"block":"empty"}, "block500":{"block":"error500"} }
def result(r):
    for e in reversed(r["events"]):
        if e.get("type")=="result": return e.get("metadata") or {}
    return {}
def errs(r): return [(e.get("content"),{k:v for k,v in (e.get("metadata") or {}).items() if k in ("error_code","retryable","code","turn_terminal")}) for e in r["events"] if e.get("type")=="error"]
async def run(name, mode, fault=None, tools=("web_search",), show=500, content="酶是怎样工作的", **kw):
    control(research=mode, once=1, **(fault or {})); n=len(seen(10**7)); t=time.time()
    cfg={"mode":"report","depth":"quick"}
    r=await turn(content, capability="deep_research", config=cfg, tools=list(tools), **kw)
    o=result(r); n1=len(seen(10**7))-n
    print(f"## {name}: outline {time.time()-t:.1f}s requests={n1} status={(r.get('done') or {}).get('status')} preview={o.get('outline_preview')} subs={[x['title'] for x in o.get('sub_topics') or []]} topic={str(o.get('topic'))[:40]} text={r['text'][:80]!r} errs={errs(r)} warn={r['progress'][:3]}")
    if not o.get("outline_preview"): control(research=None); return r
    t=time.time(); n=len(seen(10**7))
    r=await turn(o["topic"], capability="deep_research", config={**cfg,"confirmed_outline":o["sub_topics"]}, tools=list(tools), session=r["session"], **kw)
    o=result(r); q=len(seen(10**7))-n
    print(f"   report {time.time()-t:.1f}s requests={q} status={(r.get('done') or {}).get('status')} meta={ {k:v for k,v in (o.get('metadata') or {}).items() if k in ('citation_count','partial','failed_block_count','unwritten_parts')} } len={len(r['text'])}")
    print("   tail:", r["text"][-160:].replace("\n","|")); print("   heads:", [l for l in r["text"].split("\n") if l.startswith("#")])
    print("   errs:", errs(r), "warn:", [w[:140] for w in r["progress"][:6]])
    control(research=None); return r
if __name__=="__main__":
    async def main():
        for name in (sys.argv[1:] or CASES): await run(name, CASES[name])
    asyncio.run(main())
