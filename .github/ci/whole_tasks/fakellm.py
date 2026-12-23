"""Fake OpenAI-compatible model. The brain plays an obedient mastery tutor."""
import asyncio, json, re, sys, time, itertools, os
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse, JSONResponse
import uvicorn
app = FastAPI()
LOG = open(os.environ.get("FAKE_LOG", "/tmp/e2e/requests.jsonl"), "a", buffering=1)
ids = itertools.count(1)
STATE = {"brain": "tutor", "fault": None, "faults_left": 0}

@app.middleware("http")
async def needs_key(req: Request, call_next):
    """With {"key": "sk-fake"} the service checks the key, as every real one does."""
    if STATE.get("key") and req.url.path.startswith("/v1/"):
        got = req.headers.get("authorization", "")
        if got != "Bearer " + STATE["key"]:
            return JSONResponse({"error": {"message": f"Incorrect API key provided: {got[7:12]}***. You can find your API key in the settings.", "type": "invalid_request_error", "code": "invalid_api_key"}}, 401)
    return await call_next(req)
@app.post("/control")
async def control(req: Request):
    STATE.update(await req.json()); return STATE

@app.get("/parts")
async def parts():
    return LOG_PARTS

@app.get("/v1/models")
async def models():
    return {"object": "list", "data": [{"id": "fake-model", "object": "model"}]}

def text_of(m):
    c = m.get("content")
    if isinstance(c, list):
        return "\n".join(p.get("text", "") for p in c if isinstance(p, dict))
    return str(c or "")

def snapshot(messages):
    """Latest mastery status, from the prompt or a mastery_status result."""
    snap = None
    for m in messages:
        t = text_of(m)
        for marker in ("[Current-turn mastery_status snapshot]", "[mastery_status after this step]"):
            i = t.find(marker)
            if i >= 0:
                j = t.find("{", i)
                try: snap = json.JSONDecoder().raw_decode(t[j:])[0]
                except Exception: pass
        if m.get("role") == "tool":
            try:
                d = json.loads(t)
                if isinstance(d, dict) and "control" in d: snap = d
            except Exception: pass
    return snap or {}

def last_user(messages):
    for m in reversed(messages):
        if m.get("role") == "user": return text_of(m)
    return ""

QN = itertools.count(1)
def quiz_args(kp, name, en=False):
    n = next(QN)
    if en:
        return {"knowledge_point_id": kp, "question_type": "choice", "question": f"Item {n}: which statement about {name} agrees with the textbook?",
          "options": [f"{name} needs its folded shape and active site to work ({n})", f"{name} only changes at very high temperature ({n})", f"{name} is never affected by acid or base ({n})", f"{name} has nothing to do with its amino acids ({n})"],
          "expected_answer": "A", "explanation": f"{name} needs its folded shape; the active site does the work."}
    return {"knowledge_point_id": kp, "question_type": "choice",
      "question": f"关于{name}，第{n}题：下列哪一项说法与课本的描述一致？",
      "options": [f"{name}依赖特定的构象与活性部位来完成功能（{n}）", f"{name}只在高温下才会出现变化（{n}）", f"{name}完全不受酸碱度的任何影响（{n}）", f"{name}与氨基酸组成没有任何关系（{n}）"],
      "expected_answer": "A", "explanation": f"{name}需要特定构象，活性部位决定它的功能。"}

