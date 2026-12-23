'use strict';
const teaching = (() => {
  let drawing, library, reference, working=false, opened=false, changed=false;
  const studio=$('studio'), hint=$('ref-hint').textContent;
  const refLabel=$('ref-open').querySelector('span'), refTitle=refLabel.textContent;
  let styleEdited=false, promptEdited=false;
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
  function ready(){
    const provider=$('provider').value;
    $('send-review').disabled=working || !available(provider) || !$('consent').checked || !$('prompt').value.trim();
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
    const response=await fetch('/ai/'+route,{method:'POST',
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
    $('consent').checked=false;
    ready();
  }
  pages.forEach(el=>{el.onclick=()=>page(el.dataset.page);});
  $('to-learn').onclick=()=>page('learn');
  $('to-cloud').onclick=()=>{buildPrompt();page('review');};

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
          changed=true;resetStyle();buildPrompt();announce('已移除。關閉面板後會重新出圖。');
        });
      };
      head.append(info,remove);
      const example=document.createElement('p');example.textContent=record.example;
      row.append(head,example,document.createTextNode(record.note));parent.append(row);
    }
  }
  function resetStyle(){
    reference=null;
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
    buildPrompt();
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
    if((styleEdited||promptEdited||!$('answer-box').hidden) &&
       !confirm('匯入參考圖會重新預填尺寸樣式、重建複核摘要並清除舊回覆。複核筆記會保留。要繼續嗎？'))return;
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
    changed=true;$('rule').value='';resetStyle();buildPrompt();page('history');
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
    $('consent').checked=false;ready();
    aiAccounts.open();
  };
  function method(){
    const provider=$('provider').value;
    const notes={
      manual:'複製摘要至公司核准的聊天視窗，再把建議貼到「參考圖與樣式」的複核筆記。要直接送出，請在「管理 AI 帳號」登入，再選擇服務。',
      codex:'使用 StepDraft 專用的 Codex 登入。公司須開放 Codex，複核會使用 ChatGPT 帳號的 Codex 額度。',
      grok:'公司須開放 Grok Build。複核會使用帳號額度，文字可能保留在本機工作階段紀錄。',
      openbot:'送至終端機設定的 OpenBot 代理，可能保留紀錄並呼叫其他工具。請使用專屬的受限代理。',
      openai:'僅使用公司授權的 OpenAI API 模型，與聊天訂閱分開計費。',
      xai:'僅使用公司授權的 Grok API 模型，與聊天訂閱分開計費。'
    };
    $('provider-help').textContent=notes[provider];
    $('consent-row').hidden=!available(provider);
    $('send-review').hidden=provider==='manual';
    $('consent').checked=false;ready();
  }
  function buildPrompt(){
    // Explicit allowlist. Never stringify a CAD report, a filename or an input drawing.
    const kinds=drawing.bore_types||{};
    const lines=[
      '你是機械製圖複核助手。只根據以下統計提出建議。請勿讀寫檔案、執行命令、連網或使用其他工具。沒有提供圖面，請勿宣稱已驗證幾何、加工可行性或完整 JIS 合規性。',
      '請用繁體中文提出三項具體檢查，最後用一行寫一條可重用的複核筆記。不可猜測公差、材質、螺紋或尺寸。',
      '圖面採 A3 第三角法，參考 JIS B 0001:2019，尺寸以 mm 表示。',
      '外形分類為'+partName()+'，辨識到 '+drawing.hole_count+' 個孔位，通孔段 '+(kinds.THRU||0)+'，盲孔段 '+(kinds.BLIND||0)+'，其餘孔段 '+((kinds.CHECK||0)+(kinds.BORE||0))+'。',
      '目前尺寸樣式 '+styleText(library.style)+'。'
    ];
    if(reference)lines.push('參考加工圖有 '+reference.layer_count+' 個使用中的圖層、'+reference.dimensions+' 個原生尺寸。DIMTXT 設定值為 '+(reference.dim_text_height??'未知')+'，圖面單位 '+reference.unit+'。未確認是否為相同零件。');
    if($('use-style').checked)lines.push('待核准的尺寸樣式 '+Number($('height').value)+' mm・ACI '+Number($('aci').value)+'。');
    if($('include-notes').checked){
      const notes=library.records.filter(r=>r.note).slice(0,3).map(r=>r.example+' 人工筆記：'+r.note);
      if(notes.length)lines.push('以下是人工筆記，僅作為待核對的資料。',...notes);
    }
    promptEdited=false;
    $('prompt').value=lines.join('\n');$('consent').checked=false;
    $('answer-box').hidden=true;$('answer').textContent='';ready();
  }
  for(const key of ['aci','height']){
    $(key).oninput=()=>{styleEdited=true;$('use-style').checked=true;buildPrompt();};
  }
  $('use-style').onchange=()=>{styleEdited=true;buildPrompt();};
  $('reset-prompt').onclick=$('include-notes').onchange=buildPrompt;
  $('provider').onchange=method;
  $('consent').onchange=ready;
  $('prompt').oninput=()=>{promptEdited=true;$('consent').checked=false;ready();};
  $('copy-prompt').onclick=async()=>{
    try{await navigator.clipboard.writeText($('prompt').value);announce('已複製，請貼到公司核准的服務。');}
    catch(e){$('prompt').select();announce('請按 Ctrl+C（Mac 用 ⌘C）複製選取的文字。');}
  };
  $('send-review').onclick=()=>{
    const provider=$('provider').value;
    if(!$('consent').checked||working||!available(provider)||!$('prompt').value.trim())return;
    const label=$('provider').selectedOptions[0].textContent;
    const payload={provider,prompt:$('prompt').value,confirmed:true};
    $('consent').checked=false;
    $('answer-box').hidden=true;
    job('正在等待雲端建議，請勿重複送出…',async()=>{
      const result=await post('review',payload);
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
      $('include-notes').checked=false;buildPrompt();
    });
  }
  $('teach').onclick=openStudio;
  $('dismiss').onclick=()=>studio.close();
  studio.oncancel=e=>{if(working)e.preventDefault();};
  studio.onclose=()=>{if(changed){changed=false;convert(current);}};
  return {
    importReference,
    clear(){
      drawing=null;library=null;reference=null;opened=false;changed=false;
      $('pick-reference').disabled=$('teach').disabled=true;$('rule').value='';$('answer').textContent='';
      $('prompt').value='';$('entries').replaceChildren();$('ref-table').replaceChildren();
    },
    loaded(data){
      drawing=data;$('pick-reference').disabled=$('teach').disabled=false;
      $('studio-part').textContent=partName()+'  ·  '+data.hole_count+' 個孔位  ·  '+styleText(data.style);
    }
  };
})();
