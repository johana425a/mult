"""Import every kind of reading material and read it back."""
import io, json, sys, time, uuid, urllib.request, urllib.error, zipfile
import files as F
from drive import http, API, SLOWER
def upload(name, data, reuse=True):
    b=uuid.uuid4().hex
    body=(f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\nContent-Type: application/octet-stream\r\n\r\n').encode()+data+f"\r\n--{b}--\r\n".encode()
    req=urllib.request.Request(API+f"/api/reading/materials?reuse={'true' if reuse else 'false'}",data=body,headers={"Content-Type":f"multipart/form-data; boundary={b}"})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req,timeout=60*SLOWER) as r: return json.loads(r.read())
    except urllib.error.HTTPError as e: return {"HTTP":e.code,"body":e.read().decode()[:400]}
def epub():
    b=io.BytesIO()
    with zipfile.ZipFile(b,"w") as z:
        z.writestr("mimetype","application/epub+zip")
        z.writestr("META-INF/container.xml",'<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/c.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
        z.writestr("OEBPS/c.opf",'<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="i"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>酶学入门</dc:title><dc:identifier id="i">x</dc:identifier><dc:language>zh</dc:language></metadata><manifest><item id="a" href="a.xhtml" media-type="application/xhtml+xml"/><item id="b" href="b.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="a"/><itemref idref="b"/></spine></package>')
        for n,t,x in (("a","第一章 酶","酶是生物催化剂。"),("b","第二章 动力学","Km 是半最大速度时的底物浓度。")):
            z.writestr(f"OEBPS/{n}.xhtml",f'<html xmlns="http://www.w3.org/1999/xhtml"><head><title>{t}</title></head><body><h1>{t}</h1><p>{x*20}</p></body></html>')
    return b.getvalue()
CASES=[("论文.pdf",F.pdf(3)),("教材300页.pdf",F.pdf(300)),("扫描.pdf",F.scanned(2)),("空白扫描.pdf",F.pdf(2,image=True)),("加密.pdf",F.pdf(2,password="x")),("坏的.pdf",b"%PDF-1.4 broken"),
 ("讲义.docx",F.docx()),("课件.pptx",F.pptx()),("数据.xlsx",F.xlsx()),("书.epub",epub()),("坏.epub",b"PK\x03\x04nope"),("笔记.md","# 酶\n\n## 动力学\n\nKm 是底物浓度。\n\n## 抑制\n\n竞争性抑制 Km 变大。\n".encode()),
 ("笔记.txt","别构效应使曲线呈 S 形。\n\n第二段。".encode("gbk")),("空.txt",b""),("空白.txt","  \n ".encode()),("页.html","<html><body><h1>题</h1><p>正文一</p></body></html>".encode()),("旧.doc",b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"+b"0"*600),("图.png",F.png()),("x.exe",b"MZ"),("CON.txt","保留名".encode()),("无扩展名","正文".encode()),
 ("a"*240+".txt","长名".encode()),("字幕.srt","1\n00:00:01,000 --> 00:00:03,000\n你好\n".encode())]
if __name__=="__main__":
    only=sys.argv[1:]; ids={}
    for name,data in CASES:
        if only and name not in only: continue
        t=time.time(); d=upload(name,data); dt=time.time()-t
        if "HTTP" in d: print(f"{name[:20]:20} {dt:5.1f}s HTTP {d['HTTP']} {d['body']}"); continue
        mid=d.get("material_id") or d.get("id"); n=d.get("unit_count") or 0; ids[name]=mid
        u1=http("GET",f"/api/reading/materials/{mid}/units/1"); ul=http("GET",f"/api/reading/materials/{mid}/units/{n}") if n else {}; o=http("GET",f"/api/reading/materials/{mid}/units/{n+1}")
        print(f"{name[:20]:20} {dt:5.1f}s units={n} mode={d.get('render_mode')} title={d.get('title')!r} notes={ {k:v for k,v in d.items() if k in('warning','notice','text_status','extraction','has_text','status','error')} }\n      u1={str(u1.get('text',u1))[:70]!r} last={str(ul.get('text',ul))[:50]!r} past={o}")
    json.dump(ids,open("/tmp/e2e/rd_ids.json","w"),ensure_ascii=False)
