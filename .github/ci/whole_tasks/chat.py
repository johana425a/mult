"""Everyday chat with attachments against the real backend and Harness Host."""
import asyncio, json, sys, time
from drive import http, turn, show
import files as F, urllib.request
def control(**kw):
    req=urllib.request.Request("http://127.0.0.1:9911/control", data=json.dumps(kw).encode(), headers={"Content-Type":"application/json"})
    urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req).read()
def seen(k=1):
    """The last k requests the model received."""
    return [json.loads(l) for l in open("/tmp/e2e/requests.jsonl")][-k:]
def att(name, data, mime, kind=None):
    return {"type": kind or ("image" if mime.startswith("image/") else "file"), "filename": name, "mime_type": mime, "base64": F.b64(data)}
async def main():
    r=await turn("你好，解释一下 Km"); show("plain", r)
    cases=[("docx", [att("讲义.docx", F.docx(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")], "米氏常数"),
      ("pptx", [att("课件.pptx", F.pptx(), "application/vnd.openxmlformats-officedocument.presentationml.presentation")], "糖酵解"),
      ("xlsx", [att("数据.xlsx", F.xlsx(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")], "底物"),
      ("pdf", [att("论文.pdf", F.pdf(3), "application/pdf")], "底物浓度"),
      ("scan", [att("扫描.pdf", F.scanned(), "application/pdf")], ""),
      ("flat", [att("空白扫描.pdf", F.pdf(2, image=True), "application/pdf")], ""),
      ("doc", [att("旧.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"+b"0"*600, "application/msword")], ""),
      ("big", [att("教材.pdf", F.pdf(200), "application/pdf")], "底物浓度"),
      ("locked", [att("加密.pdf", F.pdf(2, password="x"), "application/pdf")], ""),
      ("broken", [att("坏的.pdf", b"%PDF-1.4 broken", "application/pdf")], ""),
      ("empty", [att("空.txt", b"", "text/plain")], ""),
      ("gbk", [att("笔记.txt", "别构效应使曲线呈 S 形".encode("gbk"), "text/plain")], "别构效应"),
      ("png", [att("图.png", F.png(), "image/png")], ""),
      ("zip", [att("包.zip", F.zipped(), "application/zip")], ""),
      ("exe", [att("x.exe", b"MZ", "application/x-msdownload")], ""),
      ("two", [att("讲义.docx", F.docx(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"), att("图.png", F.png(), "image/png")], "米氏常数"),
      ]
    only=sys.argv[1:] 
    for name, files, want in cases:
        if only and name not in only: continue
        n=len(seen(10**6)); t=time.time()
        r=await turn("总结这个文件", attachments=files); 
        reqs=seen(10**6)[n:]; hit=want and any(want in json.dumps(q["messages"],ensure_ascii=False) for q in reqs)
        print(f"\n## {name}: {time.time()-t:.1f}s text={r['text'][:120]!r} found={hit if want else '-'} requests={len(reqs)} errors={r['errors']} warn={r['progress']}")
        if want and not hit and reqs: print(json.dumps(reqs[-1]["messages"][-1],ensure_ascii=False)[:1500])
        if not want and reqs: b=json.dumps(reqs[0]["messages"],ensure_ascii=False); k=b.find("\\n- id="); print("   manifest:", b[k:k+900]) if k>0 else print("   last user:", json.dumps(reqs[-1]["messages"][-1],ensure_ascii=False)[-0:])
if __name__=="__main__": asyncio.run(main())
