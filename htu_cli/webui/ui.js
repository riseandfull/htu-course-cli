'use strict';
/* 保留原型的布局与交互，业务操作通过 bridge.js 交给终端。 */
const $ = s => document.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const WD = ['', '星期一', '星期二', '星期三', '星期四', '星期五', '星期六', '星期日'];
const WS = ['', '周一', '周二', '周三', '周四', '周五', '周六', '周日'];
const range = (a, b, step = 1) => { const r = []; for (let i = a; i <= b; i += step) r.push(i); return r; };
const pad = n => String(n).padStart(2, '0');
const now = Date.now;
const hms = t => { const d = new Date(t); return pad(d.getHours()) + ':' + pad(d.getMinutes()) + ':' + pad(d.getSeconds()); };
const when = t => t ? new Date(t).toDateString()===new Date().toDateString() ? hms(t).slice(0,5) : new Date(t).toLocaleDateString('zh-CN')+' '+hms(t).slice(0,5) : '未读取';
const mmss = ms => { const s = Math.max(0, Math.ceil(ms / 1000)); return pad(s / 60 | 0) + ':' + pad(s % 60); };
const fmtWeeks = w => {
  if (w.length > 2 && w.every((x, i) => !i || x - w[i - 1] === 2)) return `${w[0]}–${w.at(-1)} ${w[0] % 2 ? '单' : '双'}周`;
  const out = []; let s = w[0], p = w[0];
  for (const x of [...w.slice(1), null]) { if (x === p + 1) { p = x; continue; } out.push(s === p ? s : `${s}–${p}`); s = p = x; }
  return out.join('、') + ' 周';
};
const COL = {
  title:{n:'课程', w:180, flex:1}, t:{n:'教师', w:58}, time:{n:'时间', w:108}, weeks:{n:'周次', w:118},
  num:{n:'已选 / 限选', w:112, tip:'人数仅为快照。自动选课不按人数判断，实际结果以教务回执为准。'}, st:{n:'状态', w:66}, watch:{n:'监控', w:46},
  loc:{n:'地点', w:138}, credits:{n:'学分', w:42}, wd:{n:'退选', w:46}, id:{n:'任务号', w:84}, hours:{n:'学时', w:42}, cls:{n:'分类', w:164}, grp:{n:'大类', w:90}, mode:{n:'方式', w:46},
  candidate:{n:'候选', w:40, tip:'点击星星加入或移出候选'}, act:{n:'选课', w:46},
  recent:{n:'最近一轮',w:150}, at:{n:'时间',w:94}, outcome:{n:'结果',w:78}, reply:{n:'教务返回',w:140,flex:1.4},
  request:{n:'请求',w:128,flex:1}, kind:{n:'类型',w:50}, duration:{n:'用时',w:84},
  verb:{n:'方法',w:54}, endpoint:{n:'接口',w:135,flex:1}, http:{n:'HTTP',w:54}, biz:{n:'业务码',w:50}, bytes:{n:'响应大小',w:78}
};
const COLS0 = {
  search:{order:['title','t','time','weeks','num','st','candidate','watch','id','credits','hours','cls','mode','grp','loc','act'], hidden:['id','credits','hours','cls','mode','grp','loc','act']},
  cand:{order:['title','t','time','weeks','num','st','watch','id','credits','hours','cls','mode','grp','loc','act'], hidden:['id','credits','hours','cls','mode','grp','loc','act']},
  mine:{order:['title','t','time','weeks','loc','credits','wd','st','num','id','hours','cls','mode','grp'], hidden:['st','num','id','hours','cls','mode','grp']},
  watch:{order:['title','time','num','st','recent','watch'],hidden:[]},
  rec:{order:['at','title','outcome','reply'],hidden:[]},
  log:{order:['at','request','kind','st','duration'],hidden:[]},
  net:{order:['at','verb','endpoint','http','biz','bytes','duration'],hidden:[]}
};
const PS = {
  unchecked:  {s:'·', n:'未核对', k:'mute'},
  notEnrolled:{s:'–', n:'未选上', k:'mute'},
  enrolled:   {s:'✓', n:'已选上', k:'ok'},
  needsReview:{s:'?', n:'待核对', k:'rev'}
};
const OUT = {
  accepted:{s:'✓', n:'已选上', k:'ok'}, full:{s:'–', n:'未选上', k:'mute'}, declined:{s:'✕', n:'未选上', k:'bad'},
  actionRequired:{s:'!', n:'需本人处理', k:'rev'}, uncertain:{s:'?', n:'待核对', k:'rev'}, withdrawn:{s:'✓', n:'已退选', k:'ok'}
};

let S, M, C=[], BY=Object.create(null), WEEKS=18;
const periods = () => range(1, Math.max(10, ...[...S.cand,...S.mine.items].flatMap(i => BY[i].segs.flatMap(s=>s.ps)).filter(n=>n<=36)));
const category = c => c.online ? '线上课' : c.cls;
// 仅改变展示，选退请求和同名班比较保留原始课程名称。
function displayTitle(c) {
  if (!c.online) return c.title;
  const name = c.title.replace(/^线上课\s*-\s*/, '')
    .replace(/\s*[\[【（(]\s*线上(?:课程?)?\s*(?:[+＋]\s*线下指导\s*)?[\]】）)]\s*$/, '').trim();
  return '线上课 - ' + (name || c.title);
}
const classes = () => ['线上课', ...new Set(S.list.ids.map(id=>category(BY[id])).filter(x=>x && x!=='未知' && x!=='线上课'))];
const meetings = c => c.meetings || [];
const freshMonitor = () => ({st:'idle', mode:'auto', iv:60, tg:[], q:0, sub:0, next:0, fly:null, flyId:null, fails:0, why:'', run:0, log:[]});
const ps = id => S.personal[id] || (S.synced ? 'notEnrolled' : 'unchecked');
const label = id => `${BY[id].title} ${BY[id].sec}`;
const short = id => { const t = BY[id].title; return (t.length > 14 ? t.slice(0, 13) + '…' : t) + ' ' + BY[id].sec; };
const twin = id => C.find(c => c.id !== id && c.title === BY[id].title && ps(c.id) === 'enrolled');
const isFull = id => { const n = S.cnt[id]; return n.e != null && n.c != null && n.e >= n.c; };
const active = () => M.tg.filter(t => t.st === 'active');
const live = () => ['running','pausing','paused','ending'].includes(M.st);
function watchState(id) {
  if (!S.watch.includes(id)) return null;
  const t = M.tg.find(x => x.id === id);
  if (M.st === 'idle' || (M.st === 'ended' && !t)) return {s:'', n:'未启动', k:'off'};
  if (!t) return {s:'', n:'未纳入', k:'off', tip:'本次监控启动之后才勾选，重新启动后才会参与'};
  if (t.st === 'done') return {s:'✓', n:'已完成', k:'off', tip:t.note};
  if (t.st === 'held') return {s:'!', n:'已停止', k:'off', tip:t.note};
  if (M.st === 'ended') return {s:'■', n:'已结束', k:'off', tip:M.why};
  if (M.st === 'paused') return {s:'‖', n:'已暂停', k:'hold', tip:'不会自动恢复'};
  if (M.flyId === id) return {s:'↑', n:'提交中', k:'run', tip:'请求已发出，不可撤回'};
  return {s:'▶', n:'运行中', k:'run', tip:t.note};
}
function planBatch(ids, name) {
  return {name, st:'preview', stop:false, why:'', rows: ids.map(id => {
    const p = ps(id);
    return {id, st: p === 'enrolled' || p === 'needsReview' ? 'out' : 'ready', m: p === 'enrolled' ? '已选上，不提交' : p === 'needsReview' ? '待核对，不提交' : ''};
  })};
}
let sayT;
function say(text, act) { S.toast = {text, act}; clearTimeout(sayT); sayT = setTimeout(() => { S.toast = null; render(); }, 6000); render(); }

/* ───────── 3. 渲染 ───────── */
const P = {s:'<circle cx="11" cy="11" r="7"/><path d="m20 20-4-4"/>',b:'<path d="M5 5h14v14H5zM5 10h14M10 5v14"/>',h:'<path d="m12 4 2.4 5 5.6.8-4 3.9 1 5.5-5-2.7-5 2.7 1-5.5-4-3.9 5.6-.8z"/>',c:'<path d="m5 12.5 4.5 4.5L19 7.5"/>',e:'<path d="M3 12s3.5-6 9-6 9 6 9 6-3.5 6-9 6-9-6-9-6z"/><circle cx="12" cy="12" r="2.5"/>',r:'<path d="M20 12a8 8 0 1 1-2.3-5.6M20 3v4h-4"/>',l:'<path d="M5 7h14M5 12h14M5 17h9"/>',o:'<path d="M5 8h8M17 8h2M5 16h2M11 16h8"/><circle cx="15" cy="8" r="2"/><circle cx="9" cy="16" r="2"/>',x:'<path d="M6 6l12 12M18 6 6 18"/>',q:'<path d="M10 5H5v14h5M14 8l4 4-4 4M18 12H9"/>',u:'<path d="M9.2 9.2a2.9 2.9 0 1 1 4 2.7c-.8.3-1.2.9-1.2 1.8M12 17.4h.01"/>',w:'<path d="M12 6v7M12 17h.01"/>',m:'<path d="M7 12h10"/>',i:'<circle cx="12" cy="12" r="8"/><path d="M12 11v5M12 8h.01"/>',up:'<path d="m6 14 6-6 6 6"/>',dn:'<path d="m6 10 6 6 6-6"/>',lt:'<path d="m14 6-6 6 6 6"/>',rt:'<path d="m10 6 6 6-6 6"/>'};
const ic = (k, c = '') => `<svg viewBox="0 0 24 24" aria-hidden="true"${c ? ` class="${c}"` : ''}>${P[k]}</svg>`;
let raf = 0, W = 1440;
const render = () => { raf ||= requestAnimationFrame(paint); };
const keyOf = e => e.id ? '#' + CSS.escape(e.id) : e.dataset?.a ? `[data-a="${e.dataset.a}"]` + ['id','v'].map(k => e.dataset[k] != null ? `[data-${k}="${CSS.escape(e.dataset[k])}"]` : '').join('') : '';
/* 内容有变化才改写，并保住焦点、输入内容和滚动位置 */
function put(el, h) {
  if (el._h === h) return false;
  const a = document.activeElement, k = a && a !== el && el.contains(a) ? keyOf(a) : '', q = el.querySelector('#q')?.value, w = el.querySelector('#wt')?.value;
  const sc = [...el.querySelectorAll('[data-s]')].map(x => [x.dataset.s, x.scrollTop]);
  el.innerHTML = h; el._h = h;
  if (el.id === 'bar' && $('#q')) $('#q').value = q ?? S.list.q; if (w != null && $('#wt')) $('#wt').value = w;
  for (const [s, t] of sc) { const x = el.querySelector(`[data-s="${s}"]`); if (x) x.scrollTop = t; }
  if (k) el.querySelector(k)?.focus({preventScroll:true});
  return true;
}
const at = (a, o = {}) => `data-a="${a}"${o.id != null ? ` data-id="${esc(o.id)}"` : ''}${o.v != null ? ` data-v="${esc(o.v)}"` : ''}${o.why ? ` aria-disabled="true" data-tip="${esc(o.why)}"` : o.tip ? ` data-tip="${esc(o.tip)}"` : ''}${o.f ? ' data-f' : ''}`;
const bt = (t, a, c = '', o = {}) => `<button type="button" class="bt ${c}" ${at(a, o)}>${t}</button>`;
const lk = (t, a, o = {}) => `<button type="button" class="lk ${o.c || ''}" ${at(a, o)}>${t}</button>`;
function starHtml(c){
  const chosen=S.cand.includes(c.id);
  const action=chosen ? '移出候选' : '加入候选';
  const tip=chosen && S.watch.includes(c.id) ? '移出候选，同时取消该课监控' : action;
  return `<button type="button" class="star" aria-pressed="${chosen}" aria-label="${action} · ${esc(c.title)} · ${c.id}" ${at('star',{id:c.id,tip})}>${ic('h')}</button>`;
}
const day = s => `${WS[s.wd]} ${s.ps.length>1 && s.ps.at(-1)-s.ps[0]+1===s.ps.length ? s.ps[0]+'–'+s.ps.at(-1) : s.ps.join('、')} 节`;
const more = c => c.segs.length > 1 ? ` <span class="mu" data-tip="${esc(c.segs.map(s => day(s) + '，' + fmtWeeks(s.weeks)).join('；'))}">+${c.segs.length - 1}</span>` : '';
const nums = id => { const n = S.cnt[id]; return `${n.e ?? '–'} / ${n.c ?? '–'}`; };
const bar = id => { const n = S.cnt[id], u = n.e == null || n.c == null; return `<div${u ? ' data-tip="人数未知，需要核实"' : ''}><span class="n ${isFull(id) ? 'nf' : ''}">${nums(id)}</span><div class="pb"><i style="width:${u ? 0 : Math.min(100, n.e / (n.c || 1) * 100)}%${isFull(id) ? ';background:var(--full)' : ''}"></i></div></div>`; };
/* 状态列：本人结果优先，其次才是监控是否真的在运行 */
function state(id) {
  const p = ps(id), w = watchState(id);
  if (p === 'enrolled') return ['已选上', 'ok', '清单或回执确认已选上'];
  if (p === 'needsReview') return ['待核对', 'warn', '提交结果未知，已暂停选课和退选'];
  if (w && w.k === 'run') return [w.s === '↑' ? '提交中' : '监控中', 'acc', w.tip];
  if (w && w.k === 'hold') return ['已暂停', 'mu', '监控已暂停，不会自动恢复'];
  if (p === 'unchecked') return ['未核对', 'mu', '还没有读取已选清单'];
  return null;
}
const stHtml = id => { const s = state(id); return s ? `<span class="st ${s[1]}" data-tip="${esc(s[2] || '')}">${s[0]}</span>` : '<span></span>'; };
const swHtml = id => {
  const w = watchState(id);
  if(S.manage)return '<span class="mu">'+(w?'在名单':'—')+'</span>';
  return `<button type="button" class="sw" role="switch" tabindex="-1" aria-checked="${!!w}" aria-label="监控 ${id}" ${at('sw', {id, tip: w ? `在监控名单，${w.n}` : '加入监控名单'})}></button>`;
};

