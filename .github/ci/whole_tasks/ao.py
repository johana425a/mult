import asyncio, json, sys
from drive import http, turn, show
from chat import control
S=json.dumps({"title":"酶","segments":[{"speaker":"host","text":"今天讲酶。"},{"speaker":"expert","text":"酶降低活化能。","source_ids":["S1"]}]},ensure_ascii=False)
async def main():
    kbs=[k.get("name") for k in http("GET","/api/knowledge-bases")["knowledge_bases"]] if isinstance(http("GET","/api/knowledge-bases"),dict) else http("GET","/api/knowledge-bases"); print(str(kbs)[:300])
    kb=sys.argv[1]
    for fault in (None,1):
        control(speech_fault=fault, script_any=1, script=[{"text":S}])
        r=await turn("酶", capability="audio_overview", knowledge_bases=[kb]); show("ao",r)
        print("done", (r.get("done") or {}).get("status")); 
        for e in r["events"]:
            if e["type"] in ("result","sources"): print(e["type"], json.dumps(e["metadata"],ensure_ascii=False)[:700])
        s=http("GET",f"/api/sessions/{r['session']}"); m=(s.get("messages") or [])[-1]; print("saved:", repr(m.get("content"))[:300])
    control(script_any=None, script=[], speech_fault=None)
asyncio.run(main())
