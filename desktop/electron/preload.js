'use strict';
const {ipcRenderer}=require('electron');
window.addEventListener('DOMContentLoaded',()=>{
  if(location.protocol==='file:'&&location.pathname.endsWith('/loading.html')){
    ipcRenderer.on('desktop:progress',(_e,msg)=>{const el=document.getElementById('startupStage');if(el)el.textContent=String(msg)});
    ipcRenderer.on('desktop:failed',()=>{document.getElementById('startupRetry').hidden=false});
    document.getElementById('startupRetry').onclick=()=>ipcRenderer.invoke('desktop:retry');
    document.getElementById('startupLog').onclick=()=>ipcRenderer.invoke('desktop:log');
    return;
  }
  if(location.origin!=='http://127.0.0.1:3000')return;
  const btn=document.createElement('button');
  btn.type='button';btn.textContent='⟳ Обновить приложение';btn.title='Загрузить изменения из GitHub (Ctrl+Shift+U)';
  btn.style.cssText='position:fixed;bottom:14px;left:14px;z-index:2147483646;padding:10px 16px;border:1px solid #e49b62;border-radius:8px;background:#30221d;color:#ffe1c6;font:600 13px Segoe UI,sans-serif;cursor:pointer;box-shadow:0 3px 12px #0006';
  btn.addEventListener('click',async()=>{if(btn.disabled)return;btn.disabled=true;try{await ipcRenderer.invoke('desktop:update')}finally{btn.disabled=false}});
  document.body.appendChild(btn);
});
