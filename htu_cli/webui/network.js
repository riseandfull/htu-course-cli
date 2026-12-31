'use strict';

/* 回执、操作记录和全部传输共用同一详情视图。关联只使用终端生成的标识。 */
const Traffic=(()=>{
  const labels={active:'进行中',queued:'排队中',done:'完成',stopped:'已停止',failed:'失败',unknown:'结果未知'};
  const tabs={general:'概览',request:'请求',response:'响应',timing:'耗时'};
  const clock=t=>hms(t)+'.'+String(t%1000).padStart(3,'0');
  const elapsed=n=>n==null?'—':n>=1000?(n/1000).toFixed(2)+' 秒':Number(n.toFixed(2))+' ms';
  const bytes=n=>n==null?'—':n<1024?n+' B':(n/1024).toFixed(1)+' KiB';
  const tone=x=>x.pending?'acc':x.error||x.status>=400||x.code<0?'full':x.status>=300?'warn':'ok';
  const http=x=>x.pending?'等待中':x.status??'未完成';
  const value=x=>x==null||x===''?'—':esc(x);
  let selected,filters,view;
  function reset(){
    selected={log:null,rec:null};
    filters={q:'',method:'',status:''};
    view=null;
  }
  function current(){
    if(S.rtab==='net')return null;
    const rows=S.rtab==='log'?S.acts:S.receipts;
    return rows.find(r=>r.key && r.key===selected[S.rtab])||rows[0];
  }
  function openRow(key){
    selected[S.rtab]=key;showPane();sync();
  }
  function showPane(){
    S.collapsed=false;
    if(W<1180)S.over='network';
  }
  function changePage(page=1){
    view=null;$('#list').scrollTop=0;
    sync(page);render();
  }
  function filter(k,v){
    filters[k]=v.trim();
    changePage();
  }
  function sync(page){
    if(!networkOpen())return;
    const row=current(),all=S.rtab==='net';
    if(!S.net||(!all&&!row?.key)){view=null;return;}
    const scope=S.rtab+':'+(row?.key||'');
    if(!view||view.scope!==scope)
      view={scope,page:page||1,link:row?.key||'',result:null,detail:null,id:null,loading:false,
        error:'',part:'general',detailError:'',version:-1,manual:false};
    if(view.version!==S.net.version&&!view.loading)readPage(view);
  }
  async function readPage(v){
    v.loading=true;v.error='';v.version=S.net.version;
    try{
      const result=await api('network',{page:v.page,size:50,link:v.link,...(v.link?{}:filters)});
      if(view!==v)return;
      v.result=result;v.page=result.page;
      const items=result.items;
      let focus=items.find(x=>x.id===v.id);
      if(!v.manual&&v.link)focus=items.find(x=>x.name==='add'||x.name==='cancel')||focus;
      focus=focus||items[0];
      if(!focus){v.id=null;v.detail=null;v.revision=(v.revision||0)+1;}
      else if(v.id!==focus.id||v.detail?.pending&&!focus.pending)
        readDetail(v,focus.id);
    }catch(e){
      if(view===v)v.error=e.message;
    }finally{
      v.loading=false;
      if(view===v)render();
    }
  }
  async function readDetail(v,id){
    v.id=id;v.detail=null;v.detailError='';
    const revision=v.revision=(v.revision||0)+1;
    try{
      const detail=await api('network',{id});
      if(v===view&&revision===v.revision){
        v.detail=detail;
        // 列表刷新可能比旧的详情响应先到，避免停留在“等待中”。
        if(detail.pending&&v.result.items.some(r=>r.id===id&&!r.pending))v.version=-1;
      }
    }catch(e){
      if(v===view&&revision===v.revision)v.detailError=e.message;
    }finally{if(view===v)render();}
  }
  function choose(id){
    if(!view?.result?.items.some(x=>x.id===id))return;
    view.manual=true;showPane();readDetail(view,id);
  }
  function filterBar(){
    if(S.rtab==='log')return `<div class="f trace-progress"><span>后台教学日历　${S.pre.n} / ${S.pre.total}</span>${lk('查看进度','calProgress')}</div>`;
    if(S.rtab==='rec'){
      const b=S.batch;
      return b&&b.st!=='preview'?`<div class="f trace-progress"><b>上次一键选课　${hms(b.at)}</b>${lk('查看每门结果','batchShow')}</div>`:'';
    }
    const select=(k,label,options)=>'<select class="cp" aria-label="'+label+'" data-c="netFilter" data-v="'+k+'">'+
      Object.entries({'':label,...options}).map(([v,s])=>'<option value="'+v+'"'+(filters[k]===v?' selected':'')+'>'+s+'</option>').join('')+'</select>';
    return `<div class="f net-filter">
      <label class="f q">${ic('s')}<input id="net-filter" type="search" maxlength="150" placeholder="接口、课程名、任务号或状态码" aria-label="搜索网络日志" value="${esc(filters.q)}" autocomplete="off"></label>
      ${select('method','全部方法',{GET:'GET',POST:'POST'})}
      ${select('status','全部状态',{pending:'等待响应',failed:'异常或未成功','2xx':'2xx','3xx':'3xx','4xx':'4xx','5xx':'5xx'})}
      ${bt('筛选','netSearch','x')}${lk('清除','netClear')}
      <span class="mu">当前会话 · 已脱敏</span><div id="net-pages"></div></div>`;
  }
  function updatePages(){
    if(S.rtab==='net'&&$('#net-pages'))put($('#net-pages'),view?.result?pager(view.result):'');
  }
  function pager(result){
    const {matched,page,size}=result, pages=Math.max(1,Math.ceil(matched/size));
    if(pages===1&&view.link)return '';
    return `<div class="f net-pages"><span>共 ${matched} 条</span><span class="g"></span>
      ${pages>1?lk('上一页','netPage',{v:page-1,why:page===1?'已是第一页':''})+'<span>'+page+' / '+pages+'</span>'+
       lk('下一页','netPage',{v:page+1,why:page===pages?'已是最后一页':''}):''}</div>`;
  }
  function summaryRows(){
    const log=S.rtab==='log', rows=log?S.acts:S.receipts;
    const action=current();
    if(!rows.length)return em(log?'还没有请求记录':'还没有回执',log?'操作记录会列在这里':'选课和退选的结果会列在这里');
    return plainTable(S.rtab,rows,(r,cells)=>{
      const out=log?null:OUTS(r);
      const fields=log?{
        request:`<span class="el">${esc(r.text)}</span>`,
        kind:`<span class="mu">${r.kind==='write'?'提交':'只读'}</span>`,
        st:`<span class="st ${{failed:'full',unknown:'warn',active:'acc'}[r.st]||'mu'}">${labels[r.st]||'—'}</span>`,
        duration:`<span class="n mu">${r.t1?elapsed(r.t1-r.t0):'—'}</span>`
      }:{
        title:`<b class="el">${esc(r.title)}</b>`,
        outcome:`<span class="st ${out[1]}">${out[0]}</span>`,
        reply:`<span class="mu el" data-tip="${esc(r.m)}">${esc(r.m)}</span>`
      };
      fields.at=`<span class="n mu">${hms(r.at)}</span>`;
      return `<button type="button" class="ro" ${at('netRow',{id:r.key})} aria-pressed="${r===action}">${cells(fields)}</button>`;
    },log?'trace-rows activity-rows':'trace-rows receipt-rows');
  }
  function listHtml(){
    if(S.rtab!=='net')return summaryRows();
    if(!S.net)return em('请重启本机终端','当前服务尚未加载网络日志');
    if(view?.error)return em('日志读取失败',esc(view.error),bt('重新读取','netRetry'));
    if(!view?.result)return em('正在读取网络日志','');
    const result=view.result;
    if(!result.items.length)return em('没有匹配的网络请求','试试更换筛选条件',lk('清除筛选','netClear'));
    const slow=Math.max(1,...result.items.map(r=>r.ms||0));
    return plainTable('net',result.items,(r,cells)=>
      `<button type="button" class="ro" aria-pressed="${view.id===r.id}" ${at('netSelect',{id:r.id})}>${cells({
        at:`<span class="n mu">${clock(r.at)}</span>`,
        verb:`<span class="verb">${esc(r.method)}</span>`,
        endpoint:`<span class="net-path el" data-tip="${esc(r.path)}"><b>${esc(r.name||'其他请求')}</b><small class="el">${esc(r.path)}</small></span>`,
        http:`<span class="n st ${tone(r)}">${http(r)}</span>`,
        biz:`<span class="n">${value(r.code)}</span>`,
        bytes:`<span class="n mu">${bytes(r.bytes)}</span>`,
        duration:`<span class="n duration">${elapsed(r.ms)}<i style="width:${Math.max(1,100*r.ms/slow)}%"></i></span>`
      })}</button>`,'trace-rows network-rows');
  }
  function fields(obj){
    const entries=Object.entries(obj||{});
    if(!entries.length)return '<p class="mu">无可展示字段</p>';
    return '<dl class="net-fields">'+entries.map(([k,v])=>'<dt>'+esc(k)+'</dt><dd>'+value(v)+'</dd>').join('')+'</dl>';
  }
  const block=(title,body)=>'<section class="trace-section"><h4>'+title+'</h4>'+body+'</section>';
  function detail(d,part){
    const result=d.error?'<p class="nf">'+esc(d.error)+'</p>':d.pending?'<p class="mu">等待教务返回</p>':'';
    const note=d.note?'<p class="mu">'+esc(d.note)+'</p>':'';
    if(part==='request')return block('查询参数',fields(d.query))+block('表单数据',fields(d.form))+
      block('请求头',fields(d.requestHeaders))+'<p class="mu">仅保留允许展示的字段，登录凭据和验证信息已省略。</p>';
    if(part==='response')return result+block('响应预览',note+(d.preview?'<pre>'+esc(d.preview)+'</pre>':''))+
      block('响应头',fields(d.responseHeaders));
    if(part==='timing')return block('请求耗时',fields({'开始时间':clock(d.at),
      'HTTPS 连接':d.httpsReused===true?'复用':d.httpsReused===false?'新建':'未知',
      '连接准备':elapsed(d.connectMs),'等待响应头':elapsed(d.waitMs),
      '读取正文':elapsed(d.downloadMs),'总用时':elapsed(d.ms)}))+
      block('本次超时设置',fields({'连接':d.connectTimeout+' 秒','读取':d.readTimeout+' 秒'}))+
      '<p class="mu">等待响应头已包含连接准备耗时。新建连接时包括加载信任根、TCP 建连和 TLS 握手，复用时记为 0 ms。未采集的耗时显示为 —。</p>';
    return result+fields({'HTTP 状态':http(d),'业务码':d.code,'响应类型':d.type,'请求正文':bytes(d.requestBytes),
      '响应正文':bytes(d.bytes),'总用时':elapsed(d.ms)})+note+
      (d.preview?block('响应预览','<pre>'+esc(d.preview)+'</pre>'):'');
  }
  function related(){
    if(!view?.link)return '';
    const result=view.result;
    if(!result)return '';
    if(!result.items.length)return '<p class="mu">'+(current()?.st==='active'?'正在处理，尚未发出教务请求。':'这次操作没有单独发起教务请求，可能使用了本地缓存。')+'</p>';
    return `<div><h4>关联请求 · ${result.matched} 条</h4><div class="related sc">${result.items.map(r=>
      `<button type="button" aria-pressed="${view.id===r.id}" ${at('netSelect',{id:r.id})}>
        <span class="n">${hms(r.at)}</span><b class="el">${esc(r.method)} ${esc(r.name||r.path)}</b>
        <span class="st ${tone(r)}">${http(r)}</span><span class="n mu">${elapsed(r.ms)}</span></button>`).join('')}</div>${pager(result)}</div>`;
  }
  function detailHtml(){
    const row=current(),v=view,d=v?.detail;
    const close=W<1180?'<button type="button" class="ib xx" data-a="closePane" aria-label="关闭详情">'+ic('x')+'</button>':'';
    let heading='';
    if(S.rtab!=='net'){
      if(!row)return close+em('没有选中的记录','');
      const operation=S.rtab==='log';
      const title=operation?row.text:row.title;
      const info=operation?labels[row.st]:(row.drop?'退选':'选课')+' · '+OUTS(row)[0]+' · '+row.id;
      heading=`<div><h2>${esc(title)}</h2><p class="mu">${clock(row.at)}　${esc(info)}</p>
        ${operation?'':'<p>'+esc(row.m)+'</p>'}</div>`;
    }
    let body='';
    if(!S.net||(row&&!row.key))body='<p class="mu">本机服务版本过旧，重启终端后可记录新的网络请求。</p>';
    else if(v?.error||v?.detailError)body='<p class="wa">'+esc(v.error||v.detailError)+'</p>'+lk('重新读取','netRetry');
    else if(!v?.result)body='<p class="mu">正在读取本机记录…</p>';
    else if(!d)body=v.id?'<p class="mu">正在读取详情…</p>':v.link?'':'<p class="mu">未选中请求</p>';
    else body=`<div class="trace-endpoint"><h3>${esc(d.method)} ${esc(d.name)} <small class="mu n">#${d.id}</small></h3>
      <p class="mu n">${clock(d.at)} · ${elapsed(d.ms)} · <b class="st ${tone(d)}">${http(d)}</b></p>
      <code>${esc(d.url||d.path)}</code></div>
      <div class="trace-tabs">${Object.entries(tabs).map(([id,title])=>
        `<button type="button" ${at('netPart',{v:id})} aria-pressed="${v.part===id}">${title}</button>`).join('')}</div>
      ${detail(d,v.part)}`;
    const group=v?.scope||S.rtab;
    return close+`<div class="in sc trace-detail" data-s="trace-${esc(group)}-${v?.id||0}-${v?.part||''}">${heading}${related()}${body}</div>`;
  }
  Object.assign(A,{
    netRow:e=>openRow(e.id),netSelect:e=>choose(Number(e.id)),
    netPage:e=>changePage(Number(e.v)),netRetry:()=>changePage(view?.page),
    netPart:e=>{if(view)view.part=e.v;},
    netSearch:()=>filter('q',$('#net-filter').value),
    netClear:()=>{filters={q:'',method:'',status:''};$('#net-filter').value='';changePage();}
  });
  CH.netFilter=el=>{filters.q=$('#net-filter').value.trim();filter(el.dataset.v,el.value);};
  return {reset,sync,listHtml,detailHtml,filterBar,filter,updatePages};
})();
