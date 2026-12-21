/** Keep the current renderer's visible access choices distinct from other windows. */
function createManagementControls(React, Access, Jobs, tr) {
  const {createElement:h, useState, useRef, useCallback, useLayoutEffect} = React;
  return function ManagementControls({compact,disabled,sessionId,onChange,onSaving}) {
    const [revision,reload]=useState(0);
    const [failed,setFailed]=useState(false);
    const [level,setLevel]=useState(null);
    const [busy,setBusy]=useState(false);
    const key=useRef({});
    const zh = /^zh/i.test(globalThis.document?.documentElement?.lang||'') || /[\u3400-\u9fff]/.test(tr('Stop'));
    const changed=useCallback(value=>{
      const valid=value==='workspace'||value==='full';
      setFailed(!valid);
      setLevel(valid?value:null);
      onChange?.(valid?value:null);
    },[onChange]);
    const saving=useCallback(value=>{
      setBusy(value);
      onSaving?.(value);
    },[onSaving]);
    useLayoutEffect(()=>{
      if(!compact)return;
      const views=globalThis.__deepSteamAccessViews??=new Map();
      const id=key.current;
      views.set(id,busy ? null : level);
      return ()=>{views.delete(id);};
    },[compact,busy,level]);
    return h(React.Fragment,null,
      failed ? h('button',{type:'button',className:'rounded-lg px-2 text-xs underline',disabled:busy||disabled,
        onClick:()=>{setFailed(false);reload(n=>n+1);}},
        zh?'权限未加载 · 重试':'Retry access settings') :
        h(Access,{key:revision,disabled:!!disabled||!level,compact,onChange:changed,onSaving:saving}),
      h(Jobs,{compact,sessionId}));
  };
}
