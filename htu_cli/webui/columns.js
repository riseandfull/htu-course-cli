'use strict';

/* 右键菜单即时改显隐，设置窗口保留草稿，表头拖动只交换可见列。 */
const ColumnUI=(()=>{
  let drag=null,skipClick=false;
  const grip='<span class="col-grip" aria-hidden="true"></span>';
  function open(v,point){
    const c=colsOf(v);
    S.dlg={k:'cols',v,order:[...c.order],hidden:[...c.hidden],visibleOnly:!!point,...point};
  }
  function commit(v,order,hidden){
    S.cols[v]={order:[...order],hidden:[...hidden]};
    savePrefs();
  }
  function save(){
    const d=S.dlg;
    if(!d.visibleOnly)commit(d.v,d.order,d.hidden);
    S.dlg=null;
  }
  function reset(){
    const d=S.dlg;
    if(!d.visibleOnly)Object.assign(d,{order:[...COLS0[d.v].order],hidden:[...COLS0[d.v].hidden]});
  }
  function toggle(el){
    const d=S.dlg,k=el.value;
    if(!d.order.includes(k))return;
    if(el.checked)d.hidden=d.hidden.filter(x=>x!==k);
    else if(d.order.length-d.hidden.length>1&&!d.hidden.includes(k))d.hidden.push(k);
    else {el.checked=true;return;}
    if(d.visibleOnly)commit(d.v,d.order,d.hidden);
  }
  function dialog(d){
    const n=d.order.length-d.hidden.length, menu=d.visibleOnly;
    const rows=d.order.map(k=>{
      const on=!d.hidden.includes(k);
      const check='<input type="checkbox" data-c="chide" id="cc-'+k+'" value="'+k+'"'+
        (on?' checked':'')+(on&&n===1?' disabled':'')+'>';
      return menu?'<label>'+check+COL[k].n+'</label>':
        '<label class="col-card" data-card="'+k+'">'+grip+'<span class="g">'+COL[k].n+'</span>'+check+'</label>';
    }).join('');
    const title='<div class="f"><h2 class="g">显示哪些列</h2><span class="mu n">已选 '+n+' 列</span></div>';
    if(menu)return box(title+'<div class="col-choices">'+rows+'</div>',shut('完成','',1),'col-menu','显示哪些列');
    return box(title+'<p class="mu">拖动卡片调整顺序，勾选要显示的列。</p><div class="col-cards">'+rows+'</div>',
      bt('恢复默认','cReset')+G+shut()+bt('保存','cSave','k',{f:1}),'m col-dialog','显示哪些列');
  }
  function position(el,d){
    const menu=el.querySelector('.col-menu');
    if(!menu)return;
    menu.style.left=Math.max(8,Math.min(d.x,innerWidth-menu.offsetWidth-8))+'px';
    menu.style.top=Math.max(8,Math.min(d.y,innerHeight-menu.offsetHeight-8))+'px';
  }
  function reordered(v,visible){
    const {order,hidden}=colsOf(v);
    let i=0;
    return order.map(k=>hidden.includes(k)?k:visible[i++]);
  }
  function move(arr,i,j){
    arr.splice(j,0,arr.splice(i,1)[0]);
  }

  document.addEventListener('contextmenu',ev=>{
    const table=ev.target.closest('[data-columns] .ro.h')?.closest('[data-columns]');
    if(!table)return;
    ev.preventDefault();
    if(drag||S.dlg)return;
    hide();
    open(table.dataset.columns,{x:ev.clientX,y:ev.clientY});
    if(typeof Diagnostics!=='undefined')Diagnostics.event('contextmenu','ui','columns.js');
    render();
  });
  function consumeClick(ev){
    if(skipClick){skipClick=false;ev.preventDefault();return true;}
    if(S.dlg?.visibleOnly&&ev.target===$('#mask')){A.close();render();return true;}
    return false;
  }
  function down(ev){
    if(ev.button!==0||ev.isPrimary===false||drag)return;
    skipClick=false;
    const cell=ev.target.closest('[data-columns] .ro.h [data-col],.col-cards [data-card]');
    if(!cell||ev.target.closest('input'))return;
    const horizontal=!!cell.dataset.col;
    const table=cell.closest('[data-columns]');
    const root=cell.parentElement, rows=horizontal?[...table.children]:[root];
    const cells=Array.from(root.children).filter(x=>x.dataset[horizontal?'col':'card']);
    if(cells.length<2)return;
    drag={horizontal,cell,table,root,rows,offset:root.children.length-cells.length,
      scroll:horizontal?$('#list'):cell.closest('.bd'),v:table?.dataset.columns||S.dlg.v,
      id:ev.pointerId,x:ev.clientX,y:ev.clientY,start:horizontal?ev.clientX:ev.clientY,
      index:cells.indexOf(cell),keys:cells.map(x=>x.dataset[horizontal?'col':'card']),
      from:cells.indexOf(cell),active:false};
  }
  // 只克隆可见单元格。悬浮层不接收点击，原行和真实数据仍在表内。
  function lift(d){
    const {horizontal:h,table,scroll,cell,offset,root}=d;
    d.active=true;
    hide();
    document.body.classList.add('moving-column');
    if(h&&table.classList.contains('pin-title')){
      if(!d.index)scroll.scrollLeft=0;
      table.classList.remove('pin-title');
    }
    try{scroll.setPointerCapture(d.id);}catch{}
    const r=cell.getBoundingClientRect(), frame=scroll.getBoundingClientRect();
    d.grab=d.start-(h?r.left:r.top);
    d.sizes=new Map(d.keys.map((k,i)=>{
      const rect=root.children[offset+i].getBoundingClientRect();
      return [k,h?rect.width:rect.height];
    }));
    d.gap=parseFloat(getComputedStyle(root)[h?'columnGap':'rowGap'])||0;
    d.ghost=document.createElement('div');
    const g=d.ghost;
    g.className='col-lift'+(h?' whole-col':'');
    g.setAttribute('aria-hidden','true');
    g.inert=true;
    if(h){
      const top=root.getBoundingClientRect().top;
      const bottom=Math.min(table.getBoundingClientRect().bottom,frame.top+scroll.clientHeight);
      g.style.cssText='top:'+top+'px;left:0;height:'+Math.max(0,bottom-top)+'px;width:'+(r.width+16)+'px';
      d.visible=[];
      for(const row of d.rows){
        const rc=row.getBoundingClientRect();
        if(rc.bottom<=top||rc.top>=bottom)continue;
        d.visible.push(row);
        const band=document.createElement('div');
        band.className='ro'+(row===root?' h':'');
        band.style.cssText='top:'+(rc.top-top)+'px;height:'+rc.height+'px';
        if(row.matches('[aria-selected=true],[aria-pressed=true]'))band.classList.add('highlight');
        band.append(row.children[offset+d.index].cloneNode(true));
        g.append(band);
      }
    }else{
      d.visible=d.rows;
      g.style.cssText='left:'+r.left+'px;top:0;width:'+r.width+'px';
      g.append(cell.cloneNode(true));
    }
    for(const node of g.querySelectorAll('[id]'))node.removeAttribute('id');
    for(const row of d.rows)row.children[offset+d.index].classList.add('col-slot');
    d.motion=!matchMedia('(prefers-reduced-motion: reduce)').matches;
    document.body.append(g);
    d.animations=new Map();
  }
  // 以占位格的边界判断是否跨过相邻项中线，避免窄列和宽列互换后反复跳动。
  function place(d){
    const {horizontal:h,scroll,keys,offset,root,index:i}=d;
    const rect=scroll.getBoundingClientRect(), pos=(h?d.x:d.y)-d.grab;
    const slot=root.children[offset+i].getBoundingClientRect();
    const a=h?slot.left:slot.top, size=d.sizes.get(keys[i]);
    const min=h?rect.left:rect.top,max=min+(h?scroll.clientWidth:scroll.clientHeight)-size;
    const follow=Math.max(min,Math.min(max,pos));
    d.ghost.style.transform=h?'translate3d('+(follow-8)+'px,0,0)':'translate3d(0,'+follow+'px,0)';
    let j=i,edge=a;
    const dir=pos>a?1:-1;
    while(j+dir>=0&&j+dir<keys.length){
      const w=d.sizes.get(keys[j+dir]);
      if((pos-edge)*dir<w/2+d.gap/2)break;
      j+=dir;edge+=dir*(w+d.gap);
    }
    if(i===j)return;
    move(keys,i,j);
    for(const row of d.rows){
      const c=row.children;
      row.insertBefore(c[offset+i],c[offset+j+(j>i?1:0)]||null);
    }
    if(h)d.table.style.setProperty('--tracks',(offset?'18px ':'')+keys.map(k=>d.sizes.get(k)+'px').join(' '));
    d.index=j;
    if(!d.motion)return;
    for(const row of d.visible){
      for(let k=i;k!==j;k+=dir){
        const n=row.children[offset+k];
        const prior=d.animations.get(n);
        let delta=dir*(size+d.gap);
        if(prior?.playState==='running'){
          const t=getComputedStyle(n).transform;
          if(t!=='none')delta+=new DOMMatrix(t)[h?'m41':'m42'];
          prior.cancel();
        }
        const start=(h?'translateX(':'translateY(')+delta+'px)';
        d.animations.set(n,n.animate([{transform:start},{transform:'none'}],
          {duration:160,easing:'cubic-bezier(0.23, 1, 0.32, 1)'}));
      }
    }
  }
  function edgeScroll(d){
    if(d!==drag||!d.active)return;
    const {horizontal:h,scroll:s}=d,r=s.getBoundingClientRect();
    const p=h?d.x:d.y,lo=h?r.left:r.top,hi=lo+(h?s.clientWidth:s.clientHeight);
    const step=Math.round(Math.max(-16,Math.min(16,(Math.max(0,p-hi+38)-Math.max(0,lo+38-p))*0.42)));
    const prop=h?'scrollLeft':'scrollTop',old=s[prop];
    if(step)s[prop]+=step;
    if(old!==s[prop])place(d);
    d.frame=requestAnimationFrame(()=>edgeScroll(d));
  }
  function motion(ev){
    const d=drag;
    if(!d||ev.pointerId!==d.id)return;
    d.x=ev.clientX;d.y=ev.clientY;
    if(!d.active){
      if(Math.abs((d.horizontal?d.x:d.y)-d.start)<5)return;
      if(!d.cell.isConnected)return finish(false);
      lift(d);
      edgeScroll(d);
    }
    ev.preventDefault();place(d);
  }
  function finish(apply){
    const d=drag;if(!d)return;
    drag=null;
    if(!d.active){render();return;}
    cancelAnimationFrame(d.frame);
    d.ghost.remove();
    document.body.classList.remove('moving-column');
    if(d.scroll.hasPointerCapture?.(d.id))d.scroll.releasePointerCapture(d.id);
    skipClick=true;setTimeout(()=>{skipClick=false;},0);
    const el=d.horizontal?$('#list'):$('#mask');
    el._h=null;
    if(apply&&d.from!==d.index){
      if(d.horizontal)commit(d.v,reordered(d.v,d.keys),colsOf(d.v).hidden);
      else if(S.dlg?.v===d.v)S.dlg.order=d.keys;
      if(typeof Diagnostics!=='undefined')Diagnostics.event('drag','ui','columns.js');
    }
    paint();
  }
  function key(ev){
    if(!drag)return false;
    if(ev.key==='Escape')finish(false);
    ev.preventDefault();return true;
  }
  document.addEventListener('pointerdown',down);
  document.addEventListener('pointermove',motion);
  document.addEventListener('pointerup',ev=>{if(ev.pointerId===drag?.id)finish(true);});
  for(const type of ['pointercancel','lostpointercapture'])
    document.addEventListener(type,ev=>{if(ev.pointerId===drag?.id)finish(false);});
  addEventListener('blur',()=>finish(false));
  addEventListener('resize',()=>finish(false));
  return {open,reset,toggle,save,dialog,position,key,consumeClick,reordered,
    holdsTable:()=>!!drag?.horizontal,cancel:()=>finish(false)};
})();
