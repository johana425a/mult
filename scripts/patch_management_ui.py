"""Install the management controls into both entry points of the bundled Next frontend.

Run with the bundled Python. Rebuilds replace only marked sections. Each marker
includes the previous output hash so concurrent changes are never overwritten.

The controls are part of the web source (components/education/AccessLevelControl,
DesktopControls and HarnessWorkspaceAgent). A frontend built from that source
carries SOURCE_MARKERS; for such a build this script changes nothing and exits 0
("already included"), with or without --check. Only an older installed bundle,
identified by its pinned chunk names, is patched.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "integration/frontend"
SHARED = "2516-3b2c4df6d76ef08e.js"
PAGE = "app/(workspace)/workspace-agent/page-c625e2751b094ba2.js"
# Emitted by components/education/DesktopControls.tsx (AccessLevelControl and
# the workspace agent form). Both must be present somewhere in the build.
SOURCE_MARKERS = ("deepsteam-desktop-controls-v1", "deepsteam-workspace-agent-v1")


def read(name):
    return (STATIC / name).read_text(encoding="utf-8").strip() + "\n"


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:20]


def plan(shared):
    """Anchor -> replacement for one entry point (shared chat bundle or workspace page)."""
    require, react, jsx, modal = ("r", "s", "n", "i") if shared else ("s", "n", "r", "o")
    changes = {}

    def edit(key, old, new):
        if key in changes:
            raise ValueError("Duplicate key")
        changes[key] = old, new

    # The shared chat bundle and the workspace entry each carry copies of
    # modules 92671 and 95836. Either one may be cached first on navigation.
    header = 'function m({disabled:e,onChange:t,compact:' + require + '}){'
    controls = read("background_jobs.js") + read("management_controls.js")
    controls += f"""
