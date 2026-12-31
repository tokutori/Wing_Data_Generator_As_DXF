// Work in original DXF millimetres (positive Y up), never in rounded screen pixels.
const meter=(()=>{
  const el=id=>document.getElementById(id);
  const svg=el('preview'), layer=el('overlay'), bar=el('meter'), result=el('reading');
  const shapes=[], buttons=bar.querySelectorAll('[data-mode]');
  let mode='move', picks=[], selected=null, hover=null, down=null, label='';
  const dist=(a,b)=>Math.hypot(b.x-a.x,b.y-a.y);
  const fmt=v=>Number(v.toFixed(4)).toString();
  const xy=p=>'('+fmt(p.x)+', '+fmt(p.y)+')';
  const deg=v=>fmt(v*180/Math.PI)+'°';
  const lineAngle=(a,b)=>dist(a,b)?deg(Math.atan2(b.y-a.y,b.x-a.x)):'未定義';
  function add(kind,d,node){
    const pts=d[10].map((x,i)=>({x,y:d[20][i]}));
    if(kind==='LINE')pts.push({x:d[11][0],y:d[21][0]});
    const closed=kind==='LWPOLYLINE'&&!!(d[70]?.[0]&1);
    const edges=pts.slice(1).map((p,i)=>[pts[i],p]);
    if(closed)edges.push([pts.at(-1),pts[0]]);
    shapes.push({kind,pts,edges,closed,node,r:d[40]?.[0],layer:d[8]?.[0]??'0'});
  }
  function hit(e){
    const matrix=svg.getScreenCTM();
    const local=new DOMPoint(e.clientX,e.clientY).matrixTransform(matrix.inverse());
    const p={x:local.x,y:-local.y,tag:'自由点'};
    if(e.shiftKey&&mode!=='shape')return p;
    let best=null;
    function candidate(s,q,priority,tag){
      const delta=dist(p,q);
      if(mode==='shape')priority=0;
      if(delta<=12/matrix.a&&(!best||priority<best.priority||(priority===best.priority&&delta<best.delta)))
        best={...q,priority,tag,delta,s};
    }
    for(const s of shapes){
      const circle=s.kind==='CIRCLE';
      for(const v of s.pts)candidate(s,v,0,circle?'中心':'頂点');
      if(circle){
        const c=s.pts[0],l=dist(c,p);
        if(l)candidate(s,{x:c.x+s.r*(p.x-c.x)/l,y:c.y+s.r*(p.y-c.y)/l},2,'円周上');
      }
      for(const [a,b] of s.edges){
        const dx=b.x-a.x,dy=b.y-a.y;
        if(!dx&&!dy)continue;
        const t=Math.min(1,Math.max(0,((p.x-a.x)*dx+(p.y-a.y)*dy)/(dx*dx+dy*dy)));
        candidate(s,{x:a.x+dx/2,y:a.y+dy/2},1,'中点');
        candidate(s,{x:a.x+t*dx,y:a.y+t*dy},2,'線分上');
      }
    }
    return best||(mode==='shape'?null:p);
  }
  function describe(s){
    const a=s.pts[0],b=s.pts.at(-1),r=s.r;
    if(s.kind==='POINT')return '点 '+xy(a);
    if(s.kind==='CIRCLE')return '円　中心 '+xy(a)+'　半径 '+fmt(r)+' mm　直径 '+fmt(2*r)+' mm　円周 '+fmt(2*Math.PI*r)+' mm　面積 '+fmt(Math.PI*r*r)+' mm²';
    const length=s.edges.reduce((v,[p,q])=>v+dist(p,q),0);
    const span=k=>{let lo=Infinity,hi=-Infinity;for(const p of s.pts){lo=Math.min(lo,p[k]);hi=Math.max(hi,p[k])}return fmt(hi-lo)};
    const box='　範囲 '+span('x')+' × '+span('y')+' mm';
    if(!s.closed)return (s.kind==='LINE'?'線分':'ポリライン')+'　長さ '+fmt(length)+' mm　端点間 '+fmt(dist(a,b))+' mm　角度 '+lineAngle(a,b)+box;
    let twice=0,x=0,y=0;
    for(const [p,q] of s.edges){
      const cross=p.x*q.y-q.x*p.y;
      twice+=cross;x+=(p.x+q.x)*cross;y+=(p.y+q.y)*cross;
    }
    return '閉じた輪郭　周長 '+fmt(length)+' mm　面積 '+fmt(Math.abs(twice)/2)+' mm²'+(twice?'　重心 '+xy({x:x/(3*twice),y:y/(3*twice)}):'')+box;
  }
  function pick(p){
    if(mode==='shape'){
      selected?.node.classList.remove('measured');
      selected=p?.s;
      selected?.node.classList.add('measured');
      result.textContent=selected?describe(selected)+'　レイヤ '+selected.layer:'図形を選択してください。';
      return;
    }
    const n=mode==='distance'?2:3;
    if(picks.length===n){picks=[];label=''}
    if(mode==='angle'&&picks.length&&dist(picks.at(-1),p)<1e-10){
      result.textContent='同じ点では角度を計測できません。別の点を選んでください。';return;
    }
    picks.push(p);
    const [a,b,c]=picks;
    if(picks.length<n){
      result.textContent='P'+picks.length+' '+p.tag+' '+xy(p)+'　→ '+(n===2?'2点目':b?'終点':'頂点')+'を選択';
    }else if(n===2){
      label=fmt(dist(a,b))+' mm';
      result.textContent='距離 '+label+'　ΔX '+fmt(b.x-a.x)+' mm　ΔY '+fmt(b.y-a.y)+' mm　角度 '+lineAngle(a,b)+'　'+xy(a)+' → '+xy(b);
    }else{
      const x=a.x-b.x,y=a.y-b.y,u=c.x-b.x,v=c.y-b.y;
      label=deg(Math.atan2(Math.abs(x*v-y*u),x*u+y*v));
      result.textContent='角度 '+label+'　腕1 '+fmt(dist(a,b))+' mm　腕2 '+fmt(dist(c,b))+' mm　頂点 '+xy(b);
    }
  }
  function paint(){
    layer.replaceChildren();
    if(bar.hidden||mode==='move'||!svg.clientWidth)return;
    const m=svg.getScreenCTM(),rect=svg.getBoundingClientRect();
    const project=p=>({x:p.x*m.a+m.e-rect.left,y:-p.y*m.d+m.f-rect.top});
    function mark(type,attrs,text){
      const node=document.createElementNS('http://www.w3.org/2000/svg',type);
      for(const [k,v] of Object.entries(attrs))node.setAttribute(k,v);
      if(text)node.textContent=text;
      layer.append(node);
    }
    const points=picks.map(project);
    if(points.length>1)mark('polyline',{points:points.map(p=>p.x+','+p.y).join(' ')});
    points.forEach(({x,y},i)=>{
      mark('circle',{cx:x,cy:y,r:4});mark('text',{x:x+6,y:y-7},'P'+(i+1));
    });
    if(label){
      const [a,b,c]=points;
      const center=c?b:{x:(a.x+b.x)/2,y:(a.y+b.y)/2};
      mark('text',{x:center.x,y:center.y+20,'text-anchor':'middle'},label);
    }
    if(hover){
      const {x,y}=project(hover);
      mark('circle',{cx:x,cy:y,r:7,class:'snap'});
      mark('text',{x:x+(x>rect.width/2?-10:10),y:y<28?y+22:y-14,'text-anchor':x>rect.width/2?'end':'start'},hover.tag+' '+xy(hover));
    }
  }
  function change(value){
    mode=value;picks=[];hover=null;down=null;label='';
    selected?.node.classList.remove('measured');selected=null;
    for(const b of buttons)b.setAttribute('aria-pressed',String(b.dataset.mode===mode));
    svg.classList.toggle('measuring',mode!=='move');
    el('clearMeasure').disabled=mode==='move';
    result.textContent={move:'',angle:'始点 → 頂点 → 終点を選択',distance:'2点を選択',shape:'計測する図形を選択'}[mode];
    paint();
  }
  for(const b of buttons)b.onclick=()=>change(b.dataset.mode);
  el('clearMeasure').onclick=()=>change(mode);
  document.addEventListener('keydown',e=>{
    if(e.key==='Escape'&&!document.querySelector('dialog[open],:popover-open'))change('move');
  });
  svg.addEventListener('pointerdown',e=>{
    if(mode!=='move'&&e.isPrimary&&e.button===0){
      down={x:e.clientX,y:e.clientY,id:e.pointerId};svg.setPointerCapture(e.pointerId);
    }
  });
  svg.addEventListener('pointermove',e=>{
    if(mode==='move')return;
    if(down&&Math.hypot(down.x-e.clientX,down.y-e.clientY)>4)down=null;
    hover=e.buttons?null:hit(e);paint();
  });
  svg.addEventListener('pointerup',e=>{
    if(down?.id===e.pointerId&&Math.hypot(down.x-e.clientX,down.y-e.clientY)<=4){
      hover=null;pick(hit(e));paint();
    }
    down=null;
  });
  svg.addEventListener('pointercancel',()=>{down=null});
  svg.addEventListener('pointerleave',()=>{hover=null;paint()});
  new ResizeObserver(paint).observe(svg);
  return {add,reset(){bar.hidden=true;shapes.length=0;change('move')},
    ready(){bar.hidden=false},repaint(){hover=null;paint()}};
})();
