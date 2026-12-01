'use strict';
const {app,BrowserWindow,Menu,dialog,shell,ipcMain}=require('electron');
const {spawn}=require('node:child_process');
const fs=require('node:fs');
const path=require('node:path');
const http=require('node:http');

const origin='http://127.0.0.1:3000';
const stateDir=path.join(process.env.LOCALAPPDATA||app.getPath('userData'),'AutoClipperDesktop');
app.setName('Auto-Clipper Studio');
app.setAppUserModelId('com.autoclipper.studio');
let win=null, preparing=false, quitting=false, child=null, ready=false;
const startupLog=path.join(stateDir,'desktop-startup.log');
function progress(message){
  const msg=String(message).slice(0,400);
  try{fs.mkdirSync(stateDir,{recursive:true});fs.appendFileSync(startupLog,new Date().toISOString()+' '+msg+'\n')}catch{}
  if(win&&!win.isDestroyed())win.webContents.send('desktop:progress',msg);
}
const pause=ms=>new Promise(r=>setTimeout(r,ms));
function status(){
  return new Promise(resolve=>{
    let token;
    try{token=JSON.parse(fs.readFileSync(path.join(stateDir,'session.json'),'utf8').replace(/^\uFEFF/,'' )).token;}catch{return resolve(null);}
    if(typeof token!=='string'||!token)return resolve(null);
    const req=http.get(origin+'/api/desktop/status',{headers:{'X-Auto-Clipper-Desktop':token}},res=>{
      let body='';
      res.on('data',data=>{body+=data;if(body.length>10000)req.destroy()});
      res.on('end',()=>{try{const v=JSON.parse(body);resolve(res.statusCode===200&&v.ok?v:null)}catch{resolve(null)}});
    });
    req.on('error',()=>resolve(null));req.setTimeout(3000,()=>req.destroy());
  });
}
function local(url){
  try{return new URL(url).origin===origin;}catch{return false;}
}
function bootstrap(mode){
  return new Promise((resolve,reject)=>{
    const ps=path.join(process.env.SystemRoot||'C:\\Windows','System32','WindowsPowerShell','v1.0','powershell.exe');
    const script=app.isPackaged?path.join(process.resourcesPath,'bootstrap.ps1'):path.join(__dirname,'bootstrap.ps1');
    const proc=spawn(ps,['-NoLogo','-NoProfile','-STA','-ExecutionPolicy','Bypass','-File',script,'-Mode',mode,...(mode==='Update'?['-ConfirmedUpdate']:[])],
      {windowsHide:true,stdio:['ignore','pipe','pipe']});
    child=proc;
    let tail='',pending='',settled=false,lastActivity=Date.now();
    const started=Date.now();
    function finish(error){
      if(settled)return;
      settled=true;clearInterval(watchdog);
      if(child===proc)child=null;
      proc.stdout.destroy();proc.stderr.destroy();
      error?reject(error):resolve();
    }
    const watchdog=setInterval(()=>{
      if(Date.now()-lastActivity>180000||Date.now()-started>1800000){
        progress('Запуск не завершился: превышено время ожидания.');
        // Do not kill Node, Python, FFmpeg or an unrelated server tree.
        proc.kill();
        finish(new Error('Превышено время ожидания запуска. Проверь desktop-startup.log и повтори запуск. Незавершённые дочерние операции могут ещё выполняться.'));
      }
    },1000);
    for(const stream of [proc.stdout,proc.stderr])stream.on('data',b=>{
      lastActivity=Date.now();
      const chunk=b.toString();tail=(tail+chunk).slice(-6000);
      if(stream===proc.stdout){
        pending+=chunk;
        const lines=pending.split(/\r?\n/);pending=lines.pop().slice(-1000);
        for(const line of lines)if(line.startsWith('[desktop] '))progress(line.slice(10));
      }
    });
    proc.once('error',finish);
    // 'close' can wait indefinitely for inherited stdio handles; the
    // bootstrap's process exit plus a separate HTTP readiness check is enough.
    proc.once('exit',code=>finish(code===0?null:new Error(tail.trim()||'PowerShell exit '+code)));
  });
}
async function prepare(mode){
  if(preparing)return;
  preparing=true;
  const oldReady=ready;
  try{
    if(mode==='Update'){
      const st=await status();
      if(st?.busy){await dialog.showMessageBox(win,{type:'info',message:'Дождись завершения текущего рендера или анализа.'});return;}
      const answer=await dialog.showMessageBox(win,{type:'question',buttons:['Обновить','Отмена'],defaultId:1,cancelId:1,
        message:'Обновить Auto-Clipper из GitHub?',detail:'Заверши также всю очередь и загрузку файлов. Настройки и исходники сохраняются.'});
      if(answer.response!==0)return;
    }
    ready=false;
    await win.loadFile(path.join(__dirname,'loading.html'));
    progress('Проверка локального проекта...');
    await bootstrap(mode);
    progress('Проверка доступности движка...');
    const st=await status();
    if(!st)throw new Error('Local Auto-Clipper server is not ready.');
    await win.webContents.session.clearCache();
    await win.loadURL(origin+'/film.html');
    ready=true;
  }catch(e){
    await dialog.showMessageBox(win,{type:'error',title:'Auto-Clipper',message:'Не удалось запустить или обновить приложение.',detail:String(e.message).slice(-6000)});
    if(await status()){await win.loadURL(origin+'/film.html');ready=true;}
    else{progress('Запуск не завершён. Нажми «Повторить запуск» или открой журнал.');win.webContents.send('desktop:failed');}
  }finally{preparing=false;}
}
function makeWindow(){
  win=new BrowserWindow({width:1550,height:950,minWidth:920,minHeight:620,backgroundColor:'#19171b',title:'Auto-Clipper Studio',
    icon:path.join(__dirname,'icon.png'),webPreferences:{preload:path.join(__dirname,'preload.js'),nodeIntegration:false,contextIsolation:true,sandbox:true,webSecurity:true,webviewTag:false,allowRunningInsecureContent:false}});
  const wc=win.webContents;
  win.setAutoHideMenuBar(false);
  win.setMenuBarVisibility(true);
  wc.on('will-navigate',(e,url)=>{if(!local(url))e.preventDefault()});
  wc.on('will-redirect',(e,url)=>{if(!local(url))e.preventDefault()});
  wc.setWindowOpenHandler(({url})=>{
    if(local(url)){win.loadURL(url).catch(()=>{});}
    else if(/^https?:\/\//i.test(url)){dialog.showMessageBox(win,{type:'question',buttons:['Открыть ссылку','Отмена'],cancelId:1,message:'Открыть внешний сайт в системном браузере?',detail:url.slice(0,300)}).then(r=>{if(r.response===0)shell.openExternal(url)});}
    return {action:'deny'};
  });
  wc.session.setPermissionRequestHandler((_contents,_permission,callback)=>callback(false));
  wc.session.setPermissionCheckHandler(()=>false);
  win.on('close',async e=>{
    if(quitting)return;
    e.preventDefault();
    if(preparing){dialog.showMessageBox(win,{type:'info',message:'Сейчас выполняется запуск или обновление.'});return;}
    const st=await status();
    if(st?.busy){await dialog.showMessageBox(win,{type:'info',message:'Идёт обработка. Оставь приложение открытым до завершения очереди.'});return;}
    const r=await dialog.showMessageBox(win,{type:'question',buttons:['Закрыть','Отмена'],cancelId:1,
      message:'Закрыть Auto-Clipper?',detail:'Перед закрытием убедись, что вся очередь завершена. Локальный сервер останется запущенным.'});
    if(r.response===0){quitting=true;win.close();}
  });
  win.on('closed',()=>{win=null});
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    {label:'Auto-Clipper',submenu:[
      {label:'Обновить из GitHub',accelerator:'Ctrl+Shift+U',click:()=>prepare('Update')},
      {label:'Повторить запуск',click:()=>prepare('Launch')},
      {label:'Открыть папку проекта',click:async()=>{
        try{const state=JSON.parse(fs.readFileSync(path.join(stateDir,'settings.json'),'utf8').replace(/^\uFEFF/,''));if(typeof state.root==='string')await shell.openPath(state.root)}catch{dialog.showMessageBox(win,{message:'Папка проекта ещё не выбрана.'})}
      }},
      {type:'separator'},{label:'Выход',click:()=>win.close()}
    ]},
    {label:'Вид',submenu:[{role:'resetZoom',label:'Обычный размер'},{role:'zoomIn',label:'Увеличить'},{role:'zoomOut',label:'Уменьшить'},{role:'togglefullscreen',label:'Полный экран'}]}
  ]));
  prepare('Launch');
}
function trustedLoading(event){
  return !!win&&event.sender===win.webContents&&event.senderFrame===win.webContents.mainFrame&&event.senderFrame.url.startsWith('file:')&&event.senderFrame.url.endsWith('/loading.html');
}
ipcMain.handle('desktop:retry',async event=>{if(trustedLoading(event)&&!preparing)await prepare('Launch')});
ipcMain.handle('desktop:log',async event=>{if(trustedLoading(event))await shell.openPath(startupLog)});
ipcMain.handle('desktop:update',async event=>{
  if(!win||event.sender!==win.webContents||event.senderFrame!==win.webContents.mainFrame||!local(event.senderFrame.url))return;
  await prepare('Update');
});
if(!app.requestSingleInstanceLock()){app.quit();}
else{
  app.on('second-instance',()=>{if(win){if(win.isMinimized())win.restore();win.focus()}});
  app.whenReady().then(makeWindow);
  app.on('window-all-closed',()=>app.quit());
}
