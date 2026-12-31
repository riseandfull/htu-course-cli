'use strict';

/* 页面只保存视图状态。刷新或另开页面时从同一个终端取回快照。 */
const key = $('meta[name="page-key"]').content;
let epoch = -1, seq = 0, version = -1, pollId = 0, applied = 0;
let foreground = false, initialized = false, disconnected = false;
const docsBusy = new Set();
let docGeneration = 0;

function resetPage(){
  if(typeof ColumnUI!=='undefined')ColumnUI.cancel();
  if(typeof Diagnostics!=='undefined')Diagnostics.reset();
  M = freshMonitor();
  WEEKS = 18;
  C = []; BY = Object.create(null);
  S = {
    screen:'login', mode:'offline', removeOnDrop:false, saved:false, login:{m:'offline', st:'form', msg:''},
    sc:'ok', ctx:{}, view:'search', cand:[], watch:[], personal:{}, synced:false,
    mine:{items:[],at:0,loading:false}, cnt:{}, list:{ids:[],q:'',src:'none'}, req:null,
    lerr:null, size:150, all:0, flt:{t:'',cls:'',wd:'',free:false}, theme:'sage',
    collapsed:false, manage:null, marked:new Set(), rtab:'rec', week:3, cmpId:null, calAll:false, wset:{mode:'auto',iv:5},
    sort:null, scope:'all',res:'all',sel:{},cols:{},over:false,doc:{cal:{}},
    acts:[], net:null, receipts:[], batch:null,dlg:null,toast:null,pre:{n:0,total:0,hold:false},
    timeouts:{connect:8,read:60,config:60,add:300}, qv:''
  };
  docsBusy.clear(); docGeneration++;
  if(typeof Traffic!=='undefined')Traffic.reset();
  for(const id of ['#login','#side','#pane','#list','#bar','#mon','#mask','#toast','#demo','#note','#filters']){
    const el=$(id);
    el.replaceChildren(); el._h=null;
  }
}

function linkError(offline){
  disconnected = offline;
  const banner=$('#connection');
  banner.hidden=!offline;
  banner.className=offline?'block':'';
  banner.textContent=offline?'本地服务已断开。请查看终端，重新启动后刷新本页。已发送的请求请先核对，勿重复提交。':'';
}

async function api(op, params={}){
  const body=JSON.stringify({op,epoch,seq,...params});
  let res;
  try {
    res=await fetch('/api',{method:'POST',body,credentials:'omit',cache:'no-store',
      keepalive:op==='debug'&&!!params.events,
      headers:{'Content-Type':'application/json','X-Page-Key':key}});
  }catch{linkError(true);throw new Error('本地服务连接中断');}
  if(res.status===403){linkError(true);throw new Error('请重新打开终端显示的地址');}
  if(!res.ok)throw new Error('本地请求未完成，请刷新状态');
  const message=await res.json();
  if(!message.ok) throw new Error(message.message);
  return message.data;
}

// 人数变动不影响日历。刷新时按教学班和上课安排区分新旧排课。
const calendarKey = c=>c && JSON.stringify([c.id,c.title,c.sid,c.sec,c.schedule].map(v=>String(v??'').replace(/\s+/g,'')));
function setCourses(courses){
  const prev=BY;
  C=courses;
  BY=Object.fromEntries(C.map(c=>[c.id,c]));
  S.cnt=Object.create(null);
  for(const c of C){
    S.cnt[c.id]={e:c.e,c:c.c};
    const old=prev[c.id];
    if(calendarKey(old)===calendarKey(c)){
      if(old.calendar) Object.assign(c,old.calendar,{calendar:old.calendar});
    }else delete S.doc.cal[c.id];
    for(const s of c.segs)WEEKS=Math.max(WEEKS,...s.weeks);
  }
  if(S.dlg?.id && !BY[S.dlg.id])S.dlg=null;
  if(S.manage){
    const visible=new Set(rowsOf(S.view));
    for(const id of S.marked) if(!visible.has(id)) S.marked.delete(id);
  }
}

