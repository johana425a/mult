"""Apply the DeepSteam desktop controls to the pinned, partial r11.6 web tree.

The same behaviour is part of the web source: the Bilibili controls refresh the
open material in place (components/reading/workspace/BilibiliSubtitleControls),
the reading provider supports cancellable background refreshes that never undo
annotation edits (context/ReadingContext), and the DeepSeek Harness settings
describe the built-in service (components/settings/SubagentSettingsEditor,
features/settings/navigation/settings-nav). A frontend built from that source
carries SOURCE_MARKERS; for such a build this script changes nothing and exits
0 ("already included"), with or without --check. Only the pinned older bundle
is patched.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FILES = {
    '4389.7a182d92a1133388.js': '20609cbbd99b81593c4dae62d138d67319baf6a9d2156aa674bd4f67e662e8e6',
    '6549-af8b82254ba0c0b9.js': '4c83f9dec2fd7137ae1b679d5e6be657d8cc0bec8f75686df1be473759187f5e',
    '6772.5f8eb1676d363378.js': 'e8a858bef9584413869457ddfa01077cc3379cf9c9fb0d0751b461e70ca7d1ab',
    '6509-816a6fa1ca79d4c4.js': 'c25ef28ed6ff9daad9a563a8d47b4f9290b01ee1d4605549238d87f96c8f59c5',
}
MARKER = '/* DeepSteam native service and reading controls v1 */'
# Literals a build from the current web source carries (each in some chunk):
# the Bilibili controls root, the reading provider's refresh option, and the
# Harness settings copy.
SOURCE_MARKERS = (
    'deepsteam-reading-controls-v1',
    'refreshSignal',
    'This check makes no inference request.',
    'Check the built-in Harness service and delegation settings.',
)

# In the pinned ReadingProvider, p is the navigation sequence, t the current
# material, d its loading flag, and n/u the setters for material and marks.
# A background refresh has no authority to start navigation or change global
# loading/error state. Recheck the owner after both HTTP reads, even if the
# transport ignores a cancelled request.
READER_REFRESH_V1 = r"""
const refreshTarget = (0,i.useRef)(null);
refreshTarget.current = d ? null : t?.material_id;
let w=(0,i.useCallback)(async (e, options)=>{
  if (options?.refreshSignal) {
    const generation = p.current;
    const live = () => generation === p.current && refreshTarget.current === e
      && !options.refreshSignal.aborted && options.isCurrent();
    if (!live()) return false;
    const next = await (0,r.wg)(e,options);
    if (!live() || next.material_id !== e) return false;
    const marks = await (0,r.x)(e,options);
    if (!live()) return false;
    n(next);
    u(marks);
    return true;
  }
"""

READER_REFRESH = r"""
const refreshTarget = (0,i.useRef)(null);
const refreshSequence = (0,i.useRef)(0);
const markChanges = (0,i.useRef)({version:0,pending:0});
refreshTarget.current = d ? null : t;
let w=(0,i.useCallback)(async (e, options)=>{
  if (options?.refreshSignal) {
    const generation = p.current;
    const active = () => generation === p.current && refreshTarget.current?.material_id === e
      && !options.refreshSignal.aborted && options.isCurrent();
    if (!active()) return false;
    const sequence = ++refreshSequence.current;
    const live = () => sequence === refreshSequence.current && active();
    const changes = markChanges.current;
    const version = changes.pending ? null : changes.version;
    const next = await (0,r.wg)(e,options);
    const valid = () => live() && next?.material_id === e && Number.isSafeInteger(next.revision)
      && next.revision >= (refreshTarget.current.revision ?? 1);
    if (!valid()) return false;
    const marks = await (0,r.x)(e,options);
    if (!valid()) return false;
    // React may batch both updates. Advance the revision before another read.
    refreshTarget.current = next;
    n(next);
    if (version === changes.version) u(marks);
    return true;
  }
  refreshTarget.current = null;
  markChanges.current = {version:0,pending:0};
"""

# Track writes at dispatch, including optimistic edits that have not rendered
# yet. A failed delete can only restore its own mark in the same navigation.
READER_MUTATIONS = (
    ('p.current+=1,n(null),u([])', 'p.current+=1,refreshTarget.current=null,n(null),u([])'),
    ('let i=p.current,o=l.find(e=>e.annotation_id===n.annotation_id);',
     'const writes=markChanges.current;writes.version++;writes.pending++;'
     'let i=p.current,o=l.find(e=>e.annotation_id===n.annotation_id);'),
    ('"That annotation could not be saved."),!1}},[t,l])',
     '"That annotation could not be saved."),!1}finally{writes.pending--}},[t,l])'),
    ('async e=>{let n=t?.material_id;if(!n)return;let a=[];'
     'u(t=>(a=t,t.filter(t=>t.annotation_id!==e.annotation_id)));'
     'try{await (0,r.Xm)(n,e.annotation_id)}catch{u(a),y("That annotation could not be removed.")}},[t])',
     r"""async mark=>{
  if (!t?.material_id) return;
  const navigation = p.current, writes = markChanges.current;
  const index = l.findIndex(item=>item.annotation_id === mark.annotation_id);
  writes.version++;
  writes.pending++;
  u(items=>items.filter(item=>item.annotation_id !== mark.annotation_id));
  try {
    await (0,r.Xm)(t.material_id,mark.annotation_id);
  } catch {
    if (navigation !== p.current) return;
    if (index >= 0) u(items=>items.some(item=>item.annotation_id === mark.annotation_id)
      ? items : [...items.slice(0,index),l[index],...items.slice(index)]);
    y("That annotation could not be removed.");
  } finally {
    writes.pending--;
  }
},[t,l])"""),
    ('e?.annotation_id&&u(t=>[...t.filter(t=>t.annotation_id!==e.annotation_id),e])',
     'if(!e?.annotation_id)return;markChanges.current.version++;'
     'u(t=>[...t.filter(t=>t.annotation_id!==e.annotation_id),e])'),
)


def replace(value, before, after):
    if value.count(before) != 1:
        raise ValueError('Unexpected control structure near ' + before[:50])
    return value.replace(before, after)


def local(zh, en):
    return 'A(' + json.dumps({'zh':zh,'en':en},ensure_ascii=False) + ')'


def patch(name, value):
    if name.startswith('4389'):
        component = (ROOT/'integration/frontend/bilibili_controls.js').read_text('utf8')
        if MARKER not in value:
            value = replace(value, 'annotations:$,saveMark:I,removeMark:F}=(0,N.c)()',
                            'annotations:$,saveMark:I,removeMark:F,openMaterial:refreshVideo}=(0,N.c)()')
            value = replace(value, '(H,{materialId:e.material_id})',
                            '(H,{materialId:e.material_id,openMaterial:refreshVideo})')
        start = value.index('function H({materialId:' if MARKER not in value else '// DeepSteam renderer')
        end = value.index('var Y=r(70165);function O(', start)
        value = value[:start] + component.rstrip() + '\n' + value[end:]
    elif name.startswith('6549'):
        if MARKER not in value:
            value = replace(value, 'let w=(0,i.useCallback)(async e=>{let t=++p.current',
                            READER_REFRESH_V1 + 'let t=++p.current')
            for method, suffix in (('d', ''), ('E', '/annotations')):
                fetch = ('async function ' + method + '(e){return s(await (0,a.nr)((0,a.y0)('
                         '`${l}/materials/${e}' + suffix + '`),{cache:"no-store"}))}')
                cancellable = fetch.replace('(e){', '(e,options){').replace(
                    '{cache:', '{signal:options?.refreshSignal,cache:')
                value = replace(value, fetch, cancellable)
        if READER_REFRESH_V1 in value:
            value = replace(value, READER_REFRESH_V1, READER_REFRESH)
            for old, new in READER_MUTATIONS:
                value = replace(value, old, new)
        if (value.count(READER_REFRESH) != 1 or value.count('signal:options?.refreshSignal,cache:') != 2
                or any(value.count(new) != 1 for _, new in READER_MUTATIONS)):
            raise ValueError('Unexpected reading provider version')
    elif MARKER in value:
        return value
    elif name.startswith('6509'):
        value = replace(value, '配置 DeepSeek Harness 的 Python SDK 或后台命令行。', '检查内置 Harness 服务和委托设置。')
        value = replace(value, 'Python SDK or headless CLI settings for DeepSeek Harness.',
                        'Check the built-in Harness service and delegation settings.')
    else:
        def choose(old, zh, en):
            nonlocal value
            value = replace(value, old, old.rsplit(':',1)[0] + ':"deepseek_harness"===e?' +
                            local(zh,en) + ':' + old.rsplit(':',1)[1])
        value = replace(value,'deepseek_harness:{effort:!0','deepseek_harness:{effort:!1')
        choose('title:er,description:Z?', '内置 Harness 使用当前对话的模型和推理强度。请在模型设置或对话中调整。',
               'Harness uses the model and reasoning effort selected in chat or model settings.')
        choose('en:"Connection & sync"}),description:Z?', '检查内置服务是否正常运行。登录与额度请在模型设置中确认。',
               'Check whether the built-in service is running. Check sign-in and quota in model settings.')
        value = replace(value,'title:Z?A({zh:"Gateway status"','title:"deepseek_harness"===e?'+
                        local('内置服务','Built-in service')+':Z?A({zh:"Gateway status"')
        value = replace(value,'description:M.available?M.version:M.detail||',
                        'description:"deepseek_harness"===e?M.detail||M.version:M.available?M.version:M.detail||')
        value = replace(value,'M.available?Z?A({zh:"Reachable"',
                        '"deepseek_harness"===e?M.available?'+local('运行中','Running')+':'+
                        local('服务未就绪','Unavailable')+':M.available?Z?A({zh:"Reachable"')
        value = replace(value,'title:A({zh:"Model list",en:"Model list"}),description:ee?',
                        'title:"deepseek_harness"===e?'+local('重新检测','Check again')+
                        ':A({zh:"Model list",en:"Model list"}),description:"deepseek_harness"===e?'+
                        local('检查服务不会发起模型请求。','This check makes no inference request.')+':ee?')
        value = replace(value,'title:A({zh:"Model",en:"Model"}),description:A(',
                        'title:"deepseek_harness"===e?'+local('委托任务','Delegation')+
                        ':A({zh:"Model",en:"Model"}),description:"deepseek_harness"===e?'+
                        local('此开关只控制额外委托，不会停用主对话的 Harness 引擎。',
                              'This switch controls additional delegation. The main chat keeps using Harness.')+':A(')
        value = replace(value,'(0,n.jsx)(p.pM,{title:A({zh:"Model",en:"Model"}),control:',
                        '"deepseek_harness"!==e&&(0,n.jsx)(p.pM,{title:A({zh:"Model",en:"Model"}),control:')
    return value if MARKER in value else MARKER + '\n' + value


def frontend_chunks(root=ROOT):
    front = root / json.loads((root/'runtime/native-frontend.json').read_text('utf-8-sig'))['root']
    candidates = [front / name / 'static/chunks' for name in ('.next-contest', '.next-contest-native', '.next')]
    chunks = next((path for path in candidates if path.is_dir()), candidates[0])
    if not chunks.resolve().is_relative_to((root/'runtime/native-frontends').resolve()):
        raise RuntimeError('Unexpected frontend')
    return chunks


def source_build_includes(chunks):
    """True when every source marker appears in some chunk of this build."""
    missing = set(SOURCE_MARKERS)
    for path in sorted(Path(chunks).rglob('*.js')):
        if not missing:
            break
        try:
            text = path.read_text('utf8', errors='ignore')
        except OSError:
            continue
        missing = {marker for marker in missing if marker not in text}
    return not missing


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    chunks = frontend_chunks(ROOT)
    if source_build_includes(chunks):
        print('Reading and Harness settings controls already included in this build')
        return 0
    if not any((chunks/name).is_file() for name in FILES):
        raise SystemExit('Unexpected frontend build: neither the source controls nor the pinned bundle were found. '
                         'Rebuild the frontend from source.')
    pending = []
    for name, digest in FILES.items():
        path = chunks/name
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != digest and not data.startswith(MARKER.encode()):
            raise ValueError('Unexpected bundle version for '+name)
        updated = patch(name, data.decode('utf8')).encode()
        subprocess.run([str(ROOT/'runtime/node/node.exe'), '--check'], input=updated, check=True)
        if updated != data:
            pending.append((path, data, updated))
    if '--check' in argv and pending:
        raise SystemExit('Frontend controls have not been applied')
    for path, original, data in pending:
        if path.read_bytes() != original:
            raise ValueError('Chunk changed during patch: ' + path.name)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
            output.write(data)
        os.replace(output.name, path)
    print('Checked',len(FILES),'chunks. Updated',len(pending))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