/* ── 列 ── */
const columnView=()=>S.view==='rec'?S.rtab:S.view;
const colsOf = v => { const c = S.cols[v]; return c && c.order.length === COLS0[v].order.length ? c : COLS0[v]; };
function layout(v) {
  const {order,hidden}=colsOf(v);
  const ks=order.filter(k=>!hidden.includes(k));
  // 以勾选的列为准。课程名填满剩余空间，窄窗口保留每列最小宽度。
  const width=ks.reduce((sum,k)=>sum+COL[k].w+12,-12);
  const tpl=ks.map(k=>COL[k].flex || ks.length===1 ? 'minmax(0,'+(COL[k].flex||1)+'fr)' : COL[k].w+'px').join(' ');
  return {ks,width,tpl};
}
function cell(k, c) {
  const id = c.id, s = c.segs[0];
  if(S.manage && k==='act')return '<span></span>';
  switch (k) {
    case 'title': return `<span class="nm" title="${esc(c.sec)}"><b class="el">${esc(displayTitle(c))}</b></span>`;
    case 'cls': return `<span>${esc(c.cls)}</span>`;
    case 't': return `<span class="mu">${esc(c.t)}</span>`;
    case 'time': return s ? `<span>${day(s)}${more(c)}</span>` : '<span class="mu">待定</span>';
    case 'weeks': return `<span class="mu">${s ? fmtWeeks(s.weeks) : ''}</span>`;
    case 'num': return bar(id); case 'st': return stHtml(id); case 'watch': return swHtml(id);
    case 'candidate': return starHtml(c);
    case 'loc': return `<span class="mu">${esc(s?.loc || '待定')}</span>`;
    case 'id': return `<span class="n">${id}</span>`; case 'mode': return `<span>${c.online ? '线上' : (S.mode==='offline'?'线下':'待核实')}</span>`;
    case 'wd': return ps(id) === 'needsReview' ? lk('核对', 'recheck', {id}) : lk('退选', 'withdraw', {id, c:'r'});
    case 'act': return ps(id) === 'enrolled' ? '<span></span>' : lk(ps(id) === 'needsReview' ? '核对' : '选课', ps(id) === 'needsReview' ? 'recheck' : 'enroll', {id});
    default: return `<span>${esc(c[k])}</span>`;
  }
}
const SORT = {title: i => displayTitle(BY[i]), t: i => BY[i].t, time: i => { const s = BY[i].segs[0]; return s ? s.wd * 100 + s.ps[0] : 999; }, weeks: i => BY[i].segs[0]?.weeks[0] ?? 99, num: i => { const n = S.cnt[i]; return n.e == null || n.c == null ? 9e3 : n.e - n.c; }, st: i => ['needsReview','enrolled'].indexOf(ps(i)) * -1 || (S.watch.includes(i) ? 1 : 2), candidate: i => S.cand.includes(i) ? 0 : 1, watch: i => S.watch.includes(i) ? 0 : 1, id: i => i, credits: i => BY[i].credits, hours: i => BY[i].hours, cls: i => BY[i].cls, loc: i => BY[i].segs[0]?.loc || '', mode: i => BY[i].online ? 0 : 1, grp: i => BY[i].grp};
function rowsOf(v) {
  let r;
  if (v === 'search') { const f = S.flt; r = S.list.ids.filter(i => (!f.t || BY[i].t === f.t) && (!f.cls || category(BY[i]) === f.cls) && (!f.wd || BY[i].segs.some(s => s.wd === +f.wd)) && (!f.free || (S.cnt[i].e!=null && S.cnt[i].c!=null && !isFull(i)))); }
  else if (v === 'cand') r = S.cand.filter(i => (S.scope === 'all' || S.watch.includes(i)) && (S.res === 'all' || ps(i) === S.res));
  else if (v === 'mine') r = S.mine.items;
  else if (v === 'watch') r = [...new Set([...M.tg.map(t => t.id).filter(i => S.watch.includes(i)), ...S.watch])];
  else r = [...new Set(S.receipts.map(x => x.id))];
  const q = S.sort; if (q?.v === v && SORT[q.k]) r = [...r].sort((a, b) => { const x = SORT[q.k](a), y = SORT[q.k](b); return q.d * (typeof x === 'string' ? x.localeCompare(y, 'zh') : x - y); });
  return r;
}
const cur = () => { const r = rowsOf(S.view), s = S.sel[S.view]; return r.includes(s) ? s : r[0] || null; };
const picks = () => rowsOf('cand').filter(i => (!S.manage || S.marked.has(i)) && !['enrolled','needsReview'].includes(ps(i)));
/* 多选仅处理当前分组，提交时另行排除已选上和待核对的课程。 */
function manageButton(){
  return bt('多选','manage','x manage-button',{why:rowsOf(S.view).length?'':'名单为空'});
}
function batchButton(size='s'){
  if(S.batch?.st==='run')return bt('选课进行中','batchShow','k '+size);
  const count=picks().length;
  const why=S.ctx.mode!=='normal'?'仅普通模式可一键选课':count?'':S.manage?'请勾选可提交的课程':'没有可提交的课程';
  return bt('一键选课 · '+count+' 门','batch','k '+size,{why});
}
function manageBar(){
  const visible=rowsOf(S.view);
  const n=visible.filter(i=>S.marked.has(i)).length;
  return '<div class="f manage-bar">'+
    '<b class="n">'+(S.manage==='cand'?'候选':'监控')+' · '+n+' / '+visible.length+'</b>'+
    lk('全选','markAll')+lk('反选','invert')+lk('清空勾选','markNone')+
    (visible.some(i=>ps(i)==='enrolled')?lk('只勾已选上','markEnrolled'):'')+
    '<span class="g"></span>'+(S.view==='cand'?batchButton('x'):'')+bt('删除所选','removeAsk','r x',{why:n?'':'请先勾选课程'})+bt('完成','manage','x')+'</div>';
}
function markBox(id){
  const checked=S.marked.has(id);
  return `<button type="button" class="ck" role="checkbox" aria-checked="${checked}" aria-label="选择 ${esc(label(id))} · ${id}" ${at('mark',{id})}>${ic('c')}</button>`;
}
function markAllBox(){
  const items=rowsOf(S.view), n=items.filter(i=>S.marked.has(i)).length;
  const checked=!n?'false':n===items.length?'true':'mixed';
  return `<button type="button" class="ck" role="checkbox" aria-checked="${checked}" aria-label="全选当前分组" ${at(checked==='true'?'markNone':'markAll')}>${ic(checked==='mixed'?'m':'c')}</button>`;
}
function manageClick(id){
  if(S.marked.has(id))S.marked.delete(id);else S.marked.add(id);
}
function markedCourses(){
  const ids=rowsOf(S.view).filter(i=>S.marked.has(i));
  return {ids,lines:ids.map(i=>[BY[i].title,BY[i].sec,i]),count:ids.filter(i=>S.watch.includes(i)).length};
}
function removePreview(){
  const items=markedCourses();
  if(items.ids.length)S.dlg={k:'remove',scope:S.manage,...items};
}
function markedList(lines){
  return '<ul class="remove-list">'+lines.map(([title,section,id])=>'<li><b>'+esc(title)+'</b><small>'+esc(section)+' · '+esc(id)+'</small></li>').join('')+'</ul>';
}
function removeDialog(d){
  const source=d.scope==='watch'?'监控名单':'候选';
  const note=d.scope==='watch'?'保留普通候选。':(d.count?'同时取消 '+d.count+' 门课的监控。':'');
  return box('<h2>从'+source+'移除 '+d.ids.length+' 门课？</h2>'+
    '<p class="mu">'+note+'只修改本机名单，不会退课。'+(d.count&&live()?'在途请求无法撤回。':'')+'</p>'+
    markedList(d.lines)+(d.error?'<p role="alert" class="wa">'+esc(d.error)+'</p>':''),
    shut(d.busy?'后台处理':'取消','',1)+bt(d.busy?'正在移除':'确认移除','removeGo','rf',{why:d.busy?'正在处理':''}),'','批量移除');
}
function table(v,L){
  const editing=v==='cand'&&!!S.manage;
  const cols=(editing?'18px ':'')+L.tpl;
  const min=L.width+(editing?30:0)+(W<640?28:44);
  const header=L.ks.map(k=>`<button type="button" data-col="${k}" ${at('sort',{v:k,tip:COL[k].tip})}>${COL[k].n}${S.sort?.v===v&&S.sort.k===k?(S.sort.d>0?' ↑':' ↓'):''}</button>`).join('');
  const pin=L.ks[0]==='title'&&!editing&&W>=640?' pin-title':'';
  return `<div class="course-table${pin}" data-columns="${v}" style="min-width:${min}px;--tracks:${cols}">
    <div class="ro h">${editing?markAllBox():''}${header}</div>`+
    rowsOf(v).map(id=>`<div class="ro" role="row" id="r-${id}" data-id="${id}">${editing?markBox(id):''}${L.ks.map(k=>cell(k,BY[id])).join('')}</div>`).join('')+'</div>';
}

