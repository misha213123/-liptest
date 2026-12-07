const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const {rankingPage}=require('../webjs/film_rank_page');

test('rank page is isolated and retains Film Studio controls',()=>{
  const original=fs.readFileSync(path.join(__dirname,'../webjs/public/film.html'),'utf8');
  const rank=rankingPage(original);
  assert.equal(rankingPage(original.replace(/\r?\n/g,'\r\n')),rank);
  assert.equal(fs.readFileSync(path.join(__dirname,'../webjs/public/film-rank.html'),'utf8').replace(/\r\n?/g,'\n'),rank);
  assert.match(original,/href="\/film-rank\.html" class="button"/);
  assert.match(rank,/href="\/film\.html" class="button secondary"/);
  assert.match(rank,/TOP Moments Studio/);
  assert.match(rank,/id="rankTitles"/);
  assert.match(rank,/id="rankCombine"/);
  assert.match(rank,/id="rankBatch"/);
  assert.match(rank,/id="rankTotal"/);
  assert.match(rank,/id="rankMats" type="checkbox" checked/);
  assert.match(rank,/rank_total_seconds:Number/);
  assert.match(rank,/id="rankPreviewCount"/);
  assert.match(rank,/id="rankPreviewPlace"/);
  assert.match(rank,/<option value="10">10 мом\.<\/option>/);
  assert.ok(rank.indexOf('id="preview" class="preview"') < rank.indexOf('<div class="preview-compare-controls">'));
  assert.match(rank,/rankStudioVisualPresetsV1/);
  assert.doesNotMatch(rank,/filmStudioVisualPresetsV1/);
  assert.match(rank,/rankComedyPlanUIV1/);
  assert.match(rank,/\/api\/film\/plans\?rank=1/);
  assert.match(rank,/rank_layout:true/);
  assert.match(rank,/id="captionPosition"[^>]+value="35"/);
  for(const id of ['video2xEnabled','vividEnabled','faceBeautyEnabled','captionFont','fps','exportBitrate','renderSpeed','captions'])
    assert.ok(rank.includes('id="'+id+'"'),id);
  for(const x of rank.matchAll(/<script>([\s\S]*?)<\/script>/g))new vm.Script(x[1]);
  assert.doesNotMatch(original,/rankTitles|rankStudioVisualPresetsV1/);
});

test('TOP rank labels are one word for cached and manual titles',()=>{
  const rank=rankingPage(fs.readFileSync(path.join(__dirname,'../webjs/public/film.html'),'utf8'));
  const start=rank.indexOf('function rankOneWord('),end=rank.indexOf('function rankPreviewOptions(');
  const scope={ $:id=>({value:({rankTitles:'',rankDirection:'down',highlightCount:'2',rankPosition:'2',exportTitle:''})[id]}),selectedHighlight:null };
  const labels=vm.runInNewContext(rank.slice(start,end)+'\n({rankOneWord,rankOptions})',scope);
  assert.equal(labels.rankOneWord('Золотой парашют'),'Парашют');
  assert.equal(labels.rankOneWord('Дупло большое',true),'Дупло');
  assert.equal(labels.rankOneWord(''),'');
  assert.equal(labels.rankOptions([{title:'Золотой парашют'},{title:'Новый директор'}],true).rank_titles.join(','),'Директор,Парашют');
});