const DsJobs=createBackgroundJobs({react},{jsx},{require}(75927),a.r,{modal}.l);
const DsManagement=createManagementControls({react},DsAccess,DsJobs,a.r);
function m(props){{return (0,{jsx}.jsx)(DsManagement,{{...props}})}}
function DsAccess({{disabled:e,onChange:t,compact:{require},onSaving:notifySaving}}){{
"""
    edit("controls",header,controls)
    edit("accessFailure",'.catch(()=>{}),()=>{e=!1}},[t]);let j=async e=>{',
         '.catch(()=>{if(e)t?.(null)}),()=>{e=!1}},[t]);let j=async e=>{notifySaving?.(true);')
    state = "y" if shared else "w"
    edit("accessSaved",'finally{'+state+'(!1)}},N=t=>','finally{notifySaving?.(false);'+state+'(!1)}},N=t=>')
    edit("accessWaiting",f'if({require}){{if(!p)return null;',f'if(!p)return null;if({require}){{')
    edit("accessInitial",f'=(0,{react}.useState)("full"),[p,',f'=(0,{react}.useState)("workspace"),[p,')
    edit("promise", '(0,a.r)("Password stores, browser profiles and DeepSteam&apos;s own settings stay protected. You can switch back at any time; it applies from the next task.")',
         'dsText("Commands can run with your user permissions without asking. Installing extensions, starting MCP services and desktop interaction each still need your confirmation. Changes apply to new tasks.",'
         '"终端命令可不经询问、以你的系统账户权限运行。安装扩展、启动 MCP 服务和操作桌面仍需你逐次确认。更改从新任务开始生效。")')
    edit("scopeHint",'(0,a.r)("Agents read and edit only the opened folder. Switch to Full computer to let them use other drives.")',
         'dsText("File tools stay in this folder. You approve each command and repair check before it runs; approved commands use your account and can reach other folders. Extensions and MCP services need Full computer.",'
         '"文件工具只访问当前目录。每条命令和修复检查都需你确认后才运行；已允许的命令使用你的账户权限，可能访问其他目录。扩展和 MCP 服务需要整机访问。")')
    edit("tip",'"Agents stay inside the opened folder. Click to allow other drives."',
         'dsText("File tools stay in this folder. Each command needs your approval. Click to allow other drives.",'
         '"文件工具仅限此目录，每条命令都需你确认。点击可选择整机访问。")')
    keep = '("button",{className:(0,c.K0)("secondary"),disabled:' + ('v,onClick:()=>b(!1)' if shared else 'b,onClick:()=>v(!1)') + ',children:(0,a.r)("Keep workspace only")'
    edit("keepFocus",keep,keep.replace('{className:', '{"data-autofocus":!0,type:"button",className:'))
    grant = '("button",{"data-autofocus":!0,className:(0,c.K0)("primary"),disabled:' + ('v' if shared else 'b') + ',onClick:()=>void j("full")'
    edit("grantFocus",grant,grant.replace('"data-autofocus":!0,','type:"button",'))
    edit("turn",f'turn:(e,t,{require}=null)=>',f'turn:(e,t,{require}=null,level)=>')
    edit("level",'{text:t,llm_selection:'+require+'}','{text:t,llm_selection:'+require+',access_level:level}')
    cancel = 'cancel:e=>(0,'+jsx+'.O1)(`/harness/sessions/${encodeURIComponent(e)}/cancel`,(0,'+jsx+'.RL)({}))'
    edit("cancel",cancel,cancel.replace('cancel:e=>','cancel:(e,run_id)=>').replace('({})','({run_id})'))
    translator = """
function dsText(en,cn){return /^zh/i.test(globalThis.document?.documentElement?.lang||"")||/[一-鿿]/.test((0,a.r)("Stop"))?cn:en}
"""
    changes["controls"] = header, translator + controls
    if not shared:
        interactions = read("workspace_interactions.js") + translator + """
const DsInteractions=createWorkspaceInteractions(i,r,y,a.r,async()=>{
  await Promise.all([s.e(2213),s.e(3433)]);
  const pdf=s(12810);
  pdf.GlobalWorkerOptions.workerSrc=s(53228);
  return pdf;
});
function W(){
"""
        edit("interactions","function W(){",interactions)
        edit("draft",'[Y,B]=(0,i.useState)("")',
            '[dsDrafts,dsWrite]=(0,i.useState)(()=>new Map()),dsKey=A?.id?JSON.stringify([s,A.id]):null,'
            'Y=dsDrafts.get(dsKey)??"",B=value=>{if(dsKey)dsWrite(old=>{const next=new Map(old);'
            'if(value)next.set(dsKey,value);else next.delete(dsKey);return next})},'
            '[dsLevel,dsConfirm]=(0,i.useState)(null),'
            '[dsSaving,dsPending]=(0,i.useState)(false),[dsRevision,dsReload]=(0,i.useState)(0)')
        edit("keepOnRefresh",'U([]),B(""),ef.current=a','U([]),ef.current=a')
        edit("keepOnOpen",'V(""),B(""),es(`Opened folder:', 'V(""),es(`Opened folder:')
        edit("keepOnArchive",'U([]),B(""),n(e.find','U([]),n(e.find')
        edit("selector",'(z.O,{disabled:!!Z||ew})',
             '(z.O,{disabled:!!Z||ew,onChange:dsConfirm,onSaving:dsPending,sessionId:A?.id},dsRevision)')
        edit("selected","eg=e.find(e=>e.id===s&&!e.archived)","eg=e.find(e=>e.id===s&&(!e.archived||e.read_only))")
        edit("retained","s.workspaces.some(e=>e.id===r&&!e.archived)","s.workspaces.some(e=>e.id===r&&(!e.archived||e.read_only))")
        edit("archiveTitle",'(0,a.r)("Removed workspaces (")','dsText("Workspace history (","历史工作区（")')
        restore='(0,r.jsx)("button",{className:"mt-2 underline underline-offset-4",disabled:!!Z,onClick:()=>{eN("restore",'
        edit("history",restore,"""e.read_only?(0,r.jsxs)("div",{className:"mt-2 break-all",children:[
          (0,r.jsx)("p",{children:dsText("Moved to ","已迁移至 ")+(e.migrated_to||"")}),
          (0,r.jsx)("button",{type:"button",disabled:!!Z||ew,onClick:()=>n(e.id),className:"mt-2 underline",
          children:dsText("View previous sessions","查看历史会话")})]}):""" + restore)
        edit("newSession",'disabled:!!Z||ew,onClick:()=>void eN("session",async()=>{if(!eg)return;',
            'disabled:!!Z||ew||!!eg.read_only,onClick:()=>void eN("session",async()=>{if(!eg||eg.read_only)return;')
        edit("explorer", '(0,b.q0)()&&(0,r.jsxs)("button",{className:`${O} mt-2`',
            '!eg.read_only&&(0,b.q0)()&&(0,r.jsxs)("button",{className:`${O} mt-2`')
        edit("approvals",'G.map(e=>(0,r.jsxs)("article",','!eg?.read_only&&G.map(e=>(0,r.jsxs)("article",')
        form='(0,r.jsxs)("form",{onSubmit:e=>{if(e.preventDefault(),!A||!Y.trim()||ew)return;'
        edit("cards",form,"""eg?.read_only?(0,r.jsxs)("div",{role:"status",className:"mb-4 break-all text-sm",children:[
         dsText("Read-only history. Open the new location to continue. ","当前为只读历史，请在新位置继续。"),eg.migrated_to,
         (()=>{const next=eg.migrated_workspace_id&&ev.find(item=>item.native_workspace_id===eg.migrated_workspace_id&&!item.read_only);
         return next?(0,r.jsx)("button",{type:"button",className:"ml-2 underline",disabled:!!Z||ew,
         onClick:()=>n(next.id),children:dsText("Open new location","打开新位置")}):
         (0,r.jsx)("p",{children:dsText("New location not available. Refresh when it is connected.","新位置暂不可用，连接后请刷新。")})})()]}):
         A&&(0,r.jsx)(DsInteractions,{sessionId:A.id,running:ew,busy:!!Z},A.id),
         Y.trim().length>24000&&(0,r.jsx)("p",{role:"alert",className:"my-2 text-xs text-[var(--destructive)]",
         children:Y.trim().length+dsText(" / 24,000. Split the task or attach a file."," / 24,000。请分段发送或改用文件。")}),
         """+form.replace('!A||','!A||!eg||eg.read_only||!!Z||'))
        edit("admit","let e=await k.G.turn(t,Y.trim(),ek);","""
          if(dsSaving||!["workspace","full"].includes(dsLevel))throw Error(dsText("Wait for access settings to load.","请等权限设置加载完成。"));
          if(Y.trim().length>24000)throw Error(dsText("Split the task into shorter messages.","任务过长，请分段发送。"));
          const current=(await k.G.access()).default_access;
          if(!eh.current||ef.current!==s)return;
          if(current!==dsLevel){
            dsConfirm(null);dsReload(n=>n+1);
            throw Error(dsText("Access changed in another window. Check the updated setting before sending again.","另一窗口更改了权限，请核对更新后的设置再发送。"));
          }
          let e=await k.G.turn(t,Y.trim(),ek,dsLevel);
          if(!eh.current||ef.current!==s)return;
        """)
        edit("response",'{...s,status:e.status,llm_selection:ek,resolved_model:e.resolved_model}',
            '{...s,status:e.status,run_id:e.run_id,access_level:e.access_level??dsLevel,llm_selection:ek,resolved_model:e.resolved_model}')
        edit("length",'value:Y,onChange:e=>B(e.target.value),maxLength:3e4,','value:Y,onChange:e=>B(e.target.value),"aria-invalid":Y.trim().length>24000,')
        edit("draftLock",'disabled:!A||!!Z||ew}', 'disabled:!A||!eg||!!eg.read_only||!!Z||ew}')
        edit("submit",'disabled:!A||!Y.trim()||!!Z||ew,',
             'disabled:!A||!eg||!!eg.read_only||!Y.trim()||!!Z||ew||dsSaving||!dsLevel||Y.trim().length>24000,')
        edit("stop",'disabled:!!Z,onClick:()=>void eN("cancel",async()=>{A&&(await k.G.cancel(A.id)',
             'disabled:!!Z||!A?.run_id||!!eg?.read_only,onClick:()=>void eN("cancel",async()=>{A?.run_id&&!eg?.read_only&&(await k.G.cancel(A.id,A.run_id)')
        edit("intro",'(0,a.r)("Ask the agent to read materials, search files, edit content or run commands. Terminal commands are shown for your approval before execution.")',
             'dsText("Ask the agent to work with files or run commands. Check the selected access level before sending.",'
             '"可以让助手处理文件或运行命令。发送前请核对所选权限。")')
        edit("notice",'(0,a.r)("Tasks are sent to the model selected above. Terminal operations use your current computer permissions; review the full command before approving. Learning chats and course records remain in their original features.")',
            'dsText("Commands run with your user permissions. Full computer access can run them without another prompt. Screen, mouse and keyboard access requires separate confirmation.",'
            '"终端命令使用你的系统账户权限。整机模式下可直接执行。截屏和操作鼠标、键盘需另行确认。")')

    return changes


def transform(text, shared):
    changes = plan(shared)

    def original(match):
        key, old_digest, block = match.groups()
        if key not in changes or digest(block) != old_digest:
            raise ValueError("Unexpected change in installed block " + key)
        return changes[key][0]

    text = re.sub(r"/\*dsManagement:(\w+):(\w+)\*/(.*?)/\*dsManagementEnd\*/", original, text, flags=re.S)
    if "/*dsManagement" in text:
        raise ValueError("Partial installation")
    # Resolve all offsets against unmodified bytes, before embedding new source.
    rows = []
    for key, (old, new) in changes.items():
        if text.count(old) != 1:
            raise ValueError(f"Recheck adapter {key}, found {text.count(old)} matches")
        offset = text.index(old)
        rows.append((offset,offset+len(old),f"/*dsManagement:{key}:{digest(new)}*/{new}/*dsManagementEnd*/"))
    cursor = len(text)
    for start,end,block in sorted(rows,reverse=True):
        if end>cursor:
            raise ValueError("Overlapping patches")
        text = text[:start] + block + text[end:]
        cursor = start
    return text


def source_build_includes(chunks):
    """True when every source marker appears in some chunk of this build."""
    missing = set(SOURCE_MARKERS)
    for path in sorted(Path(chunks).rglob("*.js")):
        if not missing:
            break
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        missing = {marker for marker in missing if marker not in text}
    return not missing


def frontend_chunks(root=ROOT):
    runtime = root / "runtime"
    frontend = json.loads((runtime / "native-frontend.json").read_text(encoding="utf-8-sig"))["root"]
    candidates = [(root / frontend / name / "static/chunks") for name in (".next-contest", ".next-contest-native", ".next")]
    chunks = next((path for path in candidates if path.is_dir()), candidates[0]).resolve(strict=True)
    chunks.relative_to((runtime / "native-frontends").resolve(strict=True))
    return chunks


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check",action="store_true")
    args = parser.parse_args(argv)
    runtime = ROOT / "runtime"
    chunks = frontend_chunks(ROOT)
    if source_build_includes(chunks):
        print("Management controls already included in this build")
        return 0
    if not all((chunks / name).is_file() for name in (SHARED, PAGE)):
        raise SystemExit("Unexpected frontend build: neither the source controls nor the pinned bundle were found. "
                         "Rebuild the frontend from source.")
    pending=[]
    for name in (SHARED,PAGE):
        path=(chunks / name).resolve(strict=True)
        path.relative_to(chunks)
        data=path.read_bytes()
        text=transform(data.decode(),name==SHARED)
        if transform(text,name==SHARED)!=text:
            raise ValueError("Non-idempotent frontend adapter")
        out=text.encode("utf-8")
        result=subprocess.run([str(runtime / "node/node.exe"),"--check","-"],input=out,capture_output=True,
            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        if result.returncode:
            raise ValueError(result.stderr.decode(errors="replace")[-800:])
        if data != out:
            pending.append((path,data,out))
        else:
            print("Verified",path.name)
    if args.check and pending:
        raise SystemExit("Management UI requires an update")
    for path,data,out in pending:
        with tempfile.NamedTemporaryFile(dir=path.parent,delete=False,suffix=".tmp") as temp:
            staged=Path(temp.name)
            temp.write(out)
        try:
            if path.read_bytes()!=data:
                raise RuntimeError("Frontend changed while staging")
            os.replace(staged,path)
        finally:
            staged.unlink(missing_ok=True)
        print("Installed",path.name)
    return 0


if __name__=="__main__":
    raise SystemExit(main())
