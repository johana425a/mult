"""Guard ordinary DeepSteam chat consent cards in the pinned message list.

Use --preview for in-memory testing or --check for installed verification.
The shared chat installer can strip and reapply this independent overlay.

The card now lives in the web source (components/chat/home/permission-card.ts
and AskUserOptions.tsx). A build made from that source carries
SOURCE_MARKER; for it this script changes nothing and reports the controls
as already included. It still patches an old installed r11.6 bundle.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CHUNK = "5454-1b9f39c8688a7c9c.js"
PREVIOUS_MARKER = "/* DeepSteam chat consent v1 */"
PREVIOUS_DIGEST = "111fe0db02102e550e695f6c120d5c0011a1e2fbeb311cdde0c4763bbd176baa"
MARKER = "/* DeepSteam chat consent v2 */"
# Must equal PERMISSION_CARD_SOURCE_MARKER in
# upstream/DeepTutor/web/components/chat/home/permission-card.ts.
SOURCE_MARKER = "DeepSteam chat consent in source v1"
CARD_DIGEST = "2b2dc301985c4bd57424d20bf75f3a16d88a40a3eaa29622babd93ffd4b0e160"
# Insert one branch in AskUserOptions. Reuse its submit hook and receipt
# binding but never mount the generic question's global number shortcuts.
# The review comes only from the server's ask_user result, not Markdown,
# text deltas, assistant content offsets, or the previous tool call.
CONSENT = MARKER + r"""
function isPermission(q) {
  return /^(?:terminal|desktop)_permission(?:_|$)/.test(q.id);
}
function permissionOptions(raw, parsed) {
  // The general quiz parser trims labels and drops malformed entries.
  // Check both the receipt and what will actually be rendered.
  if (raw.length !== 1 || parsed.length !== 1) return false;
  const original = raw[0], q = parsed[0];
  if (original.id !== q.id || original.multi_select || original.multiSelect ||
      original.allow_free_text !== false || original.allowFreeText || !Array.isArray(original.options)) return false;
  const terminal = q.id.startsWith('terminal_');
  const sets = terminal ? [['Deny','Allow once'],['不允许','仅允许这次']] :
    [['Keep desktop off','Allow this task'],['不允许','允许本次任务'],
     ['Keep desktop off','Allow this task','Background window actions only'],['不允许','允许本次任务','仅允许后台窗口操作']];
  return sets.some(labels => labels.length === original.options.length && labels.length === q.options.length &&
    labels.every((label, i) => original.options[i]?.label === label && q.options[i]?.label === label));
}
function terminalReview(q, review) {
  if (!review || review.question_id !== q.id) return null;
  const text = review.detail;
  if (typeof text !== 'string' || text.length > 8000) return null;
  const fence = text.slice(0, text.indexOf('\n'));
  if (!/^`{3,}$/.test(fence) || !text.endsWith('\n' + fence)) return null;
  const body = text.slice(fence.length+1, -fence.length-1);
  if (body.includes(fence) || !/\n\n\s*\S/.test(body)) return null;
  return body;
}
function PermissionCard({data, onSubmit}) {
  const {t} = (0,d.Bd)(), h = o.createElement;
  const {questions, permission_review:review} = data.payload;
  const q = questions.find(isPermission), terminal = q.id.startsWith('terminal_');
  const command = terminal && terminalReview(q, review);
  const zh = /[\u3400-\u9fff]/.test(q.prompt) || /^zh/i.test(document.documentElement.lang);
  const [choice, select] = o.useState(null);
  const pending = o.useRef(false);
  const {sending, failed, failureMessage, submit} = (0,c.U)(onSubmit);
  const locked = !!data.streaming || sending;
  // A bad or partial answer list must never turn the first remaining
  // option into an unconditional approval. Use the Host's denial labels.
  const deny = label => label === '不允许' || label === (terminal ? 'Deny' : 'Keep desktop off');
  const valid = questions.length === 1 && !q.multi_select && !q.allow_free_text &&
    data.payload.permission_options_valid === true &&
    /^(?:terminal|desktop)_permission_[0-9a-f]{32}$/.test(q.id) &&
    Number.isSafeInteger(data.waitingVersion) && data.waitingVersion > 0 &&
    typeof data.waitingTurn === 'string' && !!data.waitingTurn;
  const canAllow = valid && (!terminal || !!command);
  const allowed = index => deny(q.options[index]?.label) || (canAllow && (index === 1 || (!terminal && index === 2)));
  const canSubmit = choice !== null && allowed(choice);
  const reply = async skip => {
    if (locked || pending.current || (!skip && !canSubmit)) return;
    pending.current = true;
    const text = skip ? '' : q.options[choice].label;
    try {
      await submit({text, answers:[{questionId:q.id,text}]});
    } finally {
      pending.current = false;
      select(null);
    }
  };
  const button = 'rounded-md border border-[var(--border)] px-3 py-1.5 text-sm disabled:opacity-50 disabled:cursor-not-allowed';
  return h('section', {className:'mt-3 rounded-xl border border-[var(--border)] bg-[var(--card)] p-3', 'aria-label':q.header || q.prompt},
    h('p', {className:'text-sm font-medium'}, q.prompt),
    command && h('pre', {tabIndex:0, className:'mt-2 rounded-md bg-[var(--muted)] p-2 text-xs',
      style:{whiteSpace:'pre-wrap', overflowWrap:'anywhere', maxHeight:'45vh', overflow:'auto'}}, command),
    !canAllow && !data.streaming && h('p', {role:'status', className:'mt-2 text-sm'},
      zh ? '无法核对此请求的完整内容，请拒绝或跳过后重新发起。' :
      'The complete request could not be verified. Deny or skip it and request it again.'),
    h('div', {className:'mt-2 flex flex-col gap-1'}, q.options.slice(0,terminal ? 2 : 3).map(({label}, index) =>
      h('button', {key:index,type:'button',disabled:locked || !allowed(index),
        className:button+' text-left'+(choice === index ? ' bg-[var(--primary)] text-[var(--primary-foreground)]' : ''),
        'aria-pressed':choice === index, onClick:()=>select(index)}, label))),
    failed && h('p', {role:'alert', className:'mt-2 text-sm'}, t(failureMessage ?? p.Y)),
    sending && h('p', {role:'status'}, t('Sending your answers…')),
    h('div', {className:'mt-2 flex justify-end gap-2'},
      h('button', {type:'button',className:button,disabled:locked,onClick:()=>reply(true)}, t('Skip')),
      h('button', {type:'button',className:button+' bg-[var(--primary)] text-[var(--primary-foreground)]',
        disabled:locked || !canSubmit,onClick:()=>reply(false)}, t('Submit'))));
}
"""
WRAPPER = 'let C=(0,o.memo)(function({data:e,onSubmit:t,collapsible:n,defaultCollapsed:a}){'
PARSER = '{intro:r,questions:n}:null}let n=w('
PREVIOUS_PARSER = '{intro:r,questions:n,...(n.some(isPermission)?{permission_review:e.permission_review}:{})}:null}let n=w('
PREVIOUS_BRANCH = """
if(!e.resolved && e.payload.questions.some(isPermission)) {
  const key = JSON.stringify([e.waitingTurn,e.waitingVersion,e.payload.questions,e.payload.permission_review]);
  return (0,r.jsx)(PermissionCard,{data:e,onSubmit:t},key);
}
"""
CHANGES = [
    (PARSER, '{intro:r,questions:n,...(n.some(isPermission)?{permission_review:e.permission_review,'
             'permission_options_valid:permissionOptions(e.questions,n)}:{})}:null}let n=w('),
    (WRAPPER, CONSENT + WRAPPER + PREVIOUS_BRANCH.replace(
        'e.payload.permission_review]', 'e.payload.permission_review,e.payload.permission_options_valid]')),
]


def replace(text: str, old: str, new: str) -> str:
    if text.count(old) != 1:
        raise ValueError("Unexpected chat consent anchor: " + old[:54])
    return text.replace(old, new, 1)


def built_from_source(text: str) -> bool:
    """The chunk was built from source that already contains the card."""
    return SOURCE_MARKER in text


def strip_patch(text: str) -> str:
    if built_from_source(text):
        return text
    if PREVIOUS_MARKER in text:
        # Only migrate the exact previous installer. Refuse mixed overlays
        # and partial edits so that a concurrent chat repair survives.
        start = text.index(PREVIOUS_MARKER)
        end = text.index(WRAPPER, start)
        if MARKER in text or hashlib.sha256(text[start:end].encode()).hexdigest() != PREVIOUS_DIGEST:
            raise ValueError('Unexpected previous chat consent controls. No changes made.')
        text = replace(text, text[start:end] + WRAPPER + PREVIOUS_BRANCH, WRAPPER)
        text = replace(text, PREVIOUS_PARSER, PARSER)
    if MARKER in text:
        for old, new in reversed(CHANGES):
            text = replace(text, new, old)
    return text


def patch(text: str) -> str:
    if built_from_source(text):
        return text
    text = strip_patch(text)
    begin = text.index('function S(e,{allowNoQuestions:t=!1}={})')
    end = text.index('$.displayName="InteractiveAskUserCard";', begin)
    if hashlib.sha256(text[begin:end].encode()).hexdigest() != CARD_DIGEST:
        raise ValueError("Unsupported AskUser controls. No changes made.")
    for old, new in CHANGES:
        text = replace(text, old, new)
    return text


def source_build(chunks: Path) -> bool:
    """Whether any chunk of this build was compiled from the ported source.

    Chunk names change with every build, so search them all. A build whose
    pinned r11.6 chunk is missing and that lacks the marker is not one this
    script knows, and the normal path below fails closed on it.
    """
    marker = SOURCE_MARKER.encode('utf-8')
    for chunk in sorted(chunks.rglob('*.js')):
        try:
            if marker in chunk.read_bytes():
                return True
        except OSError:
            continue
    return False


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--preview', action='store_true')
    args = parser.parse_args()
    runtime = ROOT / 'runtime'
    info = json.loads((runtime / 'native-frontend.json').read_text('utf-8-sig'))
    chunks = (ROOT / info['root'] / '.next-contest/static/chunks').resolve(strict=True)
    chunks.relative_to((runtime / 'native-frontends').resolve(strict=True))
    if source_build(chunks):
        if args.preview:
            raise SystemExit('This build already includes the consent controls from source.')
        print('Consent controls are already included in this build (from source).')
        return
    path = (chunks / CHUNK).resolve(strict=True)
    path.relative_to((runtime / 'native-frontends').resolve(strict=True))
    before = path.read_bytes()
    text = before.decode('utf-8')
    target = patch(text)
    if patch(target) != target or strip_patch(target) != strip_patch(text):
        raise ValueError('Consent patch does not round-trip.')
    output = target.encode()
    subprocess.run([str(runtime / 'node/node.exe'), '--check', '-'], input=output, check=True,
                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if args.preview:
        sys.stdout.buffer.write(output)
        return
    if output == before:
        print('Verified', path.name)
        return
    if args.check:
        raise SystemExit('Consent controls are not installed.')
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, suffix='.tmp') as file:
        staging = Path(file.name)
        file.write(output)
    try:
        if path.read_bytes() != before:
            raise RuntimeError('Message list changed during staging.')
        os.replace(staging, path)
    finally:
        staging.unlink(missing_ok=True)
    print('Patched', path.name)


if __name__ == '__main__':
    main()