def tutor(body):
    messages = body["messages"]; tools = {t["function"]["name"] for t in body.get("tools") or []}
    snap = snapshot(messages); c = snap.get("control") or {}; nxt = snap.get("next") or {}
    kp = c.get("objective_id") or nxt.get("knowledge_point_id") or ""
    name = c.get("objective_name") or nxt.get("knowledge_point_name") or "该知识点"
    last_u = max((i for i, m in enumerate(messages) if m.get("role") == "user" and "[mastery_status after" not in text_of(m)), default=0)
    after = messages[last_u + 1:]
    results = [text_of(m) for m in after if m.get("role") == "tool"]
    moved = any("[mastery_status after this step]" in text_of(m) for m in after)
    user = text_of(messages[last_u]) if messages else ""
    say = user.split("[Current-turn mastery_status")[0].strip()
    pend = c.get("pending_action") or ""
    en = not re.search(r"[\u4e00-\u9fff]", name)
    def out(text, *calls): return {"text": text, "calls": list(calls)}
    if snap.get("status") == "empty" and "mastery_build" in tools and "mastery_materials" in tools:
        notes = next((r for r in results if re.search(r"^\[A\d+", r, re.M)), "")
        if not results: return out("我先把你的资料通读一遍。", ("mastery_materials", {}))
        if notes:
            n = max(int(x) for x in re.findall(r"^\[A(?:\d+-)?(\d+)\]", notes, re.M))
            a, b, c = n // 40 + 1, n * 3 // 10, n * 6 // 10
            return out("我照着整份资料拟一份大纲。", ("mastery_build", {"path_name": "酶学", "modules": [
                {"name": "酶的作用", "objective": "能解释酶怎样工作", "knowledge_points": [{"name": "酶的活性中心", "type": "concept", "pages": [f"A{a}-{b}"]}, {"name": "米氏常数定义", "type": "memory", "pages": [f"A{b + 1}-{c}"]}]},
                {"name": "代谢", "objective": "能说出代谢怎样调节", "knowledge_points": [{"name": "代谢调节", "type": "concept", "pages": [f"A{c + 1}-{n * 13 // 15}"]}]}]}))
    if results and not moved:
        # one retry when a card was refused, otherwise close the turn
        t = results[-1]
        return out(f"（工具结果：{t[:300]}）我们继续。")
    if len(results) >= 5: return out("（本轮已做了 5 步）")
    if not results and re.search("跳过这个知识点|skip this topic", say):
        return out("好，先放一放。", ("mastery_defer_objective", {"reason": "学习者要求"})) if "mastery_defer_objective" in tools else out("我需要 mastery_defer_objective，但它不在可用工具里。")
    if not results and re.search("改大纲", say) and "mastery_mode" in tools: return out("切到大纲。", ("mastery_mode", {"mode": "outline", "reason": "改大纲"}))
    if not results and re.search("我想复习", say) and "mastery_mode" in tools: return out("切到复习。", ("mastery_mode", {"mode": "review", "reason": "复习"}))
    if not results and pend != "quiz" and pend != "ack_review" and re.search("再.*题|练习", say):
        return out("", ("mastery_practice", {"prompt": f"练习：{name}为什么依赖构象？"})) if "mastery_practice" in tools else out("我需要 mastery_practice，但它不在可用工具里。")
    if c.get("has_pending_question") and not results:
        if re.match(r"^\s*(我?选\s*)?[A-D]\b|^\s*(我?选\s*)?[A-D](?=[，。,. ]|$)", say) and "mastery_grade" in tools:
            q = (snap.get("pending_interaction") or {}).get("question_id", "")
            return out("", ("mastery_grade", {"question_id": q, "answer": say}))
        return out("这道题先放着，我回答你的问题：构象决定功能。")
    if pend == "ack_summary":
        if "mastery_next_module" in tools and re.search("继续|下一|next|continue", say, re.I):
            return out("好，进入下一章。", ("mastery_next_module", {}))
        return out(f"（本章小结：next={nxt.get('next_module_name')!r}，可用工具 {'mastery_next_module' in tools}）")
    if pend == "ack_review": return out("今天的目标已经达到。", *([("mastery_quiz", quiz_args(kp, name, en))] if re.search("再练|考我", say) else []))
    if pend == "outline":
        if re.search("开始学习|start", say) and "mastery_mode" in tools: return out("切换到学习。", ("mastery_mode", {"mode": "study", "reason": "学习者想开始"}))
        return out("大纲如上，可以改，也可以开始学习。")
    if snap.get("status") == "empty" and not results: pend = "build"
    if pend == "build":
        if "mastery_build" not in tools: return out("我需要 mastery_build，但它不在可用工具里。")
        return out("我先拟一份大纲。", ("mastery_build", {"path_name": "酶学", "modules": [{"name": "酶", "objective": "能解释酶", "knowledge_points": [{"name": "酶的活性中心", "type": "concept"}, {"name": "米氏常数定义", "type": "memory"}]}]}))
    want = {"quiz": "mastery_quiz", "explain": "mastery_explain", "restate": "mastery_explain", "reteach": "mastery_reteach",
            "micro_drill": "mastery_micro_drill", "assess": "mastery_assess", "practice": "mastery_practice"}.get(pend, "")
    if want and want not in tools:
        return out(f"我需要 {want}，但它不在可用工具里。")
    if en:
        lesson = f"### {name}\n\n**Core**: {name} depends on the folded shape and the active site.\n\n**Mechanism**: the substrate binds first and is then converted.\n\n**Example**: trypsin."
    else:
        lesson = f"### {name}\n\n**核心**：{name}依赖特定的构象与活性部位。\n\n**机制**：底物先结合，再转化。\n\n**易错点**：不要把变性和水解混为一谈。\n\n**例子**：胰蛋白酶。"
    if want == "mastery_quiz":
        return out("Let us check:" if en else "先看你掌握得怎样：", (want, quiz_args(kp, name, en)))
    if want == "mastery_explain":
        return out(lesson, (want, {"knowledge_point_id": kp, "prompt": f"Explain in your own words why {name} depends on its folded shape." if en else f"请用自己的话说明{name}为什么依赖构象。", "focus": "shape\nactive site\ndenaturation" if en else "构象\n活性部位\n变性"}))
    if want == "mastery_reteach":
        return out("", (want, {"knowledge_point_id": kp, "remediation_text": lesson}))
    if want == "mastery_micro_drill":
        return out("", (want, {"knowledge_point_id": kp, "point": "构象", "question": f"{name}的功能主要取决于？", "options": ["构象", "颜色", "体积", "气味"], "expected_answer": "A"}))
    if want == "mastery_assess":
        good = "不知道" not in user and "don't know" not in user
        return out("", (want, {"knowledge_point_id": kp, "passed": good, "score": 0.9 if good else 0.2, "feedback": "说清了构象和活性部位。" if good else "还没有说出构象。", "correct_answer": "构象决定功能", "points": "构象 ✓\n活性部位 ✓" if good else "构象 ✗\n活性部位 ✗"}))
    return out(f"（状态 {c.get('state_id')}，要求 {pend}，没有对应工具）")