/* ── 整页 ── */
function paint() {
  raf = 0; const b = document.body; W = innerWidth;
  b.dataset.t = S.theme; b.classList.toggle('nar', W < 1180); b.classList.toggle('ico', W < 940); b.classList.toggle('pho', W < 640);
  const main = S.screen === 'main'; $('#demo').hidden=!main || S.mode!=='offline'; $('#app').toggleAttribute('data-live',S.mode==='online'); $('#app').hidden = !main; $('#login').hidden = main;
  if (!main) {
    put($('#login'), loginHtml());
    // 单独更新调试状态，不重建用户正在填写的 Cookie 输入框。
    const dbg = $('#login-debug');
    if (dbg && typeof Diagnostics !== 'undefined') put(dbg, Diagnostics.toolbar());
  }
  else {
    const trace=networkOpen(), showPane=paneVisible();
    const shell=$('#main'), ls=$('#list'), pane=$('#pane'), mn=$('#mon');
    shell.toggleAttribute('data-split',showPane);
    shell.toggleAttribute('data-trace',trace);
    put($('#side'),sideHtml()); put($('#bar'),toolbar());
    put($('#filters'),trace?Traffic.filterBar():'');$('#filters').hidden=!$('#filters')._h;
    if(trace)Traffic.updatePages();
    put($('#note'),noteHtml()); $('#note').hidden=!$('#note')._h;
    ls.classList.toggle('busy',S.view==='search'?!!S.req:S.view==='mine'&&S.mine.loading);
    ls.setAttribute('aria-label',trace?'教务请求与响应':'列表');
    if(typeof ColumnUI==='undefined'||!ColumnUI.holdsTable())put(ls,PAGE[S.view]());
    if(!trace)mark();
    pane.hidden=!showPane;
    if(showPane)put(pane,trace?Traffic.detailHtml():paneHtml(cur()));
    mn.className='f '+M.st; put(mn,monHtml());
    updateCalendarButton();
  }
  paintDlg(); put($('#toast'), S.toast ? `<div role="status">${esc(S.toast.text)}${S.toast.act ? `<button type="button" data-a="${S.toast.act.a}">${S.toast.act.t}</button>` : ''}</div>` : ''); put($('#demo'), demoHtml()); ticks();
}
function mark() {
  const id = cur(), l = $('#list'); l.querySelector('[aria-selected=true]')?.removeAttribute('aria-selected');
  const r = id && document.getElementById('r-' + id); if (r) { r.setAttribute('aria-selected', 'true'); l.setAttribute('aria-activedescendant', r.id); } else l.removeAttribute('aria-activedescendant');
}
function sideHtml() {
  const it = (k, i, t, n) => `<button type="button" class="i" ${at('go', {v:k, tip: W < 940 ? t : ''})} aria-label="${t}"${S.view === k ? ' aria-current="page"' : ''}>${ic(i)}<span>${esc(t)}</span><span class="n">${n || ''}</span></button>`;
  return `<h1>选课助手</h1>${it('search','b','课程',S.all)}${it('cand','h','候选',S.cand.length)}${it('mine','c','已选',S.mine.at ? S.mine.items.length : '')}${it('watch','e','监控',S.watch.length)}${it('rec','l','回执',S.receipts.length)}
  ${S.view === 'search' ? `<h4>分类</h4>${classes().map(t => `<button type="button" class="i cat" ${at('cls', {v:t})}${S.flt.cls === t ? ' aria-current="true"' : ''}><span>${esc(t)}</span><span class="n">${S.list.ids.filter(i => category(BY[i]) === t).length}</span></button>`).join('')}` : ''}
  <span class="g"></span><div class="f th" role="group" aria-label="配色">${[['sage','鼠尾草绿','#85AB8D'],['sky','晴空蓝','#2456E6'],['peach','蜜桃橙','#E8763F']].map(([k, t, c]) => `<button type="button" style="background:${c}" aria-label="${t}" aria-pressed="${S.theme === k}" ${at('theme', {v:k, tip:t})}></button>`).join('')}</div>
  <button type="button" class="i" ${at('ctx', {tip:'选课状态'})} aria-label="选课状态">${ic('i')}<span>${esc(S.ctx.term)}</span></button><button type="button" class="i" ${at('out', {tip:'退出登录'})} aria-label="退出">${ic('q')}<span>退出</span></button>`;
}
const colBtn = () => `<button type="button" class="cp ic" ${at('cols', {tip:'列设置'})} aria-label="列设置">${ic('o')}</button>`;
const chip = (t, n, a, v, on) => `<button type="button" class="cp" ${at(a, {v})} aria-pressed="${on}">${t}${n != null ? `<span class="n">${n}</span>` : ''}</button>`;
function preloadStatus(){
  const p=S.pre;
  if(p.error)return '已中断';
  if(!p.running&&p.n>=p.total)return p.total?p.failed?'部分完成':'已完成':'暂无任务';
  if(p.hold)return '已暂停';
  if(M.st==='running'||M.st==='pausing')return '监控期间暂停';
  return '正在预读';
}
function calendarButton(){
  return `<button type="button" class="cp cal-progress" id="calendar-progress" ${at('calProgress')}>
    ${ic('b')}<span>后台日历<small class="n" id="calendar-count"></small></span></button>`;
}
/* 仅更新底部日历数字，保留按钮焦点。 */
function updateCalendarButton(){
  const button=$('#calendar-progress');
  if(!button)return;
  const p=S.pre;
  const status=preloadStatus(), count=p.n+' / '+p.total;
  button.dataset.tip='后台教学日历 · '+status;
  button.setAttribute('aria-label','后台日历，'+status+'，'+count);
  $('#calendar-count').textContent=p.error||p.hold&&p.running||!p.total?status:count;
}
function refreshButton(){
  const l=S.list, cached=l.src==='snap';
  const tip=S.mode==='online'?'向教务重新查询当前页，跳过课程快照':'向模拟服务重新查询当前页';
  const stamp=l.src==='none'?'':cached?'快照 '+when(l.at):hms(l.at);
  return `<button type="button" class="cp t refresh-courses" aria-label="刷新课程" ${at('refresh',{tip,why:S.req?'正在读取':''})}>
    ${ic('r',S.req?'spin':'')}<span>${S.req?'读取中':'刷新课程'}<small class="n">${stamp}</small></span></button>`;
}
function calendarDialog(){
  const p=S.pre, busy=p.running&&p.n<p.total;
  const status=preloadStatus();
  return box(`<h2>后台教学日历</h2><div class="f"><strong class="g">${status}</strong><span class="n">已处理 ${p.n} / ${p.total}</span></div>
    <progress class="cal-meter" aria-label="日历预读进度" value="${p.n}" max="${Math.max(p.total,1)}"></progress>
    <p>已缓存 ${Math.max(0,p.n-(p.failed||0))} 项　未缓存 ${p.failed||0} 项</p>
    <p class="mu">刷新课程时复用已有日历，只补充缺失或排课有变化的教学班。关闭网页后预读继续，监控运行期间自动暂停。</p>
    ${p.failed?'<p class="wa">未缓存的课程可在详情中单独读取日历。排课不完整时请人工核对。</p>':''}
    ${p.error?'<p class="wa">'+esc(p.error)+'</p>':''}`,
    (busy?bt(p.hold?'继续预读':'暂停预读','preHold'):'')+shut('关闭','k',1),'','后台教学日历');
}
const networkOpen=()=>S.view==='rec'&&typeof Traffic!=='undefined';
const paneVisible=()=>W>=1180?!S.collapsed:!!S.over;
/* 多选时只取监控名单与本次勾选的交集。按钮计数与启动操作共用同一份筛选规则。 */
function watchPlan(){
  const ids=S.watch.filter(i=>(!S.manage||S.marked.has(i))&&!['enrolled','needsReview'].includes(ps(i)));
  const mode=S.ctx.mode==='normal'?S.wset.mode:'notify';
  const why=ids.length?'':!S.watch.length?'请先添加监控课程':S.manage?'请勾选尚未选上且无需核对的课程':'名单里的课程都已选上或待核对';
  return {ids,mode,iv:S.wset.iv,why};
}
function watchControls(plan){
  const on=live();
  const mode=plan.mode==='auto'?'自动选课 · 直接提交':'仅提醒 · 不提交';
  const pause=M.st==='paused'?bt('继续','resume','s'):M.st==='running'?bt('暂停','pause','s'):'';
  const actions=on?pause+bt('停止监控','end','r s',{why:M.st==='ending'?'正在等待本轮结束':''}):
    bt('一键监控 · '+plan.ids.length+' 门','watchNow','k s',{why:plan.why});
  return `<div class="hero-controls"><div class="f">${actions}</div><span class="mu">${mode} · 间隔 ${plan.iv} 秒</span></div>`;
}
function watchProgress(){
  if(M.fly==='submit')return `已提交 ${esc(M.flyId)}，等待回执`;
  return M.mode==='auto'?'正在处理本轮选课':'正在查询名额';
}
function toolbar(){
  const open=paneVisible(), label=open?'收起详情':'展开详情';
  const toggle=`<button class="cp pane-toggle" type="button" aria-controls="pane" aria-expanded="${open}" aria-label="${label}" ${at('pane',{tip:label})}>
    <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M15 4v16m${open?'6 9 3 3-3 3':'10 9-3 3 3 3'}"/></svg>
    <span>${label}</span></button>`;
  return (S.manage?manageBar():barHtml())+'<div class="f toolbar-end">'+toggle+'</div>';
}
function barHtml() {
  const v = S.view;
  if (v === 'search') {
    const sel = (k, t, o) => `<select id="f-${k}" class="cp ${S.flt[k] ? 'on' : ''}" data-c="flt" data-v="${k}" aria-label="按${t}筛选本页"><option value="">${t}</option>${o.map(([x, y]) => `<option value="${esc(x)}"${S.flt[k] === String(x) ? ' selected' : ''}>${esc(y)}</option>`).join('')}</select>`;
    return `<label class="f q">${ic('s')}<input id="q" type="text" placeholder="搜索课程" aria-label="搜索课程" autocomplete="off">${S.list.q ? `<button type="button" class="ib" ${at('all', {tip:'查看全部'})} aria-label="查看全部">${ic('x')}</button>` : ''}</label>${W<940?sel('cls','分类',classes().map(t=>[t,t])):''}${sel('wd', '星期', range(1, 7).map(d => [d, WS[d]]))}${sel('t', '教师', [...new Set(S.list.ids.map(i => BY[i].t))].sort((a, b) => a.localeCompare(b, 'zh')).map(t => [t, t]))}<button type="button" class="cp" ${at('free', {tip:'只看记录中未满的课'})} aria-pressed="${S.flt.free}">未满</button>
    <span class="g"></span>${refreshButton()}${colBtn()}`;
  }
  if (v === 'cand') {
    const inS = i => S.scope === 'all' || S.watch.includes(i), n = k => S.cand.filter(i => inS(i) && ps(i) === k).length;
    return `${chip('全部', S.cand.length, 'scope', 'all', S.scope === 'all' && S.res === 'all')}${chip('监控名单', S.watch.length, 'scope', 'watch', S.scope === 'watch')}${['notEnrolled','enrolled','needsReview','unchecked'].filter(k => n(k) || S.res === k).map(k => chip(PS[k].n, n(k), 'res', k, S.res === k)).join('')}<span class="g"></span>${manageButton()}${colBtn()}${batchButton()}`;
  }
  if (v === 'mine') return `<b style="font-size:17px">${S.mine.at ? `${S.mine.items.length} 门，${S.mine.items.reduce((a, i) => a + (Number(BY[i].credits)||0), 0)} 学分` : '已选课程'}</b><span class="g"></span><button type="button" class="cp" ${at('mineRef', {tip:'重新读取已选清单', why: S.mine.loading ? '正在读取' : ''})}>${ic('r', S.mine.loading ? 'spin' : '')}${S.mine.at ? when(S.mine.at) + ' 已核对' : '读取清单'}</button>${colBtn()}`;
  if (v === 'watch') {
    return '<b class="h3">监控名单 '+S.watch.length+' 门</b><span class="g"></span>'+manageButton()+colBtn();
  }
  return chip('回执',S.receipts.length,'rtab','rec',S.rtab==='rec')+
    chip('请求记录',S.acts.length,'rtab','log',S.rtab==='log')+
    chip('网络日志详情',S.net?.count??0,'rtab','net',S.rtab==='net')+'<span class="g"></span>'+
    (typeof Diagnostics!=='undefined'?Diagnostics.toolbar():'<span class="mu">重启本机终端后可启用 Debug</span>')+colBtn();
}
// 监控与回执保持原有行顺序，仅按用户选择排列同一张表的表头与内容。
function plainTable(v,rows,render,extra=''){
  const {ks,width,tpl}=layout(v), editing=v==='watch'&&!!S.manage;
  const min=width+(editing?30:0)+(W<640?28:44);
  const heads=ks.map(k=>`<button type="button" data-col="${k}">${COL[k].n}</button>`).join('');
  const cells=values=>ks.map(k=>values[k]).join('');
  return `<div class="course-table ${extra}" data-columns="${v}" style="min-width:${min}px;--tracks:${editing?'18px ':''}${tpl}">
    <div class="ro h">${editing?markAllBox():''}${heads}</div>${rows.map(r=>render(r,cells)).join('')}</div>`;
}
const nt = (k, i, t, b = '') => `<div class="f nt ${k}" role="status">${ic(i, i === 'r' ? 'spin' : '')}<span class="g">${t}</span>${b}</div>`;
const tick = t => `<b class="n tick" data-t="${t}"></b>`;
function noteHtml() {
  const nm = q => q ? `“${esc(q)}”` : '全部课程', wr = S.acts.find(a => a.kind === 'write' && a.st === 'active');
  let h = S.error ? nt('warn','w',esc(S.error)) : '';
  if(!('running' in S.pre)||!S.net||typeof Traffic==='undefined')h+=nt('warn','w','当前终端仍在运行旧版本。请先核对在途请求，再重启选课助手以启用新功能。');
  if (wr && !S.dlg) h += nt('', 'r', `${esc(wr.text)}处理中，已发出的请求不能撤回  ${tick(wr.t0)}`);
  if(S.manage)return h+nt('', 'i', S.manage==='watch'?'删除所选只移出监控名单，保留普通候选。':'删除所选会同时取消对应监控。不会退课。');
  if (S.view === 'search') {
    if (!S.req && S.list.src==='none' && S.job?.op==='login') return h + nt('', 'r', '正在读取课程列表 '+tick(S.job.at), bt('停止','stop','x'));
    if (S.req) return h + nt('', 'r', `正在读取${nm(S.req.q)} ${tick(S.req.t0)}`, bt('停止', 'stop', 'x'));
    const e = S.lerr; if (e) return h + nt(e.k === 'stop' ? '' : e.k === 'verify' ? 'warn' : 'bad', 'w', `${{stop:'已停止', fail:'读取失败', verify:'教务要求人工验证'}[e.k]}${S.list.src === 'none' ? '' : `，仍显示${nm(S.list.q)}，${when(S.list.at)}`}`, bt('重试', 'retry', 'x'));
  }
  if (S.view === 'mine') {
    if (S.mine.loading) return h + nt('', 'r', `正在读取已选清单 ${tick(S.acts.find(a => a.text === '读取已选清单')?.t0 || Date.now())}`, bt('停止', 'stop', 'x'));
    if (S.mine.at && S.mine.items.some(i=>BY[i].partial)) h += nt('warn','w','部分课程日历不完整。课表只展示已核实的节次，请人工核对。',bt('读取日历','compare','x'));
    if (S.mine.err) return h + nt(S.mine.err === 'fail' ? 'bad' : S.mine.err === 'stop' ? '' : 'warn', 'w', `${{stop:'已停止', fail:'读取失败', verify:'教务要求人工验证'}[S.mine.err]}，清单保持不变`, bt('重试', 'mineRef', 'x'));
  }
  const rv = rowsOf(S.view).filter(i => ps(i) === 'needsReview'), rd = S.acts.find(a => a.st === 'active' && a.text.startsWith('只读核对'));
  if (rd && !S.dlg) return h + nt('', 'r', `正在核对 ${tick(rd.t0)}`, bt('停止', 'stop', 'x'));
  if (['cand','mine'].includes(S.view) && rv.length) h += nt('warn', 'u', `${esc(rv.map(short).join('、'))} 结果待核对`, bt('核对', 'recheck', 'x', {id:rv[0]}));
  return h;
}
const em = (t, p, b = '') => `<div class="em"><h3>${t}</h3><p>${p}</p>${b}</div>`;
const segAt = (c, d, p, w) => c.segs.some(s => !s.hint && s.wd === d && s.ps.includes(p) && (!w || s.weeks.includes(w)));
/* 候选与已选之间的重叠：同一星期、相交节次为一组 */
/* 只用已解析的实际日历比较，不从时段摘要猜测周次；按每一对课程精确给出交集。 */
function clash() {
  const ids = [...new Set([...S.cand, ...S.mine.items])], out=[];
  for (const [i,id] of ids.entries()) for(const other of ids.slice(i+1)){
    if(!S.cand.includes(id) && !S.cand.includes(other)) continue;
    for(const a of BY[id].segs) for(const b of BY[other].segs){
      if(a.hint || b.hint || a.wd!==b.wd)continue;
      const ps=a.ps.filter(p=>b.ps.includes(p)), weeks=a.weeks.filter(w=>b.weeks.includes(w));
      if(ps.length && weeks.length)out.push({wd:a.wd,ps,weeks,items:[{id,s:a,x:weeks},{id:other,s:b,x:weeks}]});
    }
  }
  return out;
}
const PAGE = {
  search() {
    const L = layout('search'), n = rowsOf('search').length, l = S.list, pg = Math.max(1, Math.ceil(l.total / S.size)), f = S.flt;
    if (l.src === 'none') return S.req || S.job?.op==='login' ? em('正在读取课程', '第一次读取，还没有快照') : em('还没有课程', '读取没有完成', bt('重新读取', 'all', 'k'));
    if (!n) return l.total ? em('没有符合筛选的课程', '筛选只作用于当前页', bt('清除筛选', 'fltX')) : em(`没有找到“${esc(l.q || S.qv)}”`, '换个关键词试试', bt('查看全部', 'all'));
    return table('search', L) + `<div class="f pg"><span>${n === l.ids.length ? `共 ${l.total} 门` : `筛选出 ${n} 门，本页 ${l.ids.length} 门`}</span>${f.t || f.cls || f.wd || f.free ? lk('清除筛选', 'fltX') : ''}<span class="g"></span>${pg > 1 ? `<button type="button" class="ib" ${at('page', {v:l.page - 1, why:l.page < 2 ? '已是第一页' : ''})} aria-label="上一页">${ic('lt')}</button><span class="n">${l.page} / ${pg}</span><button type="button" class="ib" ${at('page', {v:l.page + 1, why:l.page >= pg ? '已是最后一页' : ''})} aria-label="下一页">${ic('rt')}</button>` : ''}<label>每页 <select id="psz" data-c="size"><option${S.size === 50 ? ' selected' : ''}>50</option><option${S.size === 150 ? ' selected' : ''}>150</option></select></label></div>`;
  },
  cand() {
    if (!S.cand.length) return em('还没有候选课程', '在课程页点击空心星加入候选', bt('去看课程', 'go', 'k', {v:'search'}));
    const n = rowsOf('cand').length, g = clash(), bad = [...new Set([...S.cand,...S.mine.items])].filter(i => BY[i].partial);
    return (n ? table('cand', layout('cand')) : em('这一组没有课程', '', bt('显示全部', 'scope', '', {v:'all'}))) + `<div class="ov"><h3>时间重叠</h3><p class="mu">仅比较候选与已读取的已选课程，不含完整个人课表。${lk("读取缺失日历","compare")}</p>${bad.length ? `<p class="wa"><b>需要人工核对：</b>${bad.map(i => `${esc(short(i))}，${esc(BY[i].partial)}`).join('；')}</p>` : ''}${g.length ? g.map((x, k) => `<div><b>${WS[x.wd]} ${x.ps.join('、')} 节</b>　<b class="nf">第 ${fmtWeeks(x.weeks)}重叠</b><div class="gp">${k ? '' : `<span></span><div class="wn">${range(1, WEEKS).map(w => `<i>${w}</i>`).join('')}</div>`}${x.items.map(a => `<span class="el" data-tip="${esc(label(a.id))}，${fmtWeeks(a.s.weeks)}">${esc(short(a.id))}${ps(a.id) === 'enrolled' ? ' <b class="st ok">已选</b>' : ''}</span><div class="tr" role="img" aria-label="${fmtWeeks(a.s.weeks)}，重叠 ${a.x.length} 周">${range(1, WEEKS).map(w => `<i class="${a.x.includes(w) ? 'x' : a.s.weeks.includes(w) ? 'o' : ''}"></i>`).join('')}</div>`).join('')}</div></div>`).join('') : `<p class="mu">${bad.length ? '日历不完整，暂不能排除冲突' : '没有发现重叠'}</p>`}</div>`;
  },
  mine() {
    if (!S.mine.at) return em(S.mine.loading ? '正在读取已选清单' : '还没有读取已选清单', '', S.mine.loading ? '' : bt('读取清单', 'mineRef', 'k'));
    if (!S.mine.items.length) return em('还没有选上课程', '清单已完整读取');
    const w = S.week;
    return table('mine', layout('mine')) + `<div class="f hh" style="gap:8px"><h3 class="h3 g">本次已选排课</h3>${lk("读取日历","compare")}<button type="button" class="ib" ${at('week', {v:-1, why:w < 2 ? '已是第一周' : ''})} aria-label="上一周">${ic('lt')}</button><b class="n">第 ${w} 周</b><button type="button" class="ib" ${at('week', {v:1, why:w >= WEEKS ? '已是最后一周' : ''})} aria-label="下一周">${ic('rt')}</button></div><div class="tt"><span></span>${WS.slice(1).map(d => `<span class="d">${W < 640 ? d[1] : d}</span>`).join('')}${periods().map(p => `<span class="p n" style="grid-row:${p + 1};grid-column:1"><b>${p}</b>　</span>${range(1, 7).map(d => `<span class="ce" style="grid-row:${p + 1};grid-column:${d + 1}"></span>`).join('')}`).join('')}${S.mine.items.flatMap(i => BY[i].segs.filter(s => !s.hint && s.weeks.includes(w)).map(s => `<button type="button" class="bk" ${at('sel', {id:i})} aria-pressed="${cur() === i}" style="grid-column:${s.wd + 1};grid-row:${s.ps[0] + 1}/span ${s.ps.length}"><b>${esc(BY[i].title)}</b>${esc(s.loc)}</button>`)).join('')}</div>`;
  },
  watch() {
    if (!S.watch.length && !live()) return em('监控名单是空的', '在课程或候选里打开“监控”开关', bt('去看课程', 'go', 'k', {v:'search'}));
    const on = live(), run = M.st === 'running', say1 = {idle:'未启动', ended:'已结束', paused:'已暂停', pausing:'正在暂停', ending:'正在结束'}[M.st];
    const sub = run ? (M.fly ? watchProgress() : '后开始下一轮') : M.st === 'idle' ? (S.manage?'只监控本次勾选的课程':'已选上、待核对的课程会自动跳过') : M.st === 'paused' ? '不会自动恢复' : M.st === 'ended' ? esc(M.why) : '等待已发出的请求';
    const plan = on ? M : watchPlan();
    const snapshot = plan.mode==='auto' ? ' · 人数仅为快照' : '';
    const rows=plainTable('watch',rowsOf('watch'),(id,cells)=>{
      const c=BY[id], w=watchState(id), t=M.tg.find(x=>x.id===id);
      const tone={run:'acc',hold:'mu',off:t?.st==='done'?'ok':t?.st==='held'?'warn':'mu'}[w.k];
      const status=ps(id)==='enrolled'?'已选上':ps(id)==='needsReview'?'待核对':w.s==='▶'?'监控中':w.n;
      return `<div class="ro" role="row" id="r-${id}" data-id="${id}">${S.manage?markBox(id):''}${cells({
        title:cell('title',c), time:cell('time',c), num:bar(id), watch:swHtml(id),
        st:`<span class="st ${ps(id)==='enrolled'?'ok':tone}">${status}</span>`,
        recent:`<span class="mu el" data-tip="${esc(t?.note||'')}">${esc(on||M.st==='ended'?t?.note||'下次开始时加入':'')}</span>`
      })}</div>`;
    });
    return `<div class="f hero ${run ? '' : 'off'}"><div><div class="big n">${run ? (M.fly ? '…' : `<span class="cd" data-t="${M.next}"></span>`) : say1}</div><p>${sub}${snapshot}</p></div><span class="g"></span>${M.st === 'idle' ? '' : `<dl><div><dt>剩余</dt><dd class="n">${active().length} 门</dd></div><div><dt>轮次</dt><dd class="n">${M.q} 轮</dd></div><div><dt>提交</dt><dd class="n">${M.sub} 次</dd></div></dl>`}${watchControls(plan)}</div>
    ${rows}
    ${M.log.length ? `<h3 class="h3 hh">过程</h3><ol class="lgx">${M.log.map(l => `<li><span class="n mu">${hms(l.at)}</span><span class="${l.k}">${esc(l.t)}</span></li>`).join('')}</ol>` : ''}`;
  },
  rec() {
    return networkOpen()?Traffic.listHtml():em('请重启本机终端','当前服务尚未加载网络日志模块');
  }
};
const OUTS = r => r.drop ? {withdrawn:['已退选','ok'], declined:['未退选','full'], actionRequired:['需处理','warn'], uncertain:['待核对','warn']}[r.o] : {accepted:['已选上','ok'], full:['未选上','full'], declined:['未选上','full'], actionRequired:['需处理','warn'], uncertain:['待核对','warn']}[r.o];
const sums = B => { const n = s => B.rows.filter(r => s.includes(r.st)).length; return `<div class="sm">${[['已选上',['accepted'],'ok'],['未选上',['full','declined'],'full'],['跳过',['skip'],''],['待核对',['review'],'warn'],['需处理',['todo'],'warn'],['未提交',['unsent'],'']].filter(x => x[0] !== '需处理' || n(x[1])).map(([t, s, k]) => `<div class="${n(s) ? k : ''}"><b class="n">${n(s)}</b>${t}</div>`).join('')}</div>`; };
function monHtml() {
  const state={idle:'监控未启动',ended:'监控已结束',paused:'监控已暂停',pausing:'正在暂停',ending:'正在停止',running:'监控中'}[M.st];
  const info=M.st==='running'?M.fly?watchProgress():'下一轮 <span class="cd" data-t="'+M.next+'"></span>':M.st==='ended'?esc(M.why):'';
  return `<i></i><b>${state}</b><span class="n">监控名单 <b>${S.watch.length}</b> 门</span>
    <span class="n">候选 <b>${S.cand.length}</b> 门</span>${calendarButton()}${live()?'<span class="n">本轮目标 '+active().length+' 门</span>':''}
    <span class="g el mu">${info}</span>`;
}

