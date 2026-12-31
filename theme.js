'use strict';
(()=>{
  const key='Wing_Data_Generator_As_DXF.theme';
  const root=document.documentElement;
  const os=matchMedia('(prefers-color-scheme: dark)');
  let manual=false;
  function render(value){
    manual=value==='light'||value==='dark';
    root.dataset.theme=manual?value:(os.matches?'dark':'light');
    for(const choice of document.querySelectorAll('.themes input'))
      choice.checked=choice.value===root.dataset.theme;
  }
  function restore(){
    try{render(localStorage.getItem(key))}catch{render(null)}
  }
  restore();
  document.addEventListener('DOMContentLoaded',()=>{
    const group=document.querySelector('.themes');
    render(manual?root.dataset.theme:null);
    group.addEventListener('change',e=>{
      render(e.target.value);
      try{localStorage.setItem(key,root.dataset.theme)}catch{}
    });
  });
  os.addEventListener('change',()=>{if(!manual)render(null)});
  window.addEventListener('storage',e=>{if(e.key===key||e.key===null)restore()});
})();
