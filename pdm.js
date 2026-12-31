'use strict';
// Only static markup is built as HTML. All remote metadata is rendered as text.
(() => {
  const dialog = document.createElement('dialog');
  dialog.id = 'pdm-dialog';
  dialog.setAttribute('aria-labelledby', 'pdm-title');
  dialog.innerHTML = `
    <div class="dialog-head">
      <div class="pd-h"><h2 id="pdm-title">公司製圖規範學習中心</h2><span class="pd-tag" id="pdm-mode">讀取中</span></div>
      <button id="pdm-close" aria-label="關閉學習中心"><svg aria-hidden="true"><use href="#i-close"/></svg></button>
    </div>
    <div class="pd-body" id="pdm-body">
      <div class="pd-h pd-tabs">
        <button id="pdm-source" aria-pressed="true">CP-PDM</button>
        <button id="pdm-local" aria-pressed="false">指定資料夾</button>
        <button id="pdm-library" aria-expanded="false">已學規範</button>
        <button id="pdm-preferences" aria-haspopup="dialog" aria-controls="preferences-dialog">PDF 批註學習</button>
      </div>
      <section id="pdm-profiles" hidden></section>
      <div id="pdm-work">
      <div id="pdm-folder" hidden>
        <p>選取含單件 STEP／STP 和 DWG／DXF 的資料夾，含子資料夾。可分放在 STEP 和 DWG 目錄。檔案只在本機分析。</p>
        <input hidden type="file" id="pdm-input" webkitdirectory multiple>
        <button class="pd-primary" id="pdm-pick">選擇資料夾</button>
        <small id="pdm-root"></small>
      </div>
      <p id="pdm-help"></p>
      <form id="pdm-filter">
        <label>專案<select id="pdm-project"></select></label>
        <label>圖號主體<input type="search" id="pdm-query" maxlength="80" placeholder="可輸入部分圖號" autocomplete="off"></label>
        <button class="pd-primary" id="pdm-scan">掃描配對</button>
      </form>
      <div id="pdm-placeholder">
        <svg viewBox="0 0 56 46" aria-hidden="true"><path d="M3 3h33v29H3zM11 24V11h18v13zm9-14v16m-11-9h22"/><path d="M40 15h13v28H20v-7m6 2h21M40 30h7v-9h-7"/></svg>
        <h3>從最新發行版找出同版圖檔</h3>
        <p>掃描只讀取文件資料。選取配對後，才會下載 STEP 與 DWG 或 DXF 進行本機分析。</p>
      </div>
      <div id="pdm-example" hidden>
        <h3>用相同圖號和版次命名</h3>
        <p>例如 STEP/PA-120_REV-A.step 與 DWG/PA-120_REV-A.dwg。若有多個候選，系統會保留給您核對。</p>
      </div>
      <div id="pdm-results" hidden>
        <div class="pd-h pd-tools">
          <strong id="pdm-count"></strong>
          <label class="pd-check"><input type="checkbox" id="pdm-ready">只看可分析</label>
          <button class="pd-outline" id="pdm-export">匯出已核准 JSONL</button>
        </div>
        <div class="pd-grid">
          <div class="pd-left">
            <div class="pd-h pd-select">
              <label class="pd-check"><input type="checkbox" id="pdm-all">本頁可選</label>
              <button class="pd-primary" id="pdm-analyze">分析選取</button>
            </div>
            <div id="pdm-list"></div>
            <div class="pd-h pd-between">
              <button id="pdm-prev">上一頁</button><small id="pdm-page"></small><button id="pdm-next">下一頁</button>
            </div>
            <section id="pdm-sketch" hidden>
              <strong></strong>
              <canvas aria-label="STEP 投影與標註點" width="620" height="380"></canvas>
              <small>移至右側尺寸查看對應位置</small>
            </section>
          </div>
          <div class="pd-right" id="pdm-detail">
            <p id="pdm-empty">請選取圖號查看配對。</p>
            <div id="pdm-pair" hidden>
              <div class="pd-h pd-between">
                <h3 id="pdm-name"></h3>
                <button id="pdm-model" class="pd-outline">用 STEP 出圖</button>
              </div>
              <div class="pd-meta" id="pdm-files"></div>
              <p id="pdm-reason"></p>
              <button class="pd-primary" id="pdm-one">分析這一組</button>
              <div id="pdm-analysis" hidden>
                <div id="pdm-facts" class="pd-facts"></div>
                <p class="pd-caution" id="pdm-warnings"></p>
                <p id="pdm-saved">本版樣式已核准。</p>
                <form id="pdm-form">
                  <div class="pd-fields">
                    <label>尺寸字高（mm）<select id="pdm-height" required><option value="">請選擇</option><option>2.5</option><option>3.5</option></select></label>
                    <label>DIM 圖層色號（ACI）<input id="pdm-aci" type="number" min="1" max="255" step="1" placeholder="1–255" required></label>
                  </div>
                  <section id="pdm-alignment"></section>
                  <div id="pdm-rules"></div>
                  <label>複核筆記（選填）<textarea id="pdm-note" rows="2" maxlength="600" placeholder="記下判讀依據，避免填入機密"></textarea></label>
                  <label class="pd-check"><input id="pdm-consent" type="checkbox" required>我已核對原圖、版次與尺寸樣式，確認可用於學習。</label>
                  <label class="pd-check pd-caution" id="pdm-replace-row"><input type="checkbox" id="pdm-replace">我同意以此版取代舊版核准紀錄。</label>
                  <div class="pd-h pd-between"><small id="pdm-effect"></small><button class="pd-primary" id="pdm-approve">核准規範</button></div>
                </form>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
    </div>
    <div class="pd-h pd-between pd-footer"><span role="status" aria-live="polite" id="pdm-status"></span><button class="pd-outline" id="pdm-stop" hidden>本筆後停止</button></div>`;
  document.body.append(dialog);
  const el = key => $('pdm-' + key);
  const put = (key, value) => {el(key).textContent = value;};
  const node = (tag, text, cls='') => {
    const n = document.createElement(tag);
    n.textContent = String(text);
    if(cls)n.className=cls;
    return n;
  };
  const report = (message='', error=false) => {
    put('status',message);
    el('status').classList.toggle('pd-error',error);
  };
  // Compact screens show only the original sample icon in the app header.
  $('sample').setAttribute('aria-label','載入範例');
  $('sample').title='載入範例';
  const pageSize = 10, maxBatch = 20;
  let working=false, stop=false, changed=false, info, active, rows=[], page=0;
  const selected = new Set();
  let local=false, files=[], remote;
  const scans=new Map();
  async function send(action,data={},binary=null){
    const route=action==='standards'?action:(local?'folder/':'pdm/')+action;
    const query=binary?'?id='+encodeURIComponent(data.id):'';

    const res = await fetch('/ai/'+route+query,{
      method:'POST',headers:{'Content-Type':binary?'application/octet-stream':'application/json','X-StepDraft':'local',
      'X-PDM-Session':window.pdmSession||''}, body:binary||JSON.stringify(data),
      cache:'no-store',redirect:'error',mode:'same-origin'
    });
    if(!res.ok){
      const err = await res.json().catch(()=>({}));
      throw new Error(err.error||'目前無法完成操作，請確認本機終端機的連線。');
    }
    return action==='model'?res.blob():res.json();
  }
  const message = err => err instanceof TypeError ? '無法連線至本機程式，請確認終端機仍在執行。' : err.message;
  async function task(status, action) {
    if(working||!dialog.open)return;
    working=true;stop=false;
    el('close').disabled=true;el('body').inert=true;
    report(status);
    try{await action();}
    catch(err){report(message(err),true);}
    finally{
      working=false;el('body').inert=false;el('close').disabled=false;
      el('stop').hidden=true;el('stop').disabled=false;
    }
  }
  const visibleRows = () => el('ready').checked ? rows.filter(r=>!r.reason) : rows;
  const selectable = r => info.can_download && !r.reason && !r.analysis;
  const shown = () => visibleRows().slice(page*pageSize, (page+1)*pageSize);
  function selection(){
    const candidates = shown().filter(selectable);
    const chosen = candidates.filter(r=>selected.has(r)).length;
    el('all').disabled=!candidates.length;
    el('all').checked=!!chosen && chosen===candidates.length;
    el('all').indeterminate=!!chosen && chosen<candidates.length;
    el('analyze').disabled=!selected.size;
    put('analyze','分析選取（'+selected.size+'）');
  }
  function toggle(row,checked){
    if(!checked)selected.delete(row);
    else if(selected.size<maxBatch)selected.add(row);
    else report('一次最多選取 20 組，已保留目前的選取。',true);
  }
  function showList(){
    const filtered = visibleRows();
    const pages = Math.max(1, Math.ceil(filtered.length/pageSize));
    page = Math.min(Math.max(page,0),pages-1);
    const list=el('list');
    list.replaceChildren();
    const ready=rows.filter(r=>!r.reason).length;
    put('count',rows.length+' 組 · 可分析 '+ready+' · 待釐清 '+(rows.length-ready));
    put('page',(page+1)+' / '+pages);
    el('prev').disabled=!page;el('next').disabled=page>=pages-1;
    el('export').disabled=!info.can_download||!rows.some(r=>r.saved && !r.reason);
    if(!filtered.length)list.append(node('p',rows.length?'沒有可分析的配對。':'未找到相符文件，請調整搜尋條件。'));
    for(const row of shown()){
      const item=node('div','','pd-row');
      const box=document.createElement('input');
      box.type='checkbox';box.checked=selected.has(row);box.disabled=!selectable(row);
      box.setAttribute('aria-label','選取 '+row.base);
      box.onchange=()=>{toggle(row,box.checked);box.checked=selected.has(row);selection();};
      const open=node('button','');
      open.setAttribute('aria-pressed',String(row===active));
      const ident=node('span','');
      ident.append(node('strong',row.base||'無圖號'),node('small',[row.project,row.revision?'版次 '+row.revision:''].filter(Boolean).join(' · ')));
      const state=row.reason?'待釐清':row.error?'分析失敗':row.saved?'已核准':row.analysis?'待複核':row.older?'有舊版':'可分析';
      open.append(ident,node('span',state,'pd-tag '+(row.reason||row.error?'pd-hold':row.saved?'pd-ok':'')));
      open.onclick=()=>{active=row;showList();showDetail(true);};
      item.append(box,open);list.append(item);
    }
    selection();
  }
  const dimensions={dimasz:'箭頭大小', dimgap:'文字間隙',dimexo:'延伸線起點間距',dimexe:'延伸線突出量',dimdec:'小數位數',dimzin:'零抑制',dimtad:'文字位置'};
  const roles={PROFILE:'外形',CENTER:'中心線',HIDDEN:'隱藏線',DIM:'尺寸',FRAME:'圖框',TABLE:'表格',TEXT:'文字',NOTE:'註記','HOLE-CALL':'孔註','HOLE-ID':'孔號',ISO:'等角圖'};
  function describe(key,v){
    if(roles[key])return v.name+' · ACI '+v.aci+(v.weight!=null?' · '+v.weight/100+' mm':'')+(v.line?' · '+v.line:'');
    if(key==='dimzin')return ({0:'保留零',4:'省略前導零',8:'省略尾零',12:'省略前後零'})[v];
    if(key==='dimtad')return v?'尺寸線上方':'置中';
    return v+(key==='dimdec'?' 位':' mm');
  }
  function drawRules(parent,rules,edit=false){
    parent.replaceChildren();
    for(const [group,title] of [['dimensions','尺寸標註'],['layers','圖層對應']]){
      const entries=Object.entries(rules?.[group]||{});
      if(!entries.length)continue;
      parent.append(node('h4',title+' · '+entries.length));
      for(const [key,value] of entries){
        const line=node(edit?'label':'div','','pd-rule');
        if(edit){
          const box=document.createElement('input');
          box.type='checkbox';box.checked=true;box.name=group;box.value=key;
          line.append(box);
        }
        const votes=rules.support?.[key];
        line.append(node('strong',roles[key]||dimensions[key]),node('span',describe(key,value)));
        if(votes)line.append(node('small',votes.join('/')));
        parent.append(line);
      }
    }
    if(edit&&rules?.unmapped?.length){
      parent.append(node('h4','自訂圖層 · 選擇用途'));
      rules.unmapped.forEach((v,i)=>{
        const line=node('label','','pd-rule');
        const menu=node('select','');
        menu.name='custom'+i;
        menu.add(new Option('略過',''));
        for(const [key,label] of Object.entries(roles))menu.add(new Option(label,key));
        line.append(menu,node('span',describe('PROFILE',v)));
        parent.append(line);
      });
    }
    if(edit&&parent.children.length)parent.prepend(node('small','勾選要學習的項目。尺寸層色號以上方複核值為準，未識別的設定不納入。'));
    if(rules?.conflicts?.length)parent.append(node('p','未達多數或名稱衝突，沿用預設值 · '+rules.conflicts.map(k=>roles[k]||dimensions[k]).join('、'),'pd-caution'));
  }
  function showDetail(reveal=false){
    const row=active;
    el('sketch').hidden=true;
    el('empty').hidden=!!row;el('pair').hidden=!row;
    if(!row)return;
    put('name',row.base+(row.revision?' · 版次 '+row.revision:''));
    put('files',[row.project,'3D　'+(row.model||'缺少模型'),'2D　'+(row.drawing||'缺少圖面')].filter(Boolean).join('\n'));
    const a=row.analysis;
    el('model').disabled=!(row.can_model ?? !row.reason)||!info.can_download;
    el('one').hidden=!!a||!selectable(row);
    el('analysis').hidden=!a;
    const issue=row.reason&&row.can_model&&info.can_download?row.reason+'。可用 3D 模型出圖，暫不列入配對學習。':row.reason;
    put('reason',issue||row.error||(!info.can_download?'目前帳號只能查看文件資料。':a?'':local?'選取後，以本機檔案內容核對外形並提取規範。':'分析會下載兩份圖檔，取出零件特徵及尺寸樣式。'));
    el('reason').classList.toggle('pd-caution',!!(row.reason||row.error));
    if(a){
      const r=a.reference, s=a.stats;
      const matched=a.matched_extents==null?'無法判斷':a.matched_extents+' / 3';
      const facts=el('facts');facts.replaceChildren();
      for(const [label,value] of [
        ['模型',(families[a.family]||'其他')+' · '+a.size.map(n=>Number(n.toFixed(3))).join(' × ')+' mm'],
        ['孔位',s.holes+' 個 · 通孔段 '+s.through+' · 盲孔段 '+s.blind+' · 其他 '+s.other],
        ['參考圖',r.layer_count+' 層 · '+r.dimensions+' 個原生尺寸 · '+r.unit],
        ['圖面樣式','DIMTXT '+(r.dim_text_height??'—')+' · ACI '+(r.aci??'—')],
        ['外形尺寸相符',matched]
      ])facts.append(node('small',label),node('strong',value));
      window.dimensionTools.alignment(el('alignment'),row);
      drawRules(el('rules'),a.rules,true);
      for(const box of el('rules').querySelectorAll('input,select')){
        const value=row.choices?.[box.name];
        if(value!==undefined){
          if(box.type==='checkbox')box.checked=value.includes(box.value);
          else box.value=value;
        }
      }
      put('warnings',a.warnings.join('\n'));
      el('warnings').hidden=!a.warnings.length;
      el('saved').hidden=!row.saved;
      el('form').hidden=row.saved;
      const v=row.draft||a.suggested||{};
      el('height').value=v.height??'';el('aci').value=v.aci??'';el('note').value=v.note||'';
      el('consent').checked=el('replace').checked=false;
      el('replace-row').hidden=!row.older;el('replace').required=!!row.older;
      put('effect',info.demo?'只存入隔離的示範庫。':'核准後會影響同類零件的出圖樣式。');
      approveState();
    }
    if(reveal && matchMedia('(max-width:740px)').matches)el('detail').scrollIntoView({block:'start'});
  }
  function approveState(){
    el('approve').disabled=!el('consent').checked||(active.older&&!el('replace').checked);
  }
  el('form').oninput=e=>{
    if(!active)return;
    if(e.target!==el('consent')&&e.target!==el('replace')){
      const fields=new FormData(el('form'));
      active.choices={dimensions:fields.getAll('dimensions'),layers:fields.getAll('layers')};
      for(const menu of el('rules').querySelectorAll('select'))active.choices[menu.name]=menu.value;
      active.draft={height:el('height').value,aci:el('aci').value,note:el('note').value};
      el('consent').checked=el('replace').checked=false;
    }
    approveState();
  };
  el('form').onsubmit=e=>{
    e.preventDefault();
    const row=active;
    if(!row?.analysis||row.saved||!el('consent').checked||(row.older&&!el('replace').checked))return;
    task('正在儲存核准紀錄…',async()=>{
      const chosen=new FormData(el('form'));
      const assignments={};
      for(const [name,role] of chosen)if(name.startsWith('custom')&&role)assignments[name.slice(6)]=role;
      const result=await send('approve',{id:row.id,assignments,annotations:window.dimensionTools.selections(row),snapshot:row.analysis.snapshot,
        dimensions:chosen.getAll('dimensions'),layers:chosen.getAll('layers'),confirmed:true,replace:!!row.older&&el('replace').checked,
        height:Number(el('height').value),aci:Number(el('aci').value),note:el('note').value.trim()});
      if(!result.saved)throw Error('尚未儲存，請重新掃描。');
      row.saved=true;row.older=false;changed=true;
      showList();showDetail();
      report(info.demo?'已核准示範樣式。正式樣本庫不受影響。':'已核准本機樣式。沒有修改 PDM。');
    });
  };
  el('all').onchange=()=>{
    for(const row of shown().filter(selectable))toggle(row,el('all').checked);
    showList();
  };
  el('ready').onchange=()=>{page=0;active=visibleRows()[0];showList();showDetail();};
  for(const [key,step] of [['prev',-1],['next',1]])el(key).onclick=()=>{
    page+=step;active=shown()[0];showList();showDetail();el('list').scrollTop=0;
  };
  el('filter').onsubmit=e=>{
    e.preventDefault();
    if(!dialog.open||working)return;
    if(!info)return getInfo();
    task('正在比對最新發行版…',async()=>{
      const query={project_id:Number(el('project').value)||null,q:el('query').value.trim()};
      rows=[];active=null;selected.clear();page=0;el('ready').checked=false;
      el('results').hidden=true;el('placeholder').hidden=false;
      rows=(await send('scan',query)).rows;
      active=rows.find(r=>!r.reason)||rows[0];
      if(active)page=Math.floor(rows.indexOf(active)/pageSize);
      el('results').hidden=false;el('placeholder').hidden=true;
      showList();showDetail();
      report(info.can_download?'僅分析選取的配對。一次最多 20 組，逐一下載到本機處理。':'此帳號無原檔下載權限，僅能查看文件資料。');
    });
  };
  function batch(items){
    if(!items.length||!info.can_download)return;
    task('準備分析…',async()=>{
      el('stop').hidden=items.length<2;
      let done=0,errors=0;
      for(const row of items){
        if(stop)break;
        report('本機分析 '+(done+1)+' / '+items.length+'　'+row.base+'　請保留此視窗');
        try{
          const binary=local?new Blob(row.indices.map(i=>files[i])):null;
          const a=await send('analyze',{id:row.id},binary);
          Object.assign(row,{analysis:a,saved:a.saved,older:a.older,error:''});
        }catch(err){row.error=message(err);errors++;}
        selected.delete(row);done++;
        showList();
      }
      active=items.slice(0,done).find(r=>r.analysis&&!r.saved)||items[0];
      page=Math.max(0,Math.floor(visibleRows().indexOf(active)/pageSize));
      showList();showDetail(true);
      report((stop?'已停止。':'')+'成功 '+(done-errors)+' 組，失敗 '+errors+' 組。'+(errors?'點選失敗的圖號查看原因。':'請逐筆複核，確認後再核准。'),!!errors);
    });
  }
  el('one').onclick=()=>batch([active]);
  el('analyze').onclick=()=>batch([...selected]);
  el('stop').onclick=()=>{stop=true;el('stop').disabled=true;report('完成目前這筆後停止。');};
  el('model').onclick=()=>task('正在讀取 STEP…',async()=>{
    const row=active;
    const blob=local?files[row.indices[0]]:await send('model',{id:row.id});
    if($('studio').open)throw Error('請先關閉製圖學習面板。');
    const name=(row.full_number||[row.base,row.revision].filter(Boolean).join('-')).replace(/[^a-zA-Z0-9._\u4e00-\u9fff-]/g,'_').slice(0,130);
    changed=false;dialog.close();
    await convert(new File([blob],(name||'part')+'.step'));
  });
  el('export').onclick=()=>task('正在整理本次掃描中已核准的樣本…',async()=>{
    const {samples}=await send('export');
    if(!samples.length)throw Error('沒有可以匯出的核准樣本。');
    const blob=new Blob([samples.map(s=>JSON.stringify(s)).join('\n')+'\n'],{type:'application/x-ndjson'});
    const link=document.createElement('a');
    link.download='StepDraft-'+(info.demo?'demo-':'')+'PDM.jsonl';
    link.href=URL.createObjectURL(blob);
    document.body.append(link);link.click();link.remove();
    setTimeout(()=>URL.revokeObjectURL(link.href),60000);
    report('已建立 '+samples.length+' 筆樣本。請存放在公司核准的位置。');
  });
  function viewProfiles(show){
    el('profiles').hidden=!show;el('work').hidden=show;
    el('library').setAttribute('aria-expanded',String(show));
    el('source').setAttribute('aria-pressed',String(!show&&!local));
    el('local').setAttribute('aria-pressed',String(!show&&local));
    el('body').scrollTop=0;report();
  }
  el('library').onclick=()=>{
    if(!el('profiles').hidden){viewProfiles(false);return;}
    task('統計本機核准規範…',async()=>{
      const {profiles}=await send('standards');
      const panel=el('profiles');
      panel.replaceChildren(node('p','目前出圖使用的本機樣本庫。各項規範需超過半數支持，右側列出支持票數與有效樣本數。尺寸字高與色號按最常見組合套用。'));
      for(const p of profiles){
        const group=node('details','');
        const sources=Object.entries(p.sources).map(([k,n])=>({folder:'資料夾',pdm:'CP-PDM',manual:'手動'})[k]+' '+n);
        group.append(node('summary',families[p.family]+'　'+(p.total?sources.join(' · '):'尚無樣本')));
        if(p.total){
          group.open=true;
          group.append(node('p','字高 '+p.style.height+' mm · ACI '+p.style.aci+'　'+p.votes+'/'+p.total));
          window.dimensionTools.library(group,p.engineering);
          const rules=node('div','');drawRules(rules,p.rules);group.append(rules);
        }
        panel.append(group);
      }
      viewProfiles(true);
      report('移除樣本請載入同類零件，再到「製圖學習 → 已核准」。');
    });
  };
  function switchSource(folder){
    if(local===folder){viewProfiles(false);return;}
    scans.set(local,{rows,active,page,selected:[...selected],ready:el('ready').checked,
                     visible:!el('results').hidden});
    local=folder;viewProfiles(false);
    el('folder').hidden=!local;
    el('export').hidden=local;
    el('filter').hidden=el('help').hidden=local;
    const scan=scans.get(local);
    el('placeholder').hidden=local||!!scan?.visible;el('example').hidden=!local||!!scan?.visible;
    el('results').hidden=!scan?.visible;
    rows=scan?.rows||[];active=scan?.active;page=scan?.page||0;
    selected.clear();
    for(const row of scan?.selected||[])selected.add(row);
    el('ready').checked=!!scan?.ready;
    if(local){
      remote=info;info={can_download:true,demo:!!remote?.temporary};
      put('mode',info.demo?'示範暫存 · 結束後清除':'本機檔案');
      report('每檔上限 40 MiB。只讀取選取的配對，先分析再逐筆核准。');
    }else{
      info=remote;
      if(!info)return getInfo();
      put('mode',info.demo?'離線示範':'CP-PDM · 唯讀');
    }
    if(scan?.visible){showList();showDetail();}
  }
  window.addEventListener('stepdraft-removed',()=>{
    scans.clear();rows=[];active=null;page=0;selected.clear();files=[];
    el('ready').checked=false;el('input').value='';put('root','');
    el('results').hidden=true;el('placeholder').hidden=local;el('example').hidden=!local;
  });
  el('source').onclick=()=>switchSource(false);
  el('local').onclick=()=>switchSource(true);
  el('pick').onclick=()=>{el('input').value='';el('input').click();};
  el('input').onchange=()=>{
    const picked=Array.from(el('input').files);
    if(!picked.length)return;
    task('比對相對檔名和版次…',async()=>{
      files=picked.filter(f=>/\.(stp|step|dwg|dxf)$/i.test(f.name)&&!f.webkitRelativePath.split('/').some(s=>/^[.~$]/.test(s)));
      rows=[];active=null;selected.clear();page=0;el('ready').checked=false;
      el('results').hidden=true;el('example').hidden=false;
      put('root',picked[0].webkitRelativePath.split('/')[0]+' · '+files.length+' 個 CAD 檔');
      if(!files.length)throw Error('未找到 STEP、STP、DWG 或 DXF。');
      if(files.length>10000)throw Error('超過 10,000 個 CAD 檔，請改選子資料夾。');
      const manifest=files.map(f=>({path:f.webkitRelativePath,size:f.size}));
      rows=(await send('scan',{files:manifest})).rows;
      active=rows[0];el('results').hidden=false;el('example').hidden=true;
      showList();showDetail();
      report('一次最多分析 20 組。若原檔有更新，請重選資料夾再分析。');
    });
  };
  el('open').setAttribute('aria-haspopup','dialog');
  el('open').onclick=()=>{
    if(working||dialog.open||$('studio').open)return;
    dialog.showModal();viewProfiles(false);
    if(info){showDetail();return;}
    getInfo();
  };
  function getInfo(){
    task('讀取專案清單…',async()=>{
      el('project').disabled=el('query').disabled=el('scan').disabled=true;
      put('mode','讀取中');
      try{info=await send('info');}
      catch(err){put('mode','無法連線');put('scan','重新連線');el('scan').disabled=false;throw err;}
      el('project').disabled=el('query').disabled=el('scan').disabled=false;
      put('scan','掃描配對');
      put('mode',info.demo?'離線示範':'CP-PDM · 唯讀');
      put('help',info.demo?'使用內附範例，未連線至公司。登入正式 PDM 請執行 connect_pdm.bat（Windows）或 connect_pdm.command（Mac）。':
        '依專案、圖號主體和發行版次配對。此面板只讀取 PDM，分析結果不會傳送給雲端 AI。');
      const project=el('project');
      project.replaceChildren(new Option('全部專案',''));
      for(const p of info.projects)project.add(new Option(p.code+' · '+p.name,p.id));
      report(info.can_download?'掃描不會下載原始圖檔。':'此帳號無原檔下載權限，僅能查看文件資料。');
      if(!info.can_download)el('mode').textContent+=' · 僅查詢';
    });
  }
  el('close').onclick=()=>{if(!working)dialog.close();};
  dialog.oncancel=e=>{if(working)e.preventDefault();};
  dialog.onclose=()=>{
    if(changed&&!$('studio').open){changed=false;convert(current);}
  };
  // Keep document-wide STEP drop handlers from replacing a part during approval.
  for(const name of ['dragenter','dragover','drop']){
    document.addEventListener(name,event=>{
      if(dialog.open&&!$('preferences-dialog').open){event.preventDefault();event.stopImmediatePropagation();}
    },true);
  }
})();
