"""course.py zh|en wrong=1,4 typed=2 turns=N : a learner walks a two-chapter course."""
import asyncio, sys
from drive import *
P="/api/mastery-paths"
opts=dict(a.split("=") for a in sys.argv[1:] if "=" in a); en="en" in sys.argv
wrong={int(x) for x in opts.get("wrong","").split(",") if x}; typed={int(x) for x in opts.get("typed","").split(",") if x}
N=int(opts.get("turns",30)); click=int(opts.get("click",0)); fail_explain={int(x) for x in opts.get("failx","").split(",") if x}
Z=[{"name":"蛋白质","objective":"能解释","knowledge_points":[{"name":"肽键定义","type":"memory"},{"name":"蛋白质构象","type":"concept"}]},{"name":"酶","objective":"能解释","knowledge_points":[{"name":"酶的活性中心","type":"memory"}]}]
E=[{"name":"Cell signalling","objective":"explain it","knowledge_points":[{"name":"Peptide bond","type":"memory"},{"name":"Protein folding","type":"concept"}]},{"name":"Enzymes","objective":"explain","knowledge_points":[{"name":"Active site","type":"procedure"}]}]
GO="continue" if en else "继续"; EX="Because the substrate binds at the active site; when the shape is lost the active site is gone." if en else "因为底物要在活性部位结合，构象一变，活性部位就没了，所以变性后失活。"
async def main():
    t=http("POST",P+"/topics",{"name":"Bio" if en else "生化","goal":"x","modules":E if en else Z}); pid=t["id"] if "id" in t else t["path_id"]
    base=dict(capability="mastery_path",workspace_mode="mastery",mastery_path_id=pid,language="en" if en else "zh")
    o=await turn("Start" if en else "开始学习",**base,mastery_session_mode=opts.get("mode","study")); s=o["session"]; last=None; same=0; nq=nx=0
    for i in range(N):
        card=o["cards"][-1] if o["cards"] else (None,None); drill=card[1] if card[0]=="mastery_explain" and card[1].get("progress") else None; pr=http("GET",P+f"/progress/{pid}")
        st=pr.get("control_state"); sig=(st,len(pr.get("quiz_attempts") or []),pr.get("current_module_id"),card[0])
        same=same+1 if sig==last else 0; last=sig
        print(f"{i:2} {str(st):15} m{str(pr.get('current_module_id'))[-1:]} cards={[c[0] for c in o['cards']]} tools={[t for t in o['tools'] if not str(t).startswith('->')]} err={o['errors']} text={o['text'][-110:]!r}")
        if same>=3: print("   STUCK"); break
        if "last" in o["text"] or "next=''" in o["text"]: print("   COURSE FINISHED"); break
        kw={}
        if card[0]=="mastery_question":
            q=card[1]; good=[op["label"] for op in q["options"] if any(w in op["body"] for w in ("构象","folded shape"))][0]; bad=[op["label"] for op in q["options"] if op["label"]!=good][0]
            lab=bad if nq in wrong else good; ty=nq in typed; print(f"      q{nq} {'WRONG' if nq in wrong else 'right'} {'typed' if ty else 'card'} {q['prompt'][:60] if 'prompt' in q else q.get('question','')[:60]}"); nq+=1
            msg=f"我选{lab}" if ty and not en else lab
            if not ty: kw["mastery_answer"]={"question_id":q["question_id"],"text":lab}
        elif drill and "typedrill" in sys.argv: msg="A"; print("      drill typed",msg)
        elif drill:
            r=http("POST",P+f"/topics/{pid}/micro-drill/result",{"point_id":drill.get("point_id"),"answer":"A"}); print("      drill:",str(r)[:200]); msg="继续下一个错点。"
        elif card[0]=="mastery_explain" and card[1].get("kind")!="reteach":
            msg=("I don't know" if en else "不知道") if nx in fail_explain else EX; nx+=1
        elif st=="module_summary" and click:
            r=http("POST",P+f"/progress/{pid}/module-summary/action",{"action":"continue","module_id":pr["current_module_id"],"session_id":s}); print("      click:",str(r)[:120]); msg=GO
        else: msg=GO
        o=await turn(msg,s,**base,**kw)
    pr=http("GET",P+f"/progress/{pid}"); print("mastery",pr.get("mastery_levels"),pr.get("qualitative_mastery"),"attempts",[(a["is_correct"]) for a in pr.get("quiz_attempts",[])])
asyncio.run(main())