def jtext(d): return {"text": json.dumps(d, ensure_ascii=False)}
def book(sys_text, u):
    """Obedient answers for the book engine, by the JSON keys its prompt asks for."""
    has=lambda *k: all(x in sys_text for x in k)
    if has('"estimated_chapters"','"scope"','target_level'): return jtext({"title":"酶学入门","description":"讲清酶如何工作。","scope":"只讲酶。","target_level":"introductory","estimated_chapters":3,"rationale":"由浅入深"})
    if has('"concept_graph"','"chapters"') or has('"chapters"','content_type'):
        ch=[("酶的活性中心","concept","n1"),("米氏方程的推导","derivation","n2"),("酶学发展史","history","n3")]
        return jtext({"concept_graph":{"nodes":[{"id":f"n{i}","label":l,"description":l,"weight":0.5} for i,l in enumerate(["活性中心","米氏方程","历史"],1)],"edges":[{"src":"n1","dst":"n2","relation":"depends_on","rationale":"先后"}]},
          "chapters":[{"title":t,"learning_objectives":[f"说清{t}"],"content_type":c,"covers":[n],"source_anchors":[],"prerequisites":[],"summary":f"{t}。"} for t,c,n in ch]})
    if "可视化代码生成器" in sys_text or "可视化代码修复器" in sys_text:
        if "html" in (u + sys_text).lower() and "渲染类型：html" in (u + sys_text).replace(" ", "") or "render_type: html" in u or "<!DOCTYPE" in sys_text and "SVG" not in sys_text[:3000]:
            return {"text": "```html\n<!DOCTYPE html><html><head><meta name=\"viewport\" content=\"width=device-width\"></head><body><button aria-label=\"开始\">开始</button><button>重置</button><script>1</script></body></html>\n```"}
        good = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50"><title>酶</title><desc>活性中心</desc><text x="5" y="20">酶</text></svg>'
        STATE["drawn"] = STATE.get("drawn", 0) + 1
        return {"text": "好的：\n```svg\n" + (good if "修复器" in sys_text else good.replace("</text>", "")) + "\n```"}
    if '"issues"' in sys_text: return jtext({"issues":[],"verdict":"ok"})
    if '"queries"' in sys_text: return jtext({"queries":["酶 活性中心","米氏方程"]})
    if '"blocks"' in sys_text: return jtext({"blocks":[{"type":"section","focus":"核心","params":{"role":"core","target_words":1200}},{"type":"animation","focus":"推导过程","transition_in":"看推导"},{"type":"figure","focus":"结构"},{"type":"code","params":{"language":"python"}},{"type":"timeline"},{"type":"quiz","params":{"num_questions":2}},{"type":"flash_cards","params":{"count":3}},{"type":"callout","params":{"variant":"key_idea"}}]})
    if '"subsections"' in sys_text: return jtext({"intro":"先看整体。","subsections":[{"heading":"结构","role":"core","focus":"活性中心","target_words":300},{"heading":"例子","role":"example","focus":"胰蛋白酶","target_words":300}],"key_takeaway":"构象决定功能"})
    if '"cards"' in sys_text or "'cards'" in sys_text: return jtext({"cards":[{"front":f"问{i}","back":f"答{i}","hint":""} for i in range(3)]})
    if '"events"' in sys_text: return jtext({"events":[{"date":str(1900+i*13),"title":f"事件{i}","description":"说明"} for i in range(4)]})
    if '"explanation"' in sys_text and '"code"' in sys_text: return jtext({"language":"python","code":"print(1)","explanation":"打印。"})
    if '"render_type"' in sys_text + u and '"visual_genre"' in sys_text + u:
        kind = (re.search(r"渲染类型已固定为：(\w+)", u) or [0, "svg"])[1]
        return jtext({"render_type":kind,"visual_genre":"structural","description":"图","data_description":"","chart_type":"","visual_elements":[],"rationale":"图"})
    if '"render_type"' in sys_text: return jtext({"render_type":"svg","description":"图","data_description":"","chart_type":"","visual_elements":[],"rationale":"图"})
    if '"candidate_concepts"' in sys_text or '"summary"' in sys_text: return jtext({"summary":"酶的概要。","candidate_concepts":["活性中心"],"coverage_gaps":[]})
    return None

