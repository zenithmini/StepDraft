'use strict';
(()=>{
  const el=id=>$('preferences-'+id);
  const dialog=el('dialog'), input=el('text'), pick=el('pick');
  let busy=false;

  function node(tag,text){
    const item=document.createElement(tag);
    item.textContent=text;
    return item;
  }
  function status(message,error=false){
    el('status').textContent=message;
    el('status').dataset.error=String(error);
  }

  // Illustrate the line starts and ends, never infer a part measurement.
  function sketch(rules){
    const prefs=Object.fromEntries(rules.map(r=>[r.key,r.value]));
    const base=prefs.compact?85:97;
    const end=base+6*(prefs.overrun??.5), start=prefs.center==='center'?34:54;
    el('witnesses').setAttribute('d','M32 '+(60+6*(prefs.gap??.5))+'V'+end+
      'M104 '+start+'V'+end+'M235 '+start+'V'+end);
    el('baseline').setAttribute('transform','translate(0 '+base+')');
    el('quantity').textContent='2'+(prefs.separator||'−')+'Ø9';
  }

  function record(entry){
    const details=document.createElement('details');
    details.id='preferences-import-'+entry.id;
    const summary=node('summary',(entry.starter?'初始偏好 #':'匯入 #')+entry.id);
    summary.append(node('small',(entry.starter?'個人版設定':entry.count+' 則批註')+' · 套用 '+entry.active+' 項'));
    details.append(summary);
    for(const note of entry.notes){
      if(entry.starter){
        details.append(node('p',note.status));
        continue;
      }
      const item=node('div','');
      item.className='pref-note';
      const pos=note.rect.slice(0,2).map(Math.round).join(', ');
      item.append(node('small','第 '+note.page+' 頁 · ('+pos+')'),node('span',note.status));
      details.append(item);
    }
    if(!entry.starter)details.append(node('small','座標自頁面左上角起算，單位為 pt。'));
    const remove=node('button','移除此筆紀錄');
    remove.className='pref-remove';
    remove.onclick=()=>{
      if(confirm('移除'+(entry.starter?'初始偏好 #':'匯入 #')+entry.id+' 的紀錄並重新計算標註習慣？')){
        update('remove',JSON.stringify({id:entry.id}));
      }
    };
    details.append(remove);
    return details;
  }

  function render({rules,imports},openLatest){
    sketch(rules);
    el('count').textContent=rules.length+' 項';
    preferenceBadge(rules.length);
    el('rules').replaceChildren();
    if(!rules.length)el('rules').append(node('p','尚無批註偏好。可試著在圖面加上「尺寸界線從中心線接出」或「補上凹槽長寬深」等文字批註。'));
    for(const rule of rules){
      const row=node('div','');
      const starter=imports.find(entry=>entry.id===rule.source)?.starter;
      const source=node('button','#'+rule.source+(starter?' · 個人版':' · 共 '+rule.count+' 則'));
      source.title=starter?'查看個人版初始偏好':'查看匯入 #'+rule.source+' 的批註位置與辨識結果';
      source.setAttribute('aria-label',rule.label+'，'+source.title);
      source.onclick=()=>{
        const entry=el('import-'+rule.source);
        entry.open=true;
        entry.querySelector('summary').focus();
        entry.scrollIntoView({block:'start'});
      };
      row.append(node('span',rule.label),source);
      el('rules').append(row);
    }
    el('records').hidden=!imports.length;
    const latest=imports[0]&&!el('import-'+imports[0].id);
    el('history').replaceChildren(...imports.map(record));
    if(openLatest&&latest)el('history').firstElementChild.open=true;
  }

  async function update(action,body='{}',type='application/json'){
    if(busy)return;
    busy=true;
    el('body').inert=el('done').disabled=el('close').disabled=true;
    status(action==='import'?'正在本機辨識批註…':'正在讀取本機標註習慣…');
    try{
      const response=await fetch('/ai/preferences/'+action,{
        method:'POST',body,mode:'same-origin',redirect:'error',cache:'no-store',
        headers:{'Content-Type':type,'X-StepDraft':'local','X-PDM-Session':window.pdmSession||''}
      });
      const data=await response.json();
      if(!response.ok)throw Error(data.error||'無法更新批註紀錄。');
      render(data,action==='import');
      if(action==='import'&&typeof body==='string'){
        input.value='';
        el('learn').disabled=true;
        el('paste').open=false;
      }
      status(data.message||'批註只在本機辨識。');
      if(data.changed)document.dispatchEvent(new Event('preferences-changed'));
    }catch(err){
      status(err instanceof TypeError?'無法連線至本機程式，請確認終端機仍在執行。':err.message,true);
    }finally{
      busy=false;
      el('body').inert=el('done').disabled=el('close').disabled=false;
    }
  }
  function read(files){
    if(!files.length)return;
    if(files.length!==1||!/\.pdf$/i.test(files[0].name))return status('請一次選擇一個含文字批註的 PDF。',true);
    if(!files[0].size||files[0].size>16*1024*1024)return status('請選擇內容不為空且大小在 16 MiB 以內的 PDF。',true);
    update('import',files[0],'application/octet-stream');
  }
  pick.onclick=()=>el('file').click();
  el('file').onchange=event=>{read(event.target.files);event.target.value='';};
  // Only dropping into this explicit target opts into local learning.
  pick.ondragover=event=>{
    event.preventDefault();
    event.stopPropagation();
    event.dataTransfer.dropEffect='copy';
    pick.classList.add('pref-drag');
  };
  pick.ondragleave=()=>pick.classList.remove('pref-drag');
  pick.ondrop=event=>{
    event.preventDefault();
    event.stopPropagation();
    pick.classList.remove('pref-drag');
    read(event.dataTransfer.files);
  };
  input.oninput=()=>{el('learn').disabled=!input.value.trim();};
  el('learn').onclick=()=>update('import',input.value.trim(),'text/plain;charset=utf-8');
  el('open').onclick=$('pdm-preferences').onclick=()=>{
    dialog.showModal();
    el('body').scrollTop=0;
    update('list');
  };
  el('done').onclick=el('close').onclick=()=>dialog.close();
  dialog.oncancel=event=>{if(busy)event.preventDefault();};
  dialog.onclose=()=>{
    input.value='';
    el('learn').disabled=true;
    el('paste').open=false;
  };
})();
