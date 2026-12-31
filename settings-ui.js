'use strict';
(()=>{
const layout={
 "balsa": {
  "stringer_offset_mm": [
   "補強用バルサのストリンガー線からの両側距離",
   "mm"
  ],
  "hole_diameter_mm": [
   "位置合わせ穴の直径",
   "mm"
  ],
  "triangle_offset_mm": [
   "三角の長方形穴までの距離",
   "mm"
  ],
  "triangle_rectangle_width_mm": [
   "三角の長方形穴の幅",
   "mm"
  ],
  "triangle_rectangle_depth_mm": [
   "三角の長方形穴の奥行き",
   "mm"
  ],
  "triangle_upper_distance_mm": [
   "三角の後縁から上側交点までの距離",
   "mm"
  ],
  "triangle_lower_distance_mm": [
   "三角の上側から下側交点までの距離",
   "mm"
  ],
  "triangle_upper_hole_shift_mm": [
   "三角の上側穴を前縁へ移す距離",
   "mm"
  ],
  "support_hole_margin_mm": [
   "補強用バルサの穴の余白",
   "mm"
  ],
  "triangle_hole_margin_mm": [
   "三角の穴の通常余白",
   "mm"
  ],
  "triangle_min_hole_margin_mm": [
   "三角の穴の最小余白（再配置時）",
   "mm"
  ],
  "label_margin_mm": [
   "文字の余白（共通）",
   "mm"
  ],
  "triangle_shift_reference_mm": [
   "三角の上側穴の基準移動量（文字線配置時）",
   "mm"
  ],
  "cnc_thickness_mm": [
   "CNCリブの板厚",
   "mm"
  ],
  "plate_thickness_mm": [
   "バルサの板厚",
   "mm"
  ],
  "hole_color_aci": [
   "バルサの穴の色（ACI）",
   ""
  ],
  "label_color_aci": [
   "バルサの文字の色（ACI）",
   ""
  ]
 },
 "nesting": {
  "emit": [
   "板取りDXFを出力",
   ""
  ],
  "board_width_mm": [
   "板幅",
   "mm"
  ],
  "board_length_mm": [
   "板長さ",
   "mm"
  ],
  "gap_mm": [
   "部品間隔",
   "mm"
  ],
  "triangle_quantity": [
   "三角バルサの個数（1リブあたり）",
   "個"
  ]
 },
 "design": {
  "spar_position_pct": [
   "桁穴の位置（翼弦に対する割合）",
   "%"
  ],
  "spar_diameter_mm": [
   "桁穴の直径",
   "mm"
  ],
  "stringer_position_pct": [
   "ストリンガー位置（旧形式）",
   "%"
  ],
  "trailing_distance_mm": [
   "後縁補助線の位置（後縁からの距離）",
   "mm"
  ],
  "angle_of_attack_deg": [
   "迎角",
   "°"
  ],
  "spar_enabled": [
   "桁穴を作成する",
   ""
  ],
  "spar_hole_offset_mm": [
   "桁穴オフセット（垂線方向）",
   "mm"
  ],
  "spar_chord_offset_mm": [
   "桁穴オフセット（翼弦方向）",
   "mm"
  ],
  "pipe_enabled": [
   "アルミパイプ穴を作成する",
   ""
  ],
  "pipe_offset_x_mm": [
   "アルミパイプ穴位置X（前縁点から）",
   "mm"
  ],
  "pipe_offset_y_mm": [
   "アルミパイプ穴位置Y（前縁点から）",
   "mm"
  ],
  "pipe_diameter_mm": [
   "アルミパイプ穴の直径",
   "mm"
  ],
  "stringer_enabled": [
   "ストリンガー窪みを作成する",
   ""
  ],
  "stringer1_position_pct": [
   "ストリンガー窪み位置1（前縁からの割合）",
   "%"
  ],
  "stringer2_position_pct": [
   "ストリンガー窪み位置2（前縁からの割合）",
   "%"
  ],
  "stringer3_position_pct": [
   "ストリンガー窪み位置3（前縁からの割合）",
   "%"
  ],
  "stringer1_surface": [
   "窪み1の配置面",
   ""
  ],
  "stringer2_surface": [
   "窪み2の配置面",
   ""
  ],
  "stringer3_surface": [
   "窪み3の配置面",
   ""
  ],
  "stringer_side_mm": [
   "ストリンガー窪みの一辺",
   "mm"
  ],
  "leading_edge_width_mm": [
   "前縁穴の短辺",
   "mm"
  ],
  "leading_edge_length_mm": [
   "前縁穴の長辺",
   "mm"
  ],
  "offset_enabled": [
   "オフセット輪郭を作成する",
   ""
  ],
  "offset_base_mm": [
   "オフセット（基本）",
   "mm"
  ],
  "offset_wide_mm": [
   "オフセット（拡大）",
   "mm"
  ],
  "offset_step_clearance_mm": [
   "窪みからオフセット段差までの距離",
   "mm"
  ],
  "offset_te_radius_mm": [
   "オフセット（後縁半径）",
   "mm"
  ],
  "closure_mode": [
   "後縁処理",
   ""
  ],
  "default_chord_mm": [
   "dat直接入力の翼弦長",
   "mm"
  ],
  "default_wing_no": [
   "dat直接入力の翼番号",
   ""
  ],
  "default_master_no": [
   "dat直接入力のマスター番号",
   ""
  ]
 }
};
layout.design.inputChord=['先頭リブの翼弦長','mm'];
const dialog=$('editor'), target=$('editTarget'), owner=$('owner'), note=$('editorNote');
const groups=[...dialog.querySelectorAll('[data-group]')];
const unified='wing-dxf-processing-settings';
const request='wing-dxf-conversion-request';
let choices=[],source,doc,task,original;
function group(key){
  for(const btn of groups)btn.setAttribute('aria-pressed',String(btn.dataset.group===key));
  for(const box of $('fields').children)box.hidden=box.id!=='group-'+key;
  $('fields').scrollTop=0;
  cad.view(key);
}
for(const btn of groups)btn.onclick=()=>group(btn.dataset.group);
function control(k,value){
  const options=k.endsWith('_enabled')||k==='emit'?[[true,'有効'],[false,'無効']]:
    k.endsWith('_surface')?[['upper','上面'],['lower','下面'],['both','両面']]:
    k==='closure_mode'?['sharp','straight','loft','open'].map(v=>[v,v]):null;
  const input=document.createElement(options?'select':'input');
  input.name=k;
  if(options){
    input.add(new Option('未指定',''));
    for(const [v,l] of options)input.add(new Option(l,String(v)));
  }else if(!k.endsWith('_no')){
    input.type='number';input.step='any';input.placeholder='未指定';
  }
  input.value=value??'';
  input.dataset.initial=input.value;
  return input;
}
function render(){
  source=choices[target.selectedIndex];
  doc=structuredClone(source.data);
  owner.value=doc.team||'';
  owner.disabled=source.kind!=='new';
  owner.parentElement.hidden=doc.kind===request;
  $('fields').replaceChildren();
  for(const btn of groups){
    const key=btn.dataset.group, values=doc.processing[key];
    btn.disabled=source.kind!=='new'&&!values;
    if(btn.disabled)continue;
    const box=document.createElement('div');box.id='group-'+key;
    for(const [k,[title,unit]] of Object.entries(layout[key])){
      if(k==='inputChord'&&!doc.ribs?.[0]?.airfoil)continue;
      if(doc.kind!==unified&&doc.kind!==request&&!(k in values))continue;
      const row=document.createElement('label'),input=control(k,k==='inputChord'?doc.ribs[0].chord_mm:values?.[k]);
      const suffix=document.createElement('span');suffix.textContent=unit;
      row.append(title,input,suffix);
      box.append(row);
    }
    $('fields').append(box);
  }
  cad.start(doc,layout);
  group(groups.find(b=>!b.disabled)?.dataset.group);
  $('applySettings').textContent=source.kind==='demo'?'合成例を入力に追加':source.item?'入力に反映':'デフォルトに登録';
  note.className='';
  note.textContent=source.kind==='demo'?'合成例の編集です。登録済み設定には影響しません。':source.item?'選択中の入力にだけ反映します。元ファイルは変更しません。':
    '登録するとこのブラウザに保存されます。入力側の個別設定が優先されます。';
}
target.onchange=render;
$('editSettings').onclick=()=>openEditor();
$('editDrawing').onclick=()=>openEditor($('parts').value.split('/')[0]);
async function openEditor(folder){
  if(worker||registration){status('処理完了後に設定を編集できます。');return}
  original=saved;choices=[];
  target.replaceChildren();
  function option(name,obj){
    choices.push(obj);target.add(new Option(name,String(choices.length-1)));
  }
  for(const item of inputs.values()){
    if(!item.active||!item.path.toLowerCase().endsWith('.json'))continue;
    try{
      const raw=await item.file.text(),data=JSON.parse(raw);
      if(data.processing&&typeof data.processing==='object'&&
        (data.kind===request||/^wing-dxf-(.*-)?processing-settings$/.test(data.kind)))
        option('入力 ／ '+item.path,{kind:'input',item,data,raw});
    }catch{/* Generation diagnoses malformed files. */}
  }
  if(saved)option('登録済み ／ '+saved.name,{kind:'default',data:JSON.parse(saved.text)});
  if(!inputs.size){
    try{
      const data=await (await fetch('example.json?v=4412')).json();
      option('合成例で試す ／ '+data.ribs[0].airfoil.name,{kind:'demo',data});
    }catch{/* Keep manual entry available offline. */}
  }
  option('新規チーム設定',{kind:'new',data:{kind:unified,schema_version:1,processing:{}}});
  dialog.showModal();render();
  const tab=({'マスターDXF':'design','CNC':'design','三角バルサ':'balsa','補強用バルサ':'balsa','板取り':'nesting'})[folder];
  if(tab&&groups.some(b=>!b.disabled&&b.dataset.group===tab)){
    group(tab);
    if(folder==='三角バルサ'){
      $('cadPart').value='triangle';cad.view(tab);
    }
  }
};
$('closeEditor').onclick=()=>dialog.close();
dialog.onclose=()=>{cad.stop();task?.terminate();task=null;busy(false);choices=[];source=doc=original=null;$('fields').replaceChildren()};
function busy(value){
  for(const field of [target,$('applySettings'),$('exportSettings')])field.disabled=value;
  $('cadPanel').inert=$('fields').inert=$('groups').inert=value;
  owner.readOnly=value;
}
function serialize(){
  const out=structuredClone(doc);
  if(source.kind==='new'){
    if(!owner.value.trim())throw Error('所有チームIDを入力してください。');
    out.team=owner.value.trim();
  }
  for(const box of $('fields').children){
    const key=box.id.slice(6), values=out.processing[key]??={};
    for(const input of box.querySelectorAll('input,select')){
      const k=input.name,v=input.value;
      if(!input.validity.valid)throw Error(layout[key][k][0]+' を確認してください。');
      if(v===input.dataset.initial)continue;
      if(k==='inputChord'){
        if(!(Number(v)>0))throw Error('翼弦長は正の値を入力してください。');
        out.ribs[0].chord_mm=Number(v);continue;
      }
      if(v===''){
        if(values[k]!=null)delete values[k];
      }else if(input.type==='number')values[k]=Number(v);
      else if(k.endsWith('_enabled')||k==='emit')values[k]=v==='true';
      else values[k]=v;
    }
  }
  return out;
}
function problem(message){busy(false);note.textContent=message;note.className='error'}
function save(download){
  try{
    const data=serialize(),text=JSON.stringify(data,null,2)+'\n';
    const name=source.kind==='demo'?'example.json':source.item?.file.name||(source.kind==='default'?original.name:'processing.local.json');
    busy(true);note.className='';note.textContent='入力値を検証しています…';
    const check=task=new Worker('worker.js?v=4');
    check.onerror=()=>{check.terminate();problem('設定を検証できませんでした。')};
    check.onmessage=({data:result})=>{
      check.terminate();
      if(check!==task)return;
      busy(false);
      if(!result.ok)return problem(result.error||'設定を検証できませんでした。');
      const file=new File([text],name,{type:'application/json'});
      if(download){
        const link=document.createElement('a');
        link.download=name;link.href=URL.createObjectURL(file);link.click();
        setTimeout(()=>URL.revokeObjectURL(link.href),30000);
        note.textContent='JSONを書き出しました。設定にはまだ反映していません。';return;
      }
      if(source.kind==='demo'){
        if(inputs.size)return problem('入力が変わりました。開き直してください。');
        add([file],true);dialog.close();return;
      }
      if(source.item){
        if(inputs.get(source.item.path)!==source.item)return problem('入力が変わりました。開き直してください。');
        source.item.file=file;source.item.edited=true;
      }else{
        if(saved!==original)return problem('登録内容が変更されました。開き直してください。');
        const value={name,text,team:data.team?.trim()||''};
        try{localStorage.setItem(settingKey,JSON.stringify(value))}
        catch{return problem('ブラウザに保存できませんでした。')}
        saved=value;showSetting();
      }
      refresh();dialog.close();
    };
    check.postMessage({validate:true,edit:true,settings:{text,raw:source.raw}});
  }catch(e){problem(e.message)}
}
$('exportSettings').onclick=()=>save(true);
$('applySettings').onclick=()=>save(false);
})();