@app.post("/v1/embeddings")
async def embeddings(req: Request):
    import hashlib, math
    body = await req.json(); inp = body.get("input"); inp = [inp] if isinstance(inp, str) else inp
    if STATE.get("embed_fault") and STATE.get("embed_left", 0) > 0:
        STATE["embed_left"] -= 1
        return JSONResponse({"error": {"message": "embedding " + STATE["embed_fault"]}}, int(STATE["embed_fault"]))
    if STATE.get("embed_wait"): await asyncio.sleep(float(STATE["embed_wait"]))
    data = []
    for i, t in enumerate(inp):
        v = [0.0] * 64
        t = str(t)
        for k in range(len(t) - 1): v[int(hashlib.md5(t[k:k+2].encode()).hexdigest(), 16) % 64] += 1
        norm = math.sqrt(sum(x * x for x in v)) or 1
        data.append({"object": "embedding", "index": i, "embedding": [x / norm for x in v]})
    return {"object": "list", "data": data, "model": body.get("model"), "usage": {"prompt_tokens": 10, "total_tokens": 10}}

@app.get("/search")
async def search(q: str = ""):
    """A search service of one's own (SearXNG)."""
    return {"query": q, "results": [{"title": f"{q[:40]} 第{i}条", "url": f"https://example.org/{i}", "content": "酶使反应的活化能降低，Km 是半最大速度时的底物浓度。", "engine": "scripted"} for i in (1, 2, 3)]}

@app.post("/v1/audio/speech")
async def speech(req: Request):
    from fastapi import Response
    import io, wave
    body = await req.json(); print("SPEECH", body, flush=True)
    if STATE.get("speech_fault"): return JSONResponse({"error": {"message": "voice down"}}, 503)
    b = io.BytesIO(); w = wave.open(b, "wb"); w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(b"\0\0" * 2400); w.close()
    if body.get("response_format") == "mp3":
        import subprocess
        out = subprocess.run(["ffmpeg","-loglevel","error","-i","pipe:0","-f","mp3","pipe:1"], input=b.getvalue(), capture_output=True).stdout
        return Response(out, media_type="audio/mpeg")
    return Response(b.getvalue(), media_type="audio/wav")

QUIZ_N = itertools.count(1)
def quizbrain(s, u):
    """The three quiz stages, by the label protocol in the prompt. STATE['quiz'] picks a behaviour per stage."""
    mode = STATE.get("quiz") or {}
    if "TeX" in mode.get("q", ""): pass
    if "无效" in s or "不合法的题目 JSON" in s: s += "``FINISH``"
    if "``PLAN``" in s:
        n = int((re.search(r"题目数量：(\d+)", u) or re.search(r"(?:Number of questions|Questions requested|num_questions)[^\d]*(\d+)", u) or [0, 3])[1])
        types = re.search(r"允许的题型：(.*)", u); types = [t.strip() for t in re.split("[,，、|]", types[1])] if types else []
        types = [t for t in types if t in ("choice", "concept", "fill_in_blank", "short_answer", "written", "coding")] or ["choice"]
        body = json.dumps({"analysis": "搭配", "templates": [{"question_id": f"q_{i+1}", "topic": f"酶的第{i+1}个特点", "question_type": types[i % len(types)], "difficulty": "easy"} for i in range(n)]}, ensure_ascii=False)
        m = mode.get("plan", "")
        if m == "nolabel": return {"text": body}
        if m == "fence": return {"text": "``PLAN``\n```json\n" + body + "\n```"}
        if m == "empty": return {"text": ""}
        if m == "thinkonly": return {"text": "", "think": "想了很久"}
        if m == "short": return {"text": "``PLAN``\n" + json.dumps({"analysis": "", "templates": json.loads(body)["templates"][:1]}, ensure_ascii=False)}
        return {"text": "``PLAN``\n" + body}
    if "``FINISH``" in s and re.search(r"question_type: (\w+)", u):
        t = re.search(r"question_type: (\w+)", u)[1]; k = next(QUIZ_N)
        q = {"question_type": t, "question": f"第{k}题：酶 $K_m$ 的含义是？", "correct_answer": "A" if t == "choice" else "对" if t == "concept" else "底物浓度", "explanation": "见课本。"}
        q["options"] = {"A": f"半速底物浓度{k}", "B": f"最大速度{k}", "C": f"酶浓度{k}", "D": f"温度{k}"} if t == "choice" else {}
        body = json.dumps(q, ensure_ascii=False); m = mode.get("q", "")
        if m == "tex": body = '{"question_type": "%s", "question": "求 $\\frac{1}{2}+\\sqrt{%d}$ 与 $\\theta$", "options": %s, "correct_answer": "%s", "explanation": "$\\beta$"}' % (t, k, json.dumps(q["options"], ensure_ascii=False), q["correct_answer"])
        if m == "nolabel": return {"text": body}
        if m == "fence": return {"text": "``FINISH``\n```json\n" + body + "\n```"}
        if m == "single": return {"text": "`FINISH`\n" + body}
        if m == "empty": return {"text": ""}
        if m == "badopts": q["options"] = {"A": "一", "B": "二"}; return {"text": "``FINISH``\n" + json.dumps(q, ensure_ascii=False)}
        if m == "prose": return {"text": "``FINISH``\n题目如下，希望满意：" + body + "\n祝学习顺利"}
        if m == "think": return {"text": "<think>先想</think>``FINISH``\n" + body}
        return {"text": "``FINISH``\n" + body}
    if "``FINISH``" in s and "出题" in s:
        m = mode.get("explore", "")
        if m == "nolabel": return {"text": "现在为你出题。"}
        return {"text": "``FINISH``\n现在为你出题。"}
    return None

