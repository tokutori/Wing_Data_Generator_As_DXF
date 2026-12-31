'use strict';
const $ = id=>document.getElementById(id);
const inputs=new Map();
let worker, drawings, sample=false;
function panel(output){
  document.querySelector('main').dataset.panel=output?'output':'input';
  $('showInput').setAttribute('aria-pressed',String(!output));
  $('showOutput').setAttribute('aria-pressed',String(output));
}
$('showInput').onclick=()=>panel(false);
$('showOutput').onclick=()=>panel(true);
function status(text,error=false){
  $('mobileStatus').textContent=(error||worker)?text:'';
  $('mobileStatus').classList.toggle('error',error);
  $('status').textContent=text;
  $('status').classList.toggle('error',error);
}
function release(id){
  if($(id).href) URL.revokeObjectURL($(id).href);
  $(id).removeAttribute('href');
}
function reset(){
  panel(false);
  worker?.terminate();
  worker=null;
  drawings=null;
  $('results').hidden=$('messages').hidden=true;
  $('messages').querySelector('pre').textContent='';
  $('parts').replaceChildren(new Option('図面がありません',''));
  $('prev').disabled=$('next').disabled=$('parts').disabled=true;
  $('count').textContent=inputs.size+' 件';
  meter.reset();home=null;fitView();
  release('one');release('all');
  $('preview').replaceChildren();
  $('caption').textContent='生成すると、ここに図面が表示されます';
  $('unit').textContent='';
  $('run').textContent='DXFを生成する　→';
  $('editSettings').disabled=!!registration||$('sample').disabled;
  $('run').disabled=!!registration||![...inputs.values()].some(x=>x.active);
  status(inputs.size?'入力内容を確認して生成してください。':'入力ファイルを選択してください。');
}
function refresh(){
  const csv=[...inputs.keys()].some(name=>/\.csv$/i.test(name));
  $('list').replaceChildren();
  for(const item of inputs.values()){
    if(!item.manual)item.active=!(csv && /\.dat$/i.test(item.path));
    const row=document.createElement('div'), label=document.createElement('label');
    const box=document.createElement('input'), del=document.createElement('button');
    box.type='checkbox';box.checked=item.active;
    box.onchange=()=>{item.manual=true;item.active=box.checked;reset()};
    del.textContent='×';del.setAttribute('aria-label',item.path+' を削除');
    del.onclick=()=>{inputs.delete(item.path);refresh()};
    label.append(box,' '+item.path+(item.edited?'（編集済み）':''));row.append(label,del);$('list').append(row);
  }
  $('clear').disabled=!inputs.size;
  reset();
}
function add(files,isSample=false){
  const batch=new Map();
  for(const file of files){
    if(!/\.(csv|json|dat)$/i.test(file.name)) continue;
    const path=file.webkitRelativePath?file.webkitRelativePath.split('/').slice(1).join('/'):file.name;
    if(batch.has(path)||(!sample&&!isSample&&inputs.has(path))){
      reset();status('同名のファイルがあります。先に削除してください。\n'+path,true);return;
    }
    batch.set(path,{file,path});
  }
  if(!batch.size){reset();status('CSV・JSON・DATファイルを選んでください。',true);return}
  if(sample||isSample) inputs.clear();
  sample=isSample;
  for(const [k,v] of batch)inputs.set(k,v);
  refresh();
}
$('clear').onclick=()=>{inputs.clear();sample=false;refresh()};
$('choose').onclick=()=>$('files').click();
$('folder').onclick=()=>$('dir').click();
for(const id of ['dir','files']) $(id).onchange=()=>{add($(id).files);$(id).value=''};
$('drop').ondragover=e=>{e.preventDefault();$('drop').classList.add('over')};
$('drop').ondragleave=()=>$('drop').classList.remove('over');
$('drop').ondrop=e=>{e.preventDefault();$('drop').classList.remove('over');add(e.dataTransfer.files)};
$('sample').onclick=async()=>{
  if(inputs.size&&!sample&&!confirm('現在の入力と生成結果をクリアしてサンプルに切り替えますか？'))return;
  $('sample').disabled=true;
  $('editSettings').disabled=$('editDrawing').disabled=true;
  try{
    const response=await fetch('example.json?v=4412');
    if(!response.ok)throw Error();
    add([new File([await response.blob()],'example.json')],true);
  }catch{status('サンプルを読み込めませんでした。',true)}
  finally{
    $('sample').disabled=$('editDrawing').disabled=false;
    $('editSettings').disabled=!!registration||!!worker;
  }
};
$('run').onclick=()=>{
  if(worker){reset();status('処理を中止しました。');return}
  reset();
  status('変換エンジンを準備しています…');
  $('run').textContent='中止する';
  $('editSettings').disabled=true;
  const job=worker=new Worker('worker.js?v=4');
  job.onerror=()=>{if(worker===job){reset();status('実行環境の読み込みに失敗しました。',true)}};
  job.onmessage=({data})=>{
    if(worker!==job)return;
    if(data.progress){status(data.progress);return}
    reset();
    if(data.error){status(data.error,true);return}
    try{
      drawings=fflate.unzipSync(data.zip,{filter:e=>/\.dxf$/i.test(e.name)});
      // Classify by output folder, not by substrings in a part or nesting filename.
      const order=['マスターDXF','三角バルサ','補強用バルサ','板取り','CNC'];
      function rank(name){
        const index=order.indexOf(name.split('/')[0]);
        return index<0?order.length:index;
      }
      const names=Object.keys(drawings).sort((a,b)=>rank(a)-rank(b));
      if(!names.length) throw Error();
      $('parts').replaceChildren();
      $('parts').disabled=false;
      for(const name of names)$('parts').add(new Option(name,name));
      $('all').href=URL.createObjectURL(new Blob([data.zip],{type:'application/zip'}));
      $('results').hidden=false;
      const source=saved?(data.applied?'デフォルト設定を適用':'個別の設定を優先'):'';
      status(data.count+'リブ・'+names.length+'件のDXFを生成しました。'+source);
      if(data.notices){
        $('messages').hidden=false;$('messages').open=false;
        $('messages').querySelector('pre').textContent=data.notices;
      }
      selectDrawing();
      panel(true);
    }catch{reset();status('生成物を読み取れませんでした。',true)}
  };
  job.postMessage({files:[...inputs.values()],settings:saved});
};
$('parts').onchange=selectDrawing;
// Only the viewport changes. The original DXF bytes remain untouched.
const canvas=$('preview');
let home=null, factor=1, panX=0, panY=0, drag=null;
function viewport(){
  $('scale').textContent=Math.round(100*factor)+'%';
  $('less').disabled=$('fit').disabled=!home||factor===1;
  $('more').disabled=!home||factor>=16;
  canvas.classList.toggle('movable',factor>1);
  if(!home)return;
  const [x,y,w,h]=home, a=w*(1-1/factor)/2, b=h*(1-1/factor)/2;
  panX=Math.max(-a,Math.min(a,panX));
  panY=Math.max(-b,Math.min(b,panY));
  canvas.setAttribute('viewBox',[x+a+panX,y+b+panY,w/factor,h/factor].join(' '));
  meter.repaint();
}
function fitView(){
  factor=1;panX=panY=0;drag=null;viewport();
}
function zoom(multiplier,event){
  if(!home)return;
  const next=Math.max(1,Math.min(16,factor*multiplier));
  if(event){
    const pos=new DOMPoint(event.clientX,event.clientY).matrixTransform(canvas.getScreenCTM().inverse());
    panX+=(pos.x-home[0]-home[2]/2-panX)*(1-factor/next);
    panY+=(pos.y-home[1]-home[3]/2-panY)*(1-factor/next);
  }
  factor=next;viewport();
}
$('fit').onclick=fitView;
$('more').onclick=()=>zoom(1.5);
$('less').onclick=()=>zoom(1/1.5);
canvas.onwheel=e=>{
  if(!home||e.ctrlKey||e.metaKey)return;
  e.preventDefault();zoom(Math.exp(-Math.sign(e.deltaY)*.18),e);
};
canvas.onpointerdown=e=>{
  if(factor<=1||!e.isPrimary||e.button!==0)return;
  canvas.setPointerCapture(e.pointerId);
  drag={id:e.pointerId,x:e.clientX,y:e.clientY};
};
canvas.onpointermove=e=>{
  if(drag?.id!==e.pointerId)return;
  const ratio=canvas.getScreenCTM().a;
  panX+=(drag.x-e.clientX)/ratio;panY+=(drag.y-e.clientY)/ratio;
  drag.x=e.clientX;drag.y=e.clientY;viewport();
};
canvas.onlostpointercapture=()=>{drag=null};
canvas.onkeydown=e=>{
  if(!home||e.ctrlKey||e.metaKey||e.altKey)return;
  const delta={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[e.key];
  if(delta){
    const step=40/canvas.getScreenCTM().a;
    panX+=delta[0]*step;panY+=delta[1]*step;viewport();
  }else if(e.key==='+'||e.key==='=')zoom(1.5);
  else if(e.key==='-')zoom(1/1.5);
  else if(e.key==='0')fitView();
  else return;
  e.preventDefault();
};
function stepDrawing(step){
  const menu=$('parts'), i=menu.selectedIndex+step;
  if(i>=0&&i<menu.options.length){menu.selectedIndex=i;selectDrawing()}
}
$('prev').onclick=()=>stepDrawing(-1);
$('next').onclick=()=>stepDrawing(1);

function selectDrawing(){
  meter.reset();home=null;fitView();
  $('prev').disabled=$('parts').selectedIndex===0;
  $('next').disabled=$('parts').selectedIndex===$('parts').options.length-1;
  const name=$('parts').value, bytes=drawings[name];
  release('one');
  $('one').href=URL.createObjectURL(new Blob([bytes],{type:'application/dxf'}));
  $('one').download=name.split('/').pop();
  $('preview').replaceChildren();
  $('caption').textContent=name;
  $('unit').textContent='';
  try{draw(new TextDecoder().decode(bytes))}
  catch{$('preview').replaceChildren();$('caption').textContent='この図面はプレビューできません。DXFを保存して確認してください。'}
}
// Render entities from the exported drawing without modifying its coordinates.
function draw(text){
  const svg=$('preview'), a=text.trim().split(/\r?\n/).map(s=>s.trim());
  let minX=Infinity,minY=Infinity,maxX=-Infinity,maxY=-Infinity;
  const point=(x,y)=>{
    if(!Number.isFinite(x+y))throw Error();
    minX=Math.min(minX,x);minY=Math.min(minY,y);
    maxX=Math.max(maxX,x);maxY=Math.max(maxY,y);
    return x+','+y;
  };
  function shape(type,props){
    const node=document.createElementNS('http://www.w3.org/2000/svg',type);
    for(const [k,v] of Object.entries(props))node.setAttribute(k,v);
    svg.append(node);
  }
  let i=a.indexOf('ENTITIES')+1;
  if(!i)throw Error();
  while(i<a.length){
    if(a[i]!=='0')throw Error();
    const kind=a[i+1];i+=2;
    if(kind==='ENDSEC')break;
    const d={};
    while(i<a.length&&a[i]!=='0'){
      (d[a[i]]??=[]).push(a[i]==='8'?a[i+1]:Number(a[i+1]));i+=2;
    }
    const x=d[10][0],y=-d[20][0];

    if(kind==='LINE')shape('path',{d:'M'+point(x,y)+'L'+point(d[11][0],-d[21][0])});
    else if(kind==='LWPOLYLINE'&&!d[42]?.some(Boolean)){
      const points=d[10].map((v,j)=>point(v,-d[20][j])).join(' ');
      shape(d[70]?.[0]&1?'polygon':'polyline',{points});
    }else if(kind==='CIRCLE'||kind==='POINT'){
      const r=kind==='POINT'?0.15:d[40][0];
      point(x-r,y-r);point(x+r,y+r);
      shape('circle',{cx:x,cy:y,r,stroke:'#ffcc64'});
    }else throw Error();
    meter.add(kind,d,svg.lastElementChild);
  }
  const w=maxX-minX,h=maxY-minY,p=Math.max(w,h)*.05;
  if(!(p>0))throw Error();
  home=[minX-p,minY-p,w+2*p,h+2*p];fitView();
  const units=a.indexOf('$INSUNITS');
  if(units>0&&a[units+2]==='4'){$('unit').textContent='mm';meter.ready()}
}

// Store only the validated processing document. Never persist inputs or outputs.
const settingKey='Wing_Data_Generator_As_DXF.default.v1';
let saved=null, registration=null;
function showSetting(message='',error=false){
  const label=saved ? saved.name+' ｜ '+(saved.team?'チーム '+saved.team:'チームIDなし・所属照合なし') : '未登録';
  $('registered').textContent=message?label+'　'+message:label;
  $('registered').classList.toggle('error',error);
  $('register').textContent=saved?'変更':'JSONを登録';
  $('register').disabled=!!registration;
  $('editSettings').disabled=!!registration||!!worker||$('sample').disabled;
  $('forget').hidden=!saved;
  $('forget').disabled=!!registration;
}
function restoreSetting(){
  registration?.terminate();
  registration=null;
  saved=null;
  reset();
  try{
    const raw=localStorage.getItem(settingKey);
    if(raw!==null){
      const value=JSON.parse(raw);
      if(!value?.text || !['name','team','text'].every(k=>typeof value[k]==='string'))throw Error();
      saved=value;
    }
    showSetting();
  }catch{
    showSetting('保存データを読めません。再登録してください。',true);
    $('forget').hidden=false;
  }
}
window.addEventListener('storage',e=>{
  if(e.key===settingKey||e.key===null)restoreSetting();
});
window.addEventListener('pageshow',e=>{if(e.persisted)restoreSetting()});
$('register').onclick=()=>$('settingsFile').click();
$('settingsFile').onchange=async()=>{
  const file=$('settingsFile').files[0];
  $('settingsFile').value='';
  if(!file)return;
  reset();
  const check=registration=new Worker('worker.js?v=4');
  showSetting('設定を確認しています…');
  $('run').disabled=true;
  function finish(message='',error=false){
    if(registration!==check)return;
    check.terminate();
    registration=null;
    reset();
    showSetting(message,error);
  }
  check.onerror=()=>finish('設定を確認できませんでした。',true);
  try{
    const text=new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer());
    if(registration!==check)return;
    check.onmessage=({data})=>{
      if(registration!==check)return;
      if(data.error||typeof data.team!=='string')return finish(data.error||'登録できませんでした。',true);
      const value={name:file.name,text,team:data.team};
      try{
        localStorage.setItem(settingKey,JSON.stringify(value));
        saved=value;
        finish();
      }catch{finish('ブラウザに保存できませんでした。',true)}
    };
    check.postMessage({settings:{text},validate:true});
  }catch{finish('UTF-8のJSONファイルを選択してください。',true)}
};
$('forget').onclick=()=>{
  try{localStorage.removeItem(settingKey);restoreSetting()}
  catch{showSetting('保存済みの設定を解除できませんでした。',true)}
};
restoreSetting();
