"""Repair the installed DeepSteam r11.6 chat adapter without rebuilding Next.js.

The distribution ships only a subset of the TypeScript tree. These replacements
are bound to its compiled ChatStateAdapterProvider and fail closed on drift.
Run with --check to verify an already patched installation without writing.

Every behaviour below (layers v1..v10, the page and message-list layers and
the consent card) is now part of the web source; see SOURCE_MARKERS. A build
made from that source is recognised and left untouched ("already included"),
in both modes. This script only serves old installed r11.6 bundles.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CHUNK = "1790-2267f8e199909983.js"
CHAT_PAGE = "4471-144e2062475acee8.js"
MESSAGE_LIST = "5454-1b9f39c8688a7c9c.js"
MESSAGES_SHA256 = "acb79a908b62a42d72c4fa725621f9cf476f20bdf5c18a247bd24bf3d589ac20"
PAGE_SHA256 = "d2f0187108f2f8e13e5a3649a9a7aa4697877f130c64173fce8413ddedf2f41a"
BASELINE = "8f21652542ac26664191008ac3fed99622217c6a39be303656f118af155baae6"
MARKER = "/* DeepSteam chat controls v1 */"
V1_SHA256 = "53a3c50a47f26455fe4bf09453bc9c9adaa28a898b02f49a67aa2e945669347b"
V2_MARKER = "/* DeepSteam chat controls v2 */"

# Stamped by the ported source (upstream/DeepTutor/web):
#   features/chat/model/chat-controls.ts  CHAT_CONTROLS_SOURCE_MARKER (adapter, v1..v10)
#   lib/chat-tool-scope.ts                CHAT_PAGE_SOURCE_MARKER (page and reply layers)
#   components/chat/home/permission-card.ts  PERMISSION_CARD_SOURCE_MARKER
#     (question receipt layer and the consent card)
SOURCE_MARKER = "DeepSteam chat controls in source v1"
PAGE_SOURCE_MARKER = "DeepSteam chat page controls in source v1"
CONSENT_SOURCE_MARKER = "DeepSteam chat consent in source v1"
SOURCE_MARKERS = (SOURCE_MARKER, PAGE_SOURCE_MARKER, CONSENT_SOURCE_MARKER)

# Inside eR, r is the React state reference, s dispatches, l owns the clients,
# c/g hold temporarily displaced answers and f owns in-flight submissions.
# Keep these helpers scoped to one provider so workspaces cannot share state.
HELPERS = MARKER + r"""
const navigation = (0,T.useRef)(0);
function ownsStream(key) {
  return l.current.has(key) && busy(key);
}
function busy(key) {
  const session = r.current.sessions[key];
  return !!(session?.isStreaming || session?.activeTurnId || l.current.get(key)?.starting);
}
function releaseStart(owner, message) {
  const key = owner.key;
  if (l.current.get(key) !== owner) return;
  l.current.delete(key);
  owner.client.disconnect();
  const previous = c.current.get(key) ?? g.current.get(key);
  const unsent = !previous && !!f.current.get(key);
  c.current.delete(key);
  g.current.delete(key);
  f.current.delete(key);
  s({type:"STREAM_END", key, status:message || unsent ? "failed" : "cancelled",
     submissionFailed:unsent, errorMessage:message});
  if (previous) s({type:"RESTORE_ASSISTANT", key, message:previous});
  if (message) (0,en.notify)(message, {tone:"error",durationMs:6000});
}
function requestStop(owner, turn) {
  if (l.current.get(owner.key) !== owner || owner.stopping || !turn) return;
  owner.stopping = true;
  owner.cancelOnStart = false;
  owner.cancelId ??= (0,R.px)();
  if (!owner.client.connected) owner.client.connect();
  // The v2 outbox retries the same command ID after a disconnect. The ACK
  // confirms admission only. DONE is the server's signal to allow another turn.
  owner.client.sendAwaitingAck({type:"cancel_turn",turn_id:turn,command_id:owner.cancelId})
    .then(accepted => {
      if (!accepted && l.current.get(owner.key) === owner) {
        owner.stopping = false;
        owner.client.send((0,R.pb)({turnId:turn,afterSeq:r.current.sessions[owner.key]?.lastSeq || 0}));
      }
    }).catch(() => {
      if (l.current.get(owner.key) !== owner) return;
      owner.stopping = false;
      (0,en.notify)(eo.default.language?.startsWith("zh")
        ? "未确认停止，请检查连接后再次点击停止。"
        : "Stop was not confirmed. Check the connection and try again.", {tone:"error"});
    });
}
function selectModel(key, selection) {
  const action = {type:"SET_LLM_SELECTION",key,selection};
  // A selector and a submit can fire in the same render, before layout effects.
  r.current = eb(r.current, action);
  s(action);
}
"""

TRANSPORT = r"""
if (t.type === "error" && t.source === "transport" &&
    (t.metadata?.turn_terminal || (n?.starting && t.metadata?.reason === "internal_error"))) {
  // Protocol rejections have no sequenced DONE. Retire the outbox immediately
  // so reconnecting cannot resend a command the server explicitly rejected.
  const zh = eo.default.language?.startsWith("zh");
  const message = t.metadata?.reason === "regenerate_rejected"
    ? (zh ? "无法重新生成。请确认上一个回复已结束，并检查所选模型。" :
       "Regeneration failed. Check the selected model and wait for the previous turn to finish.")
    : (zh ? "未能开始本轮对话。请检查所选模型和当前会话状态后重试。" :
       "Could not start this turn. Check the model and conversation status before retrying.");
  if (n) releaseStart(n, message);
  return;
}
// A sequenced terminal error precedes DONE during persistence and cancellation.
s({type:"STREAM_EVENT",key:i,event:t});
},[D]),B=(0,T.useCallback)(key=>{
  const current = l.current.get(key), session = r.current.sessions[key];
  if (current) {
    if (session?.activeTurnId && (!current.turn || current.turn === session.activeTurnId))
      current.client.setResumeState(session.activeTurnId,session.lastSeq);
    if (!current.client.connected) current.client.connect();
    return current;
  }
  const owner = {key, initialKey:key, turn:session?.activeTurnId || null};
  owner.client = new M.X(event=>{
    if (l.current.get(owner.key) !== owner) {
      // A completed socket may deliver its generated title for another 15s.
      const title = event.type === "session_meta" && String(event.metadata?.title || "").trim();
      if (owner.completed && title && event.turn_id === owner.turn &&
          r.current.sessions[owner.key]?.sessionTitle === owner.oldTitle)
        s({type:"SET_SESSION_TITLE",key:owner.key,title});
      return;
    }
    if (event.turn_id) {
      if (owner.turn && event.turn_id !== owner.turn) return;
      owner.turn = event.turn_id;
      if (owner.cancelOnStart && event.type !== "done") requestStop(owner, owner.turn);
    }
    P(owner.key,event);
  },()=>{
    if (l.current.get(owner.key) !== owner) return;
    const state = r.current.sessions[owner.key];
    if (state?.isStreaming && !(0,es.lH)(state.messages,state.activeTurnId))
      releaseStart(owner,eo.default.t("Connection lost while generating. Please retry your message."));
  });
  l.current.set(key,owner);
  if (owner.turn) owner.client.setResumeState(owner.turn,session.lastSeq);
  owner.client.connect();
  return owner;
},[P]),K=(0,T.useCallback)(function send(key,command,options={}){
  if (options.owner && l.current.get(key) !== options.owner) return Promise.resolve(false);
  const owner = B(key);
  if (options.awaitAck) return owner.client.sendAwaitingAck(command);
  const start = ["start_turn","message","regenerate"].includes(command.type);
  if (start) owner.starting = true;
  if (owner.client.connected) {
    if (start) owner.sent = true;
    owner.client.send(command);
    return Promise.resolve(true);
  }
  const attempt = options.attempt || 0;
  if (attempt >= Z.L) {
    releaseStart(owner,eo.default.t("Couldn't reach the server. Please check your connection and retry."));
    return Promise.resolve(false);
  }
  return new Promise(resolve=>{
    const handle = setTimeout(()=>{
      d.current.delete(handle);
      resolve(send(key,command,{...options,owner,attempt:attempt+1}));
    },Z.y);
    d.current.add(handle);
  });
},[B]),
"""

STOP = r"""
Y=(0,T.useCallback)(()=>{
  const key = r.current.selectedKey, state = r.current.sessions[key];
  if (!key || !state) return;
  const owner = l.current.get(key);
  const turn = owner?.turn || state.activeTurnId;
  if (turn) {
    requestStop(owner || B(key),turn);
  } else if (owner?.sent) {
    // A server-assigned turn ID is mandatory. Keep listening for SESSION.
    owner.cancelOnStart = true;
  } else if (owner?.starting) {
    // Nothing left this client. Invalidate only this owner's connection retries.
    releaseStart(owner,"");
  }
},[B]),
"""


def replace_once(text: str, anchor: str, replacement: str) -> str:
    if text.count(anchor) != 1:
        raise ValueError(f"Chat adapter anchor mismatch: {anchor[:55]}")
    return text.replace(anchor, replacement, 1)


def section(text: str, start: str, stop: str, replacement: str) -> str:
    if text.count(start) != 1 or text.count(stop) != 1:
        raise ValueError(f"Ambiguous chat adapter section: {start}")
    begin = text.index(start)
    return text[:begin] + replacement + text[text.index(stop, begin):]


def _install_v1(text: str) -> str:
    if MARKER in text:
        for fragment in (HELPERS, TRANSPORT, STOP, *[new for _, new in CHANGES]):
            if fragment not in text:
                raise ValueError("Incomplete chat adapter patch. Restore the original chunk.")
        return text
    if hashlib.sha256(text.encode("utf-8")).hexdigest() != BASELINE:
        raise ValueError("Unknown chat adapter. Keep this build intact.")
    text = section(text, 'let o="error"===t.type&&!!t.metadata?.turn_terminal',
                   'U=(0,T.useCallback)(e=>{let t=r.current.sessions[e]', TRANSPORT)
    text = section(text, 'Y=(0,T.useCallback)(()=>{let e=r.current,t=e.selectedKey',
                   'Q=(0,T.useCallback)(async e=>{let t=r.current,s=t.selectedKey', STOP)
    for anchor, replacement in CHANGES:
        text = replace_once(text, anchor, replacement)
    return text


CHANGES = [
    ('let C=(0,T.useCallback)(()=>(u.current+=1,', HELPERS+'let C=(0,T.useCallback)(()=>(u.current+=1,'),
    ('if((0,ea.fS)(t),"session"===t.type)',
     'if(r.current.selectedKey===i||r.current.selectedKey===n?.initialKey)(0,ea.fS)(t);if("session"===t.type)'),
    ('o&&(l.current.delete(i),window.setTimeout(',
     'o&&(o.completed=e==="completed",o.oldTitle=r.current.sessions[i]?.sessionTitle??"",l.current.delete(i),window.setTimeout('),
    ('t&&k.current?.(t).catch(()=>{})',
     't&&window.setTimeout(()=>{k.current?.(t,{revalidate:true}).catch(()=>{})},0)'),
    ('return!!t?.messages.length&&(s({type:"SELECT_SESSION",key:e}),!0)',
     'return!!t?.messages.length&&(navigation.current++,s({type:"SELECT_SESSION",key:e}),!0)'),
    # Screen navigation and background transcript reconciliation must not steal
    # focus or replace a newer stream or a just-selected model.
    ('let u=o.current,d=await (0,q.Ht)(e,t?.signal);if(t?.signal?.aborted||u!==o.current)return;',
     '''const ticket=t?.revalidate?null:++navigation.current,modelRevision=eO.current.get(e);
const pendingModel=eN.current.has(e),before=r.current.sessions[e]?.messages;
let u=o.current,d=await (0,q.Ht)(e,t?.signal);
if(t?.signal?.aborted||u!==o.current||(ticket!==null&&navigation.current!==ticket))return;
if(t?.revalidate&&before!==r.current.sessions[e]?.messages)return;
if(ownsStream(e)){
  if(!t?.revalidate)s({type:"SELECT_SESSION",key:e});
  return;
}'''),
    ('llmSelection:ew(d.preferences?.llm_selection)',
     'llmSelection:pendingModel||eN.current.has(c)||eO.current.get(c)!==modelRevision?r.current.sessions[c]?.llmSelection??null:ew(d.preferences?.llm_selection)'),
    ('n=d.status||(g?"running":"idle"),',
     'n=g?((g.status||d.status)==="waiting_input"?"waiting_input":"running"):d.status||"idle",'),
    ('"running"!==n||!Number.isFinite(a)', 'g||"running"!==n||!Number.isFinite(a)'),
    ('else if(k&&"waiting_input"===String(d.status||""))', 'else if(k&&"waiting_input"===y)'),
    ('eG=(0,T.useCallback)(e=>{let t=C();', 'eG=(0,T.useCallback)(e=>{navigation.current++;let t=C();'),
    ('_||s({type:"NEW_SESSION",key:_=C()});',
     'if(_&&busy(_))return Promise.resolve(false);_||s({type:"NEW_SESSION",key:_=C()});'),
    ('if(!a||!a.sessionId||a.isStreaming||![...a.messages]',
     'if(!a||!a.sessionId||busy(n)||![...a.messages]'),
    ('overrides:e?{replay_snapshot:!0}:{language:(0,A.Z7)()}',
     'overrides:e?{replay_snapshot:!0}:{language:a.replyLanguageOverride??(0,A.Z7)(),llm_selection:a.llmSelection??null}'),
    ('let l=B(s),u=JSON.stringify([o,(0,es.yp)(n.messages,a)])',
     '''let l=B(s);
if(l.stopping||l.cancelOnStart)return false;
let u=JSON.stringify([o,(0,es.yp)(n.messages,a)])'''),
    ('return l.replyCommand={fingerprint:u,commandId:d},o.command_id=d,K(s,o,{awaitAck:!0})',
     '''if(l.replyCommand?.pending)return l.replyCommand.fingerprint===u?l.replyCommand.pending:false;
o.command_id=d;
const reply=l.replyCommand={fingerprint:u,commandId:d,pending:K(s,o,{awaitAck:true})};
try{return await reply.pending}finally{reply.pending=null}'''),
    ('if(s({type:"SET_LLM_SELECTION",key:n,selection:e}),!a?.sessionId)return;',
     'if(selectModel(n,e),!a?.sessionId)return;'),
    ('s({type:"SET_LLM_SELECTION",key:n,selection:eq.current.get(n)??null})',
     'selectModel(n,eq.current.get(n)??null)'),
    ('s&&n===o.current&&z(a,', 's&&n===o.current&&r.current.selectedKey===l&&z(a,'),
]


# A single React batch can change chats, update settings and send a message.
# Mirror only selection and configuration actions. Replaying message actions
# would allocate different temporary IDs in the ref and in the React reducer.
CONTROL_DISPATCH = V2_MARKER + r"""
function s(action) {
  switch (action.type) {
    case "NEW_SESSION": case "SELECT_SESSION": case "CONFIGURE_SESSION":
    case "SET_TOOLS": case "SET_CAPABILITY": case "SET_KB":
    case "SET_PERSONA_SELECTION": case "SET_RESOURCE_SELECTION":
    case "SET_MASTERY_PATH_ID": case "SET_MASTERY_SESSION_MODE":
    case "SET_COURSE_ID": case "SET_LANGUAGE": case "SET_REPLY_LANGUAGE_OVERRIDE":
    case "SET_SELECTED_BRANCH":
      r.current = eb(r.current, action);
  }
  dispatchAction(action);
}
function mergeControls(action, before) {
  const current = r.current.sessions[action.key];
  if (!before || !current) return;
  // Compare immutable reducer fields individually. Unchanged preferences
  // and the transcript can still pick up updates from the server.
  const names = {
    enabledTools:"tools", activeCapability:"capability", knowledgeBases:"knowledgeBases",
    workspaceMode:"workspaceMode", courseId:"courseId", personaSelection:"personaSelection",
    resourceSelection:"resourceSelection", masteryPathId:"masteryPathId",
    masterySessionMode:"masterySessionMode", selectedBranches:"selectedBranches",
    language:"language", replyLanguageOverride:"replyLanguageOverride"
  };
  for (const [key, field] of Object.entries(names)) {
    if (current[key] !== before[key]) action[field] = current[key];
  }
}
"""

V2_CHANGES = [
    ('function eR({children:e}){let[t,s]=(0,T.useReducer)(eb,eI),',
     'function eR({children:e}){' + CONTROL_DISPATCH + 'let[t,dispatchAction]=(0,T.useReducer)(eb,eI),'),
    ('const pendingModel=eN.current.has(e),before=r.current.sessions[e]?.messages;',
     'const pendingModel=eN.current.has(e),controlsAtRead=r.current.sessions[e],before=controlsAtRead?.messages;'),
    ('s({type:t?.revalidate?"REVALIDATE_SESSION":"LOAD_SESSION",key:c,',
     'const loaded={type:t?.revalidate?"REVALIDATE_SESSION":"LOAD_SESSION",key:c,'),
    ('selectedBranches:eE(d.preferences?.selected_branches)});let k=g?.turn_id',
     'selectedBranches:eE(d.preferences?.selected_branches)};mergeControls(loaded,controlsAtRead);s(loaded);let k=g?.turn_id'),
    # Create the subscription first, so opening the socket does not also
    # send an automatic resume for a turn we have just subscribed to.
    ('return f},[B,L,K]);', 'r.current=eb(r.current,loaded);return f},[B,L,K]);'),
]


V3_MARKER = "/* DeepSteam chat controls v3 */"
V3_CHANGES = [
    ('T=I?.enabledTools??S.enabledTools,', V3_MARKER+'T=I?.enabledTools??l?.chatToolSelection??S.enabledTools,'),
    ('clientSubmissionId:ey,tools:T,capability:k,',
     'clientSubmissionId:ey,tools:Array.isArray(eR._optional_tool_scope)?null:T,capability:k,'),
]


V4_MARKER = "/* DeepSteam chat controls v4 */"
# The flat array contains every sibling. Regenerate the tip rendered by
# the message list, even when another branch was appended more recently.
BRANCH_RETRY = V4_MARKER + r"""
const path = (0,H.a)(a.messages,a.selectedBranches).messages;
const tip = path.at(-1);
const answer = tip?.role === "assistant" ? tip : null;
const question = path.findLast(row=>row.role==="user");
if (!question || (!answer && tip !== a.messages.at(-1))) return;
const overrides = e ? {replay_snapshot:true} :
  {language:a.replyLanguageOverride??(0,A.Z7)(),llm_selection:a.llmSelection??null};