RN = itertools.count(1)
LOG_PARTS = []
def researchbrain(s, u, body):
    """Deep research stages. STATE['research'] picks a behaviour per stage."""
    mode = STATE.get("research") or {}
    para = "酶依靠活性中心结合底物，再经过过渡态把底物转化为产物，这一过程降低了反应的活化能，因此速率显著提高，并受到温度、酸碱度和抑制剂的影响。"
    def lab(label, text, m):
        if m == "nolabel": return {"text": text}
        if m == "single": return {"text": f"`{label}`\n{text}"}
        if m == "bold": return {"text": f"**{label}**\n{text}"}
        if m == "empty": return {"text": ""}
        if m == "thinkonly": return {"text": "", "think": "想了很久"}
        if m == "length": return {"text": f"``{label}``\n{text}", "finish": "length"}
        if m == "fence": return {"text": f"``{label}``\n```json\n{text}\n```" if text.startswith("{") else f"``{label}``\n```markdown\n{text}\n```"}
        return {"text": f"``{label}``\n{text}"}
    if "``OUTLINE``" in s and "sub_topics" in s:
        return lab("OUTLINE", json.dumps({"sub_topics": [{"title": t, "overview": "概述"} for t in ("酶的结构", "酶动力学", "酶抑制")]}, ensure_ascii=False), mode.get("dec"))
    if "``OUTLINE``" in s and "block_ids" in s:
        blocks = re.findall(r"\[(block_\d+)\]", u)
        return lab("OUTLINE", json.dumps({"title": "酶学研究报告", "length": mode.get("asked"), "sections": [{"id": f"S{i+1}", "title": f"第{i+1}个主题", "intent": "说明", "block_ids": [b]} for i, b in enumerate(blocks)]}, ensure_ascii=False), mode.get("outline"))
    for label in ("INTRO", "SECTION", "CONCLUSION"):
        if f"``{label}``" in s:
            n = (re.search(r"编号[：为]+\s*(\d+)", u) or [0, "1"])[1]
            title = {"INTRO": "引言", "CONCLUSION": "结论"}.get(label) or (re.search(r"章节 \[\w+\]：(.*)", u) or [0, "章节"])[1]
            cits = re.findall(r"\[CIT-[\d-]+\]", u)
            m = mode.get("report")
            if mode.get("bad") == n: m = mode.get("badmode", "empty")
            head = f"## {n}. {title}\n\n"
            if m == "nonumber": head = f"## {title}\n\n"; m = None
            if m == "nohead": head = ""; m = None
            if m == "h1": head = f"# {n}. {title}\n\n"; m = None
            if m == "plainhead": head = f"{n}. {title}\n\n"; m = None
            if m == "bare": head = f"## {title}\n\n"; m = "nolabel"
            if m == "status500": return {"text": "", "status": 500}
            if m == "once429" and STATE.pop("once", 0): return {"text": "", "status": 429}
            if m == "once500" and STATE.pop("once", 0): return {"text": "", "status": 500}
            if m in ("once429", "once500"): m = None
            if m == "status429": return {"text": "", "status": 429}
            if m == "short": return {"text": f"``{label}``\n{head}很短。"}
            times = 3
            if mode.get("asked"):
                told = last_user(body["messages"]); shorter = re.search(r"精简到 (\d+) 字左右", told)
                times = max(1, round(int(shorter[1]) / 62)) if shorter else 7
                LOG_PARTS.append((label, n, "again" if shorter else "first", times, told[:150]))
            return lab(label, head + (para + (cits[0] if cits else "") + "\n\n") * times, m)
    if "``APPEND``" in s:
        tools = [t["function"]["name"] for t in body.get("tools") or []]; m = mode.get("block")
        if m == "error500": return {"text": "", "status": 500}
        done = any(x.get("role") == "tool" for x in body["messages"])
        if not done and m != "notool" and tools:
            name = next((t for t in ("rag", "read_source", "web_search") if t in tools), tools[0])
            args = {"query": "酶"} if name != "read_source" else {"source_id": "x"}
            return {"text": "" if m in ("nolabel", "native") else "``TOOL``\n", "calls": [(name, args)]}
        return lab("FINISH", "活性中心结合底物。" + para, m if m not in ("native", "notool") else None)
    if "ask_user" in s and "``FINISH``" in s and "澄清" in s: return lab("FINISH", "研究酶如何工作，以及抑制剂的影响。", mode.get("rephrase"))
    if "``FINISH``" in s and "首行" in s and "FINISH" in s and "INTRO" not in s and "摘要" in s: return {"text": "``FINISH``\n笔记：酶有活性中心。"}
    return None