async function refresh(){
  const tick=++pollId, prefAtStart=prefVersion;
  const r=await api('state',{since:version});
  if(tick<applied)return;
  applied=tick;
  if(disconnected)linkError(false);
  const entering=epoch!==r.epoch;
  if(entering){resetPage();epoch=r.epoch;}
  version=r.version; seq=r.seq;
  if(typeof Diagnostics!=='undefined')Diagnostics.sync(r.debug);
  const progress=r.pre && r.pre.n!==S.pre.n;
  // 旧轮询不能覆盖拖动后尚在排队或刚刚保存的设置。
  const prefs=entering||(!savingPrefs&&prefAtStart===prefVersion)?r.prefs:null;
  if(prefs)S.removeOnDrop=prefs.removeOnDrop===true;
  Object.assign(S,prefs,{saved:r.saved,pre:r.pre||S.pre,
    acts:r.acts||[],net:r.net||null,timeouts:r.timeouts,error:r.error,job:r.job});
  const before=M;
  M=r.monitor||freshMonitor();
  if(r.view?.mode){
    const v=r.view;
    Object.assign(S,{mode:v.mode,screen:'main',ctx:v.ctx,cand:v.cand,watch:v.watch,
      personal:v.personal,mine:{...S.mine,...v.mine},list:v.list,size:v.list.size,
      receipts:v.receipts,all:v.all,sc:v.sc||'ok'});
    setCourses(v.courses);
    if(entering){S.qv=v.list.q; S.week=3;}
  }
  if(S.screen==='login' && r.job?.op==='login') S.login={...S.login,st:'busy',t0:r.job.at};
  else if(S.screen==='login' && S.login.st==='busy' && !foreground) S.login.st='form';
  S.lastBatch=r.batch||null;
  if(r.batch && S.batch?.st!=='preview')S.batch=r.batch;
  if(r.job && S.dlg?.ph==='run')S.dlg.step=/正在提交|仅发送一次|等待回执/.test(r.job.text)?1:/正在只读核对/.test(r.job.text)?2:0;
  if(S.screen==='main' && M.chance && M.chance!==before.chance && BY[M.chance] && !S.dlg)
    S.dlg={k:'chance',id:M.chance};
  if(before.st==='running' && M.st==='ended' && !M.chance)say(M.why||'监控已结束');
  initialized=true;
  if(S.screen==='main'&&networkOpen())Traffic.sync();
  if(entering||r.view?.mode){
    paint();paint();
    if(S.screen==='main'){
      if(entering)setQ(S.list.q);
      auto();
      if(entering||['cand','mine'].includes(S.view)) quiet(cached());
    }
  } else render();
  if(progress && !entering && S.screen==='main' && S.view!=='rec'){
    const ids=['cand','mine'].includes(S.view)?[...S.cand,...S.mine.items]:[cur()];
    quiet(cached(ids));
  }
}

/* 执行一次命令，连接中断时只重读状态，不重发原命令。 */
async function command(op, data={}){
  if(foreground || S.job)throw new Error('上一次操作仍在进行，请稍候');
  foreground=true;
  try{
    return await api(op,data);
  }finally{
    foreground=false;
    await refresh();
  }
}
async function control(op, data={}){
  await api(op,data); await refresh();
}
let savingPrefs=null, prefVersion=0;
function savePrefs(update){
  const session=epoch, prefs=update||{theme:S.theme,cols:{...S.cols}};
  prefVersion++;
  const task=(savingPrefs||Promise.resolve()).catch(()=>{}).then(()=>{
    if(session===epoch)return api('prefs',{prefs});
  });
  savingPrefs=task;
  quiet(task.finally(()=>{
    if(savingPrefs===task){
      savingPrefs=null;prefVersion++;
      if(session===epoch)return refresh();
    }
  }));
}
const timeoutNames={connect:'建立连接',read:'查询与对账',config:'选课状态',add:'选课与退选'};
function loginHtml(){
  const L=S.login;
  const cookie='<label class="fd">Cookie 请求头或 32 位会话值<input id="l-s" type="password" autocomplete="off" spellcheck="false"></label>';
  const save=`<label class="ch"><input type="checkbox" id="lrem"><span>记住 Cookie<br><small class="mu">明文保存在本机 cache 目录，仅在自己的电脑上使用。</small></span></label>`;
  const alert=L.msg||S.error;
  const msg=alert?`<p class="wa" role="alert">${esc(alert)}</p>`:'';
  let html;
  if(L.st==='busy'||!initialized){
    html=`<h2>${initialized?'正在登录':'正在连接本机服务'}</h2><p class="mu">${esc(S.job?.text||'请稍候')}　${tick(L.t0||now())}</p>${initialized?bt('取消登录','loginX'):''}`;
  }else if(L.m==='offline'){
    const modes=[['offline','离线体验','64 个虚构教学班，无需账号'],['session','Cookie 登录','使用本人已有会话']];
    if(S.saved)modes.push(['saved','使用已保存的 Cookie','读取本机记录']);
    const settings=Object.entries(timeoutNames).map(([k,n])=>`<label class="fd">${n}<input id="time-${k}" type="number" min="1" max="3600" value="${S.timeouts[k]}"></label>`).join('');
    html=`<h2>进入选课助手</h2>${msg}<div class="op">${modes.map(([k,n,t])=>`<label><input type="radio" name="lm" data-c="lm" value="${k}" ${(L.pick||'offline')===k?'checked':''}><b>${n}</b><small>${t}</small></label>`).join('')}</div>
      ${bt('继续','loginNext','k')}<details><summary>连接设置 · 超时秒数</summary><div class="conn-fields">${settings}</div><br>${lk('应用到本次运行','settings')}</details>
      <p class="info">关闭页面后任务继续运行。关闭启动终端或按 Ctrl+C 停止服务。</p>`;
  }else{
    const saved=L.m==='saved';
    html=`<h2>${saved?'已保存的 Cookie':'Cookie 登录'}</h2>${msg}
      ${saved?'<p class="mu">登录时读取本机记录，页面不显示会话内容。</p>':cookie+save}
      <p class="info">将连接教务系统。请使用本人有效的会话。</p>
      ${bt('登录','loginGo','k')}
      <div class="f" style="gap:20px;justify-content:center">${lk('返回','loginB')}${saved?lk('删除记录','savedDel',{c:'r'}):''}</div>`;
  }
  return `<div class="ll"><h1>选课助手</h1><p>课程检索　·　排课比较　·　名额监控</p><div class="z" aria-hidden="true">${range(0,34).map(i=>`<i class="${({1:'a',6:'a',8:'b',13:'b',17:'c',22:'c',24:'a',29:'a',30:'b'})[i]||''}"></i>`).join('')}</div></div><div class="lr"><div>${html}${initialized?'<div id="login-debug"></div>':''}</div></div>`;
}
async function settings(){
  const values=Object.fromEntries(Object.keys(timeoutNames).map(k=>[k,Number($('#time-'+k).value)]));
  try{await command('timeouts',{values});S.login.msg='连接设置已应用。';}
  catch(e){S.login.msg=e.message;}
  render();
}
async function signIn(mode){
  if(foreground)return;
  const L=S.login;
  mode ||= {session:'cookie',saved:'saved'}[L.m];
  const args={mode,live:mode!=='demo'};
  if(mode==='cookie'){
    args.secret=$('#l-s').value;
    args.remember=$('#lrem').checked;
  }
  L.st='busy'; L.t0=now(); L.msg='';paint();
  try{
    if(typeof Diagnostics!=='undefined')await Diagnostics.ready();
    const warning=await command('login',args);
    if(warning)say(warning);
  }catch(e){
    if(S.screen==='login') S.login={m:L.m,st:'form',msg:e.message};
    else say(e.message);
  }finally{args.secret='';render();}
}