if (answer) {
  if (Number.isSafeInteger(answer.id) && answer.id>0) overrides.target_assistant_id = answer.id;
  else if (answer !== a.messages.at(-1)) return;
  c.current.set(n,{...answer,__restoreAt:a.messages.indexOf(answer)});
  s({type:"DISPLACE_BRANCH_ANSWER",key:n,answer});
} else c.current.delete(n);
s({type:"STREAM_START",key:n,startedAt:Date.now()/1e3,replyParent:question.id});
K(n,{type:"regenerate",session_id:a.sessionId,overrides})
"""
V4_CHANGES = [
    ('let i=a.messages[a.messages.length-1];i&&"assistant"===i.role?c.current.set(n,{...i}):c.current.delete(n),'
     's({type:"POP_LAST_ASSISTANT",key:n}),s({type:"STREAM_START",key:n,startedAt:Date.now()/1e3}),'
     'K(n,{type:"regenerate",session_id:a.sessionId,overrides:e?{replay_snapshot:!0}:'
     '{language:a.replyLanguageOverride??(0,A.Z7)(),llm_selection:a.llmSelection??null}})', BRANCH_RETRY),
    ('case"POP_LAST_ASSISTANT":{',
     'case"DISPLACE_BRANCH_ANSWER":{const row=e.sessions[t.key];if(!row)return e;'
     'return{...e,sessions:{...e.sessions,[t.key]:{...row,messages:row.messages.filter(m=>m!==t.answer)}}}}'
     'case"POP_LAST_ASSISTANT":{'),
    ('n.pop(),n.push(t.message),{...e,sessions:',
     'n.pop(),(()=>{const {__restoreAt,...item}=t.message;n.splice(__restoreAt??n.length,0,item)})(),{...e,sessions:'),
    ('parentMessageId:i?.id??null}],updatedAt:', 'parentMessageId:t.replyParent??i?.id??null}],updatedAt:'),
]


V5_MARKER = "/* DeepSteam chat controls v5 */"
RECEIPT_HELPERS = V5_MARKER + r"""
function recoverInterrupted(owner, confirmed=false) {
  if (l.current.get(owner.key) !== owner) return;
  const key = owner.key, saved = r.current.sessions[key]?.sessionId;
  releaseStart(owner, confirmed ? "" : (eo.default.language?.startsWith("zh")
    ? "连接中断，未确认请求状态。请查看会话记录后再重试。"
    : "Connection interrupted. Check the conversation before retrying."));
  if (saved) window.setTimeout(()=>{
    if (!l.current.has(key)) k.current?.(saved,{revalidate:true}).catch(()=>{});
  },0);
}
function sendOnce(owner,command) {
  // A regenerate or unkeyed start has no submission receipt to deduplicate
  // it. On reconnect discover the existing turn instead of replaying it.
  const runtime = owner.client.runtime;
  const change = runtime.options.onStateChange;
  runtime.options.onStateChange = state=>{
    change?.(state);
    if (state !== "connected") return;
    runtime.options.onStateChange = change;
    if (owner.turn || runtime.cursor.turnId || l.current.get(owner.key)!==owner) return;
    const question = c.current.get(owner.key)?.parentMessageId;
    if (command.type !== "regenerate" || !question) {
      recoverInterrupted(owner);
      return;
    }
    const controller = new AbortController();
    const timeout = setTimeout(()=>controller.abort(),15000);
    (0,q.Ht)(owner.key,controller.signal).then(snapshot=>{
      if (l.current.get(owner.key)!==owner || owner.turn) return;
      const row = snapshot.active_turns?.[0], id = row?.turn_id || row?.id;
      if (!id || (snapshot.session_id && snapshot.session_id !== owner.key)) {
        const prior = command.overrides?.target_assistant_id;
        const rows = snapshot.messages ?? [];
        const replaced = prior && !rows.some(m=>m.id===prior) &&
          rows.some(m=>m.role==="assistant" && m.parent_message_id===question && m.id>prior);
        recoverInterrupted(owner,!!replaced);
        return;
      }
      owner.checkReceipt = {turn:id,question};
      owner.client.setResumeState(id,0);
      owner.client.send((0,R.pb)({turnId:id,afterSeq:0}));
    }).catch(()=>recoverInterrupted(owner)).finally(()=>clearTimeout(timeout));
  };
  runtime.send({...command,protocol_version:"2.0"},{durable:false});
}
function waitingVersion(view) {
  if (!view?.activeTurnId) return null;
  const visible = (0,H.a)(view.messages,view.selectedBranches).messages.at(-1);
  for (let index=(visible?.events?.length??0)-1; index>=0; --index) {
    const event=visible.events[index];
    if (event.turn_id!==view.activeTurnId) continue;
    if (event.metadata?.ask_user_resolved) return -1;
    const version=event.metadata?.waiting_version;
    if (event.type==="tool_result" && Number.isSafeInteger(version) && version>0) return version;
  }
  return null;
}
function saveReplacement(key,previous,answerId) {
  if (!previous || !answerId) return;
  const parent = previous.parentMessageId;
  window.setTimeout(()=>{
    const session = r.current.sessions[key];
    if (!session?.sessionId || session.selectedBranches[parent]!==answerId) return;
    (0,q.s_)(session.sessionId,(0,H.LJ)(session.selectedBranches)).catch(()=>{});
  },0);
}
"""

V5_CHANGES = [
    ('function ownsStream(key) {', RECEIPT_HELPERS+'function ownsStream(key) {'),
    ('    owner.client.send(command);',
     '''    if (start && (command.type==="regenerate" || !command.client_submission_id || command.persist_user_message===false))
      sendOnce(owner,command);
    else owner.client.send(command);'''),
    ('    if (event.turn_id) {\n      if (owner.turn',
     '''    if (owner.checkReceipt) {
      // A different window may have taken the slot. A queued Stop must
      // never be forwarded before we see the original question's receipt.
      const check = owner.checkReceipt;
      if (event.type!=="session" || event.turn_id!==check.turn ||
          event.metadata?.regenerated_from_message_id!==check.question || !event.metadata?.regenerate) {
        recoverInterrupted(owner);
        return;
      }
      owner.checkReceipt = null;
    }
    if (event.turn_id) {
      if (owner.turn'''),
    ('__restoreAt:a.messages.indexOf(answer)', '__restoreAt:a.messages.indexOf(answer),__priorChoice:a.selectedBranches[question.id]'),
    ('let n=[...s.messages],r=n[n.length-1];return r?.role==="assistant"&&"number"==typeof r.id&&r.id<0&&n.pop(),'
     '(()=>{const {__restoreAt,...item}=t.message;n.splice(__restoreAt??n.length,0,item)})(),'
     '{...e,sessions:{...e.sessions,[t.key]:{...s,messages:n,updatedAt:Date.now()}}}}case"STREAM_START":',
     '''const n=[...s.messages],r=n.at(-1),{__restoreAt,__priorChoice,...item}=t.message;
let selectedBranches=s.selectedBranches;
if(r?.role==="assistant" && r.id<0){
  n.pop();
  if(__restoreAt!==undefined && selectedBranches[item.parentMessageId]===r.id){
    selectedBranches={...selectedBranches};
    if(__priorChoice===undefined)delete selectedBranches[item.parentMessageId];
    else selectedBranches[item.parentMessageId]=__priorChoice;
  }
}
n.splice(__restoreAt??n.length,0,item);
return {...e,sessions:{...e.sessions,[t.key]:{...s,messages:n,selectedBranches,updatedAt:Date.now()}}}}case"STREAM_START":'''),
    ('i=a.length>0?a[a.length-1]:null;return{...e,sessions:{...e.sessions,[t.key]:{...s,isStreaming:!0,status:"running",'
     'activeTurnId:null,lastSeq:0,messages:[...a,{id:Y(),role:"assistant",',
     '''i=a.length>0?a[a.length-1]:null;
const replyId=Y(), hasChoice=t.replyParent!=null && (
  s.selectedBranches[t.replyParent]!=null || a.some(m=>m.parentMessageId===t.replyParent));
const selectedBranches=hasChoice?(0,H.D7)(s.selectedBranches,t.replyParent,replyId):s.selectedBranches;
return{...e,sessions:{...e.sessions,[t.key]:{...s,isStreaming:!0,status:"running",selectedBranches,
activeTurnId:null,lastSeq:0,messages:[...a,{id:replyId,role:"assistant",'''),
    ('if("done"===t.type){let e=String(t.metadata?.status',
     'if("done"===t.type){saveReplacement(i,c.current.get(i),t.metadata?.assistant_message_id);let e=String(t.metadata?.status'),
    ('Q=(0,T.useCallback)(async e=>{let t=r.current,s=t.selectedKey',
     'renderedReply=em(t),Q=(0,T.useCallback)(async e=>{let t=r.current,s=t.selectedKey'),
    ('let o={type:"submit_user_reply",turn_id:a};',
     '''if(renderedReply.key!==s || renderedReply.activeTurnId!==a || (e?.waiting_turn_id && e.waiting_turn_id!==a))return false;
const version=e?.waiting_version??waitingVersion(renderedReply);
if(version===-1 || version!==waitingVersion(n))return false;
let o={type:"submit_user_reply",turn_id:a};
if(version!==null)o.waiting_version=version;'''),
    ('finally{reply.pending=null}},[B,K]),ey=',
     'finally{reply.pending=null}},[B,K,renderedReply]),ey='),
]


V6_MARKER = "/* DeepSteam regeneration receipt */"
V6_CHANGES = [
    ('function sendOnce(owner,command) {', V6_MARKER + r"""