def notesbrain(s, u):
    """Takes notes on the numbered passages of a material, three to a line."""
    if not re.search(r"从 \[\d+\] 到 \[\d+\]|from \[\d+\] to \[\d+\]", s): return None
    rows = re.findall(r"^\[(\d+)\][^\n]*\n(.*?)(?=^\[\d+\]|\Z)", u, re.M | re.S)
    out = []
    for at in range(0, len(rows), 3):
        group = rows[at:at + 3]
        marks = "、".join(m for _, t in group for m in re.findall(r"页标\d{4}", t))
        words = re.sub(r"\s+", "", re.sub(r"页标\d{4}", "", group[0][1]))[:14]
        out.append(f"[{group[0][0]}-{group[-1][0]}] {words or '小节' + group[0][0]}｜{marks}")
    return {"text": "\n".join(out), "notes": True}

def spinebrain(u):
    """An outline that names pages of the first material and leaves its beginning and its end out."""
    m = re.search(r"^## A = .*?(\d+) 页", u, re.M)
    if not m: return None
    n = int(m[1]); a, b, c = n // 40 + 1, n * 3 // 10, n * 6 // 10
    rows = [("酶的活性中心", "concept", "n1", [f"A{a}-{b}"]), ("米氏方程的推导", "derivation", "n2", [f"A{b + 1}-{c}"]), ("酶学发展史", "history", "n3", [f"A{c + 1}-{n * 13 // 15}"]), ("临床应用", "practice", "n3", [])]
    return jtext({"concept_graph": {"nodes": [{"id": f"n{i}", "label": l, "description": l, "weight": 0.5} for i, l in enumerate(["活性中心", "米氏方程", "历史"], 1)], "edges": [{"src": "n1", "dst": "n2", "relation": "depends_on", "rationale": "先后"}]},
      "chapters": [{"title": t, "learning_objectives": [f"说清{t}"], "content_type": k, "covers": [n_], "source_pages": pages, "prerequisites": [], "summary": f"{t}。"} for t, k, n_, pages in rows]})

def generic(body):
    u = last_user(body["messages"]); s = "\n".join(text_of(m) for m in body["messages"] if m.get("role") in ("system", "developer"))
    first_user = next((text_of(m) for m in body["messages"] if m.get("role") == "user"), "")
    if got := notesbrain(s, first_user): return got
    if '"source_pages"' in s and (got := spinebrain(first_user)): return got
    scripted = STATE.get("script") or []
    if scripted and (body.get("tools") or STATE.get("script_any")): return scripted.pop(0)
    got = None if STATE.get("research") is not None else quizbrain(s, next((text_of(m) for m in body["messages"] if m.get("role") == "user"), ""))
    if got: return got
    if STATE.get("research") is not None:
        got = researchbrain(s, u if "``APPEND``" in s else next((text_of(m) for m in body["messages"] if m.get("role") == "user"), ""), body)
        if got: return got
    if "BookEngine" in s or "SpineSynthesizer" in s or "SectionArchitect" in s or "SourceExplorer" in s or STATE.get("book"):
        got = book(s, u)
        if got: return got
        if "SVG" in s or "svg" in s: return {"text": "```svg\n<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"0 0 100 100\"><text x=\"10\" y=\"50\">酶</text></svg>\n```"}
        if "HTML" in s: return {"text": "```html\n<!DOCTYPE html><html><head><title>x</title></head><body><button onclick=\"this.textContent='1'\">看</button></body></html>\n```"}
        return {"text": "### 小节\n\n酶通过活性中心结合底物。"}
    if "请基于下面的材料更新摘要" in u or "Update the summary using the material below" in u or "Summarize the conversation above" in u:
        rows=[int(x) for x in re.findall(r"第(\d+)条", s + u + "".join(text_of(m) for m in body["messages"]))]
        return {"text": f"- 关键事实：摘要讲到第{min(rows)}条到第{max(rows)}条。" if rows else "- 目标：学酶。"}
    if "json" in (s + u).lower() and not body.get("tools"):
        return {"text": '{"title": "学习", "name": "学习"}'}
    if STATE.get("echo"):
        return {"text": f"第{next(RN)}次回答。你问的是：{u.strip()[-24:]}。" + "酶通过活性中心结合底物。" * int(STATE.get("echo_times") or 6)}
    return {"text": "好的，这是一个模拟回答。"}

