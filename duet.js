'use strict';
const duet=(()=>{
  const el=id=>$('duet-'+id), dialog=$('duet');
  const names={BASE:'原圖',SPACE:'文字留白',LINES:'縮短界線',BALANCE:'均衡配置',
    GAP:'退修，請加大文字淨距',TRIM:'退修，請減少交叉或縮短尺寸界線',
    STOP:'保留原圖',PASS:'建議交由工程人員複核'};
  const headers=()=>({'Content-Type':'application/json','X-StepDraft':'local','X-PDM-Session':window.pdmSession||''});
  const status=text=>{el('status').textContent=text;};
  function tag(name,text){
    const node=document.createElement(name);
    node.textContent=text;
    return node;
  }
  let original,orientation,receipt,draft,showingOriginal=false,ready=false,busy=false,epoch=0;
  const checks=()=>Array.from(el('groups').querySelectorAll('input'),box=>box.checked);
  async function post(action,data){
    const res=await fetch('/ai/duet/'+action,{method:'POST',mode:'same-origin',redirect:'error',
      headers:headers(),body:JSON.stringify(data)});
    const result=await res.json();
    if(!res.ok)throw Error(result.error||'本機服務未完成協作。');
    return result;
  }
  function cancel(){
    ++epoch;
    if(receipt)post('cancel',{id:receipt.id}).catch(()=>{});
    receipt=null;
    busy=false;
  }
  function enable(){
    el('start').disabled=busy||!ready||!receipt||!checks().every(Boolean);
    if(!busy && receipt)status(ready?'兩個帳號已登入。核准僅限本次協作。':'請先登入 Grok 和 ChatGPT。');
  }
  window.addEventListener('stepdraft:connection',event=>{
    const methods=event.detail?.methods||[];
    ready=methods.includes('grok')&&methods.includes('codex');
    enable();
  });
  function table(){
    el('table').replaceChildren();
    for(const [key,m] of Object.entries(original.layout_options)){
      if(key!=='BASE'&&!original.grades[key])continue;
      const row=tag('tr','');
      row.dataset.layout=key;
      for(const v of [names[key],m.space+' mm',m.crossings,m.length+' mm'])row.append(tag('td',v));
      el('table').append(row);
    }
    el('local').hidden=!el('table').children.length;
  }
  async function preview(){
    cancel();
    const step=epoch;
    el('groups').replaceChildren();
    el('start').disabled=true;
    status('正在本機整理訊息…');
    try{
      const data=await post('preview',{grades:original.grades,rounds:Number(el('limit').value),version:original.preference_version});
      if(epoch!==step||!dialog.open)return;
      receipt=data;
      for(const [i,group] of data.groups.entries()){
        const line=tag('div',''),details=tag('details',''),check=tag('input','');
        const title='第 '+(Math.floor(i/2)+1)+' 輪 · '+(i%2?'GPT 審圖':'Grok 繪圖');
        details.append(tag('summary',title+'　'+group.length+' 種訊息'));
        for(const msg of group)details.append(tag('p',msg));
        check.type='checkbox';
        check.setAttribute('aria-label','核准'+title);
        check.onchange=enable;
        const label=tag('label','核准');
        label.prepend(check);
        line.append(details,label);
        el('groups').append(line);
      }
      enable();
    }catch(error){if(epoch===step)status(error.message);}
  }

  function open(){
    table();
    draft=null;
    el('log').replaceChildren();
    el('compare').hidden=el('apply').hidden=el('stop').hidden=el('back').hidden=true;
    el('accounts').hidden=el('start').hidden=el('consent').hidden=false;
    const count=Object.keys(original.grades).length;
    el('limit').disabled=count<2;
    el('limit').value=count<2?'1':'2';
    dialog.showModal();
    el('body').scrollTop=0;
    if(!count){
      el('accounts').hidden=el('start').hidden=el('consent').hidden=true;
      status('本機找不到可安全改善的排法，已保留原圖，未送出雲端請求。');
      return;
    }
    aiAccounts.sync();
    preview();
  }

  function log(text){
    el('log').append(tag('li',text));
    el('body').scrollTop=el('body').scrollHeight;
  }
  function showImage(data){
    showingOriginal=data===original;
    el('image').src=data.preview;
    el('caption').textContent=data===original?'原圖':'候選草稿 · '+names[data.layout];
    el('toggle').textContent=data===original?'查看草稿':'查看原圖';
    for(const row of el('table').children)row.classList.toggle('selected',row.dataset.layout===data.layout);
  }
  function compare(){
    el('diff').replaceChildren();
    draft.dimension_plan.forEach((item,i)=>{
      const before=original.dimension_plan[i];
      if(item.gap!==before.gap)
        el('diff').append(tag('p',item.label+'　'+before.gap+' → '+item.gap+' mm'));
    });
    el('changed').textContent='已移動 '+el('diff').children.length+' 個標註 · 查看紙面偏移量';
    el('compare').hidden=false;
    showImage(draft);
    el('body').scrollTop=0;
  }

  // Compare the regenerated drawing locally. Only the selected dimension offsets may change.
  function identity(d){
    const dims=d.dimension_plan.map(({gap,moved,...fixed})=>fixed);
    return JSON.stringify([d.name,d.frame,d.size,d.hole_count,d.bore_types,d.layers,d.style,d.preference_version,d.layout_options,dims]);
  }
  async function redraw(code){
    const job=frameJob(current,orientation,code);
    if(!job)throw Error('圖框已變更，請重新開啟圖面。');
    const res=await fetch(job.url,{...job.options,mode:'same-origin',redirect:'error'});
    const data=await res.json();
    if(!res.ok)throw Error(data.error||'本機重畫失敗。');
    if(!original||data.layout!==code||!original.grades[code]||identity(data)!==identity(original)||
        !data.files?.dxf||!data.preview?.startsWith('data:image/svg+xml;'))
      throw Error('重畫結果與原圖不符，請重新出圖並核對。');
    const image=new Image();
    image.src=data.preview;
    await image.decode();
    return data;
  }
  function finish(text,approved=false){
    cancel();
    el('stop').hidden=true;
    el('back').hidden=false;
    el('apply').hidden=!approved;
    status(text);
    if(approved)compare();
    else draft=null;
    aiAccounts.sync();
  }
  async function run(){
    if(busy||!receipt||el('start').disabled)return;
    busy=true;
    const step=epoch,{id,groups}=receipt;
    let ticket=receipt.ticket,feedback;
    el('accounts').hidden=el('start').hidden=el('consent').hidden=true;
    el('stop').hidden=false;
    try{
      for(let i=0;i<groups.length;i++){
        const role=i%2?'GPT 審圖':'Grok 繪圖';
        const turn='第 '+(Math.floor(i/2)+1)+' 輪 · '+role;
        status(turn+'中…');
        const query={id,ticket};
        if(!i)query.confirmed=checks();
        const result=await post('next',query);
        if(epoch!==step||!dialog.open)return;
        log(turn+'　'+names[result.code]);
        if(result.done){
          if(result.approved && draft?.layout===result.approved)
            finish('GPT 建議採用。請比對圖面，尺寸與公差仍須人工複核。',true);
          else finish('本次建議保留原圖。');
          return;
        }
        ticket=result.ticket;
        if(i%2===1)feedback=result.code;
        else{
          status('本機 CAD 正在重畫並回讀 DXF…');
          const candidate=await redraw(result.code);
          if(epoch!==step||!dialog.open)return;
          const m=candidate.layout_options[result.code];
          if(draft){
            const before=draft.layout_options[draft.layout];
            const improved=feedback==='GAP'?m.space>before.space:
              m.crossings<before.crossings||(m.crossings===before.crossings&&m.length<before.length);
            if(!improved)return finish('第二版未改善指定項目，已保留原圖，略過末次審圖。');
          }
          draft=candidate;
          log('本機通過 · 淨距 '+m.space+' mm，交叉 '+m.crossings+' 處，界線總長 '+m.length+' mm');
        }
      }
    }catch(error){
      if(epoch===step)finish('已保留原圖。'+(error instanceof TypeError?'連線中斷，請確認帳號用量。':error.message));
    }
  }
  function use(data){
    clearLayers();
    $('downloads').replaceChildren();
    $('machining-on').checked=!!data.machining;
    sheet.src=data.preview;
    display(data);
    el('open').hidden=data!==original;
    el('revert').hidden=data===original;
  }
  el('open').onclick=open;
  el('limit').onchange=preview;
  el('accounts').onclick=()=>{dialog.close();aiAccounts.open();};
  el('start').onclick=run;
  el('stop').onclick=()=>finish('已停止後續請求。已送出的請求可能仍計入額度。');
  el('toggle').onclick=()=>showImage(showingOriginal?draft:original);
  el('apply').onclick=()=>{if(draft){use(draft);dialog.close();}};
  el('revert').onclick=()=>use(original);
  el('close').onclick=el('back').onclick=()=>dialog.close();
  dialog.onclose=()=>{
    cancel();
    draft=null;
    el('image').removeAttribute('src');
    for(const id of ['diff','groups','table','log'])el(id).replaceChildren();
  };
  window.addEventListener('pagehide',()=>{if(dialog.open){cancel();dialog.close();}});
  return {
    adopt:use,
    loaded(data,axis){original=data;orientation=axis;el('open').hidden=false;el('revert').hidden=true;},
    reset(){if(dialog.open){cancel();dialog.close();}original=draft=null;}
  };
})();
