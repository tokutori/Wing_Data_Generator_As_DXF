importScripts('./runtime/pyodide.js');
async function resource(path){
  const r=await fetch(path);
  if(!r.ok)throw Error(path);
  return r;
}
async function init(){
  const [py,engine,script,model]=await Promise.all([
    loadPyodide({indexURL:new URL('./runtime/',location.href).href}),
    resource('engine.zip').then(r=>r.arrayBuffer()),resource('cad.py?v=2').then(r=>r.text()),
    resource('project.py?v=1').then(r=>r.text())
  ]);
  py.unpackArchive(engine,'zip');
  py.FS.writeFile('project.py',model);
  py.runPython(script);
  return {py,preview:py.globals.get('preview')};
}
let ready;
onmessage=async({data:{id,params}})=>{
  try{
    ready??=init();
    const {py,preview}=await ready;
    const root='/draft-'+id;
    py.FS.mkdirTree(root+'/inputs');
    const {files=[],...options}=params;
    const names=[];
    for(const {file,path,active} of files){
      if(path.split('/').some(part=>!part||part==='.'||part==='..'||/[\\\0]/.test(part)))throw Error('path');
      const dest=root+'/inputs/'+path;
      py.FS.mkdirTree(dest.slice(0,dest.lastIndexOf('/')));
      py.FS.writeFile(dest,new Uint8Array(await file.arrayBuffer()));
      if(active)names.push(path);
    }
    postMessage({id,...JSON.parse(preview(JSON.stringify({...options,root,names})))});
  }catch{
    ready=null;postMessage({id,error:'作図エンジンを実行できませんでした。'});
  }
};
