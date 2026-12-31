'use strict';

/* 本文件只在测试页面加载。禁止联网，模拟列设置存储及页面刷新。 */
let prefWrites=0, failure='';
window.fetch=async(url,init)=>{
  const args=JSON.parse(init.body);
  let data=null;
  if(url!=='/api')throw Error('页面意外访问其他地址');
  if(args.op==='state')data=args.since===demoState.version?{...demoState,view:null}:demoState;
  else if(args.op==='prefs'){demoState.prefs=args.prefs;prefWrites++;}
  else if(args.op==='cached')data={};
  else{failure='意外请求 '+args.op;throw Error(failure);}
  return {ok:true,json:async()=>({ok:true,data:structuredClone(data)})};
};
addEventListener('error',ev=>{failure='脚本异常 '+ev.lineno+' '+ev.message;});
addEventListener('load',async()=>{
  const assert=(ok,msg)=>{if(!ok)throw Error(msg);};
  const point=(el,type,x,y)=>el.dispatchEvent(new PointerEvent(type,{
    bubbles:true,cancelable:true,button:0,buttons:type==='pointerup'?0:1,
    clientX:x,clientY:y,pointerId:7,isPrimary:true,pointerType:'mouse'
  }));
  const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
  const index=el=>Array.from(el.parentElement.children).indexOf(el);
  try{
    await delay(60);
    const teacher=()=>$('#list [data-col=t]');
    const original=teacher();
    const row=$('#list [role=row]'),cell=row.children[1];
    const {x,y}=original.getBoundingClientRect();
    point(original,'pointerdown',x+20,y+10);
    point(original,'pointermove',x+320,y+10);
    const moved=index(original);
    assert(moved>1&&row.children[moved]===cell,'表头与单元格未实时换位');
    assert($('.col-lift .ro.h')&&$('.col-lift .ro:not(.h)'),'缺少悬浮列或课程内容');
    await refresh();paint();
    assert(teacher()===original&&index(original)===moved&&prefWrites===0,'刷新打断拖动或提前保存');
    point(original,'pointermove',x+20,y+10);
    assert(index(original)===1&&row.children[1]===cell,'反向拖动未还原');
    point(original,'pointermove',x+320,y+10);
    document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));
    assert(!$('.col-lift')&&index(teacher())===1&&prefWrites===0,'撤销失败');
    const next=teacher();
    point(next,'pointerdown',x+20,y+10);
    point(next,'pointermove',x+320,y+10);
    point(next,'pointerup',x+320,y+10);
    await delay(30);paint();
    assert(!S.sort&&index(teacher())===moved&&prefWrites===1,'松手未保存或误触排序');
    assert(demoState.prefs.cols.search.order[moved]==='t','存储顺序不正确');
    teacher().click();paint();
    assert(S.sort?.k==='t','单击表头未排序');
    teacher().dispatchEvent(new MouseEvent('contextmenu',{bubbles:true,clientX:x,clientY:y}));
    paint();
    assert($('.col-menu')&&!$('.col-grip')&&!$('[data-a=cReset]'),'右键菜单应仅调整显隐');
    $('#cc-t').click();paint();
    await delay(15);
    assert(!teacher()&&prefWrites===2,'右键隐藏未生效');
    A.close();A.cols();paint();
    const el=$('[data-card=title]'),r=el.getBoundingClientRect();
    point(el,'pointerdown',r.x+25,r.y+16);
    point(el,'pointermove',r.x+25,r.y+156);
    const target=index(el);
    assert(target>1&&$('.col-lift .col-card'),'卡片未提起或未实时换位');
    point(el,'pointerup',r.x+25,r.y+156);
    assert(S.dlg.order[target]==='title'&&colsOf('search').order[0]==='title','草稿未隔离');
    A.cSave();paint();await delay(20);
    assert(demoState.prefs.cols.search.order[target]==='title'&&prefWrites===3,'卡片排序未保存');
    go('watch');A.manage();paint();
    const head=$('#list [data-col=time]'),from=head.getBoundingClientRect();
    point(head,'pointerdown',from.x+5,from.y+10);
    point(head,'pointermove',from.x+270,from.y+10);
    assert(index(head)>2&&$('.ro.h').children[0].getAttribute('role')==='checkbox','多选框被移动');
    point(head,'pointercancel',from.x+270,from.y+10);
    assert(!$('.col-lift')&&prefWrites===3,'取消后仍有悬浮层或误保存');
    document.title=failure||'拖动测试通过';
  }catch(e){document.title=failure||e.message;}
});
