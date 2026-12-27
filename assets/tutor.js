/* Self-contained offline learning. All book/user strings are rendered as text, never HTML. */
(() => {
  'use strict';
  const payload = JSON.parse(document.getElementById('book-data').textContent);
  const {book, revision, session: embedded} = payload;
  const guest = payload.shared && !payload.cloud_sync;
  const meta = book.book, key = payload.storage_namespace
    ? `deep-book-tutor:v1:host:${payload.shared?'shared:':''}${payload.storage_namespace}:${meta.id}`
    : `deep-book-tutor:v1:${meta.id}`;
  const $ = id => document.getElementById(id);
  const types = new Set(['note','review','position','question','answer','observation','annotation']);
  const names = {annotation:'划线笔记',note:'笔记',review:'阅读标记',position:'学习位置',question:'我的问题',answer:'老师回应',observation:'理解观察'};
  const supports = {independent:'独立回答',hinted:'提示后完成',self_reported:'用户自报'};
  const kinds = {quote:'原文摘录',book:'原书内容 · 转述',interpretation:'AI 解读',extension:'补充材料'};
  if(payload.quote_warning)kinds.quote='旧版摘录 · 请核对原文';
  const chapters = new Map(book.chapters.map(c => [c.id,c]));
  const lessons = new Map(book.lessons.map(l => [l.id,l]));
  const sources = new Map(book.sources.map(s => [s.id,s.locator]));
  let state, storageOK = true, current, view = 'overview', renderVersion=0;
  const cloud = payload.cloud_sync === true && /^https?:$/.test(location.protocol) && /\/(?:books|shared)\/[^/]+\/$/.test(location.pathname);
  const syncURL = cloud ? location.pathname.replace(/\/(books|shared)\/([^/]+)\/$/, '/v1/$1/$2/records') : null;
  const cursorKey = key+':cursor';
  let cursor=null, pendingCursor=null, cloudVersion=0, initialized=false, busy=false, dirty=false, etag='', syncTimer;
  let interacted=false, scrollIntent=false, restoringUntil=0, scrollTimer, noteTimer, saveNote=null, updateNote=null, resumeDone=false;
  const tail = list => list[list.length-1];
  const uid = () => globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(36).slice(2)}`;
  const assert = (ok,msg) => { if (!ok) throw new Error(msg); };
  const nonempty = x => typeof x === 'string' && !!x.trim();
  const stable = x => Array.isArray(x) ? `[${x.map(stable).join(',')}]` : x && typeof x === 'object' ? `{${Object.keys(x).sort().map(k=>JSON.stringify(k)+':'+stable(x[k])).join(',')}}` : JSON.stringify(x);
  // Python records can include microseconds. Date.parse only retains milliseconds.
  const micros = at => Number((at.match(/\.(\d+)/)?.[1]||'').padEnd(6,'0').slice(3,6));
  const timestamp = at => Date.parse(at.replace(/([+-]\d{2})(\d{2})$/, '$1:$2'));
  const order = (a,b) => timestamp(a.at)-timestamp(b.at) || micros(a.at)-micros(b.at) || (a.id<b.id?-1:a.id>b.id?1:0);
  const validTime = at => Number.isFinite(timestamp(at)) && /(Z|[+-]\d{2}:?\d{2})$/.test(at);
  function validate(s) {
    assert(s && s.schema_version === 1 && s.book_id === meta.id, '记录格式不符或属于另一本书。');
    assert(Array.isArray(s.events), '缺少事件列表。');
    if('reading_cursor' in s)assert(validCursor(s.reading_cursor),'阅读位置无效。');
    const ids = new Map();
    for (const e of s.events) {
      assert(e && ['id','at','revision','type'].every(k=>nonempty(e[k])), '事件字段不完整。');
      assert(!ids.has(e.id) && types.has(e.type), '重复事件 ID 或未知事件类型。');
      assert(/^[a-f0-9]{64}$/.test(e.revision), '事件版本无效。');
      assert(validTime(e.at), '事件时间需包含时区。');
      if(e.type==='annotation'){
        const t=e.target;
        assert(t && ['lesson','original'].includes(t.scope) && nonempty(t.id) && nonempty(t.title) && nonempty(e.quote), '划线位置或文字缺失。');
        assert(Array.isArray(t.parts) && t.parts.length>0 && t.parts.every(p=>p && nonempty(p.anchor) && nonempty(p.text) && Number.isInteger(p.start) && Number.isInteger(p.end) && p.start>=0 && p.end>p.start), '划线范围无效。');
        assert(e.revision!==revision || (t.scope==='lesson'?lessons:chapters).has(t.id), '划线对应章节不存在。');
      }else assert(nonempty(e.lesson_id) && (e.revision !== revision || lessons.has(e.lesson_id)), '当前版本包含未知主题。');
      assert(e.text === undefined || typeof e.text === 'string', '事件正文必须是文本。');
      if (['question','answer','observation'].includes(e.type)) assert(nonempty(e.text), '问题或反馈缺少正文。');
      if (e.type === 'review') assert(typeof e.value === 'boolean', '阅读标记必须为布尔值。');
      if (e.type === 'observation') {
        assert(Object.prototype.hasOwnProperty.call(supports,e.support) && nonempty(e.goal_id) && nonempty(e.feedback) && nonempty(e.next_step), '理解观察缺少依据或下一步。');
        assert(e.revision !== revision || lessons.get(e.lesson_id).goal_ids.includes(e.goal_id), '观察目标不属于该主题。');
      }
      ids.set(e.id,e);
    }
    for (const e of s.events) if (e.type === 'answer') {
      const q = ids.get(e.reply_to);
      assert(q && q.type === 'question' && q.lesson_id === e.lesson_id, '回答没有关联到同主题的问题。');
    }
    return s;
  }
  function merge(a,b) {
    validate(a); validate(b);
    const map = new Map(a.events.map(e=>[e.id,e]));
    b.events.forEach(e=>{
      assert(!map.has(e.id) || stable(map.get(e.id)) === stable(e), '同一事件 ID 内容冲突；原记录已保留，请保留两份文件核对。');
      map.set(e.id,e);
    });
    return {schema_version:1,book_id:meta.id,events:[...map.values()].sort(order)};
  }
  const message = text => {
    const status=$('status');
    status.textContent=text;
    for(const effect of status.getAnimations())effect.currentTime=0;
  };
  validate(embedded);
  // Keep the replaceable reading position separate from the append-only event log.
  const {reading_cursor:initialCursor,...initialSession}=embedded;
  state=initialSession;
  cursor=initialCursor||null;
  if(!guest)try {
    const local = localStorage.getItem(key);
    if (local) state = merge(state,JSON.parse(local));
    localStorage.setItem(key,JSON.stringify(state));
  } catch (err) {
    storageOK = false;
    message('本地记录暂不能合并或保存，原数据未覆盖。当前可继续使用，但离开前必须导出 JSON。原因：'+err.message);
  }
  const active = () => state.events.filter(e=>e.revision === revision);
  const last = (type,id,all=false) => tail((all?state.events:active()).filter(e=>e.type===type && e.lesson_id===id).sort(order));
  function newerCursor(candidate){
    return candidate && (!cursor || (candidate.revision===revision && cursor.revision!==revision) ||
      ((candidate.revision===revision)===(cursor.revision===revision) && order(candidate,cursor)>0));
  }
  function resumeTarget(){
    // A rejected device's position event must never overrule the server's cursor.
    const precise=cursor?.revision===revision?cursor:null;
    if(cloud && precise)return precise;
    const position=tail(active().filter(e=>e.type==='position').sort(order));
    return position && (!precise || order(position,precise)>0)?position:precise;
  }
  const resumePosition = () => resumeTarget()?.lesson_id || book.lessons[0].id;
  function storedPosition(){
    try{return JSON.parse(localStorage.getItem(cursorKey)||'null');}
    catch{return null;}
  }
  function adoptPending(saved){
    const candidate=saved?.cursor;
    if(!cloud || saved?.pending?.base_version!==cloudVersion || !validCursor(candidate) ||
       candidate.revision!==revision || saved.pending.cursor?.id!==candidate.id ||
       pendingCursor?.cursor.id===candidate.id)return false;
    cursor=candidate;
    scrollIntent=false;
    pendingCursor={cursor,base_version:cloudVersion};
    return true;
  }
  if(!guest){
    const saved=storedPosition();
    if(cloud && Number.isSafeInteger(saved?.version) && saved.version>=0)cloudVersion=saved.version;
    if(validCursor(saved?.cursor) && newerCursor(saved.cursor))cursor=saved.cursor;
    adoptPending(saved);
  }
  current = resumePosition();
  function persist(next, changed=true) {
    validate(next);
    if (!guest && storageOK) {
      try {
        const raw = localStorage.getItem(key);
        if (raw) next = merge(next,JSON.parse(raw));
        localStorage.setItem(key,JSON.stringify(next));
      } catch (err) {
        storageOK = false;
        message('自动保存未完成，请导出 JSON 备份。原本地数据未覆盖。原因：'+err.message);
      }
    }
    state = next;
    if(changed && cloud){dirty=true;scheduleSync();}
  }
  function add(type,lesson_id,extra={}) {
    const id = uid();
    const event = {id,at:new Date().toISOString(),revision,type,...(lesson_id?{lesson_id}:{}),...extra};
    persist({...state,events:[...state.events,event].sort(order)});
    return event;
  }
  function el(tag,text,cls) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  }
  function button(text,fn) { const b=el('button',text); b.type='button'; b.addEventListener('click',fn); return b; }
  function sourceLabel(id,span) {
    const chapter=span && book.chapters.find(c=>c.teaching_required!==false && (c.source_spans||[]).some(s=>s.source_id===id && s.start_paragraph<=span.start_paragraph && s.end_paragraph>=span.end_paragraph));
    return chapter?chapter.title:'';
  }
  function openSource(id, span, title) {
    const unit=payload.source_reader?.[id], body=$('source-body'); body.replaceChildren();
    $('source-title').textContent=title||sourceLabel(id,span)||'原文';
    const location=el('details');location.append(el('summary','详细定位'),el('p',sources.get(id),'muted'));body.append(location);
    if(!unit) body.append(el('p','此学习包未附原文，可以在原书中查阅对应章节；包内讲解仍可继续阅读。'));
    else {
      body.append(el('p','以下为原文文本，段号用于本页定位；图片、表格与原版排版请查看原书。','muted'));
      unit.paragraphs.forEach((text,i)=>{
        const p=el('p',`${i+1} · ${text}`); p.id='source-p-'+(i+1);
        if(span && i+1>=span.start_paragraph && i+1<=span.end_paragraph)p.className='source-highlight';
        body.append(p);
      });
    }
    if(typeof $('source-dialog').showModal==='function')$('source-dialog').showModal();
    else $('source-dialog').setAttribute('open','');
    if(span && unit)requestAnimationFrame(()=>$('source-p-'+span.start_paragraph)?.scrollIntoView({block:'center'}));
    else body.scrollTop=0;
  }
  function cite(ids, spans=[],chapterTitle) {
    const box=el('div',undefined,'source-ref'),targets=[];
    ids.forEach(id=>{const matches=spans.filter(s=>s.source_id===id);(matches.length?matches:[null]).forEach(span=>targets.push({id,span}));});
    targets.forEach(({id,span},i)=>{
      const title=chapterTitle||sourceLabel(id,span);
      const label='查看原文';
      box.append(button(label,()=>openSource(id,span,title)));
    });
    return box;
  }
  // Only the template creates SVG. All book-provided labels stay text nodes.
  function mapArt(type,index,count,loop){
    const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
    svg.setAttribute('viewBox','0 0 80 80');
    svg.setAttribute('aria-hidden','true');
    function draw(tag,attrs){
      const shape=document.createElementNS(svg.namespaceURI,tag);
      for(const [key,value] of Object.entries(attrs))shape.setAttribute(key,value);
      svg.append(shape);
    }
    const circle=(cx,cy,r,fill='none')=>draw('circle',{cx,cy,r,fill});
    const path=d=>draw('path',{d});
    if(type==='relationships'){
      path('M23 28L56 48M24 56L56 48');
      circle(23,28,9,'var(--paper)');circle(24,56,6,'var(--paper)');circle(56,48,12,'currentColor');
    }else if(type==='timeline'){
      circle(40,40,24);path('M40 21V40L53 47');circle(40,40,3,'currentColor');
    }else if(type==='comparison'){
      circle(29,40,20);circle(51,40,20);
      draw('path',{d:'M40 23.3A20 20 0 0 1 40 56.7A20 20 0 0 1 40 23.3',fill:'currentColor',opacity:.3});
    }else if(!loop){
      circle(40,40,24);
      circle(40,40,15);
      const arc=document.createElementNS(svg.namespaceURI,'circle');
      arc.setAttribute('cx','40');arc.setAttribute('cy','40');arc.setAttribute('r','20');
      arc.setAttribute('pathLength',count);arc.setAttribute('stroke-dasharray',(index+1)+' '+count);
      arc.setAttribute('stroke-width','6');arc.setAttribute('transform','rotate(-90 40 40)');
      svg.append(arc);
    }else if(index===0){
      for(const r of [25,17,8])circle(37,43,r);
      path('M37 43L66 14M56 24V14L65 6V15H74L66 24Z');
    }else if(index===count-1){
      path('M15 40H29L36 25L45 54L51 40H65M20 28A24 24 0 0 1 62 30L63 18M62 30L51 26M60 52A24 24 0 0 1 18 50L17 62M18 50L29 54');
    }else{
      path('M16 24H64M16 40H64M16 56H64');
      for(const [x,y] of [[30,24],[52,40],[36,56]])circle(x,y,5,'var(--paper)');
    }
    return svg;
  }

  function mapLinks(node){
    const links=el('div',undefined,'map-links');
    if(node.lesson_id && lessons.has(node.lesson_id))
      links.append(button('读这一讲 · '+lessons.get(node.lesson_id).title,()=>navigate(node.lesson_id)));
    if(node.source_ids.length)links.append(cite(node.source_ids,node.source_spans));
    return links;
  }

  // Keep real buttons and text accessible. SVG only connects their measured positions.
  let mapObserver,activeMap=0;
  const mapState=new WeakMap();
  // Printing the active view must include collapsed evidence in every browser.
  let closedOutlines=[];
  window.addEventListener('beforeprint',()=>{
    closedOutlines=[...document.querySelectorAll('.graph-outline:not([open])')];
    closedOutlines.forEach(d=>d.open=true);
  });
  window.addEventListener('afterprint',()=>closedOutlines.forEach(d=>d.open=false));
  function drawGraph(box,v){
    const network=v.type==='relationships';
    const memory=mapState.get(v)||{};
    mapState.set(v,memory);
    const hint=el('small','可在图内滚动，或展开下方的全部关系。','graph-hint');
    hint.hidden=true;
    const controls=el('div',undefined,'graph-controls');
    const frame=el('div',undefined,'graph-frame');
    const plot=el('div',undefined,'graph-plot '+v.type);
    const panel=el('div',undefined,'map-detail');
    panel.setAttribute('aria-live','polite');
    frame.append(plot);
    box.append(controls,hint,frame,panel);
    const names=new Set(v.items.flatMap(n=>n.people||[]));
    const people=el('select');
    if(network){
      const label=el('label','查看人物 ');
      for(const name of names)people.add(new Option(name,name));
      label.append(people);controls.append(label);
      if(memory.center)people.value=memory.center;
      people.onchange=()=>build(people.value);
    }
    const outline=el('details',undefined,'graph-outline');
    outline.append(el('summary','展开全部关系与出处'));
    const labels=new Map(v.items.map(n=>[n.id,n.label]));
    for(const n of v.items){
      const prefix=network?n.people.join(' 与 '): (n.parents||[]).map(id=>labels.get(id)).join('、');
      outline.append(el('strong',(prefix?prefix+(network?' · ':' → ')+(n.relation?n.relation+' → ':''):'')+n.label),
        el('p',n.text),mapLinks(n));
      if(n.detail)outline.append(el('p',n.detail));
    }
    box.append(outline);
    function build(center){
      mapObserver?.disconnect();
      if(memory.center!==center)Object.assign(memory,{center,id:null,x:0,y:0});
      plot.replaceChildren();
      const ns='http://www.w3.org/2000/svg';
      const svg=document.createElementNS(ns,'svg');
      svg.setAttribute('aria-hidden','true');plot.append(svg);
      const nodes=new Map(),columns=[],edges=[];
      const items=network?[{id:0,label:center,parents:[],text:'选择相连的人物，查看双方的关系。'},
        ...v.items.filter(n=>n.people.includes(center)).map((n,i)=>({...n,id:i+1,parents:[0],relation:n.label,label:n.people.find(x=>x!==center)||center}))]:v.items;
      function select(id){
        memory.id=id;
        const {n}=nodes.get(id);
        const trail=new Set([id]);
        for(const item of [...items].reverse()){
          if(trail.has(item.id))for(const parent of item.parents||[])trail.add(parent);
        }
        for(const {n,b} of nodes.values()){
          b.setAttribute('aria-pressed',String(n.id===id));
          b.classList.toggle('upstream',trail.has(n.id)&&n.id!==id);
        }
        for(const edge of edges)edge.path.classList.toggle('lit',trail.has(edge.to)||edge.from===id);
        const title=network&&n.people?n.people.join(' 与 ')+' · '+n.relation:n.label;
        panel.replaceChildren(el('strong',title),el('p',n.text));
        if(n.detail)panel.append(el('p',n.detail));
        if(n.parents?.length && !network){
          panel.append(el('small',n.parents.map(pid=>labels.get(pid)).join('、')+' → '+(n.relation?n.relation+' → ':'')+n.label));
        }
        if(n.source_ids)panel.append(mapLinks(n));
        if(network&&id!==0){
          panel.append(button('以'+n.label+'为中心',()=>{
            people.value=n.label;build(n.label);people.focus();
          }));
        }
      }
      for(const n of items){
        const parents=n.parents||[];
        const level=parents.reduce((d,p)=>Math.max(d,nodes.get(p).level+1),0);
        if(!columns[level]){
          columns[level]=el('div',undefined,'graph-level');
          plot.append(columns[level]);
        }
        const b=button('',()=>select(n.id));
        if(network && level===0 && Array.from(n.label).length<=3)b.className='monogram';
        if(n.relation)b.append(el('small',n.relation));
        b.append(el('span',n.label));
        columns[level].append(b);
        nodes.set(n.id,{n,b,level});
        for(const parent of parents){
          const path=document.createElementNS(ns,'path');
          svg.append(path);edges.push({from:parent,to:n.id,path});
        }
      }
      plot.style.setProperty('--depth',columns.length);
      function connect(){
        if(!plot.offsetWidth)return;
        hint.hidden=frame.scrollWidth<=frame.clientWidth+1 && frame.scrollHeight<=frame.clientHeight+1;
        const rect=plot.getBoundingClientRect();
        for(const {from,to,path} of edges){
          const a=nodes.get(from),b=nodes.get(to);
          const r=a.b.getBoundingClientRect(),s=b.b.getBoundingClientRect();
          const x=r.right-rect.left,y=r.top+r.height/2-rect.top;
          const u=s.left-rect.left,w=s.top+s.height/2-rect.top;
          const mid=(x+u)/2;
          const line=b.level===a.level+1?' C'+mid+' '+y+' '+mid+' '+w+' '+u+' '+w:
            ' H'+(x+10)+' V8 H'+(u-10)+' V'+w+' H'+u;
          path.setAttribute('d','M'+x+' '+y+line+(v.type==='causal'?' m-6 -4 l6 4 -6 4':''));
        }
      }
      mapObserver=new ResizeObserver(connect);
      mapObserver.observe(plot);
      for(const {b} of nodes.values())mapObserver.observe(b);
      frame.onscroll=()=>{memory.x=frame.scrollLeft;memory.y=frame.scrollTop;};
      select(memory.id??(network?1:items[0].id));
      requestAnimationFrame(()=>{
        if(plot.isConnected)frame.scrollTo(memory.x||0,memory.y||0);
      });
    }
    build(people.value);
  }

  function overviewMaps(root,charts){
    if(!charts?.length)return;
    const labels={mindmap:'思维导图',causal:'因果与判断',relationships:'人物关系',chain:'全书主线',timeline:'时间线',comparison:'对照'};
    const nav=el('div',undefined,'map-switch'),stage=el('div',undefined,'map-stage');
    if(charts.length>1)root.querySelector('.map-heading').append(nav);
    root.append(stage);
    function display(i){
      activeMap=i;
      mapObserver?.disconnect();
      [...nav.children].forEach((b,j)=>b.setAttribute('aria-pressed',String(i===j)));
      stage.replaceChildren();
      orientation(stage,[charts[i]]);
    }
    charts.forEach((v,i)=>nav.append(button(charts.filter(x=>x.type===v.type).length>1?v.title:labels[v.type],()=>display(i))));
    display(activeMap);
  }

  function bookMap(box,v){
    const list=el('div',undefined,'atlas '+v.type);
    if(v.items.length>4 || v.type==='timeline' || v.items.some(n=>n.label.length>12))list.classList.add('vertical');
    const panel=el('div',undefined,'map-detail');
    panel.setAttribute('aria-live','polite');
    function select(i){
      mapState.set(v,{index:i});
      const node=v.items[i];
      [...list.querySelectorAll(':scope > button')].forEach((b,j)=>{
        b.setAttribute('aria-pressed',String(i===j));
        b.classList.toggle('related',i!==j && !!node.people?.some(name=>v.items[j].people?.includes(name)));
      });
      panel.replaceChildren(el('strong',node.label),el('p',node.detail||node.text));
      panel.append(mapLinks(node));
      if(list.classList.contains('vertical'))list.querySelectorAll(':scope > button')[i].after(panel);
    }
    v.items.forEach((item,i)=>{
      const b=button('',()=>select(i));
      const art=el('span',undefined,'map-art');
      art.append(mapArt(v.type,i,v.items.length,!!v.loop_label));
      const label=el('span',undefined,'map-label');
      if(item.people)label.append(el('small',item.people.join(' 与 ')));
      label.append(el('strong',item.label));
      label.append(el('span',item.text));
      if(item.detail)label.append(el('span',item.detail,'print-detail'));
      b.append(art,label);
      list.append(b);
    });
    if(v.loop_label){
      const loop=el('div',undefined,'map-loop');
      loop.append(el('span',v.loop_label));
      loop.style.setProperty('--inset',(50/v.items.length)+'%');
      if(list.classList.contains('vertical')){
        loop.classList.add('return-top');
        loop.prepend('↶ ');
      }
      box.append(list,loop,panel);
    }else box.append(list,panel);
    select(mapState.get(v)?.index??0);
  }

  function orientation(root,items=[]) {
    items.forEach(v=>{
      const box=el('section',undefined,'orientation');box.append(el('h3',v.title),el('span',kinds[v.kind],'tag'));
      box.dataset.chart=v.type;
      if(view==='overview'){
        if(['mindmap','causal'].includes(v.type) || (v.type==='relationships' && v.items.every(n=>n.people))){
          drawGraph(box,v);
        }else bookMap(box,v);
        if(v.basis)box.append(el('p','补充依据：'+v.basis,'muted'));
        root.append(box);
        return;
      }
      const flow=el('div',undefined,'visual-flow');
      v.items.forEach(item=>{const node=el('div',undefined,'visual-node');node.append(el('strong',item.label),el('p',item.text),cite(item.source_ids,item.source_spans));flow.append(node);});
      box.append(flow);if(v.basis)box.append(el('p','补充依据：'+v.basis,'muted'));root.append(box);
    });
  }
  function paras(parent,texts) { texts.forEach(t=>parent.append(el('p',t))); }
  function navigate(id) { saveNote?.();interacted=true;current=id;view='lesson';add('position',id);setCursor('lesson-start',0);render();restoreCursor(cursor); }
  function resumeLearning(){
    saveNote?.();interacted=true;
    const target=resumeTarget();
    current=target?.lesson_id||book.lessons[0].id;
    if(target && (target===cursor || (cursor?.revision===revision && cursor.lesson_id===current && timestamp(target.at)===timestamp(cursor.at) && micros(target.at)===micros(cursor.at)))){
      view='lesson';render();restoreCursor(cursor);
    }else navigate(current);
  }
  function openView(next){
    saveNote?.();interacted=true;scrollIntent=false;view=next;render();
    const root=$('content');root.focus({preventScroll:true});
    window.scrollTo(0,Math.max(0,window.scrollY+root.getBoundingClientRect().top-readingTop()));
  }
  const searchIndex=book.lessons.flatMap(l=>{
    const items=[],seen=new Set();
    const add=(text,label,anchor)=>{if(!nonempty(text)||seen.has(text))return;seen.add(text);items.push({lesson:l.id,text,label,anchor});};
    add(l.title,'讲次标题','lesson-start');add(l.question,'本讲问题');
    l.sections.forEach((s,si)=>{add(s.title,'小节标题');s.paragraphs.forEach((p,pi)=>add(p,s.title,`section-${si}-paragraph-${pi}`));if(s.basis)add('补充依据：'+s.basis,s.title);});
    [...(l.orientation||[]),...(l.visuals||[])].forEach(v=>{add(v.title,'图解');v.items.forEach(item=>{add(item.label,v.title);add(item.text,v.title);});if(v.basis)add('补充依据：'+v.basis,v.title);});
    (l.examples||[]).forEach(e=>{add(e.title,'案例');e.paragraphs.forEach(p=>add(p,e.title));});
    l.boundaries.forEach(p=>add(p,'适用范围'));add(l.takeaway,'本讲回顾','takeaway');
    if(l.check){add(l.check.question,'思考题');add(l.check.hint,'思考提示');add(l.check.answer,'参考思路');}
    return items;
  });
  let searchLimit=40,lastSearch='';
  function highlight(node,text,q){
    node.replaceChildren();const lower=text.toLowerCase();let start=0,at;
    while((at=lower.indexOf(q,start))!==-1){node.append(document.createTextNode(text.slice(start,at)),el('mark',text.slice(at,at+q.length)));start=at+q.length;}
    node.append(document.createTextNode(text.slice(start)));
  }
  function openSearchResult(hit,q){
    saveNote?.();interacted=true;scrollIntent=false;current=hit.lesson;view='lesson';add('position',current);render();
    const root=$('content');
    const target=(hit.anchor?[...root.querySelectorAll('[data-reading-anchor]')].find(n=>n.dataset.readingAnchor===hit.anchor):null)
      ||[...root.querySelectorAll('h2,h3,strong,p')].find(n=>!n.closest('.package-recap,.source-ref')&&(n.textContent===hit.text || /^\d+\. /.test(n.textContent)&&n.textContent.endsWith(hit.text)))||root;
    for(let parent=target.parentElement;parent&&parent!==root;parent=parent.parentElement)if(parent.tagName==='DETAILS')parent.open=true;
    const anchors=[...root.querySelectorAll('[data-reading-anchor]')];
    const nearest=target.dataset.readingAnchor?target:tail(anchors.filter(n=>n.compareDocumentPosition(target)&Node.DOCUMENT_POSITION_FOLLOWING))||anchors[0];
    setCursor(nearest?.dataset.readingAnchor||'lesson-start',0);
    if(target!==root)highlight(target,target.textContent,q);
    target.classList.add('search-hit');target.tabIndex=-1;target.focus({preventScroll:true});
    restoringUntil=Date.now()+1200;
    window.scrollTo(0,Math.max(0,window.scrollY+target.getBoundingClientRect().top-readingTop()));
  }
  function similarSearches(q){
    if(!/^[\u3400-\u9fff]{3,8}$/.test(q))return [];
    const counts=new Map();
    searchIndex.forEach(hit=>{
      const seen=new Set();
      for(let i=0;i<=hit.text.length-q.length;i++){
        const candidate=hit.text.slice(i,i+q.length);let different=0;
        for(let j=0;j<q.length && different<=1;j++)if(candidate[j]!==q[j])different++;
        if(different===1 && /^[\u3400-\u9fff]+$/.test(candidate))seen.add(candidate);
      }
      seen.forEach(word=>counts.set(word,(counts.get(word)||0)+1));
    });
    return [...counts].sort((a,b)=>b[1]-a[1]).slice(0,3).map(([word])=>word);
  }
  function showSearchResults(){
    renderSearch();
    if(!$('search').value.trim()){$('search').focus();return;}
    interacted=true;scrollIntent=false;renderVersion++;
    $('search-summary').focus({preventScroll:true});
    $('directory').scrollTop=0;
  }
  function renderSearch(){
    const q=$('search').value.trim().toLowerCase(),panel=$('search-panel'),list=$('search-results');
    panel.hidden=!q;$('lesson-nav').hidden=!!q;
    if(q!==lastSearch){searchLimit=40;lastSearch=q;}
    list.replaceChildren();$('search-suggestions').replaceChildren();if(!q){$('search-summary').textContent='';return;}
    const matches=searchIndex.filter(hit=>hit.text.toLowerCase().includes(q));
    const query=$('search').value.trim();
    $('search-summary').textContent=matches.length?`“${query}”：找到 ${matches.length} 处相关内容，涉及 ${new Set(matches.map(h=>h.lesson)).size} 讲。点击片段进入对应位置。`:`没有找到“${query}”。可以缩短关键词，或换一种写法。`;
    if(!matches.length){
      const alternatives=similarSearches(q),suggestions=$('search-suggestions');
      if(alternatives.length){suggestions.append(el('p','讲解中有这些相近写法：','muted'));alternatives.forEach(word=>suggestions.append(button(`搜索“${word}”`,()=>{$('search').value=word;showSearchResults();})));}
    }
    matches.slice(0,searchLimit).forEach(hit=>{
      const result=button('',()=>openSearchResult(hit,q));result.className='search-result';
      result.append(el('strong',lessons.get(hit.lesson).title),el('small',hit.label));
      const at=hit.text.toLowerCase().indexOf(q),start=Math.max(0,at-24),end=Math.min(hit.text.length,at+q.length+56);
      const snippet=el('span');highlight(snippet,(start?'…':'')+hit.text.slice(start,end)+(end<hit.text.length?'…':''),q);result.append(snippet);list.append(result);
    });
    if(matches.length>searchLimit)list.append(button(`显示更多（还有 ${matches.length-searchLimit} 处）`,()=>{searchLimit+=40;renderSearch();}));
  }
  function renderNav() {
    const nav=$('lesson-nav');nav.replaceChildren();
    const reviews=new Map();
    for(const e of state.events){
      if(e.type!=='review'||e.revision!==revision)continue;
      const previous=reviews.get(e.lesson_id);
      if(!previous||order(e,previous)>0)reviews.set(e.lesson_id,e);
    }
    book.lessons.forEach((l,i)=>{
      const b=button('',()=>navigate(l.id));
      b.append(el('span',String(i+1).padStart(2,'0'),'folio'),el('span',l.title+(reviews.get(l.id)?.value?' ✓':'')));
      b.setAttribute('aria-current',String(view==='lesson' && current===l.id));nav.append(b);
    });
    const count=[...reviews.values()].filter(e=>e.value).length;
    $('progress').textContent=`已阅读 ${count} / ${book.lessons.length} 讲`;renderSearch();
  }
  function overview(root) {
    const heading=el('div',undefined,'map-heading');
    heading.append(el('h2','全书地图'));
    root.append(heading);
    overviewMaps(root,book.orientation);
    root.append(el('h3','这次想学会什么'));
    book.goals.forEach(g=>{
      const card=el('div',undefined,'map-card');
      card.append(el('strong',g.description),el('p','如何自查：'+g.evidence));
      const observations=active().filter(e=>e.type==='observation' && e.goal_id===g.id);
      if(observations.length)card.append(el('small',`已有 ${observations.length} 条理解反馈，可在「我的记录」回看。`));
      const actions=el('div',undefined,'lesson-actions');
      g.lesson_ids.forEach(id=>actions.append(button(lessons.get(id).title,()=>navigate(id))));
      card.append(actions); root.append(card);
    });
    const gaps=book.chapters.filter(c=>['partial','not_covered'].includes(c.coverage));
    if(gaps.length){const note=el('details');note.append(el('summary','当前讲解范围'));gaps.forEach(c=>note.append(el('p',c.title+'：'+c.coverage_note)));root.append(note);}
  }
  const originalChapters=book.chapters.filter(c=>c.teaching_required!==false || book.lessons.some(l=>l.chapter_ids.includes(c.id)));
  let originalChapter=null;
  function originalParts(chapter){
    if(!chapter?.reading_spans?.length)return null;
    const parts=[];
    for(const span of chapter.reading_spans){
      const unit=payload.source_reader?.[span.source_id];
      if(!unit || span.start_paragraph<1 || span.end_paragraph>unit.paragraphs.length)return null;
      parts.push(...unit.paragraphs.slice(span.start_paragraph-1,span.end_paragraph));
    }
    return parts;
  }
  function openOriginal(id=null){originalChapter=id;openView('original');}
  function originalView(root){
    if(!originalChapter){
      root.append(el('h2','原文阅读'),el('p',guest?'按原书目录选择章节，直接阅读原文。':'按原书目录选择章节，直接阅读原文。选中文字可以记笔记。','intro'));
      if(!payload.source_reader)root.append(el('p','这份学习包未包含原文，仍可继续阅读讲解。','muted'));
      const list=el('ol',undefined,'original-toc');list.id='original-toc';
      originalChapters.forEach(c=>{
        const row=el('li');
        if(originalParts(c))row.append(button(c.title,()=>openOriginal(c.id)));
        else row.append(el('span',c.title),el('small','本章原文暂不可用'));
        list.append(row);
      });
      root.append(list);return;
    }
    const chapter=chapters.get(originalChapter),parts=originalParts(chapter);
    root.append(button('返回原文目录',()=>openOriginal()),el('h2',chapter?.title||'原文阅读'));
    if(!parts){root.append(el('p','本章原文暂不可用，可以先阅读对应讲解。'));return;}
    const article=el('article',undefined,'original-text');
    parts.forEach(text=>article.append(el('p',text)));root.append(article);
    const actions=el('div',undefined,'lesson-actions'),idx=originalChapters.findIndex(c=>c.id===originalChapter);
    if(idx>0)actions.append(button('上一章原文',()=>openOriginal(originalChapters[idx-1].id)));
    if(idx<originalChapters.length-1)actions.append(button('下一章原文',()=>openOriginal(originalChapters[idx+1].id)));
    actions.append(button('返回原文目录',()=>openOriginal()));root.append(actions);
    const related=book.lessons.filter(l=>l.chapter_ids.includes(originalChapter));
    if(related.length){const links=el('div',undefined,'lesson-actions');related.forEach(l=>links.append(button('阅读讲解：'+l.title,()=>navigate(l.id))));root.append(links);}
  }
  function wrapUp(root){
    const box=el('section',undefined,'map-card package-recap');
    box.append(el('h3',meta.scope==='full'?'全书回顾':'本包回顾'),el('p','这是本包的最后一讲。回到开头的问题，用自己的话串起下面的内容；有不清楚的地方，可以直接返回相应讲次。'),el('p',meta.core_question));
    book.lessons.forEach(l=>{const part=el('div');part.append(button('回看：'+l.title,()=>navigate(l.id)),el('p',l.takeaway));box.append(part);});
    box.append(el('h4','对照学习目标，检查自己的理解'));
    book.goals.forEach(g=>{const part=el('div');part.append(el('strong',g.description),el('p',g.evidence));g.lesson_ids.forEach(id=>part.append(button('回到：'+lessons.get(id).title,()=>navigate(id))));box.append(part);});
    box.append(el('p','可以把总结和仍有疑问的地方记在下面；下次直接打开本包继续或回顾。','muted'));root.append(box);
  }
  function lesson(root) {
    const l=lessons.get(current), idx=book.lessons.indexOf(l);
    root.append(el('span',`第 ${idx+1} 讲 / 共 ${book.lessons.length} 讲`,'kicker'),el('h2',l.title),el('p',l.question,'intro'));
    if(Array.from(l.title).length>24)root.querySelector('h2').classList.add('long-title');
    root.querySelector('.kicker').dataset.readingAnchor='lesson-start';
    root.append(el('p','对应原书：'+l.chapter_ids.map(id=>chapters.get(id).title).join(' · '),'muted'));
    const progressChapters=book.chapters.filter(c=>c.counts_for_progress!==false);
    const positions=l.chapter_ids.map(id=>progressChapters.findIndex(c=>c.id===id)).filter(i=>i>=0);
    if(positions.length){
      const first=Math.min(...positions), end=Math.max(...positions)+1, total=progressChapters.length;
      root.append(el('p',`正文位置：第 ${first+1}${end>first+1?'–'+end:''} / ${total} 章`,'book-position'));
    }else root.append(el('p','这部分可结合相关章节一起阅读。','book-position'));
    l.chapter_ids.forEach(id=>{
      const chapter=chapters.get(id),guide=chapter.guide;
      if(!guide || book.lessons.find(item=>item.chapter_ids.includes(id)).id!==l.id)return;
      const box=el('section',undefined,'chapter-guide');box.append(el('h3','本章导读'),el('span','依据原书 · 转述','tag'));
      paras(box,guide.paragraphs);
      const flow=el('ol',undefined,'chapter-flow');flow.setAttribute('aria-label','本章结构');
      guide.steps.forEach(step=>{const item=el('li');item.append(el('strong',step.label),el('p',step.text));flow.append(item);});
      box.append(flow,cite(guide.source_ids,guide.source_spans));root.append(box);
    });
    orientation(root,l.orientation);
    l.sections.forEach((s,si)=>{
      const section=el('section'); section.append(el('h3',s.title));
      if(!s.paragraph_kinds)section.append(el('span',kinds[s.kind],'tag'));
      s.paragraphs.forEach((text,pi)=>{
        const kind=s.paragraph_kinds?.[pi]||s.kind,paragraph=el('p',text);
        paragraph.dataset.readingAnchor=`section-${si}-paragraph-${pi}`;
        if(s.paragraph_kinds){const block=el(kind==='quote'?'blockquote':'div',undefined,kind==='quote'?'book-quote':'attributed-paragraph');block.append(el('span',kinds[kind],'tag'),paragraph);section.append(block);}
        else section.append(paragraph);
      });section.append(cite(s.source_ids,s.source_spans));
      if(s.basis) section.append(el('p','补充依据：'+s.basis,'muted'));
      root.append(section);
    });
    (l.visuals||[]).forEach(v=>{
      const box=el('section',undefined,'lesson-visual');
      box.append(el('h3',v.title),el('span',kinds[v.kind]||'归属未标注（旧版图解，需回源核对）','tag'));
      if(view==='overview'){
        if(['mindmap','causal'].includes(v.type) || (v.type==='relationships' && v.items.every(n=>n.people))){
          drawGraph(box,v);
        }else bookMap(box,v);
        if(v.basis)box.append(el('p','补充依据：'+v.basis,'muted'));
        root.append(box);
        return;
      }
      const flow=el('div',undefined,'visual-flow');
      flow.dataset.chart=v.type;
      v.items.forEach((item,i)=>{ const node=el('div',undefined,'visual-node'); node.append(el('strong',(v.type==='comparison'?'':`${i+1}. `)+item.label),el('p',item.text)); if(v.kind)node.append(cite(item.source_ids,item.source_spans)); flow.append(node); });
      box.append(flow);if(v.basis)box.append(el('p','补充依据：'+v.basis,'muted'));root.append(box);
    });
    (l.examples||[]).forEach(e=>{
      const box=el('section',undefined,'example-box'); box.append(el('span',e.origin==='book'?'原书案例 · 转述':'AI 自拟例子','tag'),el('h3',e.title)); paras(box,e.paragraphs); box.append(cite(e.source_ids)); root.append(box);
    });
    if(l.boundaries.length){root.append(el('h3','什么时候适用，哪里要小心'));paras(root,l.boundaries);}
    const takeaway=el('p',l.takeaway,'takeaway');takeaway.dataset.readingAnchor='takeaway';root.append(takeaway);
    if(l.check){
      const box=el('section',undefined,'check-box');box.append(el('h3','停一小步，想一想'),el('p',l.check.question),el('small','可以先自己想一想，也可以展开提示。'));
      for(const [label,text] of [['给我一点提示',l.check.hint],['展开参考思路',l.check.answer]]){const d=el('details');d.append(el('summary',label),el('p',text));box.append(d);}
      box.append(cite(l.check.source_ids));root.append(box);
    }
    if(idx===book.lessons.length-1)wrapUp(root);
    const actions=el('div',undefined,'lesson-actions advance');
    if(idx>0)actions.append(button('上一讲',()=>navigate(book.lessons[idx-1].id)));
    if(idx<book.lessons.length-1)actions.append(button('下一讲',()=>navigate(book.lessons[idx+1].id)));
    else actions.append(button('回到全书地图',()=>openView('overview')));root.append(actions);
    if(guest)return;
    const note=el('div',undefined,'note-area');
    const review=el('input');review.type='checkbox';review.id='review-check';review.checked=!!last('review',l.id)?.value;
    review.addEventListener('change',()=>{add('review',l.id,{value:review.checked});renderNav();});
    const reviewLabel=el('label');reviewLabel.append(review,document.createTextNode(' 我已读过这一讲'));note.append(reviewLabel);
    note.append(el('p','也可以选中正文中的一段话，随时记笔记。','muted'));
    const label=el('label','我的理解、联想与疑问');label.htmlFor='lesson-note';
    const area=el('textarea');area.id='lesson-note';area.rows=5;
    const previous=last('note',l.id,true);area.value=previous?.text||'';
    note.append(label,area,el('small',previous && previous.revision!==revision?'这里保留了旧版笔记；修改并保存后会新增当前版本记录。':'离开输入框自动保存，也可点击保存。'));
    let savedText=area.value;
    updateNote=text=>{area.value=text;savedText=text;};
    const save=()=>{if(area.value!==savedText){savedText=area.value;add('note',l.id,{text:area.value});if(storageOK)message(cloud?'笔记已保存在本机，正在同步到书屋。':'笔记已保存在此浏览器，下次可直接继续；也可导出 JSON 备份。');else message('笔记暂保留在本页，请导出 JSON 备份后再关闭。');}};
    saveNote=save;
    area.addEventListener('input',()=>{clearTimeout(noteTimer);noteTimer=setTimeout(save,800);});
    area.addEventListener('change',save);note.append(button('保存笔记',save));root.append(note);
  }

  let selectionDraft=null, editingAnnotation=null, selectionTimer;
  function eventTitle(e){return e.type==='annotation'?e.target.title:(lessons.get(e.lesson_id)?.title||e.lesson_id);}
  function hideSelection(){selectionDraft=null;if($('selection-tools'))$('selection-tools').hidden=true;}
  function annotationTarget(){return view==='lesson'?{scope:'lesson',id:current,title:lessons.get(current).title}:view==='original'&&originalChapter?{scope:'original',id:originalChapter,title:chapters.get(originalChapter).title}:null;}
  function textNodes(node){const walker=document.createTreeWalker(node,NodeFilter.SHOW_TEXT);const list=[];while(walker.nextNode())list.push(walker.currentNode);return list;}
  function markOffsets(node,start,end){
    let offset=0;
    for(const text of textNodes(node)){
      const length=text.length,a=Math.max(0,start-offset),b=Math.min(length,end-offset);offset+=length;
      if(a>=b)continue;
      const range=document.createRange();range.setStart(text,a);range.setEnd(text,b);
      const mark=el('mark',undefined,'annotated-text');range.surroundContents(mark);
    }
  }
  function prepareAnnotations(root){
    const target=annotationTarget();if(!target)return;
    const blocks=[...root.querySelectorAll(view==='original'?'.original-text p':'p')].filter(p=>!p.closest('.note-area,.source-ref')&&!p.matches('.muted,.book-position,.intro'));
    blocks.forEach((p,i)=>p.dataset.annotationAnchor=p.dataset.readingAnchor||`text-${i}`);
    const parts=new Map();
    for(const e of active()){
      if(e.type!=='annotation'||e.target.scope!==target.scope||e.target.id!==target.id)continue;
      for(const p of e.target.parts){
        if(!parts.has(p.anchor))parts.set(p.anchor,[]);
        parts.get(p.anchor).push(p);
      }
    }
    blocks.forEach(node=>{
      const ranges=(parts.get(node.dataset.annotationAnchor)||[]).filter(p=>node.textContent.slice(p.start,p.end)===p.text).sort((a,b)=>a.start-b.start);
      const merged=[];ranges.forEach(r=>{const prev=tail(merged);if(prev&&r.start<=prev.end)prev.end=Math.max(prev.end,r.end);else merged.push({start:r.start,end:r.end});});
      merged.forEach(r=>markOffsets(node,r.start,r.end));
    });
  }
  function captureSelection(){
    if(guest)return;
    if($('annotation-dialog').open)return;
    const target=annotationTarget(),selection=window.getSelection();
    if(!target||!selection?.rangeCount||selection.isCollapsed){hideSelection();return;}
    const range=selection.getRangeAt(0),root=$('content');
    if(!root.contains(range.startContainer)||!root.contains(range.endContainer)){hideSelection();return;}
    const parts=[];
    root.querySelectorAll('[data-annotation-anchor]').forEach(node=>{
      if(!range.intersectsNode(node))return;
      const segment=range.cloneRange();
      if(!node.contains(range.startContainer))segment.setStart(node,0);
      if(!node.contains(range.endContainer))segment.setEnd(node,node.childNodes.length);
      const before=document.createRange();before.selectNodeContents(node);before.setEnd(segment.startContainer,segment.startOffset);
      const start=before.toString().length,end=start+segment.toString().length,text=node.textContent.slice(start,end);
      if(text.trim())parts.push({anchor:node.dataset.annotationAnchor,start,end,text});
    });
    if(!parts.length){hideSelection();return;}
    selectionDraft={target:{...target,parts},quote:parts.map(p=>p.text).join('\n\n')};
    $('selection-tools').hidden=false;
  }
  function closeAnnotation(){
    $('annotation-dialog').close();editingAnnotation=null;window.getSelection()?.removeAllRanges();hideSelection();
  }
  function returnToAnnotation(e){
    if(e.target.scope==='original')openOriginal(e.target.id);else{current=e.target.id;openView('lesson');}
    const first=e.target.parts[0],node=[...$('content').querySelectorAll('[data-annotation-anchor]')].find(n=>n.dataset.annotationAnchor===first.anchor&&n.textContent.slice(first.start,first.end)===first.text);
    if(node){
      for(let parent=node.parentElement;parent&&parent!==$('content');parent=parent.parentElement){
        if(parent.tagName==='DETAILS')parent.open=true;
      }
      node.classList.add('annotation-focus');node.tabIndex=-1;node.focus({preventScroll:true});window.scrollTo(0,Math.max(0,scrollY+node.getBoundingClientRect().top-readingTop()));}
    else message('这处文字的位置已变化，保留的摘录仍可在笔记中查看。');
  }
  document.addEventListener('selectionchange',()=>{clearTimeout(selectionTimer);selectionTimer=setTimeout(captureSelection,100);});
  $('annotate-selection').addEventListener('pointerdown',e=>e.preventDefault());
  $('annotate-selection').onclick=()=>{
    if(!selectionDraft)return;
    editingAnnotation=selectionDraft;$('selection-tools').hidden=true;
    $('annotation-excerpt').textContent=editingAnnotation.quote;$('annotation-note').value='';$('annotation-status').textContent='';
    $('annotation-dialog').showModal();$('annotation-note').focus();
  };
  $('cancel-annotation').onclick=closeAnnotation;
  $('annotation-dialog').addEventListener('cancel',e=>{e.preventDefault();closeAnnotation();});
  $('save-annotation').onclick=()=>{
    if(!editingAnnotation)return;
    const text=$('annotation-note').value;
    if(!text.trim()){$('annotation-status').textContent='写下你的想法后再保存。';$('annotation-note').focus();return;}
    saveNote?.();const draft=editingAnnotation;
    const event=add('annotation',draft.target.scope==='lesson'?draft.target.id:undefined,{text,quote:draft.quote,target:draft.target});
    closeAnnotation();returnToAnnotation(event);
    message(storageOK?'划线和笔记已保存，可在“我的记录”回看。':'划线和笔记暂保留在本页，请导出 JSON 备份后再关闭。');
  };

  function recordsView(root){
    root.append(el('h2','我的记录'),el('p','回看笔记和划线摘录，也可以回到当时的位置继续阅读。','intro'));
    const events=state.events.filter(e=>!['position','review'].includes(e.type)).slice().sort(order).reverse();
    if(!events.length){
      const empty=el('div',undefined,'empty');
      empty.append(el('h3','还没有记录'),el('p','阅读时选中文字记笔记，也可以在每讲末尾留下想法。'),button('去读讲解',resumeLearning));
      root.append(empty);
    }
    for(const e of events){
      const card=el('article',undefined,'record-card');
      card.append(el('span',e.revision===revision?'当前内容版本':'历史内容版本','tag'),el('h3',names[e.type]+' · '+eventTitle(e)),el('small',e.at));
      if(e.type==='annotation')card.append(el('small','选中文字'),el('blockquote',e.quote,'annotation-quote'));
      card.append(el('p',e.text));
      if(e.type==='annotation' && e.revision===revision)card.append(button('回到划线处',()=>returnToAnnotation(e)));
      if(e.type==='question'){
        if(e.context)card.append(el('p','提问位置：'+e.context.title),el('p',e.context.selected_text||''));
        const answers=state.events.filter(a=>a.type==='answer' && a.reply_to===e.id);
        card.append(el('strong',answers.length?'已收到老师回应':'等待老师回应'));
      }
      if(e.type==='answer'){const q=state.events.find(q=>q.id===e.reply_to);card.append(el('small','回应的问题：'+q.text));}
      if(e.type==='observation')card.append(el('p','作答情况：'+supports[e.support]),el('p','反馈：'+e.feedback),el('p','下一步：'+e.next_step));
      if(e.type!=='annotation' && lessons.has(e.lesson_id))card.append(button('回到这一讲',()=>navigate(e.lesson_id)));
      root.append(card);
    }
  }
  function setDirectory(open){
    document.body.classList.toggle('drawer',open);
    $('menu').setAttribute('aria-expanded',String(open));
    if(open){
      $('tools').open=false;
      $('directory').scrollTop=0;
      $('search').focus({preventScroll:true});
    }
  }
  $('menu').onclick=()=>setDirectory(!document.body.classList.contains('drawer'));
  $('start').onclick=resumeLearning;
  $('home').onclick=e=>{
    e.preventDefault();
    openView('overview');
    window.scrollTo(0,0);
    $('start').focus({preventScroll:true});
  };
  $('tools').ontoggle=()=>{if($('tools').open)setDirectory(false);};
  document.addEventListener('click',e=>{
    if(!e.composedPath().includes($('tools')) && !e.target.matches('a[download]'))$('tools').open=false;
    if(!e.composedPath().includes($('directory')) && e.target!==$('menu'))setDirectory(false);
  });
  document.addEventListener('keydown',e=>{
    if(e.key!=='Escape')return;
    if($('tools').open){
      $('tools').open=false;
      $('tools').querySelector('summary').focus({preventScroll:true});
    }else if(document.body.classList.contains('drawer')){
      setDirectory(false);
      $('menu').focus();
    }
  });
  matchMedia('(max-width:950px)').addEventListener('change',()=>setDirectory(false));
  function render(){
    mapObserver?.disconnect();mapObserver=null;
    setDirectory(false);
    document.body.dataset.view=view;
    $('cover').hidden=view!=='overview';
    hideSelection();renderVersion++;saveNote=null;updateNote=null;for(const [id,target] of [['overview','overview'],['original','original'],['continue','lesson'],['records','records']])$(id).setAttribute('aria-current',String(view===target));renderNav();const root=$('content');root.replaceChildren();({overview,lesson,records:recordsView,original:originalView})[view](root);prepareAnnotations(root);}
  function download(name,text,mime){const url=URL.createObjectURL(new Blob([text],{type:mime}));const a=el('a');a.href=url;a.download=name;document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);}
  function notes(){return '# '+meta.title+' · 学习记录\n\n阅读标记不等于掌握。\n\n'+state.events.filter(e=>e.type!=='position').map(e=>`## ${names[e.type]} · ${eventTitle(e)}\n${e.at} · ${e.revision===revision?'当前版本':'历史版本'}\n\n${e.type==='annotation'?'选中文字：\n'+e.quote.split('\n').map(line=>'> '+line).join('\n')+'\n\n':''}${e.text??e.value??''}\n${e.type==='observation'?`\n${supports[e.support]}\n反馈：${e.feedback}\n下一步：${e.next_step}`:''}`).join('\n\n');}
  $('book-title').textContent=meta.title;$('book-meta').textContent=meta.author+' · '+meta.genre;
  if(Array.from(meta.title).length>24)$('cover').classList.add('long-title');
  $('source-edition').textContent=meta.edition;
  if(meta.introduction?.length){
    const intro=$('book-introduction');intro.hidden=false;
    document.querySelector('.tutor-hero').classList.add('has-introduction');
    meta.introduction.forEach(part=>{
      intro.append(el('p',part.text));
      if(part.references?.length){
        const refs=el('div',undefined,'intro-references');
        part.references.forEach(ref=>{
          try{const url=new URL(ref.url);if(!['https:','http:'].includes(url.protocol))return;
            const link=el('a',ref.title);link.href=url.href;link.target='_blank';link.rel='noopener noreferrer';refs.append(link);
          }catch{}
        });
        if(refs.childElementCount)intro.append(refs);
      }
    });
  }
  $('core-question').textContent=meta.core_question;
  const readingNotices=[];
  if(payload.quote_warning)readingNotices.push('这份旧版分享中有摘录跨越了不连续的段落，请查看原文核对。');
  if(meta.scope==='excerpt')readingNotices.push('这里选读了书中的部分章节。');
  if(meta.scope==='overview')readingNotices.push('这里提供全书概览，供你先了解主要内容。');
  if(meta.reading_order==='thematic')readingNotices.push('这里按主题阅读，你可以从感兴趣的问题开始。');
  if(meta.reading_notice)readingNotices.push(meta.reading_notice);
  $('reading-notice').textContent=readingNotices.join(' ');
  $('reading-notice').hidden=!readingNotices.length;
  $('original').onclick=()=>openOriginal();
  $('overview').onclick=()=>openView('overview');$('continue').onclick=resumeLearning;$('records').onclick=()=>openView('records');
  $('search').oninput=renderSearch;$('search').onsearch=renderSearch;
  $('search-form').onsubmit=e=>{e.preventDefault();if(!e.isComposing)showSearchResults();};
  $('clear-search').onclick=()=>{$('search').value='';renderSearch();$('search').focus();};
  $('print').onclick=()=>window.print();
  $('sources-toggle').onchange=()=>document.body.classList.toggle('show-sources',$('sources-toggle').checked);
  const palettes=$('theme').querySelectorAll('input');
  let savedPalette;
  if(!guest)try{savedPalette=localStorage.getItem(key+':theme');}catch{}
  const initialPalette=[...palettes].find(input=>input.value===savedPalette)||palettes[0];
  initialPalette.checked=true;
  document.documentElement.dataset.theme=initialPalette.value;
  $('theme').onchange=event=>{
    const value=event.target.value;
    document.documentElement.dataset.theme=value;
    if(!guest)try{localStorage.setItem(key+':theme',value);}catch{}
  };
  const typography=$('typography'), typeKey=key+':typography', sizeControl=$('reading-size');
  const fonts=[...typography.querySelectorAll('[name=reading-font]')];
  const spacings=[...typography.querySelectorAll('[name=reading-spacing]')];
  function applyTypography(settings,save=false){
    const font=fonts.find(option=>option.value===settings?.font)||fonts.find(option=>option.value==='serif');
    const spacing=spacings.find(option=>option.value===settings?.spacing)||spacings.find(option=>option.value==='normal');
    const n=settings?.size;
    const size=Number.isInteger(n) && n>=Number(sizeControl.min) && n<=Number(sizeControl.max)?n:18;
    // Keep the same point in the visible paragraph through reflow, without
    // rebuilding highlighted text or treating the adjustment as a new cursor.
    const top=readingTop();
    let anchor,offset;
    if(save && window.scrollY>0 && (view==='lesson' || view==='original')){
      // Flush a real scroll still inside its debounce period before changing the layout.
      captureCursor();
      scrollIntent=false;
      for(const node of $('content').querySelectorAll('p,h2,h3,h4')){
        const rect=node.getBoundingClientRect();
        if(!rect.height || rect.bottom<=top)continue;
        if(rect.top>=innerHeight)break;
        anchor=node;
        offset=rect.top>top?top-rect.top:(top-rect.top)/rect.height;
        break;
      }
    }
    font.checked=spacing.checked=true;
    sizeControl.value=size;
    $('size-value').value=size+' px';
    const html=document.documentElement;
    html.dataset.readingFont=font.value;
    html.dataset.readingSpacing=spacing.value;
    html.style.setProperty('--reading-size',size+'px');
    if(anchor){
      const rect=anchor.getBoundingClientRect();
      window.scrollBy(0,rect.top+(offset<0?offset:offset*rect.height)-top);
    }
    if(save && !guest)try{
      localStorage.setItem(typeKey,JSON.stringify({font:font.value,size,spacing:spacing.value}));
    }catch{}
  }
  let savedType;
  if(!guest)try{savedType=JSON.parse(localStorage.getItem(typeKey));}catch{}
  applyTypography(savedType);
  typography.oninput=()=>applyTypography({
    font:fonts.find(option=>option.checked)?.value,
    size:sizeControl.valueAsNumber,
    spacing:spacings.find(option=>option.checked)?.value
  },true);
  $('type-reset').onclick=()=>applyTypography(null,true);
  $('export').onclick=()=>{saveNote?.();download(meta.id+'-session.json',JSON.stringify({...state,...(cursor?{reading_cursor:cursor}:{})},null,2),'application/json');};
  $('export-md').onclick=()=>{saveNote?.();download(meta.id+'-notes.md',notes(),'text/markdown;charset=utf-8');};
  $('import').onchange=async e=>{
    try{
      const file=e.target.files[0];if(!file)return;
      saveNote?.();
      const incoming=JSON.parse((await file.text()).replace(/^\uFEFF/,''));
      persist(merge(state,incoming));
      if(newerCursor(incoming.reading_cursor)){
        cursor=incoming.reading_cursor;
        pendingCursor=cloud && cursor.revision===revision?{cursor,base_version:cloudVersion}:null;
        saveCursor();scheduleSync();
      }
      render();
      message(storageOK && cursorOK?'记录已合并，重复事件不会重复加入。':'记录已合并，本机保存未完成，请导出 JSON 备份。');
    }catch(err){message('导入失败，原记录未改变：'+err.message);}
    finally{e.target.value='';}
  };
  $('close-source').onclick=()=>{if(typeof $('source-dialog').close==='function')$('source-dialog').close();else $('source-dialog').removeAttribute('open');};
  window.addEventListener('storage',e=>{
    if(guest || !e.newValue)return;
    if(e.key===cursorKey){
      const saved=storedPosition();
      if(!cloud && validCursor(saved?.cursor) && newerCursor(saved.cursor))cursor=saved.cursor;
      if(adoptPending(saved))scheduleSync();
      return;
    }
    if(e.key!==key)return;
    try{
      const next=merge(state,JSON.parse(e.newValue));
      if(next.events.length===state.events.length)return;
      const oldText=currentNote();
      state=next;
      // The other tab may be offline or close before uploading its new events.
      if(cloud){dirty=true;scheduleSync();}
      message('已合并另一页面的记录。正在编辑的笔记会在保存时合并。');
      refreshRecords(oldText);
    }catch(err){
      storageOK=false;
      message('同步冲突，请先导出当前记录：'+err.message);
    }
  });
  function validCursor(value){
    return value && typeof value==='object' && Object.keys(value).length===6 &&
      ['id','at','revision','lesson_id','anchor'].every(k=>nonempty(value[k]) && value[k].length<=160) &&
      validTime(value.at) && /^[a-f0-9]{64}$/.test(value.revision) &&
      (value.revision!==revision || lessons.has(value.lesson_id)) &&
      /^(lesson-start|section-\d+-paragraph-\d+|takeaway)$/.test(value.anchor) &&
      Number.isFinite(value.offset) && value.offset>=0 && value.offset<=1;
  }
  let cursorOK=true;
  function saveCursor(){
    if(guest)return;
    try{
      localStorage.setItem(cursorKey,JSON.stringify({cursor,version:cloudVersion,pending:pendingCursor}));
      cursorOK=true;
    }catch{
      cursorOK=false;
      message('阅读位置暂不能保存在本机，请导出记录备份。');
    }
  }
  function setCursor(anchor,offset){
    if(cursor?.revision===revision && cursor.lesson_id===current && cursor.anchor===anchor && Math.abs(cursor.offset-offset)<.02)return;
    cursor={id:uid(),at:new Date().toISOString(),revision,lesson_id:current,anchor,offset};
    pendingCursor=cloud?{cursor,base_version:cloudVersion}:null;saveCursor();scheduleSync();
  }
  function captureCursor(){
    if(view!=='lesson' || Date.now()<restoringUntil || !scrollIntent)return;
    // Each scroll gesture is consumed once. Later focus changes can also scroll
    // the document, without the reader choosing a new position.
    scrollIntent=false;
    const blocks=[...$('content').querySelectorAll('[data-reading-anchor]')];
    const top=readingTop();
    const block=tail(blocks.filter(node=>node.getBoundingClientRect().top<=top))||blocks[0];
    if(!block)return;const rect=block.getBoundingClientRect();
    setCursor(block.dataset.readingAnchor,Math.max(0,Math.min(1,(top-rect.top)/Math.max(1,rect.height))));
  }
  function readingTop(){
    return $('toolbar').offsetHeight + $('cloud-tools').offsetHeight + 12;
  }
  function restoreCursor(value){
    if(!validCursor(value) || value.revision!==revision || !lessons.has(value.lesson_id))return;
    restoringUntil=Date.now()+1200;scrollIntent=false;const expectedRender=renderVersion;
    requestAnimationFrame(()=>requestAnimationFrame(()=>{
      if(renderVersion!==expectedRender || view!=='lesson' || current!==value.lesson_id)return;
      const node=[...$('content').querySelectorAll('[data-reading-anchor]')].find(node=>node.dataset.readingAnchor===value.anchor)||$('content');
      const rect=node.getBoundingClientRect();window.scrollTo(0,Math.max(0,window.scrollY+rect.top+rect.height*value.offset-readingTop()));
    }));
  }
  const pendingMessage=()=>storageOK && cursorOK?'本机已保存 · 等待同步':'本机保存未完成 · 等待同步，请导出备份';
  function scheduleSync(){
    if(!cloud)return;
    clearTimeout(syncTimer);syncTimer=setTimeout(syncNow,1000);
    $('sync-status').textContent=pendingMessage();
    $('sync-status').dataset.state='pending';
  }
  const readCommand=cloud ? location.hash : '';
  if(readCommand==='#restart' || readCommand==='#read')history.replaceState(null,'',location.pathname);
  function autoResume(){
    if(resumeDone || interacted)return;resumeDone=true;
    const target=resumeTarget();
    // giometry-direct-read: wait for the remote cursor before choosing the first lesson.
    if(readCommand==='#restart' || (!target && readCommand==='#read')){
      navigate(book.lessons[0].id);
      return;
    }
    if(!target)return;
    current=target.lesson_id;view='lesson';render();
    if(target===cursor)restoreCursor(target);
    else $('content').scrollIntoView();
  }
  function hasNewEvents(events,known){
    const ids=new Set(known.map(e=>e.id));
    return events.some(e=>!ids.has(e.id));
  }
  const currentNote=()=>view==='lesson'?(last('note',current,true)?.text||''):'';
  function receive(data){
    assert(data.account===payload.storage_namespace,'登录账号已变化，请重新打开本人书籍');
    const oldText=currentNote();
    persist(merge(state,data.session),false);
    cloudVersion=data.cursor_version;
    if(pendingCursor && pendingCursor.base_version!==cloudVersion)pendingCursor=null;
    // Another tab can save while this request is in flight, before its storage event.
    const saved=storedPosition();
    if(data.revision===revision && !data.cursor_conflict)adoptPending(saved);
    if(!pendingCursor && validCursor(data.cursor)){
      if(cursor?.id!==data.cursor.id)scrollIntent=false;
      cursor=data.cursor;
    }
    if(!(saved?.version>cloudVersion))saveCursor();
    refreshRecords(oldText);
  }
  function refreshRecords(oldText){
    if(view==='records'){render();return;}
    renderNav();
    const area=$('lesson-note');
    if(area && area.value===oldText && document.activeElement!==area){
      const newest=last('note',current,true)?.text||'';
      if(newest!==oldText){updateNote?.(newest);message('已收到其他设备的笔记；打开「我的记录」可查看各次修改。');}
    }
    if(view==='lesson' && $('review-check'))$('review-check').checked=!!last('review',current)?.value;
  }
  async function requestSync(method, body){
    const controller=typeof AbortController==='function'?new AbortController():null;
    const timeout=controller?setTimeout(()=>controller.abort(),75000):null;
    try{
      const headers={'X-Reading-Account':payload.storage_namespace};
      if(method==='GET' && etag)headers['If-None-Match']=etag;
      if(body)headers['Content-Type']='application/json';
      const raw=body?JSON.stringify(body):undefined;
      const response=await fetch(syncURL,{method,headers,body:raw,credentials:'same-origin',cache:'no-store',redirect:'error',signal:controller?.signal,keepalive:!!raw && new Blob([raw]).size<60000});
      if(response.status===304)return null;
      const data=await response.json();assert(response.ok,data.error||'同步暂不可用');
      if(method==='GET')etag=response.headers.get('ETag')||'';else etag='';return data;
    }finally{if(timeout)clearTimeout(timeout);}
  }
  async function syncNow(){
    if(!cloud || busy)return;busy=true;clearTimeout(syncTimer);
    $('sync-status').textContent='正在同步…';
    try{
      if(!initialized || (!dirty && !pendingCursor)){
        const data=await requestSync('GET');
        if(data){receive(data);dirty=hasNewEvents(state.events,data.session.events);if(!initialized)autoResume();}
        initialized=true;
      }
      let conflict=false;
      if(dirty || pendingCursor){
        const sent=state, position=pendingCursor;
        const data=await requestSync('POST',{session:sent,...(position?{cursor:position.cursor,cursor_version:position.base_version}:{})});
        if(position && pendingCursor?.cursor.id===position.cursor.id)pendingCursor=null;
        else if(position && pendingCursor && !data.cursor_conflict)pendingCursor.base_version=data.cursor_version;
        receive(data);dirty=hasNewEvents(state.events,data.session.events);conflict=data.cursor_conflict;
      }
      $('sync-status').textContent=dirty||pendingCursor?pendingMessage():conflict?'笔记已同步 · 另一设备的位置较新，已保留云端位置':'已同步到书屋';
      $('sync-status').dataset.state=dirty||pendingCursor?'pending':'synced';
    }catch(err){
      etag=''; // Never accept a 304 for a response we could not merge.
      $('sync-status').textContent=(storageOK && cursorOK?'本机记录保留':'本机保存未完成，请导出备份')+' · 同步未完成：'+(err.name==='AbortError'?'网络超时':err.message);
      $('sync-status').dataset.state='error';if(!initialized)autoResume();
    }finally{busy=false;if(dirty||pendingCursor){clearTimeout(syncTimer);syncTimer=setTimeout(syncNow,15000);}}
  }
  const settingsPanel=document.querySelector('#tools > div');
  function scrollGesture(event){
    if(event.composedPath().includes(settingsPanel))return;
    interacted=true;scrollIntent=true;restoringUntil=0;
  }
  window.addEventListener('wheel',scrollGesture,{passive:true});
  window.addEventListener('pointerdown',e=>{
    interacted=true;
    // Toolbar clicks (especially manual sync) must not re-save a stale viewport.
    if(e.clientX>=document.documentElement.clientWidth){scrollIntent=true;restoringUntil=0;}
  },{passive:true});
  window.addEventListener('touchmove',scrollGesture,{passive:true});
  window.addEventListener('keydown',e=>{
    interacted=true;
    if(e.key===' ' && e.target.closest?.('summary'))return;
    if(!e.target.closest?.('input,textarea,button,select,#tools > div') && ['ArrowDown','ArrowUp','PageDown','PageUp','Home','End',' '].includes(e.key)){
      scrollIntent=true;restoringUntil=0;
    }
  });
  window.addEventListener('scroll',()=>{clearTimeout(scrollTimer);scrollTimer=setTimeout(captureCursor,600);},{passive:true});
  document.addEventListener('visibilitychange',()=>{if(document.hidden){saveNote?.();captureCursor();if(dirty||pendingCursor)syncNow();}else if(cloud)syncNow();});
  window.addEventListener('pagehide',()=>{saveNote?.();captureCursor();if(dirty||pendingCursor)syncNow();});
  window.addEventListener('online',()=>{if(cloud)syncNow();});
  if(guest){
    const preview=/\/share\/[^/]+\/(?:preview|original)$/.test(location.pathname);
    const base=location.pathname.replace(/\/(?:shared\/[^/]+\/|share\/[^/]+\/(?:preview|original))$/,'');
    $('records').hidden=true;
    document.querySelector('.transfer').hidden=true;
    $('cloud-tools').hidden=false;
    $('sync-now').hidden=true;
    $('shelf-link').href=preview?location.pathname.replace(/\/[^/]+$/,''):base+'/plaza';
    $('shelf-link').textContent=preview?'返回分享设置':'返回广场';
    $('edition-label').textContent=preview?'分享预览':'几何书屋 · 游客阅读';
    if(preview)$('sync-status').textContent=payload.source_reader?'预览 · 含原文':'预览 · 仅讲解与练习';
    else {
      const login=el('a','登录后保存进度与笔记');
      login.href=base+'/login/'+location.pathname.split('/').at(-2);
      $('sync-status').append(login);
    }
  }
  render();
  if(cloud){
    $('cloud-tools').hidden=false;$('shelf-link').href=location.pathname.replace(/(?:books|shared)\/[^/]+\/$/,'');
    const details=el('a','书籍详情');
    details.href=$('shelf-link').href+'detail/'+location.pathname.split('/').slice(-3).join('/');
    $('shelf-link').after(details);
    $('edition-label').textContent=payload.shared?'几何书屋 · 广场分享':'Giometry · 几何书屋';
    if(payload.shared){
      const link=el('a','书屋广场');
      link.href=$('shelf-link').href+'plaza';
      $('start').after(link);
      if(payload.can_collect){
        const form=el('form');
        form.method='post';
        form.action=$('shelf-link').href+'collect/'+location.pathname.split('/').at(-2);
        form.append(el('button','收藏到书架'));
        link.before(form);
      }
    }
    $('record-help').textContent='同一账号联网自动同步，额外备份时可导出 JSON。';
    $('sync-now').onclick=()=>{saveNote?.();captureCursor();syncNow();};
    syncNow();setInterval(()=>{if(!document.hidden)syncNow();},30000);
  }
})();