HOST_MASTERY = ["mastery_status","mastery_quiz","mastery_explain","mastery_reteach","mastery_micro_drill","mastery_assess","mastery_practice","mastery_grade","mastery_next_module","mastery_defer_objective","mastery_mode","mastery_build","mastery_repair_question"]
def hostlesson(body):
    """A lesson of a goal that has an outline: the same tutor as before, its tools called through the Host."""
    messages = body["messages"]; snap = snapshot(messages)
    if not snap or snap.get("status") == "empty" or not (snap.get("control") or {}): return None
    allowed = set((snap["control"].get("allowed_tools") or [])) | {"mastery_status"}
    seen = dict(body); seen["tools"] = [{"function": {"name": n}} for n in HOST_MASTERY if n in allowed]
    # The Host adds its own notes as user messages; the learner's words are in the message with the snapshot.
    at = max((i for i, m in enumerate(messages) if m.get("role") == "user" and "[Current-turn mastery_status snapshot]" in text_of(m)), default=None)
    if at is None: return None
    said = text_of(messages[at]); said = said.split("The user's message:", 1)[-1].strip()
    kept = [{"role": "user", "content": said}]
    for m in messages[at + 1:]:
        if m.get("role") == "user": continue
        kept.append(m)
    results = [text_of(m) for m in kept if m.get("role") == "tool"]
    if len([m for m in messages[at + 1:] if m.get("role") == "user"]) > 6: return {"text": "（Host 提醒了 6 次以上）"}
    seen["messages"] = kept
    got = tutor(seen)
    got["calls"] = [("invoke_surface_tool", {"name": n, "arguments": a}) for n, a in got.get("calls") or []]
    return got

def hosttutor(body):
    """The tutor of a new goal, as the Host runs it: the notes first, then an outline that names pages."""
    if (got := hostlesson(body)): return got
    messages = body["messages"]
    if "mastery_materials" not in "".join(text_of(m) for m in messages if m.get("role") != "tool"): return None
    last = max((i for i, m in enumerate(messages) if m.get("role") == "user"), default=0)
    results = [text_of(m) for m in messages[last + 1:] if m.get("role") == "tool"]
    call = lambda text, name, args: {"text": text, "calls": [("invoke_surface_tool", {"name": name, "arguments": args})]}
    if not results: return call("我先把你的资料通读一遍。", "mastery_materials", {})
    if len(results) == 1 and (rows := re.findall(r"\[A(?:\d+-)?(\d+)\]", results[0])):
        n = max(map(int, rows)); a, b, c = n // 40 + 1, n * 3 // 10, n * 6 // 10
        rest = [f"{letter}1-3" if paged else letter for letter, paged in re.findall(r"## ([B-Z]) = [^\\\n]*?(\(\d+ pages\))?(?:\\n|\n)", results[0])]
        return call("我照着整份资料拟一份大纲。", "mastery_build", {"path_name": "酶学", "modules": [
            {"name": "酶的作用", "objective": "能解释酶怎样工作", "knowledge_points": [{"name": "酶的活性中心", "type": "concept", "pages": [f"A{a}-{b}"]}, {"name": "米氏常数定义", "type": "memory", "pages": [f"A{b + 1}-{c}", *(f"{x}2" for x in rest[-1:])]}]},
            {"name": "代谢", "objective": "能说出代谢怎样调节", "knowledge_points": [{"name": "代谢调节", "type": "concept", "pages": [f"A{c + 1}-{n * 13 // 15}", *rest]}]}]})
    return {"text": "大纲定好了，共两个模块。第 1–7 页是封面和目录，没有放进大纲。可以改，也可以开始学习。"}

def think(body):
    tools = {t["function"]["name"] for t in body.get("tools") or []}
    if "invoke_surface_tool" in tools and (got := hosttutor(body)): return got
    if any(t.startswith("mastery_") for t in tools) and "mastery_status" in tools: return tutor(body)
    return generic(body)