async function query(q='',page=1,refreshList=false,size=S.size){
  if(foreground)return say('上一次请求正在处理中');
  const x={q,page,size,refresh:refreshList};
  S.req={q,t0:now()}; S.lerr=null;render();
  try{
    await command('query',x);
    if(refreshList){
      if(!S.list.ids.includes(S.sel.search))S.sel.search=S.list.ids[0];
      say((S.mode==='online'?'教务课程已刷新':'模拟课程已刷新')+' · 本页 '+S.list.ids.length+' 条');
    }else{
      S.sel.search=S.list.ids[0];S.cmpId=null;S.calAll=false;
      S.flt={t:'',cls:'',wd:'',free:false};
    }
    setQ(q);auto();
  }catch(e){
    S.lerr={...x,k:e.message.includes('停止')?'stop':'fail',message:e.message};say(e.message);
  }finally{S.req=null;render();}
}
async function loadMine(){
  S.mine.loading=true;S.mine.err=null;render();
  try{await command('mine');await cached();auto();}
  catch(e){S.mine.err=e.message.includes('停止')?'stop':'fail';say(e.message);}
  finally{S.mine.loading=false;render();}
}
async function recheck(id){
  await loadMine();
  if(!S.mine.err)say(ps(id)==='enrolled'?'已选清单中有这门课。':ps(id)==='needsReview'?'仍需核对，请勿重发。':'已核对最新清单。');
}
function applyCalendar(id,cal){
  const c=BY[id]; if(!c)return;
  S.doc.cal[id]=cal.status;
  if(!cal.segs.length)cal.segs=c.segs.filter(s=>s.hint);
  Object.assign(c,cal,{calendar:cal});
  for(const s of c.segs)WEEKS=Math.max(WEEKS,...s.weeks);
}
async function cached(keys=[...S.cand,...S.mine.items]){
  const ids=[...new Set(keys)].filter(i=>BY[i]&&!S.doc.cal[i]);
  if(!ids.length)return;
  const at=epoch;
  const keysAtStart=new Map(ids.map(id=>[id,calendarKey(BY[id])]));
  const calendars=await api('cached',{ids});
  if(epoch!==at)return;
  for(const [id,data] of Object.entries(calendars)){
    if(!S.doc.cal[id]&&keysAtStart.get(id)===calendarKey(BY[id]))applyCalendar(id,data);
  }
  render();
}
async function loadCalendar(id,force=false){
  if(!BY[id] || S.doc.cal[id]==='loading'||(!force && ['ok','empty','partial'].includes(S.doc.cal[id])))return;
  if(docsBusy.size>=2){if(force)say('另有资料正在读取，可先停止当前请求。');return;}
  const stamp=docGeneration, ref='cal:'+id;
  const original=calendarKey(BY[id]);
  if(docsBusy.has(ref))return;
  docsBusy.add(ref); S.doc.cal[id]='loading';render();
  try{
    const r=await api('doc',{id,kind:'cal'});
    if(stamp!==docGeneration||!BY[id]||S.doc.cal[id]!=='loading')return;
    if(original!==calendarKey(BY[id]))return;
    applyCalendar(id,r);
  }catch(e){
    if(stamp===docGeneration&&S.doc.cal[id]==='loading'){S.doc.cal[id]='fail';if(force)say(e.message);}
  }finally{
    if(stamp===docGeneration){docsBusy.delete(ref);if(!BY[id])delete S.doc.cal[id];}
    render();
  }
}
let comparing=false;
async function compareDocs(){
  if(comparing)return;
  if(live()&&M.st!=='paused')return say('请先暂停监控，再读取缺失日历。');
  const stamp=docGeneration;
  comparing=true;
  try{
    await cached();
    const ids=S.view==='mine'?S.mine.items:[...new Set([...S.cand,...S.mine.items])];
    for(const id of ids){
      if(stamp!==docGeneration||(live()&&M.st!=='paused'))break;
      if(!S.doc.cal[id]||['stopped','fail'].includes(S.doc.cal[id]))await loadCalendar(id,true);
    }
  }finally{comparing=false;render();}
}
async function stopCalendar(id){
  const ref='cal:'+id;
  if(!docsBusy.has(ref))return;
  S.doc.cal[id]='stopped';render();
  await control('stop',{scope:'doc',kind:'cal',id});
}
async function stopReads(){
  docsBusy.clear();docGeneration++;
  for(const dict of Object.values(S.doc))for(const id of Object.keys(dict))if(dict[id]==='loading')dict[id]='stopped';
  await control('stop');
}
const targets=ids=>({ids,confirm:ids.map(i=>[i,BY[i].title,BY[i].sid,BY[i].sec])});
async function changeOne(op,d){
  if(!d||d.ph)return;
  const data={...targets([d.id]),weight:$('#wt')?.value||'',weighted:S.ctx.mode==='weight'};
  if(op==='drop')data.removeOnDrop=!!S.removeOnDrop;
  d.wasRun=M.st==='running';d.ph='run';d.step=0;render();
  try{
    const result=await command(op,data);
    d.r={...result,o:result.o==='withdrawn'?'gone':result.o};
    if(S.dlg!==d)say(result.m,{a:'receipts',t:'查看回执'});
    if(op==='drop'&&result.o==='withdrawn'&&!BY[d.id])S.dlg=null;
  }catch(e){
    d.r={o:'none',m:e.message};
    if(S.dlg!==d)say(e.message);
  }finally{d.ph='done';render();}
}
const doEnroll=d=>changeOne('add',d);
const doWithdraw=d=>changeOne('drop',d);
async function runBatch(batch){
  if(batch.st!=='preview')return;
  const ids=batch.rows.filter(r=>r.st==='ready').map(r=>r.id);
  batch.st='run';batch.at=now();render();
  try{
    const result=await command('batch',targets(ids));
    if(result)S.batch=result;
  }catch(e){
    S.dlg=null;S.batch=null;say(e.message);
  }finally{render();}
}
const toggleWatch=id=>quiet(command('toggle',{id}));
async function removeMarked(d){
  if(d.busy)return;
  d.busy=true;render();
  try{
    const {removed,unwatched}=await command('remove',{scope:d.scope,ids:d.ids});
    if(S.dlg===d)S.dlg=null;
    S.manage=null;S.marked.clear();
    say(d.scope==='watch'? `已移出监控 ${removed} 门，普通候选保留` :
        `已移出候选 ${removed} 门`+(unwatched?`，同时取消 ${unwatched} 门监控`:''));
  }catch(e){
    d.busy=false;d.error=e.message;
    if(S.dlg!==d)say(e.message);
  }finally{render();}
}
const startWatch=(ids,mode,interval)=>quiet(command('start',{...targets(ids),mode,interval}));
const pauseWatch=()=>control('pause');
const resumeWatch=()=>quiet(command('resume'));
const endWatch=()=>quiet(control('end'));

resetPage();
addEventListener('resize',render);
addEventListener('pageshow',e=>{if(e.persisted)location.reload()});
setInterval(ticks,250);
async function syncPage(){
  try{await refresh();}
  catch(e){if(!disconnected){const el=$('#connection');el.hidden=false;el.textContent='无法读取本机状态，请刷新页面。';}}
  const wait=disconnected?3000:document.hidden?4500:foreground||S.job?350:live()?800:1700;
  setTimeout(syncPage,wait);
}
syncPage();
