'use strict';
const cad=(()=>{
  const board=$('cadBoard'),lock=$('lock');
  const svg=$('cadDrawing'),fields=$('fields'),part=$('cadPart'),number=$('cadNumber');
  const field=k=>fields.querySelector('[name="'+k+'"]');
  const read=k=>Number(field(k)?.value);
  const mid=([a,b])=>[(a[0]+b[0])/2,(a[1]+b[1])/2];
  const shift=(a,v,s)=>[a[0]+v[0]*s,a[1]+v[1]*s];
  const unit=(a,b)=>{const dx=b[0]-a[0],dy=b[1]-a[1],l=Math.hypot(dx,dy)||1;return [dx/l,dy/l]};
  const xy=[1,0],up=[0,1];
  let draft,doc,layout,key,selected,geometry,frame,drag,engine,timer,id=0,waiting=false,pending=null;
  let zoom=1,dx=0,dy=0,scale=1,example;
  let undo=[],redo=[],last={};
  function snapshot(){
    return Object.fromEntries([...fields.querySelectorAll('[name]')].map(f=>[f.name,f.value]));
  }
  function history(){
    $('cadUndo').disabled=!undo.length;$('cadRedo').disabled=!redo.length;
  }
  function commit(){
    const current=snapshot();
    if(JSON.stringify(last)!==JSON.stringify(current)){
      undo.push(last);if(undo.length>80)undo.shift();last=current;redo=[];history();
    }
  }
  function restore(from,to){
    if(!from.length)return;
    if(Object.entries(from.at(-1)).some(([k,v])=>field(k).readOnly&&field(k).value!==v)){
      $('editorNote').textContent='履歴を戻すには該当寸法の固定を解除してください。';return;
    }
    to.push(last);last=from.pop();
    for(const [k,v] of Object.entries(last))field(k).value=v;
    history();choose(selected);refresh(0);
  }
  $('cadUndo').onclick=()=>restore(undo,redo);
  $('cadRedo').onclick=()=>restore(redo,undo);
  function choose(k,focus=false){
    const f=k&&field(k);
    selected=f?.type==='number'?k:null;
    for(const row of fields.querySelectorAll('.chosen'))row.classList.remove('chosen');
    lock.hidden=number.hidden=!selected;
    number.readOnly=!!f?.readOnly;
    lock.textContent=f?.readOnly?'固定を解除':'寸法を固定';
    $('cadName').textContent='青い点をドラッグ、または寸法を選択';
    $('cadUnit').textContent='';
    if(!selected)return;
    f.parentElement.classList.add('chosen');
    const [name,u]=layout[key][k];
    $('cadName').textContent=name;$('cadUnit').textContent=u;
    number.value=f.value;
    if(focus){f.scrollIntoView({block:'nearest'});number.focus({preventScroll:true});number.select()}
  }
  lock.onclick=()=>{if(selected){field(selected).readOnly=!field(selected).readOnly;choose(selected);paint()}};
  fields.addEventListener('focusin',e=>{if(e.target.name){choose(e.target.name);paint()}});
  fields.addEventListener('input',e=>{
    if(selected===e.target.name)number.value=e.target.value;
    refresh();
  });
  fields.addEventListener('change',commit);
  number.oninput=()=>{if(selected){field(selected).value=number.value;refresh()}};
  number.onchange=commit;
  number.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();number.blur()}};
  function processing(){
    const out={};
    for(const box of fields.children){
      const values=out[box.id.slice(6)]={};
      for(const input of box.querySelectorAll('[name]')){
        const v=input.value;
        if(!v||input.name==='inputChord')continue;
        values[input.name]=input.type==='number'?Number(v):input.tagName==='SELECT'&&['true','false'].includes(v)?v==='true':v;
      }
    }
    return out;
  }
  function error(message){
    $('cadError').textContent=message;
    for(const f of fields.querySelectorAll('[name]')){
      f.classList.toggle('invalid',(message.includes('ストリンガー')&&f.name.startsWith('stringer'))||message.includes(f.name)||message.includes(layout[f.closest('div').id.slice(6)][f.name][0]));
    }
    svg.classList.toggle('outdated',!!message);
  }
  function dispatch(){
    if(waiting||!pending)return;
    if(!engine){
      engine=new Worker('cad-worker.js?v=2');
      engine.onmessage=({data})=>{
        waiting=false;
        if(data.id===id){
          if(data.error)error('作図できません。'+data.error);
          else{
            if(data.info)$('cadInfo').textContent=data.info;
            if(data.boards){
              board.replaceChildren(...data.boards.map(b=>new Option(b.path,b.path)));
              board.value=data.info;board.hidden=data.boards.length<2;
            }
            geometry=data.geometry;error('');paint();
          }
        }
        dispatch();
      };
      engine.onerror=()=>{waiting=false;engine.terminate();engine=null;error('作図エンジンを読み込めません。')};
    }
    waiting=true;engine.postMessage(pending);pending=null;
  }
  function refresh(delay=120){
    $('editor').dataset.dirty=String([...fields.querySelectorAll('[name]')].some(f=>f.value!==f.dataset.initial)||(!$('owner').disabled&&!!$('owner').value));
    clearTimeout(timer);pending=null;
    const revision=++id;
    if(geometry)error('再計算中…');
    timer=setTimeout(async()=>{
      let actual;
      try{actual=draft()}catch(e){return error(e.message)}
      const view=key==='balsa'?part.value:key;
      if(actual){
        if(!geometry)error('作図中…');
        pending={id:revision,params:{...actual,view,board:board.value||actual.board}};
        dispatch();return;
      }
      if(key==='nesting')return error('板取りの確認には形状入力が必要です。');
      const p=processing();
      if(!p.design||!Object.keys(p.design).length)return error('「マスター生成」の寸法を入力してください。');
      let rib;
      {
        const chord=p.design.default_chord_mm;
        if(!chord)return error('「マスター生成」でdat直接入力の翼弦長を指定してください。');
        try{example??=await (await fetch('example.json?v=4412')).json()}
        catch{if(revision===id)error('合成翼型を読み込めません。');return}
        if(revision!==id)return;
        rib={airfoil:example.ribs[0].airfoil,chord_mm:chord};
        $('cadInfo').textContent='設定確認用の合成翼型 ／ '+rib.airfoil.name+' ／ 翼弦 '+chord+' mm';
      }
      if(!geometry)error('作図中…');
      pending={id:revision,params:{rib,processing:p,view:key==='balsa'?part.value:key}};
      dispatch();
    },delay);
  }
  function start(data,labels,build){
    stop();draft=build;doc=data;layout=labels;last=snapshot();undo=[];redo=[];history();part.value='support';
  }
  function stop(){
    clearTimeout(timer);id++;engine?.terminate();engine=null;waiting=false;pending=null;
    board.replaceChildren();handles.clear();draft=null;
    $('cadError').textContent=$('cadInfo').textContent=number.value='';
    drag=geometry=frame=doc=null;svg.replaceChildren();last={};undo=[];redo=[];
  }
  function fit(){zoom=1;dx=dy=0;frame=null;paint()}
  function view(v){
    board.hidden=true;key=v;drag=geometry=null;part.hidden=v!=='balsa';choose(null);svg.replaceChildren();
    $('cadInfo').textContent='';error('');fit();refresh(0);
  }
  board.onchange=()=>view(key);
  part.onchange=()=>view(key);
  $('cadFit').onclick=fit;
  function magnify(n){
    const next=Math.max(.5,Math.min(12,zoom*n));dx*=next/zoom;dy*=next/zoom;zoom=next;paint();
  }
  $('cadPlus').onclick=()=>magnify(1.4);$('cadMinus').onclick=()=>magnify(1/1.4);
  svg.onwheel=e=>{if(geometry&&!e.ctrlKey&&!e.metaKey){e.preventDefault();magnify(e.deltaY<0?1.15:1/1.15)}};
  const handles=new Map();
  function node(tag,attrs,text){
    const n=document.createElementNS('http://www.w3.org/2000/svg',tag);
    for(const [k,v] of Object.entries(attrs))n.setAttribute(k,v);
    if(text)n.textContent=text;
    svg.append(n);return n;
  }
  function paint(){
    if(!geometry||!svg.clientWidth)return;
    svg.replaceChildren();handles.clear();
    const g=geometry,W=svg.clientWidth,H=svg.clientHeight;
    const bounds=g.bounds||g.triangle||g.strip||g.outer_outline||g.outline||[[0,0],[g.h,g.w]];
    if(!frame){
      const xs=bounds.map(p=>p[0]),ys=bounds.map(p=>p[1]);
      const l=Math.min(...xs),r=Math.max(...xs),t=Math.max(...ys),b=Math.min(...ys);
      frame={x:(l+r)/2,y:(t+b)/2,w:r-l,h:t-b};
    }
    scale=Math.max(.01,Math.min((W-76)/frame.w,(H-104)/frame.h))*zoom;
    const px=([x,y])=>[W/2+dx+(x-frame.x)*scale,H/2+dy-(y-frame.y)*scale];
    const path=(points,cls='edge')=>node('polyline',{points:points.map(p=>px(p).join(',')).join(' '),class:cls});
    const circle=(c,r)=>{const [cx,cy]=px(c);node('circle',{cx,cy,r:r*scale,class:'hole'})};
    const specs=[];
    function handle(k,p,axis,rate,title,offset){
      if(field(k)?.value&&!field(k).readOnly&&!g.fixed?.includes(k))specs.push({k,p,axis,rate,title,offset});
    }
    function rim(k,c,r,offset,axis=xy){
      circle(c,r);handle(k,shift(c,axis,r),axis,20,'Ø',offset);
    }
    if(key==='design'){
      if(g.outer_outline)path(g.outer_outline,'outer');
      path(g.outline);path(g.chord_reference,'guide');path(g.trailing,'guide');
      for(const line of [...g.step_links,...g.leading_edge_links])path(line,'edge');
      const L=g.chord_reference[1][0];
      const y=frame.y-frame.h*.5-25/scale;
      path([[0,0],[0,y],[L,y],[L,0]],'guide');
      handle(field('inputChord')?'inputChord':'default_chord_mm',[L,y],xy,10,'翼弦 ',[-68,0]);
      if(g.spar_center){
        handle('spar_position_pct',g.spar_center,xy,100/L,'桁 ',[-36,-55]);
        rim('spar_diameter_mm',g.spar_center,g.spar_radius_cm,[42,-30]);
      }
      if(g.pipe_hole){
        const [c,r]=g.pipe_hole;
        handle('pipe_offset_x_mm',c,xy,10,'X ',[-53,40]);
        handle('pipe_offset_y_mm',shift(c,up,-r),up,10,'Y ',[12,70]);
        rim('pipe_diameter_mm',c,r,[46,29]);
      }
      if(field('stringer_enabled')?.value==='true'){
        for(let i=1;i<=3;i++){
          const k='stringer'+i+'_position_pct',x=read(k)*L/100;
          path([[x,0],[x,frame.y+frame.h*.68]],'guide');
          handle(k,[x,frame.y+frame.h*.68],xy,100/L,'S'+i+' ',[0,-22]);
        }
      }
      handle('trailing_distance_mm',mid(g.trailing),unit(g.apex,mid(g.trailing)),10,'後縁 ',[-15,45]);
    }else if(g.strip){
      path(g.outline,'outer');path(g.strip);path(g.stringer,'guide');
      for(const line of g.offsets){
        path(line,'guide');const v=unit(...g.stringer),n=[-v[1],v[0]];
        const right=mid(line)[0]>mid(g.stringer)[0];
        handle('stringer_offset_mm',mid(line),n,(right?1:-1)*Math.sign(n[0])*10,'幅 ',[right?52:-52,0]);
      }
      g.support_holes.forEach(([c,r],i)=>rim('hole_diameter_mm',c,r,[i?-55:55,-22]));
    }else if(g.triangle){
      path(g.outline,'outer');path(g.triangle);path([...g.rectangle,g.rectangle[0]],'guide');
      const a=g.rect_end,n=g.rect_normal,v=g.rect_across;
      path([g.rect_foot,a],'guide');
      handle('triangle_offset_mm',a,n,10,'位置 ',[65,-33]);
      handle('triangle_rectangle_width_mm',shift(a,v,read('triangle_rectangle_width_mm')/20),v,20,'幅 ',[35,40]);
      handle('triangle_rectangle_depth_mm',shift(a,n,read('triangle_rectangle_depth_mm')/10),n,10,'深さ ',[-54,40]);
      handle('triangle_upper_distance_mm',g.upper_point,unit(g.apex,g.upper_point),10,'上 ',[0,-32]);
      handle('triangle_lower_distance_mm',g.lower_point,unit(g.upper_point,g.lower_point),10,'下 ',[16,29]);
      g.triangle_holes.forEach(([c,r],i)=>{
        if(i===g.upper_hole_index){circle(c,r);handle('triangle_upper_hole_shift_mm',c,unit(g.apex,g.leading),10,'移動 ',[-68,14])}
        else rim('hole_diameter_mm',c,r,[0,28]);
      });
    }else{
      for(const [a,b,sheet] of g.lines)path([a,b],sheet?'outer':'edge');
      for(const [c,r] of g.holes)circle(c,r);
      handle('board_length_mm',[g.h,-g.w/2],xy,10,'板長 ',[-42,32]);
      handle('board_width_mm',[g.h/2,-g.w],up,-10,'板幅 ',[0,-25]);
    }
    for(const [i,h] of specs.entries()){
      const [cx,cy]=px(h.p),[ox,oy]=h.offset;
      const x=Math.max(34,Math.min(W-34,cx+ox)),y=Math.max(16,Math.min(H-12,cy+oy));
      const cls=selected===h.k?' active':'';
      handles.set(String(i),h);
      node('line',{x1:cx,y1:cy,x2:x,y2:y,class:'leader'+cls});
      node('text',{x,y,class:'dimension'+cls,'data-handle':i,'data-key':h.k},h.title+field(h.k).value+' '+layout[key][h.k][1]);
    }
    for(const [i,h] of handles){
      const [cx,cy]=px(h.p);
      node('circle',{cx,cy,r:5,class:'grip'+(selected===h.k?' active':''),'data-handle':i,'data-key':h.k});
    }
  }
  svg.onpointerdown=e=>{
    if(e.button!==0||!geometry||!e.isPrimary)return;
    const h=handles.get(e.target.dataset.handle);
    if(h&&svg.classList.contains('outdated'))return;
    drag={h,x:e.clientX,y:e.clientY,dx,dy,id:e.pointerId,scale,base:h&&read(h.k)};
    svg.setPointerCapture(e.pointerId);
    if(h){choose(h.k);paint()}
  };
  svg.onpointermove=e=>{
    if(!drag||drag.id!==e.pointerId)return;
    const {h,x,y,base}=drag,X=e.clientX-x,Y=e.clientY-y;
    if(!drag.moved&&Math.hypot(X,Y)<3)return;
    drag.moved=true;
    if(!h){dx=drag.dx+X;dy=drag.dy+Y;paint();return}
    const delta=(X*h.axis[0]-Y*h.axis[1])*h.rate/drag.scale;
    let v=base+delta;
    if(h.k.endsWith('_pct'))v=Math.max(.5,Math.min(99.5,v));
    else if(!h.k.startsWith('pipe_offset')&&h.k!=='triangle_upper_hole_shift_mm')v=Math.max(.1,v);
    const value=String(Number(v.toFixed(e.shiftKey?2:1)));
    if(field(h.k).value!==value){field(h.k).value=number.value=value;refresh(0)}
  };
  svg.onpointerup=e=>{
    if(!drag||drag.id!==e.pointerId)return;
    const {h,moved}=drag;drag=null;
    if(h){commit();choose(h.k,!moved);paint()}
  };
  function cancel(){
    if(drag?.h){field(drag.h.k).value=number.value=drag.base;refresh(0)}
    drag=null;
  }
  svg.onpointercancel=cancel;
  $('editor').addEventListener('cancel',e=>{if(drag){e.preventDefault();cancel()}});
  new ResizeObserver(paint).observe(svg);
  return {start,stop,view};
})();
