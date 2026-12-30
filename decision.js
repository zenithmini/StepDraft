'use strict';
// All values derived from a drawing are inserted as text. No CAD notes in prompts.
window.dimensionTools=(()=>{
  const side={top:'上',bottom:'下',left:'左',right:'右'};
  const views={top:'俯視',front:'正視',right:'右視'};
  function tag(name,text='',cls=''){
    const e=document.createElement(name);
    e.textContent=text;
    if(cls)e.className=cls;
    return e;
  }
  const signed=n=>n>0?'+'+n:String(n);
  function tolerance(t){
    if(!t)return '';
    const lower=t.lower??t.lower_mm, upper=t.upper??t.upper_mm;
    return [t.fit,lower!=null?signed(lower)+' ～ '+signed(upper)+' mm':''].filter(Boolean).join(' · ');
  }
  function field(label,control){
    const box=tag('label',label);
    box.append(control);
    return box;
  }
  function details(title){
    const block=tag('details','','dm-details');
    block.append(tag('summary',title));
    return block;
  }
  function checkbox(text,checked,change){
    const box=tag('input');box.type='checkbox';box.checked=checked;
    box.oninput=()=>change(box.checked);
    const label=tag('label','','pd-check');
    label.append(box,tag('span',text));
    return label;
  }
  function editor(item,review){
    const native=item.tolerance;
    const spec=details('加工基準與公差'+(native?' · 原圖 '+tolerance(native):''));
    const grid=tag('div','','pd-fields');
    const choose=(key,options)=>{
      const control=tag('select');
      for(const [value,label] of options)control.add(new Option(label,value));
      control.value=review[key]||'';
      control.oninput=()=>{review[key]=control.value;};
      return control;
    };
    const datum=choose('datum',[['','不登錄'],...['X−','X+','Y−','Y+','Z−','Z+'].map(a=>[a,a+' 側基準面']),
      ...item.holes.map(h=>[h,h+' 孔軸'])]);
    const letter=choose('letter',[['','未指定'],...Array.from('ABCDEFGHIJKLMNOPQRSTUVWXYZ',x=>[x,x])]);
    grid.append(field('加工基準',datum),field('代號（選填）',letter));
    const mode=choose('mode',[['','不登錄'],...(native?[['native','已核對原圖 '+tolerance(native)]]:[]),['manual','手動輸入']]);
    const manual=tag('div','','pd-fields');
    for(const [key,label] of [['lower','下偏差（mm）'],['upper','上偏差（mm）'],['fit','配合代號（選填）']]){
      const input=tag('input');input.value=review[key]??'';
      if(key==='fit'){input.placeholder='H7';input.maxLength=4;}
      else{input.type='number';input.step='any';input.min='-100';input.max='100';}
      input.oninput=()=>{review[key]=input.value;};
      manual.append(field(label,input));
    }
    function update(){
      manual.hidden=mode.value!=='manual';
      for(const input of manual.querySelectorAll('input'))input.disabled=manual.hidden;
    }
    mode.addEventListener('input',update);update();
    spec.append(grid,field('公差來源',mode),manual);
    return spec;
  }
  function sketch(item,projection){
    if(!projection)return;
    const panel=$('pdm-sketch');
    panel.hidden=false;
    panel.querySelector('strong').textContent='#'+item.number+'　'+item.label+'　'+item.value+' mm';
    const canvas=panel.querySelector('canvas');
    const ctx=canvas.getContext('2d');
    const [w,h]=projection.size;
    const factor=Math.min(500/w,266/h);
    const x=u=>310+factor*(u-w/2), y=v=>190-factor*(v-h/2);
    ctx.clearRect(0,0,620,380);
    ctx.lineWidth=2.4;ctx.strokeStyle='#345262';
    let arc=0;
    for(const [t,u,v,a,b] of projection.marks){
      ctx.beginPath();
      if(t==='L'){ctx.moveTo(x(u),y(v));ctx.lineTo(x(u+a),y(v+b));}
      else if(t==='C')ctx.arc(x(u),y(v),a*factor,0,Math.PI*2);
      else{
        const angles=projection.arcs[arc++];
        if(!angles)continue;
        ctx.arc(x(u),y(v),a*factor,-angles[0]*Math.PI/180,-angles[1]*Math.PI/180,true);
      }
      ctx.stroke();
    }
    ctx.fillStyle=ctx.strokeStyle='#c24410';ctx.lineWidth=3;
    const pts=item.witness.map(([u,v])=>[x(u),y(v)]);
    if(pts.length===2){
      const vertical=['left','right'].includes(item.side)||(!item.side&&item.axis==={top:'Y',front:'Z',right:'Z'}[item.view]);
      const base=vertical?(item.side==='right'?x(w)+30:x(0)-30):(item.side==='bottom'?y(0)+30:y(h)-30);
      ctx.beginPath();ctx.moveTo(...pts[0]);
      for(const [u,v] of pts)ctx.lineTo(vertical?base:u,vertical?v:base);
      ctx.lineTo(...pts[1]);ctx.stroke();
    }else{
      ctx.beginPath();
      ctx.arc(...pts[0],item.value*factor/(item.kind==='diameter'?2:1),0,Math.PI*2);
      ctx.stroke();
    }
    for(const p of pts){ctx.beginPath();ctx.arc(...p,6,0,Math.PI*2);ctx.fill();}
    panel.querySelector('small').textContent=views[item.view]+'投影示意 · 橙色為對應特徵，移至尺寸可切換';
  }
  function alignment(parent,row){
    parent.replaceChildren();
    const result=row.analysis.alignment;
    if(!result)return;
    const {items,missing,unmatched}=result;
    const header=tag('div','','dm-heading');
    header.append(tag('strong','3D 幾何與 2D 尺寸'),tag('span',items.length+' 筆對應','pd-tag pd-ok'));
    parent.append(header);
    const view=Object.entries(result.views).map(([key,pair])=>views[key]+' '+pair.join('/')).join('　');
    parent.append(tag('small',view?'投影圖元吻合　'+view:'沒有可核對的視圖'));
    if(unmatched||result.truncated)parent.append(tag('p','未對應 '+unmatched+' 筆模型空間尺寸。'+(result.truncated?'已達 800 筆分析上限。':'')+'未對應項目不會自動學習。','pd-caution'));
    if(!items.length)return;
    const state=row.reviews??=items.map(()=>({include:true}));
    parent.append(tag('p','請核對勾選的標註。加工基準與公差須逐項確認，只供查閱，不會自動套用。'));
    items.forEach((item,index)=>{
      const review=state[index];
      const card=tag('div','','dm-match');
      const label='#'+item.number+'  '+item.label+'　'+item.value+' mm';
      const position=[...item.holes,item.side?side[item.side]+'側':'',item.gap!=null?'紙面距離 '+item.gap+' mm':''].filter(Boolean);
      const spec=editor(item,review);
      const preview=()=>sketch(item,result.sketch[item.view]);
      card.onmouseenter=card.onfocusin=card.onclick=preview;
      if(!index)preview();
      const enable=on=>{
        review.include=on;
        spec.hidden=!on;
        for(const control of spec.querySelectorAll('input,select'))control.disabled=!on;
      };
      if(!review.include)enable(false);
      card.append(checkbox(label,review.include,enable));
      if(position.length)card.append(tag('small',position.join(' · ')));
      card.append(spec);parent.append(card);
    });
    if(missing.length){
      const optional=details('確認可省略的參考尺寸（'+missing.length+'）');
      optional.append(tag('p','預設不學習缺項。只勾選已核對原圖且可由孔表取代的尺寸，作為省略範例。'));
      const omit=row.omit??=new Set();
      missing.forEach((c,i)=>{
        const label=c.label+'　'+c.value+' mm　('+c.range.join(' → ')+')';
        optional.append(checkbox(label,omit.has(i),on=>on?omit.add(i):omit.delete(i)));
      });
      parent.append(optional);
    }
  }
  function selections(row){
    const annotations=[];
    (row.reviews||[]).forEach((r,index)=>{
      if(!r.include)return;
      const a={index,use:true,datum:r.datum,letter:r.letter};
      if(r.mode==='native')a.tolerance='native';
      if(r.mode==='manual'){
        const t={fit:r.fit?.trim()};
        for(const k of ['lower','upper'])if(r[k]!=null&&r[k]!=='')t[k]=Number(r[k]);
        a.tolerance=t;
      }
      annotations.push(a);
    });
    for(const i of row.omit||[])annotations.push({index:row.reviews.length+i,use:false});
    return annotations;
  }
  function library(parent,stats){
    if(!stats)return;
    parent.append(tag('p',stats.parts+' 件 · 已對應 '+stats.matched+' 筆 · 確認省略 '+stats.omitted+' 筆'));
    const v=stats.validation;
    if(v){
      const box=details('本機學習驗證 · 留出樣本 #'+v.example);
      box.classList.add('dm-validation');
      box.append(tag('p','用較早的 '+v.training+' 件同類樣本，預測最近一件已核准的線性標註。該件不參與這次預測。'));
      const ratio=(n,d)=>d?n+' / '+d:'尚無可比較項目';
      box.append(tag('strong','標註或省略一致　'+ratio(v.agreed,v.decisions)));
      box.append(tag('p','共 '+v.optional+' 個選填尺寸，缺少相似例 '+v.unknown+' 個、意見分歧 '+v.split+' 個。外形必標尺寸不計分。'));
      box.append(tag('strong','標註側一致　'+ratio(v.same_side,v.sides)));
      box.append(tag('p','已核准位置 '+v.positions+' 筆，可預測標註側 '+v.sides+' 筆。'+
        (v.gaps?'同側 '+v.gaps+' 筆的紙面間距平均絕對誤差為 '+v.gap_error+' mm。':'')));
      box.append(tag('small','僅比較審核過的標註選擇與避讓前的位置建議。結果無法代表整張圖的正確率。'));
      parent.append(box);
    }else{
      parent.append(tag('p','核准至少兩件含線性標註的同類零件後，可檢查其他樣本能否預測最新一件的標註。'));
    }
    const db=details('加工基準與公差資料庫（'+stats.specs.length+'）');
    db.append(tag('p','依核准樣本編號與原圖尺寸序號追溯。基準方向依 STEP 自動選向，偏差單位為 mm。'));
    for(const r of stats.specs){
      const card=tag('div','','dm-match');
      const source=r.source==='folder'?'資料夾':'CP-PDM';
      card.append(tag('strong','#'+r.example_id+' · '+source+' · 尺寸 '+r.number+'　'+r.label+' '+r.value+' mm'));
      const datum=r.datum?'基準 '+r.datum+(r.datum_letter?'（'+r.datum_letter+'）':''):'';
      const tol=tolerance(r);
      card.append(tag('div',[...r.holes,datum,tol?tol+'（'+(r.origin==='manual'?'手動':'原圖')+'）':''].filter(Boolean).join(' · ')));
      db.append(card);
    }
    parent.append(db);
  }
  function plan(rows){
    const panel=$('dimension-plan');
    panel.replaceChildren();panel.hidden=!rows?.length;
    if(panel.hidden)return;
    const count=rows.filter(r=>r.placed).length;
    panel.append(tag('summary','線性尺寸決策 · 已標 '+count+' / '+rows.length));
    panel.append(tag('p','列出外形、凹槽與候選參考尺寸。支持率為相似樣本加權結果。'));
    for(const r of rows){
      const line=tag('div','','dm-decision');
      const where=r.placed?side[r.side]+'側 '+r.gap+' mm'+(r.moved?' · 已避讓':''):'略過';
      line.append(tag('strong',r.label+'　'+r.value+' mm'),
        tag('div',where+' · '+r.reason+(r.clear===false?' · 待複核':'')));
      if(r.votes)line.append(tag('small',r.votes+' 個近鄰 · 支持標註 '+Math.round(100*r.score)+'%'));
      panel.append(line);
    }
  }
  return {alignment,selections,library,plan};
})();
