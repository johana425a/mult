"""Attachments of every kind a learner may drop into a chat."""
import base64, io, zipfile
def b64(b): return base64.b64encode(b).decode()
def pdf(pages, text="Km 是酶促反应速度达到最大反应速度一半时的底物浓度。", image=False, password=None):
    import fitz
    d = fitz.open()
    for i in range(pages):
        pg = d.new_page()
        if image:
            pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 300, 300)); pix.clear_with(200); pg.insert_image(pg.rect, pixmap=pix)
        else:
            pg.insert_text((50, 80), f"Page {i+1}", fontsize=14); pg.insert_textbox(fitz.Rect(50, 100, 550, 700), (text + " ") * 12, fontname="china-s", fontsize=11)
    return d.tobytes(**({"encryption": fitz.PDF_ENCRYPT_AES_256, "user_pw": password, "owner_pw": password} if password else {}))
def docx():
    from docx import Document
    d = Document(); d.add_heading("酶动力学", 1); d.add_paragraph("米氏常数反映亲和力。"); t = d.add_table(1, 2); t.cell(0, 0).text = "Km"; t.cell(0, 1).text = "5 mM"
    b = io.BytesIO(); d.save(b); return b.getvalue()
def pptx():
    from pptx import Presentation
    p = Presentation(); s = p.slides.add_slide(p.slide_layouts[1]); s.shapes.title.text = "糖酵解"; s.placeholders[1].text = "十步反应，净产 2 ATP"
    b = io.BytesIO(); p.save(b); return b.getvalue()
def xlsx():
    from openpyxl import Workbook
    w = Workbook(); w.active.append(["底物", "速度"]); w.active.append([1, 2.5]); b = io.BytesIO(); w.save(b); return b.getvalue()
def png(size=64):
    from PIL import Image
    b = io.BytesIO(); Image.new("RGB", (size, size), (200, 80, 80)).save(b, "PNG"); return b.getvalue()
def zipped():
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z: z.writestr("a.txt", "压缩包里的笔记：别构效应")
    return b.getvalue()
def scanned(pages=2):
    """A real scan: rendered text pages kept only as pictures."""
    import fitz
    src = fitz.open(stream=pdf(pages), filetype="pdf"); d = fitz.open()
    for p in src:
        p.insert_text((50,60+20*0), ""); pix = p.get_pixmap(dpi=150); q = d.new_page(width=p.rect.width, height=p.rect.height); q.insert_image(q.rect, stream=pix.tobytes("jpeg"))
    return d.tobytes()