/* ── 右侧详情 ── */
function facts(c){
  const id=c.id,s=c.segs;
  const field=(k,v)=>'<span>'+k+'</span><span>'+v+'</span>';
  const schedule = s.filter(x=>!x.hint).map(x=>field('时间','<b>'+day(x)+'</b>　'+esc(x.time)+'<br>'+fmtWeeks(x.weeks)+'　'+esc(x.loc||'地点待定'))).join('');
  return '<div class="fa">'+(schedule||field('上课安排',esc(c.schedule)))+
    field('人数','<b class="n '+(isFull(id)?'nf':'')+'">'+nums(id)+'</b>　'+(isFull(id)?'已满':S.cnt[id].e==null||S.cnt[id].c==null?'需核实':''))+
    field('学分',esc(c.credits)+' 学分，'+esc(c.hours)+' 学时')+field('类别',esc(c.cls)+'，'+esc(c.grp)+(c.online?'，线上课':''))+
    field('班代码',esc(c.sid))+field('平台编号',esc(c.did))+'</div>';
}
const calendarState=(id,st)=>({
  undefined:lk('读取日历','load',{id}),
  loading:'<span class="mu">正在读取　</span>'+lk('停止','stopDoc',{id}),
  stopped:'<span class="mu">已停止　</span>'+lk('重新读取','load',{id}),
  fail:'<span class="nf">读取失败　</span>'+lk('重试','load',{id}),
  empty:'<span class="mu">本次日历为空，需人工核对</span>'
}[st]);
function calHtml(c){
  const st=S.doc.cal[c.id];
  if(!['ok','partial'].includes(st))return calendarState(c.id, st);
  const items=meetings(c), shown=S.calAll?items:items.slice(0,4);
  return '<div class="cl">'+shown.map(x=>'<span class="mu">第 '+x.w+' 周</span><span title="'+esc(x.date)+'">'+esc(x.date?.slice(5)||'待定')+'</span><span>'+WS[x.wd]+' '+x.ps.join('、')+' 节'+(S.calAll?'<br><span class="mu">'+esc([x.time,x.loc,x.teacher,x.topic].filter(Boolean).join(' · '))+'</span>':'')+'</span>').join('')+'</div>'+
    (st==='partial'?'<p class="wa">'+esc(c.partial)+'，请人工核对</p>':'');
}
const head = c => `<div><h2>${esc(displayTitle(c))}</h2><p class="mu" style="margin-top:4px">${esc(c.sec)}　${esc(c.t)}　${c.id}</p></div>`;
function paneHtml(id) {
  if(S.manage){
    const {lines}=markedCourses();
    return '<div class="in sc" data-s="marked"><h3>已勾选 '+lines.length+' 门</h3>'+
      (lines.length?markedList(lines):'<p class="mu">点击左侧课程行或勾选框，在这里核对教学班。</p>')+'</div>';
  }
  const X = W < 1180 ? `<button type="button" class="ib xx" data-a="closePane" aria-label="关闭详情">${ic('x')}</button>` : '';
  if (S.view === 'watch' && !(W < 1180 && id && S.over === 'row')) return X + setHtml();
  if (!id) return `${X}<div class="in"><p class="mu">选中一门课查看详情</p></div>`;
  const c = BY[id], p = ps(id), inC = S.cand.includes(id), same = C.filter(x => x.title === c.title && x.id !== id && (S.list.ids.includes(x.id)||S.cand.includes(x.id)));
  if (S.cmpId && BY[S.cmpId] && S.cmpId !== id) return X + vsHtml(id, S.cmpId);
  const mini = S.view === 'cand' ? `<div><h4>放进课表</h4><div class="wk"><span></span>${'一二三四五六日'.split('').map(d => `<span>${d}</span>`).join('')}${(() => { const all = [...new Set([...S.cand, ...S.mine.items])].map(i => BY[i]), gs = clash(); return periods().map(q => `<span>${q}</span>${range(1, 7).map(d => { const g = gs.find(g => g.wd === d && g.ps.includes(q)), n = g ? g.items.filter(a => a.s.ps.includes(q)).length : 0, l = all.filter(x => segAt(x, d, q)); return `<i class="${g ? 'x' : l.some(x => ps(x.id) !== 'enrolled') ? 'c' : l.length ? 'o' : ''}${segAt(c, d, q) ? ' s' : ''}"${l.length ? ` data-tip="${esc(l.map(x => short(x.id)).join('、'))}"` : ''}>${g ? n : ''}</i>`; }).join('')}`).join(''); })()}</div><div class="f lg"><span><i style="background:var(--tile)"></i>候选</span><span><i style="background:var(--fill)"></i>已选</span><span><i style="background:var(--full)"></i>重叠门数</span></div></div>` : '';
  const st = p === 'enrolled' ? `<b class="f st ok" style="gap:7px;font-size:14px">${ic('c')}已选上</b>` : p === 'needsReview' ? '<p class="wa"><b>待核对</b>　提交结果未知，已暂停选课和退选</p>' : '';
  const acts = S.view === 'mine' ? (p === 'needsReview' ? bt('核对', 'recheck', 'k w', {id}) : bt('退选', 'withdraw', 'r w', {id}))
    : p === 'enrolled' ? bt('去已选查看', 'goMine', 'w', {id}) : p === 'needsReview' ? bt('核对', 'recheck', 'k w', {id})
    : `${S.view === 'search' ? bt(`${ic('h')}${inC ? '移出候选' : '加入候选'}`, 'star', '', {id}) : bt(`${ic('e')}监控这门`, 'watchOne', '', {id, why: live() ? '先结束当前监控' : ''})}${bt('选课', 'enroll', 'k', {id})}`;
  return `${X}<div class="in sc" data-s="p-${id}">${mini}${mini ? `<div class="hr">${head(c)}</div>` : head(c)}${st}${facts(c)}${same.length && S.view !== 'mine' ? `<div class="hr"><h4>同名教学班</h4>${same.map(o => `<div class="f" style="gap:12px;margin-bottom:8px"><div class="g"><b>${esc(o.t)}　${o.segs[0] ? day(o.segs[0]) : '时间待定'}</b><p class="mu n" style="font-size:13px">${nums(o.id)}${isFull(o.id) ? '　已满' : ''}${ps(o.id) === 'enrolled' ? '　已选上' : ''}</p></div>${lk('对比', 'vs', {id:o.id})}</div>`).join('')}</div>` : ''}<div class="hr" id="d-cal"><div class="f"><h4 class="g">教学日历</h4>${['ok','partial'].includes(S.doc.cal[id]) && meetings(c).length ? `<button type="button" class="mu" style="font-size:13px;margin-bottom:8px" data-a="calAll">${S.calAll ? '简洁日历' : `展开明细 · ${meetings(c).length} 次`}</button>` : ''}</div>${calHtml(c)}</div></div>
  <div class="ac">${acts}${S.view === 'cand' ? lk('移出候选', 'star', {id, c:'w'}) : ''}</div>`;
}
function vsHtml(a, b) {
  const A = BY[a], B = BY[b], s = (c, f) => c.segs.map(f).join('；') || '待定', me = i => state(i)?.[0] || '未选上';
  const r = [['教学班', A.sec, B.sec], ['任务号', a, b], ['教师', A.t, B.t], ['时间', s(A, day), s(B, day)], ['周次', s(A, x => fmtWeeks(x.weeks)), s(B, x => fmtWeeks(x.weeks))], ['地点', s(A, x => x.loc || '待定'), s(B, x => x.loc || '待定')], ['人数', nums(a) + (isFull(a) ? ' 已满' : ''), nums(b) + (isFull(b) ? ' 已满' : '')], ['状态', me(a), me(b)], ['监控', S.watch.includes(a) ? '在名单' : '不在', S.watch.includes(b) ? '在名单' : '不在'], ['学分', A.credits, B.credits], ['分类', A.cls, B.cls], ['方式', A.online ? '线上' : '未标注线上', B.online ? '线上' : '未标注线上']];
  return `<div class="in sc" data-s="vs"><div class="f" style="gap:6px">${`<button type="button" class="ib" data-a="vsX" aria-label="返回详情" style="margin-left:-8px">${ic('lt')}</button>`}<h2 style="font-size:19px">${A.title === B.title ? esc(A.title) : '对比'}</h2></div><table class="vs"><thead><tr><th></th><th>${esc(A.sec)}</th><th>${esc(B.sec)}</th></tr></thead><tbody>${r.map(([k, x, y]) => `<tr class="${String(x) === String(y) ? 'e' : 'd'}"><th>${k}</th><td>${esc(x)}</td><td>${esc(y)}</td></tr>`).join('')}</tbody></table></div><div class="ac">${[a, b].map(i => ps(i) === 'enrolled' ? '<span></span>' : bt(`选 ${esc(BY[i].sec)}`, ps(i) === 'needsReview' ? 'recheck' : 'enroll', 'k', {id:i})).join('')}</div>`;
}
function watchModes(options, dialog=false) {
  const name=dialog?'dm':'wm', change=dialog?'dmode':'wmode', locked=!dialog&&live();
  const unavailable=S.ctx.mode!=='normal';
  if(unavailable&&!locked)options.mode='notify';
  const mode=locked?M.mode:options.mode;
  const hint=unavailable?'仅普通模式可用':'逐门直接提交，不预查人数和已选。满额或非选课时间等下一轮，选上后移出本轮目标。遇验证、警告或结果不明停止。';
  return `<div class="op">
    <label><input type="radio" name="${name}" id="${name}-a" data-c="${change}" value="auto"${mode==='auto'?' checked':''}${locked||unavailable?' disabled':''}><b>自动选课</b><small>${hint}</small></label>
    <label><input type="radio" name="${name}" id="${name}-n" data-c="${change}" value="notify"${mode==='notify'?' checked':''}${locked?' disabled':''}><b>仅提醒</b><small>只查询人数，不提交。发现余量时提醒一次并结束。</small></label>
  </div>`;
}
function setHtml() {
  const on = live(), iv = on ? M.iv : S.wset.iv;
  return `<div class="in sc" data-s="set"><h2>监控方式</h2>${watchModes(S.wset)}<div><h4>每轮结束后等待</h4><div class="f" style="gap:8px">${[5, 30, 60, 120].map(x => `<button type="button" class="cp" ${at('iv', {v:x, why:on ? '结束后才能修改' : ''})} aria-pressed="${iv === x}">${x} 秒</button>`).join('')}</div></div>${on ? '' : `<p class="mu">重新登录后需要再次开始。</p>`}</div>`;
}

