import asyncio, json, sys, time
from drive import turn, http
from chat import control, seen, att
import files as F
from quiz import run, results
async def faults():
    for name,f,k in (("500 once","500",1),("500 x3","500",3),("429 once","429",1),("cut mid","cut",1),("500 forever","500",40),("context","context",1)):
        control(fault=f, faults_left=k); await run(name, {}); control(faults_left=0)
async def types():
    await run("types", {}, {"num_questions":6,"question_types":["choice","concept","fill_in_blank","short_answer","written","coding"]})
    await run("counts bad", {}, {"num_questions":3,"question_types":["choice","concept"],"per_type_counts":{"choice":5}})
    await run("zero", {}, {"num_questions":0})
    await run("hundred", {}, {"num_questions":12})
    await run("empty topic", {}, {"topic":""}, content="")
async def mimic():
    await run("mimic none", {}, {"mode":"mimic"})
    await run("mimic pdf", {}, {"mode":"mimic"}, attachments=[att("试卷.pdf", F.pdf(2), "application/pdf")])
    await run("mimic scan", {}, {"mode":"mimic"}, attachments=[att("扫描.pdf", F.scanned(), "application/pdf")])
    await run("mimic broken", {}, {"mode":"mimic"}, attachments=[att("坏的.pdf", b"%PDF-1.4 broken", "application/pdf")])
    await run("mimic docx", {}, {"mode":"mimic"}, attachments=[att("试卷.docx", F.docx(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")])
    await run("custom docx", {}, {}, attachments=[att("试卷.docx", F.docx(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")])
async def main():
    for n in sys.argv[1:]: await globals()[n]()
asyncio.run(main())
