/** Desktop job monitor. The portal owns job identity, status and safe previews.
 * Embed beside the composer, independently of the selected conversation. */

/** Jobs of the open conversation that finished since the previous poll (a
 * job the learner stopped is not news). `before` maps job id -> was active. */
function jobsFinishedInSession(before, list, sessionId) {
  if (!before || !sessionId || !Array.isArray(list)) return [];
  return list.filter(job => job && job.session_id === sessionId && before.get(job.id) === true
    && (job.status === 'completed' || job.status === 'failed'));
}

function createBackgroundJobs(React, jsx, api, tr, Modal) {
  const {createElement:h, useState, useEffect, useRef} = React;
  const active = job => job.status === 'running' || job.status === 'stopping';
  const valid = value => typeof value === 'string' && /^[A-Za-z0-9_-]{1,100}$/.test(value);
  const known = job => valid(job?.id) && valid(job.session_id) &&
    ['running','stopping','completed','failed','killed'].includes(job.status);
  const line = '1px solid var(--border, #ccd0ca)';
  const muted = 'var(--muted-foreground, #6b7267)';
  const accent = 'var(--primary, #506135)';
  const danger = 'var(--destructive, #b32b2b)';
  const row = {display:'flex',alignItems:'center',flexWrap:'wrap',gap:8,minWidth:0};
  const note = {color:muted,fontSize:12,lineHeight:1.55,overflowWrap:'anywhere'};
  const short = id => typeof id === 'string' ? id.slice(-8) : '';
  const formatSize = n => n < 1024 ? n+' B' : n < 1048576 ? (n/1024).toFixed(1)+' KiB' : (n/1048576).toFixed(1)+' MiB';

  function BackgroundJobs({compact=false, sessionId} = {}) {
    const zh = /^zh/i.test(globalThis.document?.documentElement?.lang || '') ||
      /[\u3400-\u9fff]/.test(typeof tr === 'function' ? tr('Stop') : '');
    const t = (en,cn) => zh ? cn : en;
    const [open,show] = useState(false), [jobs,setJobs] = useState(null), [scope,setScope] = useState(false);
    const [offline,setOffline] = useState(false), [stopIssue,setStopIssue] = useState(false);
    const [pending,setPending] = useState(''), [revision,refresh] = useState(0), [updates,setUpdates] = useState(0);
    const previous = useRef(null), epoch = useRef(0), stopping = useRef(null), session = useRef('');
    const [notice,setNotice] = useState(null);
    const selected = valid(sessionId) ? sessionId : '';
    session.current = selected;
    const currentOnly = !!selected && scope;
    const title = t('Background jobs','后台任务');
    const count = (jobs || []).filter(active).length;
    const status = {
      running:t('Running','运行中'), stopping:t('Stopping','停止中'),
      completed:t('Completed','已完成'), failed:t('Did not finish','未完成'), killed:t('Stopped','已停止'),
    };
    const localPreview = text => zh ? text.replace(/ (\w+)$/, (all,word)=>({passed:' 项通过',failed:' 项失败',
      skipped:' 项跳过',errors:' 个错误',error:' 个错误'}[word]||all)) : text;
    const stateOf = job => job.interrupted ? t('Stopped when the app closed','应用关闭时已停止') : status[job.status];
    const labelOf = job => {
      const label = job.label === 'Background job' ? t('Background job','后台任务') : job.label || job.kind;
      return [label, job.job_id || short(job.id)].filter(Boolean).join(' · ');
    };
    useEffect(() => () => {
      stopping.current?.abort();
      stopping.current = null;
      epoch.current++;
    }, []);
    useEffect(() => {
      if (pending) return;
      const doc = globalThis.document;
      let timer, request, disposed = false;
      function pause() {
        clearTimeout(timer);
        epoch.current++;
        request?.abort();
      }
      async function read() {
        if (disposed || doc?.hidden || stopping.current) return;
        const token = ++epoch.current;
        request = new AbortController();
        let wait = open ? 6500 : 20000;
        try {
          const value = await api.O1('/harness/jobs', {
            signal:AbortSignal.any([request.signal, AbortSignal.timeout(12000)])
          });
          if (disposed || epoch.current !== token || doc?.hidden) return;
          const list = value?.jobs;
          if (!Array.isArray(list) || !list.every(known) || new Set(list.map(j=>j.id)).size !== list.length) {
            throw new Error('Invalid job list');
          }
          const before = previous.current;
          // A short notice in the open conversation when one of its jobs
          // finishes, so the learner need not watch the panel.
          const finished = jobsFinishedInSession(before, list, session.current);
          if (finished.length) setNotice(finished[finished.length - 1]);
          if (!open && before) {
            // Include jobs that both started and finished between idle polls.
            const finished = list.filter(job => !active(job) && (!before.has(job.id) || before.get(job.id))).length;
            if (finished) setUpdates(n => n + finished);
          }
          previous.current = new Map(list.map(job => [job.id,active(job)]));
          setJobs(list);
          setOffline(false);
          if (list.some(active)) wait = open ? 1600 : 3500;
        } catch {
          if (disposed || epoch.current !== token) return;
          setOffline(true);
        }
        if (!disposed && epoch.current === token && !doc?.hidden) timer = setTimeout(read,wait);
      }
      function changed() {
        pause();
        if (!doc?.hidden) void read();
      }
      doc?.addEventListener('visibilitychange', changed);
      void read();
      return () => { disposed = true; pause(); doc?.removeEventListener('visibilitychange',changed); };
    }, [open,revision,pending]);

    async function stop(job) {
      if (stopping.current || offline || !known(job) || !job.can_cancel || job.status !== 'running') return;
      const controller = new AbortController();
      stopping.current = controller;
      epoch.current++;
      setPending(job.id);
      setStopIssue(false);
      try {
        const reply = await api.O1('/harness/jobs/'+encodeURIComponent(job.id)+'/cancel',{
          ...api.RL({session_id:job.session_id}),
          signal:AbortSignal.any([controller.signal,AbortSignal.timeout(15000)])
        });
        if (stopping.current !== controller) return;
        const result = reply?.job;
        if (!known(result) || result.id !== job.id || result.session_id !== job.session_id || result.status === 'running') {
          throw new Error('Missing stop confirmation');
        }
        setJobs(list => list?.map(item => item.id === job.id ? result : item) || []);
      } catch {
        if (stopping.current === controller) { setStopIssue(true); setOffline(true); }
      } finally {
        if (stopping.current === controller) {
          stopping.current = null;
          setPending('');
          refresh(value => value + 1);
        }
      }
    }

    function button(text, onClick, disabled, props={}) {
      return h('button',{type:'button',disabled:!!disabled,onClick,
        style:{border:line,borderRadius:8,padding:'5px 11px',fontSize:12,fontWeight:550,lineHeight:1.5,
          cursor:disabled?'not-allowed':'pointer',opacity:disabled ? .55 : 1,color:'inherit',background:'transparent'},
        ...props}, text);
    }
    const summary = n => offline ? t('Status unavailable','状态暂不可用') :
      jobs === null ? t('Loading','正在读取') : zh ? n+' 项运行中' : n+' active';
    const unread = updates ? (zh ? updates+' 项状态更新' : updates+(updates===1?' new update':' new updates')) : '';
    const description = [title, summary(count), unread].filter(Boolean).join(' · ');
    const toggle = h('button',{
      type:'button',title:description,'aria-label':description,'aria-haspopup':'dialog','aria-expanded':open,
      'data-deepsteam-jobs':'toggle',
      onClick:()=>{ show(true); setUpdates(0); setScope(false); },
      className:'inline-flex h-8 shrink-0 items-center gap-1.5 rounded-lg px-2 text-[13px] font-medium text-[var(--muted-foreground)] hover:bg-[var(--muted)]/55 hover:text-[var(--foreground)]',
      style:{position:'relative',whiteSpace:'nowrap',cursor:'pointer',maxWidth:'100%'},
    },
    h('svg',{viewBox:'0 0 20 20',width:16,height:16,fill:'none',stroke:'currentColor',strokeWidth:1.6,
      strokeLinecap:'round',strokeLinejoin:'round','aria-hidden':true},
      h('circle',{cx:10,cy:10,r:7.7}), h('path',{d:'M10 5.5v5l3.2 2'})),
    (!compact||count>0) && h('span',{className:compact?'hidden sm:inline':undefined},title),
    // In the message box an idle monitor is only its clock; a number means work.
    (!compact||offline||count>0) && h('span',{'aria-live':'polite',style:{fontVariantNumeric:'tabular-nums',fontSize:11,fontWeight:650,
      minWidth:17,padding:'0 4px',borderRadius:7,lineHeight:'17px',background:'var(--muted, #ededed)',
      color:offline?danger:count?accent:muted}},offline?'!':jobs===null?'…':count),
    !!updates && h('span',{role:'status','aria-label':unread,title:unread,'data-job-updates':updates,
      style:{position:'absolute',width:7,height:7,top:1,right:0,borderRadius:9,background:accent}},
      h('span',{className:'sr-only'},unread)));
    const shownNotice = notice && notice.session_id === selected ? notice : null;
    const noticeLine = shownNotice && h('div',{role:'status','aria-live':'polite','data-job-notice':shownNotice.id,
      style:{...row,gap:6,fontSize:12,lineHeight:1.5,padding:'3px 8px',border:line,borderRadius:8,maxWidth:'100%'}},
      h('span',{style:{flex:'1 1 auto',minWidth:0,overflowWrap:'anywhere',
        color:shownNotice.status==='completed'?accent:muted}},
        (shownNotice.status==='completed' ? t('Background job finished: ','后台任务已完成：')
          : t('Background job did not finish: ','后台任务未完成：')) + labelOf(shownNotice) +
        (Number.isInteger(shownNotice.exit_code) ? ' · '+t('Exit code ','退出码 ')+shownNotice.exit_code
          : shownNotice.preview ? ' · '+localPreview(String(shownNotice.preview)) : '')),
      h('button',{type:'button','aria-label':t('Dismiss','关闭提示'),onClick:()=>setNotice(null),
        style:{border:0,background:'transparent',color:muted,cursor:'pointer',fontSize:13,lineHeight:1,padding:'0 2px'}},'×'));
    if (!open) return noticeLine ? h(React.Fragment,null,toggle,noticeLine) : toggle;

    const visible = (jobs || []).filter(job => !currentOnly || job.session_id === selected);
    const fmt = new Intl.DateTimeFormat(zh?'zh-CN':'en',{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',second:'2-digit'});
    const current = job => job.session_id === selected;
    function card(job) {
      const working = active(job);
      const name = labelOf(job);
      const preview = Number.isInteger(job.exit_code) ? t('Exit code ','退出码 ')+job.exit_code : String(job.preview || '');
      const stamp = job.finished_at ?? job.started_at;
      const clock = Number.isFinite(stamp) && Math.abs(stamp) < 8.64e15 ? fmt.format(stamp) : '';
      const details = [current(job) ? t('Current session','当前会话') : t('Session ','会话 ')+short(job.session_id),
        job.is_child && t('Subagent','子代理'), job.task_id ? t('Task ','任务 ')+short(job.task_id) :
        job.run_id && t('Run ','运行 ')+short(job.run_id), clock, job.output_bytes>0 && formatSize(job.output_bytes)];
      return h('li',{key:job.id,'data-job-id':job.id,style:{display:'grid',gap:5,padding:'11px 0',borderTop:line}},
        h('div',{style:row},
          h('span',{style:{flex:'1 1 140px',fontSize:13,fontWeight:600,overflowWrap:'anywhere'}},name),
          h('span',{style:{fontWeight:550,fontSize:12,color:working?accent:muted}},stateOf(job)),
          job.can_cancel && job.status==='running' && button(pending===job.id?t('Stopping…','正在停止…'):t('Stop','停止'),
            ()=>void stop(job),!!pending||offline,{'aria-label':t('Stop ','停止 ')+name,'data-stop-job':job.id})),
        h('div',{style:note},details.filter(Boolean).join(' · ')),
        preview && h('div',{style:{...note,fontVariantNumeric:'tabular-nums',color:undefined}},localPreview(preview)));
    }
    return h(React.Fragment,null,toggle,noticeLine,h(Modal,{
      open:true,title,size:'md',closeLabel:t('Close','关闭'),busy:false,
      onClose:()=>show(false),
      footer:button(t('Refresh','刷新'),()=>{setStopIssue(false);refresh(value=>value+1);},!!pending),
    },
      h('div',{style:{...row,justifyContent:'space-between',marginBottom:8}},
        h('strong',{role:'status',style:{fontSize:13}},summary(visible.filter(active).length)),
        selected && button(currentOnly?t('Show all sessions','查看全部会话'):t('Current session only','只看当前会话'),
          ()=>setScope(value=>!value),false,{'aria-pressed':currentOnly})),
      h('p',{style:{...note,marginBottom:12}},t('Jobs can keep running after a reply; when one in this conversation finishes, a short notice appears beside the chat. Stop affects only the selected job.',
        '回复结束后，作业仍可能运行；当前会话的作业完成时，聊天旁会出现一条简短提示。停止按钮只结束选中的那一项。')),
      stopIssue && h('p',{role:'alert',style:{...note,color:danger}},t('Stop was not confirmed. Check the updated status before trying again.','没有收到停止确认。请核对更新后的状态再重试。')),
      offline && h('p',{role:'alert',style:{...note,color:danger}},t('Could not refresh jobs. Previous results may be outdated.','暂时无法刷新，之前的状态可能已过期。')),
      !offline && jobs && !visible.length && h('p',{style:{...note,padding:'16px 0',textAlign:'center'}},
        currentOnly?t('No jobs in this session.','当前会话没有作业。'):t('No jobs yet.','暂无后台作业。')),
      h('ul',{style:{listStyle:'none',padding:0,margin:0}},visible.map(card))));
  }
  return BackgroundJobs;
}
