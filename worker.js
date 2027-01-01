importScripts('./runtime/pyodide.js');
async function resource(url) {
  const res = await fetch(url);
  if (!res.ok) throw Error('読込失敗');
  return res;
}
onmessage = async ({data: {files=[],settings,validate=false,edit=false,candidate}}) => {
  try {
    const [py, bundle, script, project] = await Promise.all([
      loadPyodide({indexURL:new URL('./runtime/',self.location.href).href}),
      resource('./engine.zip').then(r=>r.arrayBuffer()),
      resource('./convert.py?v=5').then(r=>r.text()),resource('./project.py?v=1').then(r=>r.text())
    ]);
    py.unpackArchive(bundle, 'zip');
    py.FS.writeFile('project.py',project);
    py.FS.mkdir('/inputs');
    py.globals.set('candidate_text',candidate?.text||'');
    py.globals.set('validate_only', validate);
    py.globals.set('edit', edit);
    py.globals.set('original_text',candidate?.raw||'');
    py.globals.set('default_text', settings?.text ?? '');
    const chosen = [];
    for(const {file,path,active} of files) {
      if(path.split('/').some(part=>!part || part==='.' || part==='..' || /[\\\0]/.test(part))) throw Error('Invalid path');
      const target='/inputs/'+path;
      py.FS.mkdirTree(target.slice(0,target.lastIndexOf('/')));
      py.FS.writeFile(target,new Uint8Array(await file.arrayBuffer()));
      if(active) chosen.push(path);
    }
    if(!validate) postMessage({progress:'図面を生成し、単位と輪郭を検査しています…'});
    py.globals.set('selection',JSON.stringify(chosen));
    const result=JSON.parse(py.runPython(script));
    if(!validate && !result.error) result.zip=py.runPython('archive').toJs();
    postMessage(result);
  } catch(e) {
    console.error(e);
    postMessage({error:'実行環境または変換処理でエラーが発生しました。ページを再読み込みし、入力を確認してください。'});
  }
};
