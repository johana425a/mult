import asyncio, json, sys, time
from drive import turn, http
from chat import control, seen
CASES={ "plain":{}, "tex":{"q":"tex"}, "fence":{"plan":"fence","q":"fence"}, "nolabel":{"plan":"nolabel","q":"nolabel","explore":"nolabel"}, "single":{"q":"single"}, "prose":{"q":"prose"}, "think":{"q":"think"}, "badopts":{"q":"badopts"}, "qempty":{"q":"empty"}, "planempty":{"plan":"empty"}, "planthink":{"plan":"thinkonly"}, "short":{"plan":"short"} }
def results(r):
    for e in reversed(r["events"]):
        if e.get("type")=="result": return e.get("metadata") or {}
    return {}
async def run(name, mode, cfg=None, content="酶动力学", **kw):
    control(quiz=mode); n=len(seen(10**7)); t=time.time()
    r=await turn(content, capability="deep_question", config={"mode":"custom","topic":content,"num_questions":2,"difficulty":"auto","question_types":[],**(cfg or {})}, **kw)
    q=seen(10**7)[n:]; control(quiz={})
    res=(results(r).get("summary") or {}).get("results") or []
    print(f"## {name}: {time.time()-t:.1f}s requests={len(q)} status={(r.get('done') or {}).get('status')} questions={len(res)} ok={[x.get('success') for x in res]}")
    print("   text:", r["text"][:300].replace("\n"," | "))
    for x in res[:2]: print("   Q:", json.dumps(x.get("qa_pair"),ensure_ascii=False)[:330])
    errs=[(e.get("content"),{k:v for k,v in (e.get("metadata") or {}).items() if k in ("error_code","retryable","turn_terminal","code")}) for e in r["events"] if e.get("type")=="error"]
    print("   errors:", errs[:4], "warn:", [w[:120] for w in r["progress"][:4]])
    return r
if __name__=="__main__":
    async def main():
        for name in (sys.argv[1:] or CASES): await run(name, CASES[name])
    asyncio.run(main())
