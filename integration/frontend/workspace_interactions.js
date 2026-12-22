/**
 * DeepSteam standalone Workspace Agent. Injected by the native build patcher.
 * The portal is the authority for question ownership and immutable file content.
 * No tool result, attachment name or model output becomes executable markup.
 */
function createWorkspaceInteractions(React, jsx, api, tr, loadPdf) {
  const {createElement:h, useState, useRef, useEffect} = React;
  const validId = value => typeof value === 'string' && /^[A-Za-z0-9_-]{1,100}$/.test(value);
  const base = id => '/harness/sessions/' + encodeURIComponent(id);
  const chinese = () => /^zh/i.test(globalThis.document?.documentElement?.lang || '') ||
    /[\u3400-\u9fff]/.test(typeof tr === 'function' ? tr('Stop') : '');
  const language = () => chinese() ? ((en,zh)=>zh) : ((en,zh)=>en);
  const accent = 'var(--primary, #515f36)';
  const muted = {color:'var(--muted-foreground, #777)',fontSize:12,lineHeight:1.55};
  const row = {display:'flex',gap:8,alignItems:'center',flexWrap:'wrap',minWidth:0};
  const line = '1px solid var(--border, #ccc)';
  const slot = {flex:'1 1 160px',minWidth:0,overflowWrap:'anywhere'};
  const block = {border:line,borderRadius:12,padding:12,background:'var(--card, transparent)',minWidth:0};
  const stack = {display:'grid',gap:8,gridTemplateColumns:'minmax(0,1fr)'};
  const plain = {margin:0,fontSize:12,whiteSpace:'pre-wrap',overflowWrap:'anywhere',
    maxHeight:'min(46vh, 440px)',overflow:'auto',lineHeight:1.6,background:'var(--muted, transparent)',padding:10,borderRadius:8};
  function button(label, click, disabled, primary=false, props={}) {
    return h('button', {type:'button',disabled:!!disabled,onClick:click,
      style:{padding:'5px 11px',borderRadius:8,border:line,fontSize:12,fontWeight:550,lineHeight:1.5,
        opacity:disabled ? .55 : 1,cursor:disabled ? 'not-allowed' : 'pointer',
        color:primary?'var(--primary-foreground, #fff)':'inherit',background:primary?accent:'transparent'},...props},label);
  }
  const permission=q=>q.id==='desktop_permission'||q.id==='terminal_permission';
  // Only a card the host issued renders as an approval card (ADR-0017). The
  // host refuses these ids from the model; this keeps the page safe as well.
  const hostCard=record=>record?.host_permission===true&&record.questions.length===1&&record.questions.some(permission);
  const isPlan=q=>q.intent?.kind==='plan-review';
  // The host puts a command between fences for chats that draw Markdown; this card shows plain text.
  const unfenced=text=>{const lines=text.split('\n');
    return lines.length>2&&/^`{3,}$/.test(lines[0])&&lines[0]===lines.at(-1)?lines.slice(1,-1).join('\n'):text;};
  function Question({record,locked,respond}) {
    const t=language(), card=useRef(null);
    const [drafts,setDrafts]=useState([]);
    // Work waits for this answer, and the card may appear below the edge of the window.
    useEffect(()=>{card.current?.scrollIntoView?.({block:'nearest'});},[]);
    const review=record.questions.some(isPlan), privileged=hostCard(record);
    const terminal=privileged&&record.questions.some(q=>q.id==='terminal_permission');
    const recovered=record.status==='continued';
    const expired=privileged && recovered;
    const update=(index,data)=>setDrafts(prev=>{
      const next=prev.slice();next[index]=data;return next;
    });
    const answer=(q,i)=>{
      const draft=drafts[i]||{}, selected=draft.selected||[], custom=draft.custom||'';
      if (draft.skip && !permission(q) && !isPlan(q)) return {id:q.id,selected:[]};
      if (!selected.length && !custom.trim()) return null;
      if (permission(q) && (selected.length!==1 || custom)) return null;
      return {id:q.id,selected,...(!custom.trim()?{}:{custom})};
    };
    const answers=record.questions.map(answer);
    const approving=record.questions.some((q,i)=>isPlan(q) && answers[i]?.selected.includes(q.intent.approve));
    const disabled=locked||expired;
    const label=terminal?t('Terminal permission','终端命令授权'):privileged?t('Desktop permission','桌面控制授权'):
      review?t('Plan review','计划审核'):t('Pending questions','等待回答');
    const title=terminal?t('Review the terminal command','请审核终端命令'):privileged?t('Desktop access requested','申请桌面控制'):
      review?t('Review the plan','请审核计划'):t('Waiting for your answer','等待你的回答');
    return h('section', {ref:card,'aria-label':label,
      style:{...block,...stack,borderInlineStart:'3px solid '+accent}},
      h('div',{style:row},
        h('strong',{style:slot},title),
        recovered&&h('span',{style:muted},t('Restored question','恢复的提问'))),
      expired && h('p',{role:'status',style:muted},t('This previous request has expired. Dismiss it and request a new task.','旧任务的授权请求已失效。请关闭这张卡，重新提出任务。')),
      recovered && !privileged && h('p',{style:muted},t('Your reply will continue this conversation as a new message.','回答将作为一条新消息继续当前对话。')),
      record.questions.map((q,i)=>{
        const draft=drafts[i]||{}, choices=draft.selected||[];
        const multiple=q.multiSelect===true && !isPlan(q) && !permission(q);
        const choose=label=>update(i,{selected:multiple ? (choices.includes(label) ? choices.filter(v=>v!==label) : [...choices,label]) : [label],
          custom:multiple?draft.custom||'':''});
        const text=isPlan(q)?t('Approve this plan and switch to execution?','是否批准这份计划并进入执行模式？'):q.question;
        return h('fieldset',{key:q.id,disabled,style:{...stack,border:0,margin:0,padding:0,minWidth:0}},
          h('legend',{style:{width:'100%',marginBottom:5,whiteSpace:'pre-wrap',overflowWrap:'anywhere',lineHeight:1.55}},
            q.header && !isPlan(q) && h('span',{style:{...muted,display:'block'}},q.header),
            text, multiple && h('span',{style:muted},t(' (choose one or more)','（可多选）'))),
          q.detail && h('pre',{style:plain,tabIndex:0},privileged?unfenced(q.detail):q.detail),
          (q.options||[]).map((option,n)=>{
            const value=option.label, checked=choices.includes(value);
            const label=isPlan(q) && value==='Approve'?t('Approve','批准执行'):
              isPlan(q) && value==='Keep planning'?t('Keep planning','继续规划'):value;
            return h('label',{key:n,style:{display:'flex',gap:8,alignItems:'flex-start',padding:'6px 9px',borderRadius:8,
              cursor:disabled?'not-allowed':'pointer',border:checked?'1px solid '+accent:line}},
              h('input',{type:multiple?'checkbox':'radio',name:'question-'+record.id+'-'+i,checked,
                disabled,style:{marginTop:4,accentColor:accent},onChange:()=>choose(value)}),
              h('span',{style:slot},h('span',null,label),
                option.description && h('span',{style:{...muted,display:'block'}},
                  isPlan(q)&&value==='Approve'?t('Execution starts on the next step.','从下一步开始执行。'):
                  isPlan(q)&&value==='Keep planning'?t('Give feedback without allowing execution.','暂不执行，继续完善计划。'):option.description)));
          }),
          !permission(q) && h('textarea',{
            rows:2,maxLength:24000,value:draft.custom||'',disabled,
            style:{display:'block',width:'100%',boxSizing:'border-box',background:'var(--background, transparent)',color:'inherit',resize:'vertical',padding:'7px 10px',border:line,borderRadius:8},
            'aria-label':t('Written reply','文字回答')+' '+(i+1),
            placeholder:isPlan(q)?t('Suggest changes to keep planning','写修改意见即可继续规划'):t('Write your own answer','输入你的回答'),
            onChange:e=>update(i,{custom:e.target.value,selected:multiple?choices:[]})
          }),
          !permission(q) && !isPlan(q) && h('label',{style:{...row,...muted}},
            h('input',{type:'checkbox',checked:!!draft.skip,disabled,onChange:e=>update(i,{skip:e.target.checked})}),t('Skip this question','跳过此题')));
      }),
      h('div',{style:row},
        !expired && button(approving?t('Confirm approval and execute','确认批准并执行'):privileged?t('Confirm selection','确认选择'):t('Send answer','提交回答'),
          ()=>respond(record,privileged&&typeof record.answer_nonce==='string'?{answers,nonce:record.answer_nonce}:{answers}),
          disabled || !answers.length || answers.some(a=>!a) || (privileged&&typeof record.answer_nonce!=='string'),true),
        button(review?t('Dismiss without approval','关闭且不批准'):t('Cancel question','取消提问'),
          ()=>respond(record,{cancel:true}),locked)));
  }

  function PdfView({bytes}) {
    const t=language(), canvas=useRef(null);
    const [doc,setDoc]=useState(null), [number,setNumber]=useState(1), [failed,setFailed]=useState(false);
    useEffect(()=>{
      let closed=false, loading;
      (async()=>{
        const pdf=await loadPdf();
        if(closed)return;
        loading=pdf.getDocument({data:new Uint8Array(bytes.slice(0)),isEvalSupported:false,enableXfa:false});
        const instance=await loading.promise;
        if(!closed)setDoc(instance);
      })().catch(()=>{if(!closed)setFailed(true);});
      return ()=>{closed=true;loading?.destroy()?.catch(()=>{});};
    },[bytes]);
    useEffect(()=>{
      if(!doc)return;
      let closed=false, rendering;
      (async()=>{
        const page=await doc.getPage(number);
        if(closed)return;
        const original=page.getViewport({scale:1});
        const viewport=page.getViewport({scale:Math.min(2,1500/original.width,2100/original.height)});
        const node=canvas.current;
        node.width=Math.ceil(viewport.width);node.height=Math.ceil(viewport.height);
        rendering=page.render({canvasContext:node.getContext('2d'),viewport,annotationMode:0});
        await rendering.promise;
      })().catch(()=>{if(!closed)setFailed(true);});
      return ()=>{closed=true;rendering?.cancel();};
    },[doc,number]);
    if(failed)return h('div',{role:'alert'},t('PDF preview is unavailable. Download the file to inspect it.','PDF 预览不可用，可下载文件后查看。'));
    return h('div',{style:stack},
      doc?h('div',{style:row},
        button(t('Previous page','上一页'),()=>setNumber(n=>n-1),number<=1),
        h('span',{style:muted},number+' / '+doc.numPages),
        button(t('Next page','下一页'),()=>setNumber(n=>n+1),number>=doc.numPages))
        : h('span',{role:'status'},t('Rendering PDF…','正在加载 PDF…')),
      h('div',{style:{overflow:'auto',maxHeight:'55vh'}},h('canvas',{ref:canvas,style:{maxWidth:'100%',height:'auto'},'aria-label':t('PDF page','PDF 页')+' '+number})));
  }

  function Diff({value}) {
    const t=language(), change=value.diff;
    if (value.status!=='ready' || change?.kind!=='text')
      return h('span',{role:'status'},change?.kind==='binary'?t('Binary file','二进制文件'):t('A detailed comparison was not retained for this file.','此文件未保留详细差异。'));
    const content=change.hunks.map(chunk=>'@@ -'+chunk.oldStart+','+chunk.oldLines+' +'+chunk.newStart+','+chunk.newLines+' @@\n'+chunk.lines.join('\n')).join('\n');
    return h('div',{style:stack},
      change.coarse && h('span',{style:muted},t('Showing a whole-file comparison.','当前显示整份文件对比。')),
      h('pre',{style:plain,tabIndex:0},content || t('No text changes','文本内容未改变')));
  }
  function Entry({sessionId,seq,index,file,kind,turn}) {
    const t=language(), [preview,setPreview]=useState(null), [error,setError]=useState(false), [loading,setLoading]=useState(false);
    const operation=useRef(null);
    const diff=kind==='changes';
    const path=base(sessionId)+(diff?'/changes/'+seq+'/diff/'+index:'/deliverables/'+seq+'/files/'+index);
    const original=file.path||file.filename||'file';
    const name=original.split(/[\\/]/).pop()||'file';
    const mime=value=>String(value||'').split(';',1)[0].trim().toLowerCase();
    const image=type=>/^image\/(jpeg|png|webp|gif)$/.test(type);
    const displayable=type=>image(type)||type==='text/plain'||(type==='application/pdf' && !!loadPdf);
    const previewable=diff?(!file.binary&&!file.oversized):displayable(mime(file.mime_type));
    useEffect(()=>()=>{operation.current?.abort();operation.current=null;},[]);
    useEffect(()=>()=>{if(preview?.imageUrl)URL.revokeObjectURL(preview.imageUrl);},[preview]);
    async function open(download) {
      if(operation.current || (!download && !previewable))return;
      const controller=new AbortController();
      const signal=AbortSignal.any([controller.signal,AbortSignal.timeout(60000)]);
      operation.current=controller;setLoading(true);setError(false);
      try {
        if(diff){
          const value=await api.O1(path,{signal});
          if(value.session_id!==sessionId||value.seq!==seq)throw new Error('Stale file comparison');
          signal.throwIfAborted();setPreview({value});return;
        }
        const response=await fetch(api.OM(3791)+'/api'+path+'?mode='+(download?'download':'preview'),
          {cache:'no-store',credentials:'omit',redirect:'error',signal});
        if(!response.ok)throw new Error('Unavailable file');
        const type=mime(response.headers.get('content-type'));
        const blob=await response.blob();
        signal.throwIfAborted();
        if(download){
          // Keep untrusted downloads as attachments even if they contain HTML.
          const url=URL.createObjectURL(blob.slice(0,blob.size,'application/octet-stream'));
          const link=document.createElement('a');link.href=url;link.download=name;
          document.body.append(link);
          try {link.click();}
          finally {link.remove();setTimeout(()=>URL.revokeObjectURL(url),30000);}
        } else {
          if(!displayable(type)||type!==mime(file.mime_type))throw new Error('Unsupported preview');
          if(image(type))setPreview({imageUrl:URL.createObjectURL(blob)});
          else if(type==='application/pdf'){
            const bytes=await blob.arrayBuffer();signal.throwIfAborted();setPreview({bytes});
          } else {
            const text=await blob.text();signal.throwIfAborted();setPreview({text});
          }
        }
      }catch{if(!controller.signal.aborted)setError(true);}
      finally{if(operation.current===controller){operation.current=null;setLoading(false);}}
    }
    const description=diff?file.binary?t('Binary','二进制'):file.oversized?t('Too large for comparison','超过对比上限'):'+'+file.added+'  −'+file.deleted:file.description;
    return h('div',{style:{...stack,borderTop:line,paddingBlock:8}},
      h('div',{style:row},
        h('div',{style:slot},h('div',{style:{fontWeight:550},title:original},diff?file.display||original:name),
          !diff&&name!==original&&h('div',{style:muted},original),
          h('div',{style:muted},t('Turn ','第 ')+turn+t('',' 轮'),description?' · '+description:'')),
        previewable && button(preview?t('Close preview','关闭预览'):diff?t('Compare','查看差异'):t('Preview','预览'),
          ()=>preview?setPreview(null):open(false),loading||file.available===false),
        !diff&&button(t('Download','下载'),()=>open(true),loading||file.available===false)),
      loading&&h('div',{role:'status',style:muted},t('Loading…','正在读取…')),
      (error||file.available===false)&&h('div',{role:'alert',style:muted},t('Could not load this file. Review access or try again.','无法读取此文件，请检查访问权限或重试。')),
      preview&&(diff?h(Diff,{value:preview.value}):preview.imageUrl?h('img',{src:preview.imageUrl,alt:name,style:{maxWidth:'100%',maxHeight:'50vh',objectFit:'contain'}}):
        preview.bytes?h(PdfView,{bytes:preview.bytes}):h('pre',{tabIndex:0,style:plain},preview.text)));
  }

  function Results({kind,groups,sessionId,title}) {
    const items=[];
    for(const group of groups.slice().reverse()){
      if(!Number.isSafeInteger(group.seq)||group.seq<0)continue;
      (group.files||[]).forEach((file,index)=>items.push(h(Entry,{sessionId,seq:group.seq,index,file,kind,turn:group.turn??group.seq,
        key:kind+'-'+group.seq+'-'+index})));
    }
    if(!items.length)return null;
    return h('details',{style:{minWidth:0}},
      h('summary',{style:{cursor:'pointer',paddingBlock:4,fontWeight:550}},title+' ('+items.length+')'),
      h('div',{style:{maxHeight:'55vh',overflow:'auto'}},items));
  }

  function Session({sessionId,running,busy,refresh}) {
    const t=language(), [state,setState]=useState(null), [fault,setFault]=useState(''), [sync,setSync]=useState(0);
    const [submitting,setSubmitting]=useState(false), [offline,setOffline]=useState(false);
    const [attempt,setAttempt]=useState(0);
    const inFlight=useRef(null), active=useRef(false), epoch=useRef(0), posted=useRef(null);
    const refreshState=()=>setSync(value=>value+1);
    useEffect(()=>{
      active.current=true;
      return ()=>{active.current=false;epoch.current++;inFlight.current?.abort();inFlight.current=null;};
    },[]);
    useEffect(()=>{
      if(submitting)return;
      const id=++epoch.current, controller=new AbortController();
      let timer;
      async function read(){
        try{
          const response=await api.O1(base(sessionId)+'/capabilities-state?poll=1',
            {signal:AbortSignal.any([controller.signal,AbortSignal.timeout(12000)])});
          if(controller.signal.aborted||id!==epoch.current)return;
          if(response?.session_id!==sessionId||!Array.isArray(response.pending_questions)||typeof response.plan?.active!=='boolean')
            throw new Error('Session changed');
          setState(response);setOffline(false);
          if(!posted.current || !response.pending_questions.some(q=>q.id===posted.current &&
            !(q.status==='continued'&&q.questions?.some(permission)))){
            posted.current=null;setFault('');
          } else {
            setFault(t('This question is still open. Review your answer and submit again.','此问题仍在等待回答。请重新核对并提交。'));
          }
        }catch{
          if(controller.signal.aborted||id!==epoch.current)return;
          setOffline(true);
        }
        if(!controller.signal.aborted && id===epoch.current)timer=setTimeout(read,running?1500:6500);
      }
      read();
      return ()=>{controller.abort();clearTimeout(timer);};
    },[sessionId,running,sync,submitting]);
    async function submit(record,body) {
      if(!active.current||inFlight.current||busy||offline||!state)return;
      if(record && (record.session_id!==sessionId||!validId(record.id)||!state.pending_questions.includes(record)))return;
      const controller=new AbortController();inFlight.current=controller;epoch.current++;
      const path=base(sessionId)+(record?'/questions/'+encodeURIComponent(record.id):'/plan');
      posted.current=record?.id||null;setSubmitting(true);setFault('');
      try{
        const response=await api.O1(path,{...api.RL(body),signal:AbortSignal.any([controller.signal,AbortSignal.timeout(30000)])});
        if(controller.signal.aborted||!active.current)return;
        if(response?.session_id!==sessionId || (record?
          (response.accepted!==true||response.question_id!==record.id):typeof response.plan?.active!=='boolean'))
          throw new Error('Missing confirmation');
        posted.current=null;
        setState(current=>record?{...current,pending_questions:current.pending_questions.filter(q=>q.id!==record.id)}
          :{...current,plan:response.plan});
        if(typeof refresh==='function')Promise.resolve().then(()=>{if(active.current)return refresh();}).catch(()=>{});
      }catch{
        if(!controller.signal.aborted) {
          // A lost response must not preserve a prior grant on the new prompt.
          setAttempt(n=>n+1);
          setFault(t('No confirmation received. Checking the current session before retrying.','未收到确认，正在重新核对当前会话。'));
          setOffline(true);
        }
      }finally{
        if(inFlight.current===controller){
          inFlight.current=null;setSubmitting(false);refreshState();
        }
      }
    }
    const cards=(state?.pending_questions||[]).filter(record=>record.session_id===sessionId&&validId(record.id)&&
      ['open','continued'].includes(record.status)&&Array.isArray(record.questions)&&record.questions.length);
    const locked=!!busy||submitting||offline;
    const plan=state?.plan;
    const pending=typeof plan?.pending==='boolean' && plan.pending!==plan.active;
    const planning=pending?plan.pending:plan?.active;
    return h('section',{'data-deepsteam-interactions':sessionId,'aria-label':t('Workspace controls','工作区任务控制'),
      style:{...stack,minWidth:0,fontSize:13,lineHeight:1.5,marginBlock:10}},
      h('div',{style:row},
        button(planning?t('Planning only','仅规划'):t('Execution mode','执行模式'),()=>submit(null,{active:!planning}),
          locked||!plan||cards.length>0||!!running,false,{'aria-pressed':!!planning,
            title:running?t('Change mode after the current task.','任务结束后可切换模式。'):t('Toggle read-only planning.','切换只读计划模式。')}),
        h('span',{style:{...slot,...muted},role:'status'},submitting?t('Submitting…','正在提交…'):pending?t('Mode changes at the next step','下一步切换模式'):
          !state?t('Checking session…','正在核对会话…'):planning?t('Read only until you approve the plan.','批准计划前只读。'):
          t('Switch to planning to review changes first.','切换到仅规划可先审核方案。')),
        button(t('Refresh','刷新'),refreshState,submitting)),
      (fault||offline)&&h('div',{role:'alert',style:muted},fault||t('Could not refresh. Waiting for the workspace service.','未能刷新，正在等待工作区服务。')),
      cards.map(record=>h(Question,{key:JSON.stringify([record.id,record.status,record.questions,
        record.questions.some(q=>permission(q)||isPlan(q))?attempt:0]),record,locked,respond:submit})),
      h(Results,{kind:'files',sessionId,title:t('Presented files','交付文件'),groups:state?.deliverables||[]}),
      h(Results,{kind:'changes',sessionId,title:t('File changes','文件变更'),groups:state?.workspace_changes||[]}));
  }
  function WorkspaceInteractions(props) {
    return validId(props.sessionId)?jsx.jsx(Session,{...props},props.sessionId):null;
  }
  return WorkspaceInteractions;
}
