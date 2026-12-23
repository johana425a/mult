import asyncio, json, sys, time
from drive import turn
from chat import control, seen
inv=lambda n,a:["invoke_surface_tool",{"name":n,"arguments":a}]
CASES={
 "normal":[{"text":"","calls":[inv("solve_plan",{"analysis":"求最值","steps":[{"goal":"求导"},{"goal":"代回"}]})]},{"text":"","calls":[inv("solve_finish_step",{"step_id":"S1","summary":"2x"})]},{"text":"","calls":[inv("solve_finish_step",{"step_id":"S2","summary":"0"})]},{"text":"最小值是 **0**。"}],
 "string_steps":[{"text":"","calls":[inv("solve_plan",{"analysis":"求最值","steps":"1. 求导\n2. 代回"})]},{"text":"","calls":[inv("solve_finish_step",{"step_id":"1","summary":"2x"})]},{"text":"最小值是 **0**。"}],
 "no_analysis":[{"text":"","calls":[inv("solve_plan",{"steps":["求导","代回"]})]},{"text":"最小值是 **0**。"}],
 "no_step_id":[{"text":"","calls":[inv("solve_plan",{"analysis":"a","steps":["求导","代回"]})]},{"text":"","calls":[inv("solve_finish_step",{"summary":"2x"})]},{"text":"最小值是 **0**。"}],
 "no_plan":[{"text":"最小值是 **0**。"}],
 "plan_only_silent":[{"text":"","calls":[inv("solve_plan",{"analysis":"a","steps":["求导"]})]},{"text":""}],
 "many_rounds":[{"text":"","calls":[inv("solve_plan",{"analysis":"a","steps":["求导"]})]}]+[{"text":f"第{i}轮","calls":[["surface_tools",{}]]} for i in range(30)]+[{"text":"最小值是 **0**。"}],
}
async def main():
    for name in (sys.argv[1:] or CASES):
        control(script=json.loads(json.dumps(CASES[name]))); n=len(seen(10**7)); t=time.time()
        r=await turn("求 y=x^2 的最小值",capability="deep_solve",tools=["rag","code_execution"]); q=seen(10**7)[n:]; control(script=[])
        print(f"## {name}: {time.time()-t:.1f}s requests={len(q)} text={r['text'][-200:]!r} status={(r.get('done') or {}).get('status')} errors={r['errors']} warn={r['progress']}")
        for x in r["tools"][:8]: print("    ", str(x)[:230].replace("\n"," "))
asyncio.run(main())
