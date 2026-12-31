/* 只加载项目的本机脚本。用内存中的元素和离线响应模拟 DOM 和 fetch，禁止真实请求。 */
'use strict';
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const states = JSON.parse(fs.readFileSync(0, 'utf8'));
const lastState = states.at(-1);
const nodes = new Map(), listeners = {}, sent = [];
const logs=[
  {id:2,at:4200,status:200,code:0,name:'cancel',method:'POST',action:'a2',receipt:'a2r1',ms:20,bytes:52,preview:'模拟退选成功',httpsReused:true,connectMs:0},
  {id:1,at:2300,status:200,code:0,name:'add',method:'POST',action:'a1',receipt:'a1r1',ms:23,bytes:64,preview:'模拟选课成功 <script>',httpsReused:false,connectMs:12.25}
];
function network(msg){
  if(msg.id)return logs.find(r=>r.id===msg.id);
  const items=logs.filter(r=>!msg.link||r.action===msg.link||r.receipt===msg.link)
    .filter(r=>!msg.q||r.name.includes(msg.q));
  return {items,matched:items.length,total:2,page:1,size:50};
}
const debug={enabled:false,count:0,version:0,items:[],file:'',writeError:''};
function debugApi(msg){
  if('enabled' in msg){
    debug.enabled=msg.enabled;
    debug.file='logs/2032-04-01.jsonl';
    if(debug.enabled)debug.items=[{at:'19:01:15.082',action:'add',kind:'end',info:'操作结束 · 23 ms',link:'a1'}];
  }
  if(msg.clear)debug.items=[];
  for(const item of msg.events||[])debug.items.unshift({...item,at:'19:01:15.099',info:item.name||item.source});
  debug.count=debug.items.length; debug.version++;
  return {...debug,items:msg.compact?undefined:debug.items.slice()};
}
function element(id) {
  if (!nodes.has(id)) nodes.set(id, {
    id, dataset:{}, classList:{toggle(){}}, value:'', scrollTop:0, clientWidth:900,
    innerHTML:'', replaceChildren(){this.innerHTML='';}, querySelector(){return null;},
    querySelectorAll(){return [];}, setAttribute(){}, removeAttribute(){}, toggleAttribute(){}, focus(){}
  });
  return nodes.get(id);
}
const ctx = vm.createContext({
  document:{body:element('body'),querySelector:element,querySelectorAll:()=>[],
    getElementById:()=>null, contains:()=>false, addEventListener(k,f){listeners[k]=f;}},
  innerWidth:1550,innerHeight:900,addEventListener(k,f){listeners['win-'+k]=f;},requestAnimationFrame(){},setInterval(){},
  setTimeout(){},clearTimeout(){},
  async fetch(url, init){
    assert.equal(url,'/api');
    const msg=JSON.parse(init.body);
    sent.push(msg);
    const data=msg.op==='state'?states.shift()??JSON.parse(JSON.stringify(lastState)):
      msg.op==='debug'?debugApi(msg):msg.op==='network'?network(msg):msg.op==='cached'?{}:msg.op==='remove'?{removed:msg.ids.length,unwatched:0}:null;
    return {ok:true,json:async()=>({ok:true,data})};
  }
});
const run = s => vm.runInContext(s,ctx);
const html=fs.readFileSync('htu_cli/webui/index.html','utf8');
for(const [,file] of html.matchAll(/<script defer src="\/([a-z]+\.js)">/g)){
  vm.runInContext(fs.readFileSync('htu_cli/webui/'+file,'utf8'),ctx,{filename:file});
}
const settle=()=>new Promise(resolve=>setImmediate(resolve));
// 只保留两列并颠倒位置，表头与行内容应同时变化，且各子页使用独立的设置。
function checkColumns(view,keys,row){
  assert.equal(run('columnView()'),view);
  assert.match(element('#bar').innerHTML,/列设置/);
  run(`{
    const page=columnView(), shown=${JSON.stringify(keys)}, rest=COLS0[page].order.filter(k=>!shown.includes(k));
    S.cols[page]={order:[...shown,...rest],hidden:rest};paint();
  }`);
  const html=element('#list').innerHTML;
  assert.ok(html.includes('data-columns="'+view+'"'));
  assert.deepEqual([...html.matchAll(/data-col="([^"]+)"/g)].map(m=>m[1]),keys);
  assert.match(html,row);
  run('delete S.cols[columnView()];paint()');
}
function click(a,params={}){
  const b={dataset:{a,...params},closest:()=>null,getAttribute:()=>null};
  listeners.click({target:{closest:()=>b},detail:1});
}
(async()=>{
  await settle();
  assert.match(element('#login').innerHTML,/离线体验/);
  assert.match(element('#login').innerHTML,/Cookie 登录/);
  assert.match(element('#login-debug').innerHTML,/开启 Debug/);
  assert.doesNotMatch(element('#login').innerHTML,/账号登录|value="account"|验证码|使用已保存的 Cookie/);
  run("S.saved=true;paint()");
  assert.match(element('#login').innerHTML,/使用已保存的 Cookie/);
  run("S.login.pick='session';A.loginNext();paint()");
  assert.match(element('#login').innerHTML,/id="l-s" type="password"/);
  click('debugToggle');await settle();run('paint()');
  assert.match(element('#login-debug').innerHTML,/关闭 Debug/);
  click('debugOpen');await settle();run('paint()');
  assert.match(element('#mask').innerHTML,/打开日志文件夹/);
  run('A.close()');click('debugToggle');await settle();run('paint()');
  assert.doesNotMatch(element('#login').innerHTML,/教务账号|教务密码|验证码/);
  run("A.loginB();S.login.pick='saved';A.loginNext();paint()");
  assert.match(element('#login').innerHTML,/删除记录/);
  assert.doesNotMatch(element('#login').innerHTML,/id="l-s"/);
  run("A.loginB();S.saved=false;paint()");
  click('loginNext');
  await settle();
  assert.equal(sent.find(x=>x.op==='login').mode,'demo');
  assert.ok(!('account' in sent.find(x=>x.op==='login')));
  assert.equal(run('S.screen'),'main');
  assert.equal(run('C.length'),64);
  assert.match(element('#mon').innerHTML,/后台日历/);
  const toolbar=element('#bar').innerHTML;
  run('S.pre={n:5,total:64,hold:false,running:true,failed:0};paint()');
  assert.equal(element('#calendar-count').textContent,'5 / 64');
  assert.equal(element('#bar').innerHTML,toolbar);
  assert.match(element('#bar').innerHTML,/刷新课程/);
  assert.doesNotMatch(element('#bar').innerHTML,/开始监控|一键监控|后台日历/);
  assert.match(element('#mon').innerHTML,/监控名单.*候选/s);
  assert.doesNotMatch(element('#mon').innerHTML,/开始监控|一键监控/);
  run("M.st='running';paint()");
  assert.doesNotMatch(element('#bar').innerHTML,/停止监控/);
  run("S.view='watch';paint()");
  assert.match(element('#list').innerHTML,/停止监控/);
  run("S.view='search'");
  run("M.st='idle';paint()");
  click('pane');run('paint()');
  assert.equal(element('#pane').hidden,true);
  click('pane');run('paint()');
  assert.equal(element('#pane').hidden,false);
  assert.doesNotMatch(element('#pane').innerHTML,/简介/);
  run("S.flt.cls='线上课';paint()");
  assert.ok(run("rowsOf('search').length>0 && rowsOf('search').every(i=>BY[i].online)"));
  assert.match(run("cell('title',{...C[0],online:true,title:'《大学》',cls:'博约经典'})"),/线上课 - 《大学》/);
  assert.equal(run("cell('cls',{...C[0],online:true,cls:'博约经典'})"),'<span>博约经典</span>');
  assert.equal(run("displayTitle({online:true,title:'《大学》精读[线上课程+线下指导]'})"),'线上课 - 《大学》精读');
  assert.equal(run("displayTitle({online:false,title:'线上传播学'})"),'线上传播学');
  run("S.flt.cls='';S.cols.search={order:[...COLS0.search.order],hidden:[]};paint()");
  assert.equal(run("layout('search').ks.length"),run("COLS0.search.order.length"));
  assert.ok(run("layout('search').width>900"));
  assert.ok(run("Object.values(COLS0).every(x=>!x.order.includes('intro')&&!x.order.includes('cal'))"));
  run("S.cols={};S.sel.search='T-301';applyCalendar('T-301',{status:'ok',segs:[],meetings:[{w:2,wd:2,ps:[9,10],topic:'模拟明细'}]});paint()");
  function doubleClick(){
    const target={closest:s=>s==='[data-a]'?null:{dataset:{id:'T-301'}}};
    for(const detail of [1,2])listeners.click({target,detail});
    run('paint()');
  }
  doubleClick();
  assert.match(element('#pane').innerHTML,/模拟明细/);
  doubleClick();
  assert.doesNotMatch(element('#pane').innerHTML,/模拟明细/);
  assert.match(element('#list').innerHTML,/class="star" aria-pressed="true"/);
  assert.match(element('#list').innerHTML,/class="star" aria-pressed="false"/);
  assert.doesNotMatch(element('#list').innerHTML,/class="kl"/);
  for(const w of [1550,1093,880,540]){
    ctx.innerWidth=w;
    for(const v of ['search','cand','mine','watch','rec']){
      run("S.view='"+v+"';paint()");
      assert.ok(element('#list').innerHTML.length>0);
      assert.doesNotMatch(element('#bar').innerHTML,/开始监控|一键监控|后台日历/);
      if(v==='cand')assert.match(element('#bar').innerHTML,/一键选课/);
      if(v==='watch')assert.match(element('#list').innerHTML,/一键监控/);
    }
  }
  ctx.innerWidth=1550;
  run("S.view='search';paint()");
  for(const cmd of ['A.cols()',"A.watchOne({id:'T-301'})",'A.calProgress()',"A.enroll({id:'T-301'})","A.withdraw({id:'T-303'})",
                    "S.view='cand';A.batch()",'A.ctx()','A.out()']){
    run(cmd+';paint()');
    assert.match(element('#mask').innerHTML,/role="dialog"/);
    run('A.close();paint()');
  }
  run("S.view='search';paint()");
  listeners.keydown({key:'Enter',preventDefault(){},target:{id:'q',value:'星港',closest:()=>null}});
  await settle();
  run('paint()');
  assert.equal(sent.find(x=>x.op==='query').q,'星港');
  assert.equal(run("rowsOf('search').length"),2);
  click('refresh');
  await settle();
  const q=sent.filter(x=>x.op==='query').at(-1);
  assert.equal(q.refresh,true);
  assert.equal(q.q,'星港');
  assert.ok(!sent.some(x=>x.op==='doc'&&x.kind==='desc'));
  click('star',{id:'T-305'});
  await settle();
  assert.equal(sent.find(x=>x.op==='candidate').id,'T-305');
  for(const scope of ['watch','cand']){
    run("go('"+scope+"');paint()");
    if(scope==='watch')checkColumns('watch',['watch','title'],/data-a="sw".*?class="nm"/s);
    assert.match(element('#bar').innerHTML,/多选/);
    assert.doesNotMatch(element('#list').innerHTML,/role="checkbox"/);
    assert.doesNotMatch(element('#list').innerHTML,/class="kl"/);
    click('manage');run('paint()');
    assert.equal(run('S.marked.size'),0);
    assert.match(element('#bar').innerHTML,/反选/);
    assert.match(element('#list').innerHTML,/全选当前分组/);
    const n=run('rowsOf(S.view).length');
    click('markAll');
    assert.equal(run('S.marked.size'),n);
    run('paint()');
    assert.match(element('#pane').innerHTML,/已勾选/);
    assert.match(element('#pane').innerHTML,/T-301/);
    assert.doesNotMatch(element('#list').innerHTML,/data-a="sw"/);
    assert.doesNotMatch(element('#pane').innerHTML,/data-a="enroll"/);
    click('mark',{id:'T-301'});
    click('invert');
    assert.equal(run('S.marked.size'),1);
    click('markNone');
    assert.equal(run('S.marked.size'),0);
    click('mark',{id:'T-301'});click('removeAsk');run('paint()');
    if(scope==='cand')assert.ok(run("picks().every(i=>i==='T-301')"));
    assert.match(element('#mask').innerHTML,/不会退课/);
    click('removeGo');await settle();
    const action=sent.filter(x=>x.op==='remove').at(-1);
    assert.equal(action.scope,scope);
    assert.deepEqual(action.ids,['T-301']);
  }
  run("S.view='cand';S.scope='watch';paint();A.manage();A.markAll()");
  assert.equal(run("S.manage"),"watch");
  assert.equal(run('S.marked.size'),run('S.watch.length'));
  run('A.manage()');
  // 人数变化不影响前端已展示的日历，排课变化要清除该教学班旧日历。
  run("applyCalendar('T-301',{status:'ok',segs:[],meetings:[],partial:''})");
  run("setCourses(C.map(c=>({...c,e:1})))");
  assert.equal(run("S.doc.cal['T-301']"),'ok');
  run("setCourses(C.map(c=>({...c,schedule:'1~2周 星期一 第01,02节'})))");
  assert.equal(run("S.doc.cal['T-301']"),undefined);
  run(`S.net={version:4,count:2};S.receipts=[
    {key:'a2r1',id:'T-301',at:4210,title:'示例课',drop:true,o:'withdrawn',m:'退选完成'},
    {key:'a1r1',id:'T-301',at:2310,title:'示例课',drop:false,o:'accepted',m:'选课完成'}];
    S.acts=[{key:'a1',at:2280,text:'选课',st:'done'},{key:'a3',at:5000,text:'本地读取',st:'done'}];
    go('rec');`);
  await settle();run("paint()");
  assert.match(element('#bar').innerHTML,/网络日志详情/);
  checkColumns('rec',['reply','title'],/>退选完成<\/span><b class="el">示例课<\/b>/);
  assert.match(element('#pane').innerHTML,/模拟退选成功/);
  click('netRow',{id:'a1r1'});await settle();run('paint()');
  assert.match(element('#pane').innerHTML,/模拟选课成功 &lt;script&gt;/);
  assert.doesNotMatch(element('#pane').innerHTML,/模拟退选成功/);
  click('rtab',{v:'log'});await settle();run('paint()');
  checkColumns('log',['kind','request'],/>只读<\/span><span class="el">选课<\/span>/);
  assert.match(element('#pane').innerHTML,/POST add/);
  click('netRow',{id:'a3'});await settle();run('paint()');
  assert.match(element('#pane').innerHTML,/没有单独发起/);
  click('rtab',{v:'net'});await settle();run('paint()');
  checkColumns('net',['http','verb'],/>200<\/span><span class="verb">POST<\/span>/);
  assert.match(element('#list').innerHTML,/cancel/);
  assert.match(element('#list').innerHTML,/add/);
  click('netSelect',{id:'1'});await settle();
  for(const [v,label] of [['request','请求头'],['response','响应预览'],['timing','总用时']]){
    click('netPart',{v});run('paint()');
    assert.ok(element('#pane').innerHTML.includes(label));
  }
  assert.match(element('#pane').innerHTML,/HTTPS 连接<\/dt><dd>新建<\/dd><dt>连接准备<\/dt><dd>12\.25 ms<\/dd>/);
  click('netSelect',{id:'2'});await settle();run('paint()');
  assert.match(element('#pane').innerHTML,/HTTPS 连接<\/dt><dd>复用<\/dd><dt>连接准备<\/dt><dd>0 ms<\/dd>/);
  delete logs[0].httpsReused;delete logs[0].connectMs;
  click('netSelect',{id:'2'});await settle();run('paint()');
  assert.match(element('#pane').innerHTML,/HTTPS 连接<\/dt><dd>未知<\/dd><dt>连接准备<\/dt><dd>—<\/dd>/);
  run("Traffic.filter('q','cancel')");await settle();run('paint()');
  assert.doesNotMatch(element('#list').innerHTML,/>add</);
  assert.ok(!sent.some(x=>['add','drop','start','batch'].includes(x.op)));
  // 调试开关可独立于网络记录运行，错误文本与 URL 不能上传。
  assert.match(element('#bar').innerHTML,/开启 Debug/);
  click('debugToggle');await settle();run('paint()');
  assert.match(element('#bar').innerHTML,/关闭 Debug/);
  listeners['win-error']({filename:'http://localhost/ui.js?private-content',lineno:19,colno:2,
    error:new TypeError('private-content')});
  run('Diagnostics.flush()');await settle();
  const events=sent.filter(x=>x.op==='debug'&&x.events).at(-1);
  assert.doesNotMatch(JSON.stringify(events),/private-content/);
  assert.equal(events.events[0].line,19);
  assert.equal(events.events[0].source,'ui.js');
  click('debugOpen');await settle();run('paint()');
  assert.ok(element('#mask').innerHTML.includes('logs/2032-04-01.jsonl'));
  assert.match(element('#mask').innerHTML,/清空页面记录/);
  click('debugFolder');await settle();
  assert.ok(sent.some(msg=>msg.op==='openLogs'&&!msg.path));
  run("Diagnostics.sync({..."+JSON.stringify(debug)+",writeError:'日志写入失败'});paint()");
  assert.match(element('#mask').innerHTML,/日志写入失败/);
  assert.match(element('#bar').innerHTML,/日志写入异常/);
  assert.match(element('#mask').innerHTML,/网络详情/);
  click('debugFilter',{v:'errors'});run('paint()');
  assert.match(element('#mask').innerHTML,/TypeError/);
  assert.doesNotMatch(element('#mask').innerHTML,/操作结束/);
  click('debugFilter',{v:'all'});click('debugToggle');await settle();run('paint()');
  assert.match(element('#mask').innerHTML,/已停止记录/);
  assert.match(element('#mask').innerHTML,/操作结束/);
  click('debugLink',{id:'a1'});await settle();run('paint()');
  assert.equal(run("S.rtab"),'log');
  assert.match(element('#pane').innerHTML,/POST add/);
  click('debugOpen');await settle();click('debugClear');await settle();run('paint()');
  assert.match(element('#mask').innerHTML,/暂无记录/);
  run("A.close();S.view='search';S.cols={};A.cols();paint()");
  assert.match(element('#mask').innerHTML,/data-card="title"/);
  assert.doesNotMatch(element('#mask').innerHTML,/cMove|最前|最后/);
  run("A.close();ColumnUI.open('search',{x:100,y:100});paint()");
  assert.match(element('#mask').innerHTML,/col-menu/);
  assert.doesNotMatch(element('#mask').innerHTML,/data-card|col-grip|恢复默认|保存/);
  run("CH.chide({value:'t',checked:false});CH.chide({value:'num',checked:false});A.close()");
  await settle();
  const prefs=sent.filter(x=>x.op==='prefs');
  assert.equal(prefs.length,2);
  assert.ok(!prefs[0].prefs.cols.search.hidden.includes('num'));
  assert.ok(prefs[1].prefs.cols.search.hidden.includes('num'));
  run("S.dlg={k:'withdraw',id:'T-303'};paint()");
  assert.match(element('#mask').innerHTML,/同时删除本课程候选和监控名单/);
  assert.doesNotMatch(element('#mask').innerHTML,/data-c="removeOnDrop" checked/);
  run("CH.removeOnDrop({checked:true});A.close();S.dlg={k:'withdraw',id:'T-303'};paint()");
  assert.match(element('#mask').innerHTML,/data-c="removeOnDrop" checked/);
  await settle();
  assert.equal(sent.filter(x=>x.op==='prefs').at(-1).prefs.removeOnDrop,true);
  run("A.close()");
  run("S.cols.search={order:[...COLS0.search.order],hidden:['t']}");
  assert.equal(run("ColumnUI.reordered('search',layout('search').ks.reverse())[1]"),'t');
  // 空选不启动。正常模式按名单，多选仅按已勾选项，跳过已选或结果待核对的课程。
  run("S.view='watch';S.watch=['T-301','T-302','T-303'];S.personal={'T-303':'enrolled'};S.ctx.mode='normal';S.manage='watch';S.marked.clear();A.watchNow()");
  assert.ok(!sent.some(x=>x.op==='start'));
  run("S.manage=null;S.personal['T-302']='needsReview'");
  assert.equal(run("watchPlan().ids.join()"),'T-301');
  // 人数快照已满或未知都不影响自动选课。单门确认框与名单使用同一份模式说明。
  run("S.personal={};S.cnt['T-301']={e:5,c:5};S.cnt['T-302']={e:null,c:null};S.wset={mode:'auto',iv:30};A.watchOne({id:'T-301'});paint()");
  for(const target of ['#pane','#mask']){
    assert.match(element(target).innerHTML,/逐门直接提交.*非选课时间.*下一轮/);
    assert.match(element(target).innerHTML,/只查询人数，不提交/);
  }
  assert.match(element('#list').innerHTML,/人数仅为快照/);
  assert.equal(run("watchPlan().ids.join()"),'T-301,T-302,T-303');
  const beforeStart=sent.length;
  run("A.close();S.manage='watch';S.marked.add('T-302');A.watchNow()");
  await settle();
  assert.deepEqual(sent.filter(x=>x.op==='start').map(x=>x.ids),[['T-302']]);
  const start=sent.find(x=>x.op==='start');
  assert.equal(start.mode,'auto');
  assert.equal(start.interval,30);
  assert.ok(!sent.slice(beforeStart).some(x=>['query','mine','add'].includes(x.op)));
  // 回执展示本次拒绝，监控行独立展示仍在等待的状态，不把选课轮数算作查询次数。
  run(`S.manage=null;S.watch=['T-301','T-302'];S.personal={'T-301':'enrolled'};
       M={...freshMonitor(),st:'running',mode:'auto',q:2,sub:3,iv:30,
          tg:[{id:'T-301',st:'done',note:'已选上'},{id:'T-302',st:'active',note:'非选课时间，等下一轮'}]};paint()`);
  assert.match(element('#list').innerHTML,/剩余.*1 门.*轮次.*2 轮.*提交.*3 次/);
  assert.match(element('#list').innerHTML,/已选上.*监控中.*非选课时间，等下一轮/s);
  assert.doesNotMatch(element('#list').innerHTML,/后查询下一轮/);
  run("M.fly='query';paint()");
  assert.doesNotMatch(element('#mon').innerHTML,/正在查询名额/);
  run("M.fly='submit';M.flyId='T-302';paint()");
  assert.match(element('#mon').innerHTML,/已提交 T-302，等待回执/);
  run("M.mode='notify';M.fly='query';M.flyId=null;paint()");
  assert.match(element('#mon').innerHTML,/正在查询名额/);
  assert.match(element('#list').innerHTML,/仅提醒 · 不提交/);
  run("M=freshMonitor();S.ctx.mode='weight';paint()");
  assert.equal(run("watchPlan().mode"),'notify');
  assert.match(element('#pane').innerHTML,/value="auto" disabled/);
  run("S.view='rec';S.rtab='rec';S.receipts=[{key:'a1r1',at:2300,id:'T-302',title:'模拟课',o:'declined',m:'当前非选课时间'}];paint()");
  assert.match(element('#list').innerHTML,/未选上.*当前非选课时间/);
  console.log('ok');
})().catch(e=>{console.error(e);process.exitCode=1;});
