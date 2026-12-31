importScripts('./runtime/pyodide.js');
async function init(){
  const [py,engine,script]=await Promise.all([
    loadPyodide({indexURL:new URL('./runtime/',location.href).href}),
    fetch('engine.zip').then(r=>r.arrayBuffer()),fetch('cad.py').then(r=>r.text())
  ]);
  py.unpackArchive(engine,'zip');
  py.runPython(script);
  return py.globals.get('preview');
}
let ready;
onmessage=async({data:{id,params}})=>{
  try{
    ready??=init();
    const preview=await ready;
    postMessage({id,...JSON.parse(preview(JSON.stringify(params)))});
  }catch{
    ready=null;postMessage({id,error:'作図エンジンの読み込みに失敗しました。'});
  }
};