function sendOnce(owner,command) {
  // Two windows can regenerate even the same answer. A parent ID alone
  // cannot establish which request owns the turn discovered on reconnect.
  let requestId;
  if (command.type==="regenerate") {
    try { requestId=globalThis.crypto?.randomUUID?.(); } catch {}
    if (requestId) command={...command,overrides:{...command.overrides,regeneration_request_id:requestId}};
  }"""),
    ('if (command.type !== "regenerate" || !question) {',
     'if (command.type !== "regenerate" || !question || !requestId) {'),
    ('owner.checkReceipt = {turn:id,question};', 'owner.checkReceipt = {turn:id,question,requestId};'),
    ('if (event.type!=="session" || event.turn_id!==check.turn ||',
     '''if (event.type!=="session" || event.turn_id!==check.turn ||
          !check.requestId || event.metadata?.regeneration_request_id!==check.requestId ||'''),
]


V7_MARKER = "/* DeepSteam per-turn access */"
V7_CHANGES = [
    ('  if (start) owner.starting = true;', V7_MARKER + r"""
  if (start && !options.attempt) {
    // Compact selectors are scoped to this renderer. Capture once before
    // connecting. Hidden, loading or unconfirmed selectors cannot grant full.
    const views = globalThis.__deepSteamAccessViews;
    if (views) {
      let level = views.size && [...views.values()].every(value=>value==="full") ? "full" : "workspace";
      const id = command.client_submission_id;
      if (id) {
        const sent = globalThis.__deepSteamSubmissionAccess ??= new Map();
        if (sent.get(id)==="workspace") level="workspace";
        sent.set(id,level);
        if (sent.size > 512) sent.delete(sent.keys().next().value);
      }
      if (command.type==="regenerate") {
        command = {...command,overrides:{...command.overrides,workspace_access:level}};
      } else {
        command = {...command,workspace_access:level};
      }
    }
  }
  if (start) owner.starting = true;"""),
]


V8_MARKER = "/* DeepSteam fail-closed access */"
V8_CHANGES = [(V7_CHANGES[0][1], V7_CHANGES[0][1]
              .replace(V7_MARKER, V8_MARKER)
              .replace("if (views) {", "{")
              .replace("level = views.size", "level = views?.size"))]


V9_MARKER = "/* DeepSteam durable draft access */"
V9_HELPERS = V9_MARKER + r"""
function draftAccess(ceiling, key, id) {
  const views = globalThis.__deepSteamAccessViews;
  if (ceiling !== "full" || !views?.size ||
      ![...views.values()].every(value=>value==="full")) return "workspace";
  // A second renderer can hold an older copy of this same failed draft.
  if (key && id) {
    const record = w(key).find(row=>row.submissionId===id);
    if (!record || record.requestSnapshot?.workspaceAccess!=="full") return "workspace";
  }
  return "full";
}
function draftsFor(workspace) {
  const key = ef(workspace);
  return w(key).filter(row=>{
    const snapshot = row.requestSnapshot;
    return snapshot?.workspaceId===undefined || ef(snapshot.workspaceId)===key;
  });
}
function narrowStart(command, pending) {
  if (command.type==="regenerate") {
    const options = command.overrides;
    return {...command,overrides:{...options,workspace_access:draftAccess(options?.workspace_access??"full")}};
  }
  const id = command.client_submission_id;
  const key = id && id===pending?.submissionId ? pending.storageKey : null;
  const level = draftAccess(command.workspace_access,key,id);
  if (level!==command.workspace_access && key) {
    // Persist a reduction made while connecting. Never resurrect a draft
    // that another tab already acknowledged or cleared.
    const row = w(key).find(item=>item.submissionId===id);
    if (row && row.requestSnapshot?.workspaceAccess==="full")
      h(key,{...row,requestSnapshot:{...row.requestSnapshot,workspaceAccess:level}});
  }
  return {...command,workspace_access:level};
}
"""

# Retain the fail-closed marker used by the installed management verifier.
V9_DISPATCH = V8_MARKER + r"""
  if (start) {
    owner.starting = true;
    const pending = f.current.get(key);
    command = narrowStart(command,pending);
    if (!options.attempt && command.type==="start_turn" && command.client_submission_id) {
      // The v2 outbox retransmits a keyed start before SESSION. Recheck
      // just that item before flushPending, leaving ACKs and resumes alone.
      const runtime=owner.client.runtime, prior=runtime.options.onStateChange;
      const id=command.client_submission_id;
      runtime.options.onStateChange=state=>{
        prior?.(state);
        if (owner.turn || runtime.cursor.turnId || l.current.get(owner.key)!==owner) {
          runtime.options.onStateChange=prior;
          return;
        }
        if (state==="connected") for (const entry of runtime.pending) {
          if (entry.command?.type==="start_turn" && entry.command.client_submission_id===id)
            entry.command=narrowStart(entry.command,pending);
        }
      };
    }
  }"""

V9_CHANGES = [
    ('function ef(){return`draft:${(0,r.jZ)()||"general"}`}',
     V9_HELPERS + 'function ef(workspace=(0,r.jZ)()){return`draft:${workspace||"general"}`}'),
    ('key:C(),failedRecords:w(ef())', 'key:C(),failedRecords:draftsFor()'),
    ('key:t,failedRecords:w(ef())', 'key:t,failedRecords:draftsFor(r.current.sessions[t]?.workspaceId)'),
    ('b=f,h=y,v=ef();', 'b=f,h=y,v=ef(d.preferences?.workspace_id);'),
    ('eA=S.sessionId??ef();', 'eA=S.sessionId??ef(S.workspaceId);'),
    ('e_=!!ey&&(em||!!l?.retrySubmissionId);', '''e_=!!ey&&(em||!!l?.retrySubmissionId);
if (v && !S.sessionId && I.workspaceId!==undefined && ef(I.workspaceId)!==ef(S.workspaceId))
  return Promise.resolve(false);
ea={...ea,workspaceAccess:draftAccess(v?I.workspaceAccess:"full",S.sessionId??ef(S.workspaceId),l?.retrySubmissionId)};
'''),
    ('(0,R.Ec)({...void 0!==g.workspaceId?', '(0,R.Ec)({workspace_access:ea.workspaceAccess,...void 0!==g.workspaceId?'),
    (V8_CHANGES[0][1], V9_DISPATCH),
    ('function waitingVersion(view) {','function waitingVersion(view,checkPermission=false) {'),
    ('    const version=event.metadata?.waiting_version;', '''    if (checkPermission && event.type==="tool_result" &&
        event.metadata?.tool_metadata?.ask_user?.questions?.some?.(q=>
          /^(?:terminal|desktop)_permission(?:_|$)/.test(q?.id))) return -2;
    const version=event.metadata?.waiting_version;'''),
    ('if(version===-1 || version!==waitingVersion(n))return false;',
     '''if(version===-1 || version!==waitingVersion(n))return false;
// The composer restores its text on false. Only the review card can
// submit a decision. A normal message must not dismiss a pending review.
if (!e?.answers?.length && waitingVersion(n,true)===-2) return false;'''),
]


# Product rule: a failure never interrupts a chat with an error toast. The
# turn already ends with its inline failure line and the unsent marker keeps
# the text, so the start release stays silent. A stop that was not confirmed
# is an info notice with calm wording. Anchors exist only in DeepSteam-owned
# fragments installed by v1 (HELPERS), so they are unique in the chunk.
V10_MARKER = "/* DeepSteam calm chat failures */"
V10_CHANGES = [
    ('  if (message) (0,en.notify)(message, {tone:"error",durationMs:6000});\n',
     '  ' + V10_MARKER + '\n'),
    ('        ? "未确认停止，请检查连接后再次点击停止。"\n'
     '        : "Stop was not confirmed. Check the connection and try again.", {tone:"error"});',
     '        ? "停止请求还没确认，可以再点一次停止。"\n'
     '        : "Stop isn\'t confirmed yet. Tap Stop once more.", {tone:"info"});'),
]

def transform(text: str) -> str:
    if SOURCE_MARKER in text:
        return text
    if V10_MARKER in text:
        for old, new in reversed(V10_CHANGES):
            text = replace_once(text, new, old)
    if V9_MARKER in text:
        if V8_MARKER not in text:
            text = replace_once(text, V9_DISPATCH[len(V8_MARKER):], V9_DISPATCH)
        for old, new in reversed(V9_CHANGES):
            text = replace_once(text, new, old)
    if V8_MARKER in text:
        for old, new in reversed(V8_CHANGES):
            text = replace_once(text, new, old)
    if V7_MARKER in text:
        for old, new in reversed(V7_CHANGES):
            text = replace_once(text, new, old)
    if V6_MARKER in text:
        for old, new in reversed(V6_CHANGES):
            text = replace_once(text, new, old)
    if V5_MARKER in text:
        for old, new in reversed(V5_CHANGES):
            text = replace_once(text, new, old)
    if V4_MARKER in text:
        for old, new in reversed(V4_CHANGES):
            text = replace_once(text, new, old)
    if V3_MARKER in text:
        for old, new in reversed(V3_CHANGES):
            text = replace_once(text, new, old)
    if V2_MARKER in text:
        for old, new in reversed(V2_CHANGES):
            text = replace_once(text, new, old)
    text = _install_v1(text)
    if hashlib.sha256(text.encode("utf-8")).hexdigest() != V1_SHA256:
        raise ValueError("Unknown v1 chat adapter. Keep this build intact.")
    for old, new in (V2_CHANGES + V3_CHANGES + V4_CHANGES + V5_CHANGES + V6_CHANGES +
                     V7_CHANGES + V8_CHANGES + V9_CHANGES + V10_CHANGES):
        text = replace_once(text, old, new)
    return text


PAGE_MARKER = "/* DeepSteam optional tool refresh */"
TOOL_REFRESH = PAGE_MARKER + r"""
const toolRead = (0,p.useRef)({revision:0,pending:true,confirmed:null});
const so = (0,p.useCallback)(async options=>{
  const state = toolRead.current;
  const revision = ++state.revision;
  state.pending = true;
  tZ(null);
  for (let attempt = 0; attempt < 2; ++attempt) {
    try {
      const tools = await (0,eW.T)({force:attempt > 0 || options?.force});
      if (revision !== state.revision) return;
      state.confirmed = tools;
      state.pending = false;
      tZ(tools);
      return;
    } catch {
      if (revision !== state.revision) return;
    }
  }
},[]);
// Use the latest successful selection even before React applies the effect.
// During an unavailable refresh the backend resolves current settings and
// grants, restricted to the capability and any prior confirmed preferences.
const V = (0,p.useCallback)((content,files,config,notes,history,options,...rest)=>{
  if (!options?.requestSnapshotOverride) {
    const {confirmed,pending} = toolRead.current;
    const scope = (confirmed ?? ns.allowedTools).filter(name=>ns.allowedTools.includes(name));
    if (pending) config = {...config,_optional_tool_scope:scope};
    else options = {...options,chatToolSelection:scope};
  }
  return submitOnChatPage(content,files,config,notes,history,options,...rest);
},[submitOnChatPage,ns.allowedTools])
"""

PAGE_CHANGES = [
    ('sendMessage:V,cancelStreamingTurn:X,submitUserReply:Y,',
     'sendMessage:submitOnChatPage,cancelStreamingTurn:X,submitUserReply:Y,'),
    ('let so=(0,p.useCallback)(async e=>{try{let t=await (0,eW.T)({force:e?.force});tZ(t)}catch{tZ([])}},[])',
     TOOL_REFRESH),
    ('U((null===tQ?t.allowedTools:tQ).filter(e=>t.allowedTools.includes(e)))',
     'null!==tQ&&U(tQ.filter(e=>t.allowedTools.includes(e)))'),
    ('t.length&&U(Array.from(new Set(t)))',
     't.length&&null!==tQ&&U(Array.from(new Set(t)).filter(name=>tQ.includes(name)))'),
]


REPLY_MARKER = "/* DeepSteam rendered question */"
REPLY_CHANGES = [
    ('if(n7.current){if(!e.trim())return;try{if(await Y({text:e}))return}',
     REPLY_MARKER+'if(n9){if(!e.trim())return;try{if(await Y({text:e}))return}'),
    ('(0,eS.notify)(M(eC.S3))}if(!e&&!tV.length',
     '(0,eS.notify)(M(eC.Y));na.current?.(e);return}if(!e&&!tV.length'),
    ('a8,a7,sM,sD,sL,Y,M,am]),sF=', 'a8,a7,sM,sD,sL,Y,M,am,n9]),sF='),
]


def transform_page(text: str) -> str:
    if PAGE_SOURCE_MARKER in text:
        return text
    if REPLY_MARKER in text:
        for old, new in reversed(REPLY_CHANGES):
            text = replace_once(text, new, old)
    if PAGE_MARKER in text:
        for old, new in reversed(PAGE_CHANGES):
            text = replace_once(text, new, old)
    if hashlib.sha256(text.encode("utf-8")).hexdigest() != PAGE_SHA256:
        raise ValueError("Unknown chat page. Keep this build intact.")
    for old, new in PAGE_CHANGES + REPLY_CHANGES:
        text = replace_once(text, old, new)
    return text


# Bind the version to the rendered card itself. A later question in the
# same turn can use exactly the same answer text and question IDs.
CARD_MARKER = "/* DeepSteam question receipt */"
CARD_CHANGES = [
    ('n={payload:s,toolCallId:a.tool_call_id??',
     CARD_MARKER+'n={payload:s,waitingVersion:e.waiting_version,waitingTurn:a.turn_id,toolCallId:a.tool_call_id??'),
    ('return{payload:n.payload,answers:null,resolved:!1,streaming:n.streaming??!1}',
     'return{payload:n.payload,waitingVersion:n.waitingVersion,waitingTurn:n.waitingTurn,answers:null,resolved:!1,streaming:n.streaming??!1}'),
    ('u[o]={...d,data:{payload:a,answers:null,resolved:!1},toolCallId:s}',
     'u[o]={...d,data:{payload:a,waitingVersion:e.waiting_version,waitingTurn:t.turn_id,answers:null,resolved:!1},toolCallId:s}'),
    ('u.push({kind:"ask_user",data:{payload:a,answers:null,resolved:!1},toolCallId:s,',
     'u.push({kind:"ask_user",data:{payload:a,waitingVersion:e.waiting_version,waitingTurn:t.turn_id,answers:null,resolved:!1},toolCallId:s,'),
    ('q=(0,s.useCallback)(e=>!!o&&o(e),[o]),M=(0,s.useCallback)(e=>{let t=x?.get(e.questionId)',
     '''q=(0,s.useCallback)(card=>answer=>!!o&&o(card.waitingVersion?
  {...(typeof answer==="string"?{text:answer}:answer),waiting_version:card.waitingVersion,waiting_turn_id:card.waitingTurn}:
  answer),[o]),M=(0,s.useCallback)(e=>{let t=x?.get(e.questionId)'''),
    ('data:C,onSubmit:q,collapsible:ee', 'data:C,onSubmit:q(C),collapsible:ee'),
    ('data:e.segment.data,onSubmit:q}', 'data:e.segment.data,onSubmit:q(e.segment.data)}'),
    ('data:C,onSubmit:q}', 'data:C,onSubmit:q(C)}'),
]


def transform_messages(text: str) -> str:
    if CONSENT_SOURCE_MARKER in text:
        return text
    # Validate the original pinned bundle before layering the permission UI.
    # Resolve the sibling installer even when Python runs in isolated mode.
    import runpy
    consent = runpy.run_path(str(Path(__file__).with_name("patch_chat_consent.py")))
    text = consent["strip_patch"](text)
    if CARD_MARKER in text:
        for old, new in reversed(CARD_CHANGES):
            text = replace_once(text, new, old)
    if hashlib.sha256(text.encode("utf-8")).hexdigest() != MESSAGES_SHA256:
        raise ValueError("Unknown message list. Keep this build intact.")
    for old, new in CARD_CHANGES:
        text = replace_once(text, old, new)
    return consent["patch"](text)


def chunk_directory() -> Path:
    runtime = ROOT / "runtime"
    manifest = json.loads((runtime / "native-frontend.json").read_text(encoding="utf-8-sig"))
    chunks = (ROOT / manifest["root"] / ".next-contest/static/chunks").resolve(strict=True)
    chunks.relative_to((runtime / "native-frontends").resolve(strict=True))
    return chunks


def active_chunk(name: str = CHUNK) -> Path:
    path = (chunk_directory() / name).resolve(strict=True)
    path.relative_to((ROOT / "runtime" / "native-frontends").resolve(strict=True))
    return path


def missing_source_markers(chunks: Path) -> list[str]:
    """Source markers no chunk of this build contains (all of them for r11.6).

    Chunk names change with every build, so every chunk is searched.
    """
    missing = {marker.encode("utf-8"): marker for marker in SOURCE_MARKERS}
    for chunk in sorted(chunks.rglob("*.js")):
        if not missing:
            break
        try:
            data = chunk.read_bytes()
        except OSError:
            continue
        for marker in [m for m in missing if m in data]:
            del missing[marker]
    return list(missing.values())


def source_build_status(chunks: Path) -> str:
    """Classify the build: 'source' when all behaviour is built in, 'bundle'
    for an old bundle to patch, 'partial' for a mixed build that neither path
    can vouch for."""
    missing = missing_source_markers(chunks)
    if not missing:
        return "source"
    return "bundle" if len(missing) == len(SOURCE_MARKERS) else "partial"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    status = source_build_status(chunk_directory())
    if status == "source":
        print("Chat controls are already included in this build (from source).")
        return
    if status == "partial":
        raise SystemExit("This build contains only part of the chat controls from source. "
                         "Rebuild the web app from one source tree.")
    changes = []
    for name, repair in ((CHUNK, transform), (CHAT_PAGE, transform_page), (MESSAGE_LIST, transform_messages)):
        path = active_chunk(name)
        original = path.read_bytes()
        output = repair(original.decode("utf-8")).encode("utf-8")
        subprocess.run([str(ROOT / "runtime/node/node.exe"), "--check", "-"], input=output,
                       check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if output == original:
            print(f"Verified {path.name}")
        elif args.check:
            raise SystemExit(f"The chat repair has not been applied to {path.name}.")
        else:
            changes.append((path, original, output))
    for path, original, output in changes:
        install(path, original, output)


def install(path: Path, original: bytes, output: bytes) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, suffix=".tmp") as file:
        staging = Path(file.name)
        file.write(output)
    try:
        if path.read_bytes() != original:
            raise RuntimeError("Chat adapter changed during staging.")
        os.replace(staging, path)
    finally:
        staging.unlink(missing_ok=True)
    print(f"Patched {path.name}")


if __name__ == "__main__":
    main()
