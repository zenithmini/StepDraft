'use strict';
const aiAccounts = (() => {
  const dialog=$('auth-dialog');
  const services={
    codex:{name:'ChatGPT',tool:'Codex CLI',docs:'https://developers.openai.com/codex/cli/'},
    grok:{name:'Grok',tool:'Grok Build CLI',docs:'https://docs.grok.com/build/overview'}
  };
  const labels={
    checking:'檢查中', missing:'未安裝', signed_out:'未登入', signing_in:'登入中',
    signed_in:'已登入', testing:'測試中', verified:'已連線', signing_out:'登出中',
    unknown:'待確認', error:'異常'
  };
  const pending=['checking','signing_in','testing','signing_out'];
  const connected=state=>state==='signed_in'||state==='verified';
  let connection, confirmation, timer, busy=false, sequence=0;

  function choose(provider,action){
    const row=$('auth-'+provider);
    if(action==='logout'||action==='test'){
      confirmation={provider,action};
      render();
      row.querySelector('[data-action=back]').focus();
    }else if(action==='back'){
      const previous=confirmation.action;
      confirmation=null;
      render();
      row.querySelector('[data-action='+previous+']').focus();
    }else if(action==='confirm'){
      if(confirmation?.provider!==provider)return;
      const request=confirmation.action;
      confirmation=null;
      update(request,provider);
    }else{
      confirmation=null;
      update(action,provider);
    }
  }

  for(const [provider,service] of Object.entries(services)){
    const row=$('auth-template').content.firstElementChild.cloneNode(true);
    row.id='auth-'+provider;
    row.setAttribute('aria-label',service.name);
    row.querySelector('h3').textContent=service.name+' · '+service.tool;
    row.querySelector('a').href=service.docs;
    const question=row.querySelector('.auth-question');
    question.id=row.id+'-question';
    for(const button of row.querySelectorAll('button')){
      if(['back','confirm'].includes(button.dataset.action))
        button.setAttribute('aria-describedby',question.id);
      button.onclick=()=>choose(provider,button.dataset.action);
    }
    $('auth-accounts').append(row);
  }

  function render(){
    const titles=[];
    for(const [provider,service] of Object.entries(services)){
      const row=$('auth-'+provider), badge=$('auth-badge-'+provider);
      const account=connection?.accounts?.[provider];
      const state=account?.state || (connection?'unknown':'checking');
      const label=labels[state]||labels.unknown;
      row.dataset.state=badge.dataset.state=state;
      badge.querySelector('span').textContent=label;
      titles.push(service.name+' '+label);
      const status=row.querySelector('.auth-badge'), detail=row.querySelector('.auth-message');
      if(status.textContent!==label)status.textContent=label;
      let message=account?.message||'';
      if(provider==='grok' && state==='missing' && !message.includes('whoami'))
        message+='請安裝支援 grok whoami 的最新版 Grok Build CLI。';
      if(detail.textContent!==message)detail.textContent=message;

      const signed=connected(state);
      if(confirmation?.provider===provider&&!signed)confirmation=null;
      const confirm=confirmation?.provider===provider?confirmation.action:null;
      const question=row.querySelector('.auth-question');
      question.hidden=!confirm;
      if(confirm){
        question.textContent=confirm==='test'
          ? '測試只會傳送「請只回覆 OK。」到 '+service.name+'，不含圖檔或摘要，可能使用公司訂閱額度。'
          : '要登出本機 StepDraft 的 '+service.name+' 帳號嗎？之後需要重新登入才能複核。';
        row.querySelector('[data-action=confirm]').textContent=confirm==='test'?'確認測試':'確認登出';
      }
      const visible={
        refresh:!pending.includes(state), install:['missing','unknown','error'].includes(state),
        login:!!account&&['signed_out','unknown','error'].includes(state),
        cancel:state==='signing_in', test:signed, logout:signed
      };
      for(const control of row.querySelectorAll('[data-action]')){
        const action=control.dataset.action;
        control.hidden=confirm?!['back','confirm'].includes(action):!visible[action];
        if(control.tagName==='BUTTON')control.disabled=busy;
      }
    }
    $('auth-open').title='管理 AI 帳號 · '+titles.join(' · ');
  }

  // Only read local status automatically. Never repeat a login, logout or paid test.
  async function update(action='status',provider){
    if(busy)return;
    clearTimeout(timer);
    const request=++sequence;
    const body=provider?{provider}:{};
    if(action==='logout'||action==='test')body.confirmed=true;
    busy=action!=='status';
    if(busy){$('auth-error').textContent='';render();}
    try{
      const response=await fetch('/ai/auth/'+action,{
        method:'POST', headers:{'X-StepDraft':'local','X-PDM-Session':window.pdmSession||'','Content-Type':'application/json'},
        body:JSON.stringify(body)
      });
      const data=await response.json();
      if(request!==sequence)return;
      if(!response.ok)throw Error(data.error||'帳號操作未完成，請重新檢查。');
      if(!data.accounts||!Array.isArray(data.methods))throw Error('請使用支援 AI 帳號的最新版 StepDraft。');
      connection=data;
      $('auth-error').textContent='';
    }catch(error){
      if(request!==sequence)return;
      $('auth-error').textContent=error instanceof TypeError||error instanceof SyntaxError
        ? '無法連線到本機帳號服務，請確認 StepDraft 仍在執行。':error.message;
      if(!busy)connection={methods:[]};
    }finally{
      if(request===sequence){
        busy=false;
        render();
        window.dispatchEvent(new CustomEvent('stepdraft:connection',{detail:connection}));
        if(Object.values(connection?.accounts||{}).some(account=>pending.includes(account.state)))
          timer=setTimeout(sync,1500);
      }
    }
  }
  const sync=()=>update();
  function open(){
    confirmation=null;
    render();
    dialog.showModal();
    sync();
  }
  $('auth-open').onclick=open;
  $('auth-close').onclick=()=>dialog.close();
  dialog.onclose=()=>{confirmation=null;};
  window.addEventListener('focus',sync);
  render();
  sync();
  return {open,sync,connected};
})();