@app.post("/v1/chat/completions")
async def chat(req: Request):
    body = await req.json(); n = next(ids)
    out = think(body)
    LOG.write(json.dumps({"n": n, "t": time.time(), "tools": [t["function"]["name"] for t in body.get("tools") or []], "schema_chars": len(json.dumps(body.get("tools") or [], ensure_ascii=False)), "tool_choice": body.get("tool_choice"),
                          "messages": body["messages"], "out": out}, ensure_ascii=False) + "\n")
    if STATE.get("window"):
        said = json.dumps(body["messages"], ensure_ascii=False); wide = sum(1 for ch in said if ord(ch) > 0x2e80); need = int(wide * 0.7 + (len(said) - wide) / 4) + len(json.dumps(body.get("tools") or [], ensure_ascii=False)) // 4 + int(body.get("max_tokens") or body.get("max_completion_tokens") or 0)
        if need > STATE["window"]:
            LOG.write(json.dumps({"n": n, "refused": need, "messages": []}) + "\n")
            w = STATE["window"]
            words = {
                "dashscope": ("invalid_parameter_error", f"<400> InternalError.Algo.InvalidParameter: Range of input length should be [1, {w}]"),
                "gemini": ("INVALID_ARGUMENT", f"The input token count ({need}) exceeds the maximum number of tokens allowed ({w})."),
                "kimi": ("invalid_request_error", f"Invalid request: Your request exceeded model token limit: {w} (requested: {need})"),
                "llama": ("exceed_context_size_error", f"the request exceeds the available context size ({w} tokens), try increasing it"),
                "zhipu": ("1261", "Prompt 超长"),
                "xai": ("invalid_request_error", f"This model's maximum prompt length is {w} but the request contains {need} tokens."),
            }.get(STATE.get("words"))
            if words: return JSONResponse({"error": {"message": words[1], "type": words[0], "param": None, "code": words[0]}}, 400)
            return JSONResponse({"error": {"message": f"This model's maximum context length is {STATE['window']} tokens. However, you requested {need} tokens. Please reduce the length of the messages or completion.", "type": "invalid_request_error", "param": None, "code": "context_length_exceeded"}}, 400)
    if STATE.get("faults_after", 0) > 0:
        STATE["faults_after"] -= 1
    elif STATE.get("faults_left", 0) > 0:
        STATE["faults_left"] -= 1
        f = STATE["fault"]
        if f == "429": return JSONResponse({"error": {"message": "Rate limit reached", "type": "rate_limit"}}, 429)
        if f == "500": return JSONResponse({"error": {"message": "server exploded"}}, 500)
        if f == "402": return JSONResponse({"error": {"message": "Insufficient Balance", "type": "unknown_error", "param": None, "code": "invalid_request_error"}}, 402)
        if f == "401": return JSONResponse({"error": {"message": "Incorrect API key provided: sk-test. You can find your API key at https://platform.openai.com/account/api-keys.", "type": "invalid_request_error", "param": None, "code": "invalid_api_key"}}, 401)
        if f == "quota": return JSONResponse({"error": {"message": "You exceeded your current quota, please check your plan and billing details.", "type": "insufficient_quota", "param": None, "code": "insufficient_quota"}}, 429)
        if f == "404": return JSONResponse({"error": {"message": "The model `fake-model` does not exist or you do not have access to it.", "type": "invalid_request_error", "param": None, "code": "model_not_found"}}, 404)
        if f == "context": return JSONResponse({"error": {"message": "This model's maximum context length is 8192 tokens. However, your messages resulted in 99999 tokens.", "code": "context_length_exceeded", "type": "invalid_request_error"}}, 400)
        if f == "vision": return JSONResponse({"error": {"message": "unknown variant `image_url`, expected `text`", "type": "invalid_request_error"}}, 400)
        out = {**out, "fault": f}
    if out.get("status"): return JSONResponse({"error": {"message": "server exploded"}}, out["status"])
    fault = out.get("fault")
    calls = [{"id": f"call_{n}_{i}", "type": "function", "function": {"name": a, "arguments": b if isinstance(b, str) else json.dumps(b, ensure_ascii=False)}} for i, (a, b) in enumerate(out.get("calls") or [])]
    if fault == "empty": out = {"text": ""}; calls = []
    def size(value):
        said = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False); wide = sum(1 for ch in said if ord(ch) > 0x2e80)
        return int(wide * 0.7 + (len(said) - wide) / 4)
    sent, told = size(body["messages"]) + size(body.get("tools") or []), size(str(out.get("text") or "")) + 20
    usage = {"prompt_tokens": sent, "completion_tokens": told, "total_tokens": sent + told}
    base = {"id": f"cmpl-{n}", "created": int(time.time()), "model": body.get("model", "fake-model")}
    if not body.get("stream"):
        msg = {"role": "assistant", "content": out.get("text") or None}
        if calls: msg["tool_calls"] = calls
        return {**base, "object": "chat.completion", "choices": [{"index": 0, "message": msg, "finish_reason": "tool_calls" if calls else out.get("finish", "stop")}], "usage": usage}
    async def gen():
        def ev(delta, fin=None): return "data: " + json.dumps({**base, "object": "chat.completion.chunk", "choices": [{"index": 0, "delta": delta, "finish_reason": fin}]}, ensure_ascii=False) + "\n\n"
        yield ev({"role": "assistant", "content": ""}); await asyncio.sleep((STATE.get("delay") or 0) * 4)
        t = out.get("text") or ""
        slow = (STATE.get("note_delay") or 0) / max(1, len(t) / 20) if out.get("notes") else 0
        if out.get("think"): yield ev({"reasoning_content": out["think"]})
        for i in range(0, len(t), 20):
            yield ev({"content": t[i:i+20]}); await asyncio.sleep((STATE.get("delay") or 0) + slow)
            if fault == "cut" and i >= 20: raise ConnectionError("cut")
        for i, c in enumerate(calls):
            yield ev({"tool_calls": [{"index": i, "id": c["id"], "type": "function", "function": {"name": c["function"]["name"], "arguments": ""}}]} if fault != "noindex" else {"tool_calls": [{"id": c["id"], "type": "function", "function": c["function"]}]})
            if fault == "noindex": continue
            a = c["function"]["arguments"]
            for k in range(0, len(a), 60): yield ev({"tool_calls": [{"index": i, "function": {"arguments": a[k:k+60]}}]})
        yield ev({}, "tool_calls" if calls else out.get("finish", "stop"))
        yield "data: " + json.dumps({**base, "object": "chat.completion.chunk", "choices": [], "usage": usage}) + "\n\n"
        yield "data: [DONE]\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")
if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=9911, log_level="warning")
