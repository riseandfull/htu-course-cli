'use strict';

/* 仅上报固定动作和程序位置。调试开关与记录由终端会话持有。 */
const Diagnostics=(()=>{
  let state,items,loaded,queue,chain,busy,reading;
  function reset(){
    state={enabled:false,count:0,version:-1};items=[];loaded=-1;
    queue=[];chain=Promise.resolve();busy=false;reading=false;
  }
  const kinds={ui:'页面',begin:'开始',end:'完成',error:'异常',rejection:'异常',monitor:'监控',calendar:'日历',status:'状态',debug:'调试'};
  const actions={login:'登录',loginNext:'选择登录方式',loginGo:'提交登录',loginX:'取消登录',removeOnDrop:'退选清理设置',query:'检索课程',mine:'已选清单',refresh:'更新配置',add:'选课',drop:'退选',batch:'一键选课',doc:'教学日历',
    watch:'监控进度',start:'启动监控',pause:'暂停监控',resume:'继续监控',end:'结束监控',preload:'后台日历',
    candidate:'候选名单',toggle:'监控名单',drag:'调整列顺序',cols:'列设置',chide:'显隐列',prefs:'保存偏好',go:'切换页面',
    contextmenu:'表头菜单',windowError:'脚本报错',unhandledrejection:'异步报错',debug:'Debug 开关'};
  const failed=x=>['error','rejection'].includes(x.kind);
  function sync(data){
    if(!data||data.version<state.version)return;
    const {enabled,count,version,file='',writeError=''}=data;
    if(writeError&&!state.writeError)say(writeError);
    state={enabled,count,version,file,writeError};
    if(data.items){items=data.items;loaded=version;}
    if(S.dlg?.k==='debug'&&loaded<version&&!reading)load();
  }
  function request(opts){
    const at=epoch;
    const task=chain.then(async()=>{
      if(epoch!==at)return;
      const data=await api('debug',opts);
      if(epoch===at){sync(data);render();}
    });
    chain=task.catch(()=>{});
    return task;
  }
  async function load(){
    if(reading)return;
    reading=true;
    const at=epoch;
    try{await request({});}
    catch{if(at===epoch)say('无法读取调试记录，请检查终端是否已更新。');}
    finally{if(at===epoch)reading=false;}
  }
  function flush(){
    if(!queue.length)return;
    const events=queue;queue=[];
    // 诊断请求本身失败不再触发新诊断，避免连接故障反复上报。
    request({events,compact:true}).catch(()=>{});
  }
  function event(action,kind='ui',source='ui.js',error,line,column){
    if(!state?.enabled||!action||action.startsWith('debug'))return;
    const item={kind,action,source};
    if(kind!=='ui'){
      item.name=['TypeError','RangeError','ReferenceError','SyntaxError','URIError','EvalError','AggregateError','DOMException'].includes(error?.name)?error.name:'Error';
      if(Number.isInteger(line))item.line=line;
      if(Number.isInteger(column))item.column=column;
    }
    queue.push(item);
    // 同一轮事件合并上报，异常立即送给本机终端，避免依赖延时定时器。
    if(queue.length>=40||kind!=='ui')flush();
    else if(queue.length===1)Promise.resolve().then(flush);
  }
  function report(kind,err,url,line,column){
    const m=String(url||err?.stack||'').match(/\b(ui|bridge|debug|columns|network)\.js\b(?::(\d+):(\d+))?/);
    event(kind==='error'?'windowError':'unhandledrejection',kind,m?m[1]+'.js':'',err,line||Number(m?.[2]),column||Number(m?.[3]));
  }
  addEventListener('error',ev=>report('error',ev.error,ev.filename,ev.lineno,ev.colno));
  addEventListener('unhandledrejection',ev=>report('rejection',ev.reason));
  addEventListener('pagehide',flush);
  async function change(options){
    if(busy)return;
    const at=epoch;
    busy=true;flush();render();
    try{
      await request(options);
      if(at===epoch&&options.enabled&&!state.writeError&&S.dlg?.k!=='debug')
        say(state.file?'Debug 已开启，脱敏记录写入 '+state.file:'请重启终端以启用日志文件。');
    }catch{if(at===epoch)say('无法修改调试设置，请检查本机终端版本。');}
    finally{if(at===epoch){busy=false;render();}}
  }
  function toolbar(){
    const on=state.enabled;
    return '<div class="f debug-controls"><button type="button" class="cp" role="switch" aria-checked="'+on+
      '" '+at('debugToggle',{why:busy?'正在更新':'',tip:on?'停止记录并记住选择，保留已有日志文件':'记住选择，脱敏调试记录和网络日志按天写入 logs 文件夹'})+
      '><span class="debug-dot"></span>'+(on?'关闭 Debug':'开启 Debug')+'</button>'+
      (on||state.count||state.file?bt(state.writeError?'日志写入异常':'调试记录 · '+state.count,'debugOpen',state.writeError?'r s':'s'):'')+'</div>';
  }
  function dialog(d){
    const list=d.errors?items.filter(failed):items;
    const rows=list.map(x=>{
      const label=actions[x.action]||x.action;
      const linked=S.screen==='main'&&x.link&&S.acts.some(a=>a.key===x.link);
      return '<div class="diag-line"><time class="n mu">'+esc(x.at)+'</time><strong class="st '+(failed(x)?'full':'acc')+'">'+
        esc(kinds[x.kind]||x.kind)+'</strong><div><b>'+esc(label)+'</b> <small class="mu">'+(label===x.action?'':esc(x.action))+
        '</small><div class="mu">'+esc(x.info)+'</div></div>'+(linked?lk('网络详情','debugLink',{id:x.link}):'')+'</div>';
    }).join('');
    const folder=state.file?'<div class="diag-file f"><div class="g"><b>'+(state.enabled?'当前文件':'最近文件')+'</b> <code>'+
      esc(state.file)+'</code></div>'+lk('打开日志文件夹','debugFolder')+'</div>':
      '<p class="wa">请重启本机终端以启用日志文件。</p>';
    return box('<div class="f"><h2 class="g">调试记录</h2><b class="st '+(state.enabled?'acc':'mu')+'">'+(state.enabled?'正在记录':'已停止记录')+'</b></div>'+
      folder+(state.writeError?'<p class="wa" role="alert">'+esc(state.writeError)+'</p>':'')+
      '<p class="mu">调试记录和网络日志按天脱敏保存，本页显示最近 500 条调试记录。清空页面或退出登录会保留文件。</p>'+
      '<div class="f diag-actions">'+chip('全部',items.length,'debugFilter','all',!d.errors)+
      chip('仅异常',items.filter(failed).length,'debugFilter','errors',!!d.errors)+G+lk('刷新','debugRefresh')+'</div>'+
      '<div class="sc diag-scroll" data-s="diag-'+(d.errors?'errors':'all')+'">'+(rows||em(loaded<0?'正在读取…':d.errors?'暂无异常':'暂无记录',''))+'</div>',
      lk('清空页面记录','debugClear',{why:!items.length?'没有记录':''})+G+
      bt(state.enabled?'关闭 Debug':'开启 Debug','debugToggle','',{why:busy?'正在更新':''})+shut('关闭窗口','k',1),'w diag','调试记录');
  }
  DLG.debug=dialog;
  Object.assign(A,{
    debugToggle:()=>change({enabled:!state.enabled}),
    debugFolder:()=>quiet(api('openLogs')),
    debugOpen:()=>{S.toast=null;S.dlg={k:'debug'};flush();load();},
    debugRefresh:()=>load(),debugClear:()=>change({clear:true}),
    debugFilter:e=>{S.dlg.errors=e.v==='errors';},
    debugLink:e=>{
      if(!S.acts.some(a=>a.key===e.id))return say('该操作已移出最近请求记录，可按时间查看网络日志。');
      S.dlg=null;A.rtab({v:'log'});A.netRow({id:e.id});
    }
  });
  return {reset,sync,toolbar,event,flush,ready:()=>{flush();return chain;}};
})();