/* ───────── 4. 弹窗、登录、演示条、动作 ───────── */
const box = (body, foot, c = '', t = '') => `<div class="dl ${c}" role="dialog" aria-modal="true" aria-label="${esc(t)}"><div class="bd" data-s="dl">${body}</div><div class="fo">${foot}</div></div>`;
const G = '<span class="g"></span>', shut = (t = '取消', c = '', f) => bt(t, 'close', c, {f});
const steps = (l, i) => `<ol class="sp">${l.map(([t, n], j) => `<li class="${j < i ? 'ok' : j === i ? 'on' : ''}">${ic(j < i ? 'c' : j === i ? 'r' : 'm', j === i ? 'spin' : '')}${t}<span>${j === i ? n : ''}</span></li>`).join('')}</ol>`;
const info = id => { const c = BY[id]; return `<div class="fa"><span>环境</span><b>${S.mode==="online"?"真实联网 · "+esc(S.ctx.term):"离线模拟"}</b><span>班级</span><b>${esc(c.sec)}　${esc(c.t)}　${id}</b><span>时间</span><span>${c.segs.map(s => `${day(s)}，${fmtWeeks(s.weeks)}`).join('<br>') || '待定'}</span><span>人数</span><span class="n">${nums(id)}${isFull(id) ? '　<b class="nf">已满</b>' : ''}</span><span>学分</span><span>${esc(c.credits)} 学分，${esc(c.hours)} 学时</span></div>`; };
const verdict = (k, i, t, p) => `<span class="ic ${k}">${ic(i)}</span><h2>${esc(t)}</h2><p class="mu">${p}</p>`;
const paused = d => d.wasRun && M.st === 'paused' ? `<p class="f wa" style="gap:10px"><span class="g">监控仍在暂停</span>${lk('继续监控', 'resume')}</p>` : '';
function result(op, id, r) {
  const n = `<b style="color:var(--ink)">${esc(label(id))}</b>`, dev = `设备时间 ${hms(now()).slice(0, 5)}，仅供参考`;
  if (op === 'withdraw') return {gone:['ok','c','已退选',`${n} 已不在已选清单中${r.cleanup?'<br>'+esc(r.cleanup):''}`], declined:['bad','x',r.m,`${n} 未确认退选成功，请核对已选清单<br>${dev}`], actionRequired:['warn','w',r.m,`${n} 未重复提交<br>请在教务系统核对提示并处理`], uncertain:['warn','u','结果待核对',`${n} 的退选结果尚不确定，已暂停重复操作<br>不会自动重试，稍后可以再核对`], none:['off','m',r.m,`${n} 没有变动`]}[r.o];
  const inn = ps(id) === 'enrolled';
  return {accepted:['ok','c','已选上',`${n} 收到成功回执`], full:['bad','x','没选上，名额已满',`${n} 可以加入监控，等待名额`], declined:['bad','x','没选上',`${n}<br>${esc(r.m)}`], actionRequired:['warn','w',r.m,`${n}<br>${r.m.includes('时间') ? dev : '请核对教务返回的提示'}`], uncertain:inn ? ['ok','c','清单内已有该课',`${n} 在清单中，但不能证明由这次请求选上`] : ['warn','u','结果待核对',`${n} 没有等到回执，核对一次仍不确定<br>不会自动重发，稍后可以再核对`], dup:['ok','c','已经选上了',`${n} 没有重复提交`], none:['off','m',r.m,`${n} 没有提交`]}[r.o];
}
const envNote = () => S.mode==='online' ? '<p class="wa">真实联网 · '+esc(S.ctx.term)+' · '+esc(S.ctx.cat)+'</p>' : '<p class="mu">离线演示 · 只影响模拟记录</p>';
const DLG = {
  remove: removeDialog, calProgress: calendarDialog,
  enroll(d) {
    const id = d.id, tw = twin(id), run = ['running','pausing'].includes(M.st), rv = ps(id) === 'needsReview';
    if (d.ph === 'done') return box(verdict(...result('enroll', id, d.r)) + paused(d), rv ? shut('知道了') + bt('再核对一次', 'recheckX', 'k', {id}) : ps(id) === 'enrolled' ? bt('查看已选', 'goMine', '', {id}) + shut('完成', 'k', 1) : shut('知道了', 'k', 1));
    if (d.ph === 'run') return box(`<h2>正在选课</h2><p>${esc(label(id))}</p>` + steps([['核对是否已选', '后台处理'], ['提交，等待回执', '不能撤回']], d.step), shut('在后台等待', '', 1));
    return box(`<h2>选 ${esc(BY[id].title)}？</h2>${info(id)}${S.ctx.mode === 'weight' ? '<label class="f" style="gap:12px">权重 <input class="wt n" id="wt" type="text" inputmode="numeric" autocomplete="off"><span class="mu">按教务要求填写</span></label>' : ''}${tw ? `<p class="wa">已选上同名课程 ${esc(tw.sec)}，教务可能拒绝</p>` : ''}${run ? '<p class="wa">会先暂停监控</p>' : ''}`, shut() + bt(run ? '暂停监控并选课' : '确认选课', 'enrollGo', 'k', {f:1}));
  },
  withdraw(d) {
    const id = d.id, run = ['running','pausing'].includes(M.st), rv = ps(id) === 'needsReview';
    if (d.ph === 'done') return box(verdict(...result('withdraw', id, d.r)) + paused(d), rv ? shut('知道了') + bt('再核对一次', 'recheckX', 'k', {id}) : shut('知道了', 'k', 1));
    if (d.ph === 'run') return box(`<h2>正在退选</h2><p>${esc(label(id))}</p>` + steps([[M.st === 'pausing' ? '等待监控中的请求' : '核对清单', '后台处理'], ['提交退选，等待回执', '不能撤回'], ['复查清单', '']], d.step), shut('在后台等待', '', 1));
    return box(`<h2>退选 ${esc(BY[id].title)}？</h2>${info(id)}<label class="ch"><input type="checkbox" id="remove-on-drop" data-c="removeOnDrop"${S.removeOnDrop?' checked':''}><span>同时删除本课程候选和监控名单<br><small class="mu">记住此选择。仅在退选成功并核对后移除这个教学班。</small></span></label><p class="wa">名额可能延迟释放，退选后不一定能马上选回${S.ctx.wd == null ? '<br>没有读到退选权限，由教务判断' : ''}${run ? '<br>会先暂停监控，等在途请求返回后再退选' : ''}</p>`, shut('取消', '', 1) + bt(run ? '暂停监控并退选' : '确认退选', 'withdrawGo', 'rf'));
  },
  result: d => box(verdict(...result(d.op, d.id, d.r)) + '<p class="mu">监控已停止，名单还在。</p>', shut('知道了', 'k', 1)),
  chance: d => box(verdict('ok', 'e', '有名额了', `<b style="color:var(--ink)">${esc(label(d.id))}</b>　${nums(d.id)}<br>没有提交，监控已结束`), shut('关闭') + bt('选课', 'enroll', 'k', {id:d.id, f:1})),
  watch: d => { const ok = d.ids.filter(i => !['enrolled','needsReview'].includes(ps(i))); return box(`<h2>监控 ${ok.length} 门课？</h2>${envNote()}<div>${ok.map(i => `<div class="f" style="gap:12px;padding:7px 0"><b class="g el">${esc(BY[i].title)}<small class="course-ref">${esc(BY[i].sec)} · ${i}</small></b><span class="n ${isFull(i) ? 'nf' : 'mu'}">快照 ${nums(i)}</span></div>`).join('')}</div>${watchModes(d,true)}<div class="f" style="gap:8px"><span class="mu">轮次间隔</span>${[5, 30, 60, 120].map(x => `<button type="button" class="cp" ${at('div', {v:x})} aria-pressed="${d.iv === x}">${x} 秒</button>`).join('')}</div>`, shut() + bt('确认监控', 'watchGo', 'k', {f:1})); },
  batch() {
    const B = S.batch, n = s => B.rows.filter(r => s.includes(r.st)).length, V = {ready:['',''], out:['不提交','mu'], sent:['已提交','acc'], accepted:['已选上','ok'], full:['未选上','full'], declined:['未选上','full'], skip:['跳过','mu'], unsent:['未提交','mu'], review:['待核对','warn'], todo:['需处理','warn']};
    const hd = B.st === 'preview' ? `<h2>依次提交 ${n(['ready'])} 门？</h2>${envNote()}<p class="mu">${esc(B.name)}。每门只提交一次，同名课程会跳过。${live() && M.st !== 'paused' ? '会先暂停监控。' : ''}</p>` : B.st === 'run' ? `<h2>正在提交　<span class="n">${B.rows.length - n(['ready','sent'])} / ${B.rows.length}</span></h2><p class="mu">${B.stop ? '余下课程已停止，等待最后一个回执' : '已提交的不能撤回，余下的可以停止'}</p>` : `<h2>一键选课结果</h2>${sums(B)}${B.why ? `<p class="wa">${esc(B.why)}</p>` : ''}`;
    return box(`${hd}<div>${B.rows.map((r, i) => `<div class="br ${r.st === 'sent' ? 'cur' : r.st === 'out' ? 'out' : ''}"><span class="n mu h">${i + 1}</span><b class="el">${esc(BY[r.id].title)}<small class="course-ref">${esc(BY[r.id].sec)} · ${r.id}</small></b><span class="n h ${isFull(r.id) ? 'nf' : 'mu'}">${nums(r.id)}</span><span class="mu h" style="font-size:13px">${esc(r.m)}</span>${B.st === 'preview' ? `<span class="f"><button type="button" class="ib" ${at('mv', {id:r.id, v:-1, why:i ? '' : '已在最前'})} aria-label="提前">${ic('up')}</button><button type="button" class="ib" ${at('mv', {id:r.id, v:1, why:i < B.rows.length - 1 ? '' : '已在最后'})} aria-label="推后">${ic('dn')}</button></span>` : `<span class="st ${V[r.st][1]}" style="min-width:48px;text-align:right">${V[r.st][0]}</span>`}</div>`).join('')}</div>${B.st === 'done' ? paused(B) : ''}`,
      B.st === 'preview' ? G + shut() + bt(`提交 ${n(['ready'])} 门`, 'batchGo', 'k', {f:1, why:n(['ready']) ? '' : '没有可提交的课程'}) : B.st === 'run' ? G + shut('在后台继续') + bt('停止余下课程', 'batchStop', 'rf', {f:1, why:B.stop ? '已停止' : ''}) : G + bt('查看回执', 'go', '', {v:'rec'}) + shut('完成', 'k', 1), 'w');
  },
  cols: d => ColumnUI.dialog(d),
  ctx: () => { const x = S.ctx; return box(`<h2>选课状态</h2><div class="fa"><span>学期</span><b>${esc(x.term)}</b><span>类别</span><span>${esc(x.cat)}</span><span>阶段</span><span>${esc(x.phase)}</span><span>退选</span><span>${x.wd === true ? '可以' : x.wd === false ? '不可以' : '<b class="st warn">待核对</b>'}</span><span>模式</span><span>${x.mode === 'weight' ? '权重' : x.mode==='normal'?'普通':'待核对'}</span><span>读取</span><span class="n">${when(x.at)}</span></div><p class="mu">阶段由页面信息推断。能否选退以教务返回为准。名额可能延迟释放。</p><p class="mu">${(x.fields||[]).map(esc).join("<br>")}</p>${S.mode==="online"?bt(S.saved?"更新本机 Cookie":"明文保存 Cookie","saveCookie"):""}`, bt('刷新', 'ctxRef') + shut('关闭', 'k', 1)); },
  out: () => box(`<h2>退出登录？</h2><p class="mu">候选、已选清单和回执会清空。监控名单 ${S.watch.length} 门、列设置和课程快照会保留。</p>${live() ? '<p class="wa">监控会结束。已提交的请求不能撤回。</p>' : ''}`, shut('取消', '', 1) + bt('退出', 'outGo', 'k'))
};
let was = null, back = null;
function paintDlg() {
  const el = $('#mask'), d = S.dlg; el.hidden = !d;
  if (d && !was) back = document.activeElement;
  const ch = put(el, d ? DLG[d.k](d) : ''), sig = d ? d.k + (d.ph || '') + (d.step ?? '') + (d.k === 'batch' ? S.batch.st : '') : '';
  if(d?.visibleOnly)ColumnUI.position(el,d);
  if (d && (d !== was || (ch && sig !== el._g))) (el.querySelector('[data-f]') || el.querySelector('.fo button'))?.focus();
  if (!d && was) { (back && document.contains(back) && back !== document.body ? back : S.screen === 'main' ? $('#list') : null)?.focus({preventScroll:true}); back = null; }
  el._g = sig; was = d;
}
const SC = {ok:['正常','选 T-301',() => { go('search'); if(!BY['T-301'])return say('请先查询全部课程'); S.sel.search = 'T-301'; S.dlg = {k:'enroll', id:'T-301'}; }], slow:['加载中','慢查询',() => { go('search'); find('星港', true); }], empty:['无结果','搜“极光”',() => { go('search'); find('极光', true); }], partial:['资料不完整','看 T-313',() => { go('cand'); S.scope = S.res = 'all'; S.sel.cand = 'T-313'; S.over = true; }], reject:['服务拒绝','退选 T-303',() => demoWd()], verify:['需人工验证','一键选课',() => demoBatch()], unknown:['结果未知','一键选课',() => demoBatch()], readfail:['读取超时','刷新列表',() => { go('search'); quiet(query(S.list.q, S.list.page, true)); }]};
const demoWd = () => { go('mine', true); S.sel.mine = 'T-303'; ps('T-303') === 'enrolled' ? S.dlg = {k:'withdraw', id:'T-303'} : say('T-303 已不是“已选上”，可以先重置'); };
const demoBatch = () => { go('cand'); S.scope = S.res = 'all'; if (S.batch?.st !== 'run') S.batch = planBatch(picks(), '全部候选'); S.dlg = {k:'batch'}; };
const setQ = q => { S.qv = q; const i = $('#q'); if (i) i.value = q; };
const find = (q, r) => { S.view = 'search'; paint(); setQ(q); S.dlg = null; quiet(query(q, 1, r)); };
function demoHtml() {
  const s = SC[S.sc], o = (l, v) => l.map(([k, t]) => `<option value="${k}"${String(v) === String(k) ? ' selected' : ''}>${t}</option>`).join('');
  return `<b>离线演示 · 模拟数据</b><select id="d-sc" data-c="sc" aria-label="演示状态">${o(Object.entries(SC).map(([k, x]) => [k, x[0]]), S.sc)}</select><button type="button" data-a="demo">${s[1]}</button>${S.more ? `<select id="d-wd" data-c="cwd" aria-label="退选权限">${o([['1','可退选'],['','退选权限未知'],['0','禁止退选']], S.ctx.wd == null ? '' : S.ctx.wd ? 1 : 0)}</select><select id="d-md" data-c="cmd" aria-label="选课模式">${o([['normal','普通模式'],['weight','权重模式']], S.ctx.mode)}</select><button type="button" data-a="release">T-312 放出名额</button>` : ''}<button type="button" data-a="dmore">${S.more ? '收起' : '更多'}</button><span class="g"></span><button type="button" data-a="reset">重置</button>`;
}
const quiet = p => Promise.resolve(p).catch(e=>say(e.message || '操作未完成'));

