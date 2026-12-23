"""Visualisations in the chat, as models really answer."""
import asyncio, json, sys, time
from drive import http, turn
from chat import control, seen
def sub(kind, payload, **kw): return {"text":"","calls":[["submit_visualization",{"visualizer":kind,"payload":payload,"title":"酶","description":"看活性中心",**kw}]]}
SVG='<svg viewBox="0 0 100 50"><text x="5" y="20">酶 & 底物</text></svg>'
HTML='<!DOCTYPE html><html><head><meta name="viewport" content="width=device-width"></head><body><button aria-label="开始">开始</button><script>1</script></body></html>'
CHART='{"type":"bar","data":{"labels":["a"],"datasets":[{"data":[1]}]}}'
CASES={
 "good svg":(sub("svg",SVG),),
 "Chart.js name, object payload, no label":(sub("Chart.js",json.loads(CHART)),),
 "chart as JS":(sub("chartjs","{type:'bar', data:{labels:['a'], datasets:[{label:'v',data:[1,2],}]}, options:{plugins:{tooltip:{callbacks:{label:(c)=>c.raw}}}}}"),),
 "html without reset, then nothing":(sub("html",HTML),{"text":"好了。"}),
 "html without reset twice":(sub("html",HTML),sub("html",HTML)),
 "broken twice":(sub("svg","<svg><text>"),sub("svg","<svg><text>"),{"text":"画不出来。"},{"text":"画不出来。"},{"text":"画不出来。"}),
 "broken, then good":(sub("svg","<svg><text>"),sub("svg",SVG)),
 "in the answer":({"text":"这是图：\n```mermaid\ngraph TD\n A[酶(E)] --> B\n```\n希望有用。"},),
 "only words, then in the answer":({"text":"我来画。"},{"text":"```svg\n"+SVG+"\n```"}),
 "only words":({"text":"我来画。"},{"text":"我还是只说话。"},{"text":"我还是只说话。"}),
 "empty":({"text":""},{"text":""},{"text":""}),
 "cut off call":({"text":"","calls":[["submit_visualization",'{"visualizer":"html","payload":"<!DOCTYPE html><html><body><script>var a=']],"finish":"length"},sub("svg",SVG)),
}
async def main():
    for name,script in CASES.items():
        if len(sys.argv)>1 and sys.argv[1] not in name: continue
        n=len(seen(10**7)); control(script=list(script)); t=time.time()
        r=await turn("画一张酶和底物结合的图", capability="visualize", config={"render_mode":"auto"})
        res=[e for e in r["events"] if e.get("type")=="result"]; md=(res[-1].get("metadata") or {}) if res else {}
        print(f"\n## {name}: {time.time()-t:.1f}s requests={len(seen(10**7))-n} status={(r.get('done') or {}).get('status')} render={md.get('render_type')} data={str((md.get('payload') or {}).get('data'))[:150]!r}")
        print("   text",r["text"][:160].replace("\n","⏎"),"| tools",[x[:140] for x in r["tools"]],"| warn",r["progress"])
        for e in r["errors"]: print("   ERR",e[:400])
    control(script=[])
asyncio.run(main())
