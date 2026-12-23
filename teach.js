'use strict';
const teaching = (() => {
  let drawing, library, reference, working=false, opened=false, changed=false;
  const studio=$('studio'), hint=$('ref-hint').textContent;
  const refLabel=$('ref-open').querySelector('span'), refTitle=refLabel.textContent;
  let styleEdited=false, preview=null;
  const pages=[...studio.querySelectorAll('button[data-page]')];
  const partName=()=>families[drawing.family] || '其他';
  const styleText=style=>style.height+' mm・ACI '+style.aci;
  const announce=(text,bad=false)=>{
    $('teach-msg').textContent=text;
    $('teach-msg').classList.toggle('bad',bad);
  };
  function available(provider){
    const connection=library?.connection;
    if(provider==='manual'||!connection?.methods?.includes(provider))return false;
    return !['codex','grok'].includes(provider)||aiAccounts.connected(connection.accounts?.[provider]?.state);
  }
  function selected(){
    return {provider:$('provider').value,topic:$('topic').value,format:$('reply-format').value};
  }
  function ready(){
    const {provider,topic,format}=selected();
    const valid=!working && preview && preview.provider===provider && preview.topic===topic &&
      preview.format===format && $('prompt').value===preview.prompt;
    $('consent').disabled=!valid;
    const confirmed=valid && $('consent').checked;
    $('send-review').disabled=!confirmed || !available(provider) || !preview?.ticket;
    $('copy-prompt').disabled=!confirmed || provider!=='manual';
  }
  function resetPreview(){
    preview=null;
    $('prompt').value='';
    $('consent').checked=false;
    $('consent-label').textContent='我已核對全文，確認不含機密。';
    $('send-hint').textContent='';
    ready();
  }
  function busy(value){
    working=value;
    studio.querySelectorAll('button,textarea,select,input').forEach(el=>{el.disabled=value;});
    ready();
  }
  async function job(description,action){
    if(working)return;
    busy(true);announce(description);
    try{await action();}
    catch(e){announce(e instanceof TypeError?'無法連線至本機程式，請確認終端機仍在執行。':e.message,true);}
    finally{busy(false);}
  }
  async function post(route,data){
    const raw=data instanceof File;
    const response=await fetch('/ai/'+route,{method:'POST',mode:'same-origin',redirect:'error',cache:'no-store',
      headers:{'X-StepDraft':'local','X-PDM-Session':window.pdmSession||'','Content-Type':raw?'application/octet-stream':'application/json'},
      body:raw?data:JSON.stringify(data)});
    const result=await response.json();
    if(!response.ok)throw Error(result.error||'操作未完成。');
    return result;
  }
  function page(name){
    pages.forEach(el=>{
      el.setAttribute('aria-pressed',String(el.dataset.page===name));
      $(el.dataset.page).hidden=el.dataset.page!==name;
    });
    $('studio-body').scrollTop=0;
    announce('');
    resetPreview();
  }
  pages.forEach(el=>{el.onclick=()=>page(el.dataset.page);});
  $('to-learn').onclick=()=>page('learn');
  $('to-cloud').onclick=()=>{page('review');};

  $('export-cases').onclick=()=>{
    const examples=library.records.filter(r=>r.note&&r.example);
    if(!examples.length)return announce('這個類別尚無附複核筆記的範例。',true);
    const lines=examples.map(r=>JSON.stringify({messages:[
      {role:'system',content:'依 JIS B 0001 常用機械製圖方式，以繁體中文撰寫一條複核筆記。不可猜測未提供的公差、螺紋與材質。'},
      {role:'user',content:r.example},
      {role:'assistant',content:r.note}
    ]}));
    const link=document.createElement('a');
    link.href=URL.createObjectURL(new Blob([lines.join('\n')+'\n'],{type:'application/x-ndjson'}));
    link.download='StepDraft-'+library.family+'.jsonl';
    document.body.append(link);link.click();link.remove();
    setTimeout(()=>URL.revokeObjectURL(link.href),60000);
    announce('已建立 '+examples.length+' 筆問答範例，尚未上傳或啟動微調。');
  };
  function showRecords(result){
    library=result;
    if(!opened){
      for(const [key,options] of [['topic',result.catalog.questions],['reply-format',result.catalog.formats]]){
        $(key).replaceChildren(...Object.entries(options).map(([v,t])=>new Option(t,v)));
      }
    }
    setConnection(result.connection,!opened);
    $('active-profile').textContent=partName()+'  ·  '+styleText(library.style)+'  ·  '+
      (library.total?library.votes+' / '+library.total+' 筆樣式':'預設樣式');
    $('library-count').textContent='已核准 ('+library.records.length+')';
    const parent=$('entries');
    parent.replaceChildren();
    if(!library.records.length)parent.textContent='尚無這一類零件的範例。';
    for(const record of library.records){
      const row=document.createElement('div'),head=document.createElement('div');
      row.className='entry';head.className='spread';
      const info=document.createElement('strong');
      info.textContent='#'+record.id+(record.source==='folder'?' · 資料夾':record.source==='pdm'?' · CP-PDM':'')+'  ·  '+(record.aci?styleText(record):'複核筆記');
      const remove=document.createElement('button');
      remove.textContent='移除';
      remove.onclick=()=>{
        if(!confirm('移除這筆核准紀錄並重新計算樣式？'))return;
        job('更新本機紀錄中…',async()=>{
          showRecords(await post('remove',{family:drawing.family,id:record.id}));
          window.dispatchEvent(new Event('stepdraft-removed'));
          changed=true;resetStyle();announce('已移除。關閉面板後會重新出圖。');
        });
      };
      head.append(info,remove);
      const example=document.createElement('p');example.textContent=record.example;
      row.append(head,example,document.createTextNode(record.note));parent.append(row);
    }
  }
  function resetStyle(){
    reference=null;
    $('answer-box').hidden=true;$('answer').textContent='';
    styleEdited=false;refLabel.textContent=refTitle;
    $('ref-detail').hidden=true;$('ref-detail').open=false;
    $('ref-table').replaceChildren();$('ref-hint').textContent=library.dwg_issue||hint;
    $('use-style').checked=false;
    $('observed').textContent='目前採用 '+styleText(library.style);
    $('height').value=String(library.style.height);
    $('aci').value=library.style.aci;
  }
  function readReference(data){
    reference=data;
    const n=data.dimensions;
    const layer=data.layers.filter(l=>l.dimensions).sort((a,b)=>b.dimensions-a.dimensions)[0];
    $('ref-hint').textContent=data.layer_count+' 個圖層 · '+n+' 個原生尺寸 · DIMTXT '+
      (data.dim_text_height??'未辨識')+' · 單位 '+data.unit;
    $('ref-notes').textContent=data.notes.join(' ');
    $('ref-detail').hidden=false;
    for(const item of data.layers){
      const row=document.createElement('tr');
      for(const value of [item.name,item.entities,item.dimensions,item.aci,item.lineweight_mm]){
        const cell=document.createElement('td');cell.textContent=value??'—';row.append(cell);
      }
      $('ref-table').append(row);
    }
    const supported=data.unit==='mm' && [2.5,3.5].includes(data.dim_text_height)
        && layer?.aci && layer.dimensions>n/2;
    if(supported){
      $('height').value=String(data.dim_text_height);$('aci').value=layer.aci;
      $('use-style').checked=true;
      $('observed').textContent='依尺寸最多的圖層預填色號';
    }
    announce(supported?'已預填尺寸樣式，請對照原圖確認後再核准。':
      '無法確認唯一適用的尺寸樣式。請檢查單位、字高及圖層後手動設定。');
  }
  async function importReference(files){
    // Drag data is protected after the drop event. Keep the File before awaiting.
    const file=files.length===1?files[0]:null;
    if(!drawing||working)return;
    if(!studio.open||!opened)await openStudio();
    if(!studio.open||!opened||working)return;
    if(!file)return announce('請一次匯入一張參考圖。',true);
    if(!/\.(dwg|dxf)$/i.test(file.name)||!file.size||file.size>41943040)
      return announce('請選擇 40 MiB 以內的 DWG 或 DXF 參考圖。STEP 零件請在主畫面匯入。',true);
    if((styleEdited||!$('answer-box').hidden) &&
       !confirm('匯入參考圖會重新預填尺寸樣式並清除舊回覆。複核筆記會保留。要繼續嗎？'))return;
    page('learn');
    await job('正在本機讀取圖層和標註…',async()=>{
      const ext=file.name.slice(-4).toLowerCase();
      const result=await post('reference?ext='+ext,file);
      // Commit the replacement only after the new reference has been analyzed.
      resetStyle();
      refLabel.textContent=file.name;
      readReference(result);
    });
  }
  $('pick-reference').onclick=$('ref-open').onclick=()=>$('reference').click();
  $('reference').onchange=event=>{
    if(event.target.files.length)importReference(event.target.files);
    event.target.value='';
  };
  $('save-record').onclick=()=>job('在本機儲存…',async()=>{
    const k=drawing.bore_types||{};
    const data={family:drawing.family,note:$('rule').value.trim(), stats:{
      holes:drawing.hole_count,through:k.THRU||0,blind:k.BLIND||0,other:(k.BORE||0)+(k.CHECK||0),
      layers:reference?.layer_count,dimensions:reference?.dimensions
    }};
    if($('use-style').checked){
      if(!$('aci').value || !$('aci').checkValidity())throw Error('色號須為 1 到 255 的整數。');
      data.height=Number($('height').value);data.aci=Number($('aci').value);
    }else if(!data.note)throw Error('請勾選記住尺寸樣式，或輸入複核筆記。');
    showRecords(await post('save',data));
    changed=true;$('rule').value='';resetStyle();page('history');
    announce('已存到本機。關閉面板後會依目前樣式重新出圖。');
  });
  function setConnection(connection,initial=false){
    if(!library)return;
    library.connection=connection;
    const select=$('provider'),previous=select.value;
    for(const option of select.options){
      option.hidden=option.value!=='manual'&&!available(option.value);
      option.disabled=option.hidden;
    }
    const choice=initial?connection?.preferred:previous;
    select.value=available(choice)?choice:'manual';
    if(initial||select.value!==previous)method();
    else ready();
  }
  window.addEventListener('stepdraft:connection',event=>setConnection(event.detail));
  $('manage-ai').onclick=()=>{
    resetPreview();aiAccounts.open();
  };
  function method(){
    const provider=$('provider').value;
    const notes={
      manual:'僅複製已確認的通用問題。要直接送出，請在「管理 AI 帳號」登入，再選擇服務。',
      codex:'使用 StepDraft 專用的 Codex 登入。公司須開放 Codex，複核會使用 ChatGPT 帳號的 Codex 額度。',
      grok:'公司須開放 Grok Build。複核會使用帳號額度，文字可能保留在本機工作階段紀錄。',
      openbot:'送至終端機設定的 OpenBot 代理，可能保留紀錄並呼叫其他工具。請使用專屬的受限代理。',
      openai:'僅使用公司授權的 OpenAI API 模型，與聊天訂閱分開計費。',
      xai:'僅使用公司授權的 Grok API 模型，與聊天訂閱分開計費。'
    };
    $('provider-help').textContent=notes[provider];
    $('send-review').hidden=provider==='manual';
    $('copy-prompt').hidden=provider!=='manual';
    resetPreview();
    $('answer-box').hidden=true;$('answer').textContent='';
  }
  for(const key of ['aci','height']){
    $(key).oninput=()=>{styleEdited=true;$('use-style').checked=true;};
  }
  $('use-style').onchange=()=>{styleEdited=true;};
  $('topic').onchange=$('reply-format').onchange=$('provider').onchange=()=>{
    method();announce('');
  };
  $('reset-prompt').onclick=()=>{
    const choice=selected();
    method();
    job('正在本機建立預覽…',async()=>{
      const result=await post('review/preview',choice);
      if($('provider').value!==result.provider)return;
      const manual=choice.provider==='manual',label=$('provider').selectedOptions[0].textContent;
      preview={...choice,...result};
      $('prompt').value=result.prompt;
      $('consent-label').textContent='我已核對全文，確認不含機密，同意'+(manual?'複製這次問題。':'這次將問題傳給「'+label+'」。');
      $('send-hint').textContent=manual?'由您自行決定貼上位置':'五分鐘內有效 · 可能使用額度';
      announce('已在本機預覽，尚未送出。');
      $('consent-row').scrollIntoView({block:'nearest'});
    });
  };
  $('consent').onchange=ready;
  $('prompt').oninput=resetPreview;
  $('copy-prompt').onclick=async()=>{
    ready();
    if($('copy-prompt').disabled)return;
    const text=preview.prompt;
    $('consent').checked=false;ready();
    try{await navigator.clipboard.writeText(text);announce('已複製通用問題，未送出。');}
    catch(e){$('prompt').select();announce('請按 Ctrl+C（Mac 用 ⌘C）複製選取的文字。');}
  };
  $('send-review').onclick=()=>{
    ready();
    if($('send-review').disabled)return;
    const {provider,ticket}=preview;
    const label=$('provider').selectedOptions[0].textContent;
    preview=null;
    $('consent').checked=false;
    $('send-hint').textContent='再次送出前請重新預覽';
    $('answer-box').hidden=true;
    job('正在等待雲端建議，請勿重複送出…',async()=>{
      const result=await post('review',{provider,ticket,confirmed:true});
      $('answer').textContent=result.answer;$('answer-box').hidden=false;
      $('answer-label').textContent=label+' 的建議';
      $('answer-box').scrollIntoView({block:'nearest'});
      announce('請由工程人員複核。尚未儲存建議或修改圖面。');
    }).finally(aiAccounts.sync);
  };
  $('use-answer').onclick=()=>{
    if($('rule').value&&!confirm('要用建議取代尚未儲存的筆記嗎？'))return;
    $('rule').value=$('answer').textContent.slice(0,600);
    page('learn');$('rule').focus();
    announce('已帶入前 600 字，請修訂後再決定是否核准。');
  };
  async function openStudio(){
    $('file-notice').textContent='';
    if(!studio.open)studio.showModal();
    $('consent').checked=false;ready();
    if(opened){aiAccounts.sync();return;}
    await job('讀取本機紀錄…',async()=>{
      showRecords(await post('list',{family:drawing.family}));
      opened=true;
      resetStyle();page('learn');
    });
  }
  $('teach').onclick=openStudio;
  $('dismiss').onclick=()=>studio.close();
  studio.oncancel=e=>{if(working)e.preventDefault();};
  studio.onclose=()=>{resetPreview();if(changed){changed=false;convert(current);}};
  return {
    importReference,
    clear(){
      drawing=null;library=null;reference=null;opened=false;changed=false;
      $('pick-reference').disabled=$('teach').disabled=true;$('rule').value='';$('answer').textContent='';
      resetPreview();$('entries').replaceChildren();$('ref-table').replaceChildren();
    },
    loaded(data){
      drawing=data;$('pick-reference').disabled=$('teach').disabled=false;
      $('studio-part').textContent=partName()+'  ·  '+data.hole_count+' 個孔位  ·  '+styleText(data.style);
    }
  };
})();