function go(v, stay) {
  S.manage=null;S.marked.clear();S.screen='main';last=null;
  if(S.view!==v){
    S.view=v;S.over=false;S.cmpId=null;S.calAll=false;
    $('#list').scrollTop=0;$('#list').scrollLeft=0;
  }
  if(v==='mine'&&!stay&&!S.mine.loading)quiet(loadMine());
  if(v==='cand')quiet(cached());
  if(networkOpen())Traffic.sync();
  render();auto();
}
let autoT;
function auto(){
  clearTimeout(autoT);
  autoT=setTimeout(()=>{
    const id=cur();
    if(S.screen!=='main'||networkOpen()||!id||$('#pane').hidden||(S.view==='watch'&&W>=1180))return;
    if(!S.doc.cal[id]) quiet(cached([id]));
  },350);
}
const pickRow = (id, open) => { if (S.sel[S.view] !== id) { S.sel[S.view] = id; S.calAll = false; if (S.view === 'watch' || S.view === 'rec') S.cmpId = null; } if (open && W < 1180) S.over = 'row'; mark(); render(); auto(); };
function toggleCalendar(id){
  S.cmpId=null;S.collapsed=false;
  pickRow(id,true);
  S.calAll=!S.calAll;
  if(S.calAll)quiet(loadCalendar(id));
  paint();
  if(S.calAll)$('#d-cal')?.scrollIntoView?.({block:'start'});
  else { const pane=$('#pane .in'); if(pane)pane.scrollTop=0; }
}
const enroll = id => { const p = ps(id); if (p === 'enrolled') { S.sel.mine = id; S.dlg = null; go('mine'); } else if (p === 'needsReview') quiet(recheck(id)); else S.dlg = {k:'enroll', id}; };
const A = {
  pane:()=>{
    if(W>=1180)S.collapsed=!S.collapsed;
    else S.over=S.over?false:'panel';
    if(paneVisible())auto();
  },
  calProgress:()=>{S.dlg={k:'calProgress'};},
  manage:()=>{S.manage=S.manage?null:S.view==='watch'||S.scope==='watch'?'watch':'cand';S.marked.clear();S.over=false;},
  mark:e=>manageClick(e.id),
  markAll:()=>{S.marked=new Set(rowsOf(S.view));},
  markNone:()=>S.marked.clear(),
  invert:()=>{S.marked=new Set(rowsOf(S.view).filter(id=>!S.marked.has(id)));},
  markEnrolled:()=>{S.marked=new Set(rowsOf(S.view).filter(id=>ps(id)==='enrolled'));},
  removeAsk:removePreview,
  removeGo:()=>quiet(removeMarked(S.dlg)),
  go: e => { if(S.dlg?.k==='batch'&&e.v==='rec')S.rtab='rec'; S.dlg=null; go(e.v); }, sel: e => pickRow(e.id, true), closePane: () => { S.over = false; }, close: () => { if(S.dlg?.k==='batch'&&S.batch?.st==='preview')S.batch=S.lastBatch; S.dlg = null; }, theme: e => { S.theme = e.v; savePrefs(); },
  sort: e => { const k = e.v, s = S.sort; if (SORT[k]) S.sort = s?.v === S.view && s.k === k ? (s.d > 0 ? {v:S.view, k, d:-1} : null) : {v:S.view, k, d:1}; },
  cls: e => { S.flt.cls = S.flt.cls === e.v ? '' : e.v; $('#list').scrollTop = 0; }, free: () => {S.flt.free = !S.flt.free;}, fltX: () => { S.flt = {t:'', cls:'', wd:'', free:false}; }, all: () => { setQ(''); quiet(query('')); },
  refresh: () => quiet(query(S.list.q, S.list.page, true)), page: e => { $('#list').scrollTop = 0; quiet(query(S.list.q, +e.v)); }, stop: () => quiet(stopReads()), stopDoc: e => quiet(stopCalendar(e.id)), retry: () => { const x = S.lerr; quiet(query(x.q, x.page, x.refresh)); }, mineRef: () => quiet(loadMine()),
  scope: e => { S.scope = e.v; S.res = 'all'; }, res: e => { S.res = S.res === e.v ? 'all' : e.v; }, week: e => { S.week += +e.v; },
  sw: e=>toggleWatch(e.id), star:e=>quiet(command('candidate',{id:e.id})),
  enroll: e => enroll(e.id), enrollGo: () => { if (S.ctx.mode === 'weight' && !$('#wt').value.trim()) return say('请按教务要求填写权重'); quiet(doEnroll(S.dlg)); },
  withdraw: e => { S.sel.mine = e.id; S.dlg = {k:'withdraw', id:e.id}; }, withdrawGo: () => quiet(doWithdraw(S.dlg)), recheck: e => quiet(recheck(e.id)), recheckX: e => { S.dlg = null; quiet(recheck(e.id)); }, goMine: e => { S.dlg = null; S.sel.mine = e.id; go('mine'); }, receipts: () => { S.toast=null; S.rtab='rec';go('rec'); },
  batch: () => { S.batch = planBatch(picks(), S.manage?'勾选的课程':S.scope === 'watch' ? '监控名单' : S.res === 'all' ? '全部候选' : PS[S.res].n); S.dlg = {k:'batch'}; }, mv: e => { const r = S.batch.rows, i = r.findIndex(x => x.id === e.id), j = i + +e.v; [r[i], r[j]] = [r[j], r[i]]; }, batchGo: () => quiet(runBatch(S.batch)), batchStop: () => quiet(control('stop',{scope:'batch'})), batchShow: () => { S.dlg = {k:'batch'}; S.toast = null; },
  watchNow: () => {
    if(S.view!=='watch'||live())return;
    const {ids,mode,iv,why}=watchPlan();
    if(why)return say(why);
    startWatch(ids,mode,iv);
  },
  watchOne: e => { S.dlg = {k:'watch', ids:[e.id], ...S.wset}; },
  watchGo: () => { const d = S.dlg; S.dlg = null; S.wset = {mode:d.mode, iv:d.iv}; startWatch(d.ids, d.mode, d.iv); }, pause: () => quiet(pauseWatch()), resume: () => { S.dlg = null; resumeWatch(); }, end: () => endWatch(), iv: e => { S.wset.iv = +e.v; }, div: e => { S.dlg.iv = +e.v; },
  cols: () => typeof ColumnUI==='undefined'?say('请重启本机终端以使用新版列设置'):ColumnUI.open(columnView()), cReset:()=>ColumnUI.reset(), cSave:()=>ColumnUI.save(),
  vs: e => { S.cmpId = e.id; quiet(loadCalendar(e.id)); }, vsX: () => { S.cmpId = null; }, load:e=>quiet(loadCalendar(e.id,true)), calAll:()=>{S.calAll=!S.calAll;},
  rtab:e=>{
    S.rtab=e.v;S.over=false;$('#list').scrollTop=0;$('#list').scrollLeft=0;
    if(networkOpen())Traffic.sync();
  }, preHold: () => { quiet(command('preload',{paused:!S.pre.hold})); },
  ctx:()=>{S.dlg={k:'ctx'}},ctxRef:()=>quiet(command('refresh')), out:()=>{S.dlg={k:'out'}},
  outGo:()=>quiet(command('logout')), saveCookie:()=>quiet(command('remember').then(()=>say('Cookie 已明文保存到 cache 目录'))),
  loginNext:()=>{const m=S.login.pick||'offline'; if(m==='offline') return quiet(signIn('demo')); S.login={m,st:'form',msg:''};},
  loginB:()=>{S.login={m:'offline',st:'form',msg:''};}, loginGo:()=>quiet(signIn()),
  loginX:()=>quiet(stopReads()), savedDel:()=>quiet(command('forget').then(()=>A.loginB())),
  settings:()=>quiet(settings()),
  demo:()=>{S.dlg=null; SC[S.sc][2]()}, dmore:()=>{S.more=!S.more;},
  reset:()=>quiet(command('demo',{reset:true})), compare:()=>quiet(compareDocs()),
  release:()=>quiet(command('demo',{release:true}).then(()=>say('模拟名额已释放，刷新课程可查看人数'))),
  reopen:()=>location.reload(),
};
const CH = {
  removeOnDrop: el => { S.removeOnDrop = el.checked; savePrefs({removeOnDrop:el.checked}); },
  flt: e => { S.flt[e.dataset.v] = e.value; }, size: e => { quiet(query(S.list.q,1,false,+e.value)); }, wmode: e => { S.wset.mode = e.value; }, dmode: e => { S.dlg.mode = e.value; }, chide:e=>ColumnUI.toggle(e), lm: e => { S.login.pick = e.value; S.login.msg = ''; },
  sc:e=>quiet(command('demo',{case:e.value})), cwd:e=>quiet(command('demo',{wd:e.value===''?null:e.value==='1'})),
  cmd:e=>quiet(command('demo',{weighted:e.value==='weight'}))

};
let last = null;
document.addEventListener('click', ev => {
  if(typeof ColumnUI!=='undefined'&&ColumnUI.consumeClick(ev))return;
  const b = ev.target.closest('[data-a]');
  if (b) {
    last=null;
    if(S.manage && b.closest('#list .ro[role=row]') && b.dataset.a!=='mark')return;
    hide(); if (b.getAttribute('aria-disabled') === 'true') return say(b.dataset.tip);
    /* 开关连点两下只切换一次 */
    if (['manage','mark','markAll','markNone','invert','removeGo','sw','star','enrollGo','withdrawGo','batchGo','watchGo','watchNow','end','debugToggle'].includes(b.dataset.a) && ev.detail > 1) return;
    if (b.closest('#list .ro[role=row]')) S.sel[S.view] = b.closest('.ro').dataset.id;
    if(typeof Diagnostics!=='undefined')Diagnostics.event(b.dataset.a);
    A[b.dataset.a]({id:b.dataset.id, v:b.dataset.v}); return render();
  }
  const r = ev.target.closest('#list .ro[role=row]'); if (!r) return;
  if(typeof Diagnostics!=='undefined')Diagnostics.event(S.manage?'mark':'sel');
  if(S.manage){if(ev.detail<=1)manageClick(r.dataset.id);return render();}
  const id = r.dataset.id, t=Date.now(), two=last?.id===id && (ev.detail===2||t-last.t<450); last = two ? null : {id, t};
  $('#list').focus({preventScroll:true}); two ? toggleCalendar(id) : pickRow(id, true);
});
document.addEventListener('change', ev => { const f = CH[ev.target.dataset?.c]; if (f) { if(typeof Diagnostics!=='undefined')Diagnostics.event(ev.target.dataset.c); f(ev.target); render(); } });
document.addEventListener('keydown', ev => {
  if(typeof ColumnUI!=='undefined'&&ColumnUI.key(ev))return;
  const k = ev.key, stop = () => ev.preventDefault();
  if (S.screen==='login' && k==='Enter' && ev.target.matches('#l-s')) {
    stop(); quiet(signIn()); return;
  }
  if (S.dlg) {
    if (k === 'Escape') { stop(); A.close(); render(); }
    if (k === 'Tab') { const f = [...$('#mask').querySelectorAll('button,input:not([disabled])')], i = f.indexOf(document.activeElement); if (f.length && (ev.shiftKey ? i <= 0 : i === f.length - 1)) { stop(); f[ev.shiftKey ? f.length - 1 : 0].focus(); } }
    return;
  }
  if (S.screen !== 'main' || ev.target.closest('#demo')) return;
  if (k === 'Escape') { if(S.manage){ A.manage(); return render(); } if (docsBusy.size || S.acts.some(a => a.kind === 'read' && a.st === 'active')) quiet(stopReads()); else S.over = false; return render(); }
  if (ev.altKey && '12345'.includes(k)) { stop(); return go(['search','cand','mine','watch','rec'][k - 1]); }
  if (k === '/' && ev.target.tagName !== 'INPUT') { stop(); if (S.view !== 'search') { go('search'); paint(); } return $('#q').focus(); }
  if(networkOpen()&&ev.target.id==='net-filter'){
    if(k==='Enter'&&!ev.isComposing){stop();Traffic.filter('q',ev.target.value);}
    return;
  }
  if(S.view==='rec')return;
  if (ev.target.id === 'q') { if (k === 'Enter' && !ev.isComposing) { S.qv = ev.target.value.trim(); $('#list').scrollTop = 0; quiet(query(S.qv).then(auto)); } return; }
  if (ev.target.id !== 'list' && ev.target !== document.body) return;
  if (ev.target === document.body && k.startsWith('Arrow')) $('#list').focus({preventScroll:true});
  const r = rowsOf(S.view), i = r.indexOf(cur()), id = r[i]; if (!id) return;
  const mv = {ArrowDown:1, ArrowUp:-1, PageDown:10, PageUp:-10, Home:-1e4, End:1e4}[k];
  if (mv) { stop(); const n = r[Math.max(0, Math.min(r.length - 1, i + mv))]; pickRow(n); const e = document.getElementById('r-' + n), l = $('#list'), a = e.getBoundingClientRect(), z = l.getBoundingClientRect(); if (a.top < z.top + 40) l.scrollTop -= z.top + 40 - a.top; else if (a.bottom > z.bottom) l.scrollTop += a.bottom - z.bottom; return; }
  if(S.manage){if(k===' '){stop();manageClick(id);render();}return;}
  if (k === ' ' && S.view !== 'mine' && S.view !== 'rec') { stop(); toggleWatch(id); }
  if (k === 'Enter') { stop(); if (ev.ctrlKey) { if (S.view === 'mine') S.dlg = {k:'withdraw', id}; else enroll(id); } else toggleCalendar(id); render(); }
});
/* 悬停提示；被截断的文字自动显示全文 */
let tipT; const hide = () => { clearTimeout(tipT); $('#tip').hidden = true; };
function tip(e) {
  const c = e.closest?.('[data-tip]'), x = e.closest?.('.el'); let t = c?.dataset.tip, a = c;
  if (!t && x && x.scrollWidth > x.clientWidth + 1) { t = x.textContent; a = x; }
  hide(); if (!t) return;
  tipT = setTimeout(() => { if (!document.contains(a)) return; const p = $('#tip'), r = a.getBoundingClientRect(); p.textContent = t; p.hidden = false; p.style.left = Math.max(8, Math.min(innerWidth - p.offsetWidth - 8, r.left)) + 'px'; p.style.top = (r.bottom + p.offsetHeight + 10 > innerHeight ? r.top - p.offsetHeight - 6 : r.bottom + 6) + 'px'; }, 350);
}
document.addEventListener('pointerover', e => e.pointerType === 'mouse' && tip(e.target)); document.addEventListener('focusin', e => e.target.matches(':focus-visible') && tip(e.target)); document.addEventListener('focusout', hide);
function ticks() {
  for (const e of document.querySelectorAll('.tick')) { const t = Math.max(0, Math.floor((Date.now() - e.dataset.t) / 1000)) + ' 秒'; if (e.textContent !== t) e.textContent = t; }
  for (const e of document.querySelectorAll('.cd')) { const t = mmss(e.dataset.t - Date.now()); if (e.textContent !== t) e.textContent = t; }
}
