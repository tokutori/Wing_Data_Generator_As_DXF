'use strict';
const $ = id=>document.getElementById(id);
const inputs=new Map();
let worker, drawings, sample=false;
function status(text,error=false){
  $('status').textContent=text;
  $('status').classList.toggle('error',error);
}
function release(id){
  if($(id).href) URL.revokeObjectURL($(id).href);
  $(id).removeAttribute('href');
}
function reset(){
  worker?.terminate();
  worker=null;
  drawings=null;
  $('results').hidden=$('messages').hidden=true;
  $('messages').querySelector('pre').textContent='';
  $('parts').replaceChildren();
  release('one');release('all');
  $('preview').replaceChildren();
  $('caption').textContent='生成すると、ここに図面が表示されます';
  $('unit').textContent='＋';
  $('run').textContent='DXFを生成する　→';
  $('run').disabled=![...inputs.values()].some(x=>x.active);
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
    label.append(box,' '+item.path);row.append(label,del);$('list').append(row);
  }
  $('clear').disabled=!inputs.size;
  $('hint').hidden=!inputs.size;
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
  try{
    const response=await fetch('example.json');
    if(!response.ok)throw Error();
    add([new File([await response.blob()],'example.json')],true);
  }catch{status('サンプルを読み込めませんでした。',true)}
  finally{$('sample').disabled=false}
};
$('run').onclick=()=>{
  if(worker){reset();status('処理を中止しました。');return}
  reset();
  status('変換エンジンを準備しています…');
  $('run').textContent='中止する';
  const job=worker=new Worker('worker.js');
  job.onerror=()=>{if(worker===job){reset();status('実行環境の読み込みに失敗しました。',true)}};
  job.onmessage=({data})=>{
    if(worker!==job)return;
    if(data.progress){status(data.progress);return}
    reset();
    if(data.error){status(data.error,true);return}
    try{
      drawings=fflate.unzipSync(data.zip,{filter:e=>/\.dxf$/i.test(e.name)});
      const names=Object.keys(drawings);
      if(!names.length) throw Error();
      for(const name of names)$('parts').add(new Option(name,name));
      $('all').href=URL.createObjectURL(new Blob([data.zip],{type:'application/zip'}));
      $('results').hidden=false;
      status(data.count+'リブ・'+names.length+'件のDXFを生成しました。');
      if(data.notices){
        $('messages').hidden=false;$('messages').open=true;
        $('messages').querySelector('pre').textContent=data.notices;
      }
      selectDrawing();
    }catch{reset();status('生成物を読み取れませんでした。',true)}
  };
  job.postMessage([...inputs.values()]);
};
$('parts').onchange=selectDrawing;
function selectDrawing(){
  const name=$('parts').value, bytes=drawings[name];
  release('one');
  $('one').href=URL.createObjectURL(new Blob([bytes],{type:'application/dxf'}));
  $('one').download=name.split('/').pop();
  $('preview').replaceChildren();
  $('caption').textContent=name;
  $('unit').textContent='＋';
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
      (d[a[i]]??=[]).push(Number(a[i+1]));i+=2;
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
  }
  const w=maxX-minX,h=maxY-minY,p=Math.max(w,h)*.05;
  if(!(p>0))throw Error();
  svg.setAttribute('viewBox',[minX-p,minY-p,w+2*p,h+2*p].join(' '));
  const units=a.indexOf('$INSUNITS');
  if(units>0&&a[units+2]==='4')$('unit').textContent='mm';
}
