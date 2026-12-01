const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const os=require('node:os');
const path=require('node:path');
const crypto=require('node:crypto');
const vm=require('node:vm');

test('film plans remain separated by local input and recover old results',()=>{
  const ROOT=fs.mkdtempSync(path.join(os.tmpdir(),'film-plans-'));
  try{
    fs.mkdirSync(path.join(ROOT,'output','film_inputs'),{recursive:true});
    const code=fs.readFileSync(path.join(__dirname,'../webjs/server.js'),'utf8');
    const start=code.indexOf('const filmPlanDir=');
    const end=code.indexOf('\nfunction filmPlanLibrary(){',start);
    assert.ok(start>=0&&end>start);
    // Library is the last helper before the rest of the server; extract its
    // complete function by the exact final return.
    const marker="return [...plans.values()].filter(p=>!p.source.input_id||fs.existsSync(path.join(ROOT,'output','film_inputs',p.source.input_id)));";
    const finish=code.indexOf(marker,end)+marker.length;
    const context={ROOT,fs,path,crypto,URL};
    vm.runInNewContext(code.slice(start,code.indexOf('\n}',finish)+2)+'\nthis.api={saveFilmPlan,filmPlanLibrary};',context);
    const first='a'.repeat(24)+'.mp4',second='b'.repeat(24)+'.mp4';
    for(const id of [first,second])fs.writeFileSync(path.join(ROOT,'output','film_inputs',id),'test');
    const result={ok:true,input_id:first,highlights:[{start:1,end:30}]};
    context.api.saveFilmPlan({input_id:first,count:12,source_label:'Episode 1'},result);
    fs.writeFileSync(path.join(ROOT,'output','.film_highlights_123.json'),JSON.stringify({...result,input_id:second}));
    const items=context.api.filmPlanLibrary();
    assert.equal(items.length,2);
    assert.equal(items.find(x=>x.source.input_id===first).settings.count,12);
    assert.equal(items.find(x=>x.source.input_id===second).settings,null);
  }finally{fs.rmSync(ROOT,{recursive:true,force:true});}
});
