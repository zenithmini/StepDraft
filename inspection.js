'use strict';
// Visual review is separate from the text-only layout workflow. Only opaque
// one-use receipts go back to the server, never client-supplied pictures or text.
(()=>{
  const el=id=>$('inspect-'+id), dialog=$('inspection');
  const kinds={DIM:'尺寸',HOLE:'孔位',GRIND:'研磨面',NOTE:'加工注意事項'};
  const layouts={BASE:'維持原排版',SPACE:'增加留白',LINES:'縮短界線',BALANCE:'均衡配置'};
  const levels={error:'不符',check:'待核對',info:'提示'};
  const status=(message,error=false)=>{
    el('status').textContent=message;
    el('status').dataset.error=String(error);
  };
  function node(tag,text){
    const item=document.createElement(tag);
    item.textContent=text;
    return item;
  }
  let methods=[], round=null;
  const live=r=>r===round && dialog.open && r.original===activeSheet;
  async function request(url,options){
    const res=await fetch(url,{...options,mode:'same-origin',redirect:'error'});
    const data=await res.json();
    if(!res.ok)throw Error(data.error||'本機服務未完成審圖。');
    return data;
  }
  const post=(action,payload)=>request('/ai/inspect/'+action,{
    method:'POST',headers:{'Content-Type':'application/json','X-StepDraft':'local','X-PDM-Session':window.pdmSession||''},
    body:JSON.stringify(payload)
  });
  function discard(receipt){
    if(receipt)post('cancel',{id:receipt.id}).catch(()=>{});
  }
  function refresh(){
    if(!round?.receipt||round.busy)return;
    const grok=el('grok').checked;
    const missing=!methods.includes('codex')?'ChatGPT':grok&&!methods.includes('grok')?'Grok':'';
    el('send').disabled=!!missing||!el('approve').checked;
    el('send').textContent=grok?'開始審圖及重畫':'開始 GPT 審圖';
    status(missing?'本機檢查完成。若要送出，請先登入 '+missing+'。':
      el('approve').checked?'已核准本次圖片及量測資料，尚未送出。':'已完成本機檢查。請先核對圖片和傳送內容。');
  }
  window.addEventListener('stepdraft:connection',event=>{
    methods=event.detail?.methods||[];
    refresh();
  });
  function showTab(name,src,caption,selected=false){
    const button=node('button',name);
    button.setAttribute('aria-pressed','false');
    button.onclick=()=>{
      for(const item of el('tabs').children)item.setAttribute('aria-pressed',String(button===item));
      el('zoom').setAttribute('aria-pressed','false');
      el('pane').scrollTo(0,0);
      el('view').src=src;
      el('view').alt=name;
      el('caption').textContent=caption+' · 點圖放大';
    };
    el('tabs').append(button);
    if(selected)button.click();
  }
  function row(box,label,text,level='info'){
    const item=node('div','');
    item.className='inspect-row';
    item.dataset.level=level;
    item.append(node('strong',label),document.createTextNode(text));
    box.append(item);
  }
  function findings(box,title,items,local=false){
    box.hidden=false;
    box.replaceChildren(node('h3',title));
    if(local){
      for(const [kind,name] of Object.entries(kinds)){
        const group=items.filter(item=>item.kind===kind);
        if(!group.length)row(box,name,'本次摘要未列出需核對的項目。');
        for(const item of group){
          row(box,[name,item.target==='ALL'?'':item.target,levels[item.level]].filter(Boolean).join(' · '),
              item.detail,item.level);
        }
      }
    }else for(const item of items){
      row(box,kinds[item.kind]+(item.target==='ALL'?'':' · '+item.target),item.detail,'check');
    }
  }
  async function drawing(r,plan){
    const job=frameJob(r.file,r.axis,plan?.layout||r.original.layout||'BASE',r.mode);
    if(!job)throw Error('圖框已變更，請重新載入零件。');
    if(plan)job.options.headers['X-StepDraft-Plan']=r.receipt.id+'.'+plan.ticket;
    const sheet=await request(job.url,job.options);
    if(!sheet.machining?.ticket||sheet.name!==r.original.name||sheet.frame!==r.original.frame||
      JSON.stringify(sheet.size)!==JSON.stringify(r.original.size)||sheet.hole_count!==r.original.hole_count||
      !sheet.files?.dxf||!sheet.preview?.startsWith('data:image/svg+xml;'))
      throw Error('重繪結果與目前圖面不符，請重新載入。');
    return sheet;
  }
  function finish(r,text,error=false){
    discard(r.receipt);
    r.receipt=null;
    r.busy=false;
    el('send').hidden=el('consent').hidden=true;
    el('accounts').hidden=false;
    el('back').textContent='保留原圖';
    status(text,error);
    aiAccounts.sync();
  }
  async function open(){
    if(!sessionReady()||!activeSheet||dialog.open)return;
    const r=round={file:current,original:activeSheet,mode:current&&current===colorDemo?'demo':'part',
      axis:document.querySelector('input[name="orientation"]:checked').value};
    el('part').textContent=activeSheet.name+'　·　'+activeSheet.size.join(' × ')+' mm　·　'+activeSheet.hole_count+' 孔';
    el('content').hidden=el('apply').hidden=el('after').hidden=el('cloud').hidden=true;
    el('approve').checked=el('grok').checked=false;
    el('back').textContent='保留原圖';
    el('send').disabled=true;
    el('send').textContent='開始 GPT 審圖';
    el('send').hidden=el('consent').hidden=el('accounts').hidden=false;
    el('tabs').replaceChildren();
    el('consent').querySelector('details').open=false;
    status('正在本機核對 STEP、DXF 與加工圖，尚未傳送資料…');
    dialog.showModal();
    aiAccounts.sync();
    try{
      const source=r.original.machining?r.original:await drawing(r);
      if(!live(r))return;
      const receipt=await post('preview',{source:source.machining.ticket});
      if(!live(r))return discard(receipt);
      r.receipt=receipt;
      el('content').hidden=false;
      el('prompt').textContent=receipt.prompt;
      el('instructions').textContent=receipt.grok;
      const names=['加工圖','3D 上方','3D 下方'];
      receipt.images.forEach((src,i)=>showTab(names[i],src,i?'STEP 等角視圖，顏色表示建議工法':'加工圖與孔表，已裁去標題欄',!i));
      findings(el('local'),'本機核對清單',receipt.findings,true);
      el('body').scrollTop=0;
      dialog.querySelector('.inspect-report').scrollTop=0;
      refresh();
    }catch(e){if(live(r))finish(r,e.message,true);}
  }
  async function run(){
    const r=round;
    if(!r?.receipt||r.busy||el('send').disabled)return;
    r.busy=true;
    const {id,ticket}=r.receipt,redraw=el('grok').checked;
    el('send').hidden=el('consent').hidden=el('accounts').hidden=true;
    el('back').textContent='停止後續請求';
    status('GPT 正在比對加工圖、兩張 3D 視圖及量測資料…');
    try{
      const result=await post('check',{id,ticket,confirmed:el('approve').checked,redraw});
      if(!live(r))return;
      const outcome=result.decision==='PASS'?'建議人工複核':result.decision==='STOP'?'保留原圖':'建議重畫';
      findings(el('cloud'),'GPT 審圖 · '+outcome,result.findings);
      dialog.querySelector('.inspect-report').scrollTop=0;
      if(!result.ticket)return finish(r,result.message||'GPT '+outcome+'。原圖已保留，請核對本機清單。');
      status('Grok 正在依審圖項目選擇重畫次序和排版…');
      const plan=await post('plan',{id,ticket:result.ticket});
      if(!live(r))return;
      if(!plan.ticket)return finish(r,'Grok 建議保留原圖，請人工核對。');
      status('本機 CAD 正在重畫，並重新檢查尺寸、孔位與工法…');
      const draft=await drawing(r,plan);
      if(!live(r))return;
      const image=new Image();
      image.src=draft.preview;
      await image.decode();
      if(!live(r))return;
      r.draft=draft;
      const report=draft.redraw;
      const changes=el('after');
      changes.hidden=false;
      changes.replaceChildren(node('h3','Grok 重畫 · '+layouts[plan.layout]));
      const summary=node('details','');
      summary.append(node('summary',plan.actions.map(k=>kinds[k]).join(' → ')+'　·　'+report.changes.length+' 項變更'));
      const list=node('ul','');
      for(const change of report.changes)list.append(node('li',change));
      summary.append(list);
      changes.append(summary);
      for(const text of report.unresolved)row(changes,'仍須人工確認',text,'check');
      findings(el('local'),'重畫後的本機核對清單',report.findings,true);
      showTab('重畫草稿',report.preview,'重畫結果僅在本機顯示，未再次送往雲端',true);
      el('apply').hidden=false;
      el('body').scrollTop=0;
      dialog.querySelector('.inspect-report').scrollTop=0;
      finish(r,'本機已回讀 DXF。請比對草稿，核對公差、材料、研磨與工法後再採用。');
    }catch(e){
      if(live(r))finish(r,(e instanceof TypeError?'連線中斷，請確認服務狀態。':e.message)+' 原圖已保留。',true);
    }
  }
  el('zoom').onclick=()=>{
    const zoom=el('zoom').getAttribute('aria-pressed')!=='true';
    el('zoom').setAttribute('aria-pressed',String(zoom));
    el('pane').scrollTo(zoom?el('pane').clientWidth/2:0,zoom?el('pane').clientHeight/2:0);
  };
  el('open').onclick=open;
  el('approve').onchange=el('grok').onchange=refresh;
  el('send').onclick=run;
  el('close').onclick=el('back').onclick=()=>dialog.close();
  el('accounts').onclick=()=>{dialog.close();aiAccounts.open();};
  el('apply').onclick=()=>{
    if(round?.draft && live(round)){
      duet.adopt(round.draft);
      dialog.close();
    }
  };
  dialog.onclose=()=>{
    discard(round?.receipt);
    round=null;
    el('view').removeAttribute('src');
    for(const id of ['tabs','after','cloud','local','prompt','instructions','part'])el(id).replaceChildren();
  };
  window.addEventListener('pagehide',()=>{if(dialog.open)dialog.close();});
})();
