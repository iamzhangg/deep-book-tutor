/* Offline teacher handoff. All book/user strings are rendered as text, never HTML. */
(() => {
  'use strict';
  const payload = JSON.parse(document.getElementById('book-data').textContent);
  const {book, revision, session: embedded} = payload;
  const meta = book.book, key = payload.storage_namespace
    ? `deep-book-tutor:v1:host:${payload.storage_namespace}:${meta.id}`
    : `deep-book-tutor:v1:${meta.id}`;
  const $ = id => document.getElementById(id);
  const types = new Set(['note','review','position','question','answer','observation']);
  const names = {note:'笔记',review:'阅读标记',position:'学习位置',question:'我的问题',answer:'老师回应',observation:'理解观察'};
  const supports = {independent:'独立回答',hinted:'提示后完成',self_reported:'用户自报'};
  const kinds = {book:'原书观点',interpretation:'老师解读',extension:'补充材料'};
  const chapters = new Map(book.chapters.map(c => [c.id,c]));
  const lessons = new Map(book.lessons.map(l => [l.id,l]));
  const sources = new Map(book.sources.map(s => [s.id,s.locator]));
  let state, storageOK = true, current, view = 'overview';
  const cloud = payload.cloud_sync === true && /^https?:$/.test(location.protocol) && /\/books\/[^/]+\/$/.test(location.pathname);
  const syncURL = cloud ? location.pathname.replace(/\/books\/([^/]+)\/$/, '/v1/books/$1/records') : null;
  const cursorKey = key+':cursor';
  let cursor=null, pendingCursor=null, cloudVersion=0, initialized=false, busy=false, dirty=false, etag='', syncTimer;
  let interacted=false, scrollIntent=false, restoringUntil=0, scrollTimer, noteTimer, saveNote=null, updateNote=null, resumeDone=false;
  const tail = list => list[list.length-1];
  const uid = () => globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(36).slice(2)}`;
  const assert = (ok,msg) => { if (!ok) throw new Error(msg); };
  const nonempty = x => typeof x === 'string' && !!x.trim();
  const stable = x => Array.isArray(x) ? `[${x.map(stable).join(',')}]` : x && typeof x === 'object' ? `{${Object.keys(x).sort().map(k=>JSON.stringify(k)+':'+stable(x[k])).join(',')}}` : JSON.stringify(x);
  const order = (a,b) => Date.parse(a.at)-Date.parse(b.at) || a.id.localeCompare(b.id);
  function validate(s) {
    assert(s && s.schema_version === 1 && s.book_id === meta.id, '记录格式不符或属于另一本书。');
    assert(Array.isArray(s.events), '缺少事件列表。');
    const ids = new Map();
    for (const e of s.events) {
      assert(e && ['id','at','revision','lesson_id','type'].every(k=>nonempty(e[k])), '事件字段不完整。');
      assert(!ids.has(e.id) && types.has(e.type), '重复事件 ID 或未知事件类型。');
      assert(/^[a-f0-9]{64}$/.test(e.revision), '事件版本无效。');
      assert(Number.isFinite(Date.parse(e.at)) && /(Z|[+-]\d{2}:\d{2})$/.test(e.at), '事件时间需包含时区。');
      assert(e.revision !== revision || lessons.has(e.lesson_id), '当前版本包含未知主题。');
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
      assert(!map.has(e.id) || stable(map.get(e.id)) === stable(e), '同一事件 ID 内容冲突；原记录已保留，请交给老师核对。');
      map.set(e.id,e);
    });
    return {schema_version:1,book_id:meta.id,events:[...map.values()].sort(order)};
  }
  const message = text => { $('status').textContent = text; };
  state = validate(embedded);
  try {
    const local = localStorage.getItem(key);
    if (local) state = merge(state,JSON.parse(local));
    localStorage.setItem(key,JSON.stringify(state));
  } catch (err) {
    storageOK = false;
    message('本地记录暂不能合并或保存，原数据未覆盖。当前可继续使用，但离开前必须导出 JSON。原因：'+err.message);
  }
  const active = () => state.events.filter(e=>e.revision === revision);
  const last = (type,id,all=false) => tail((all?state.events:active()).filter(e=>e.type===type && e.lesson_id===id).sort(order));
  const resumePosition = () => (cursor?.revision===revision && lessons.has(cursor.lesson_id) ? cursor.lesson_id : null) || tail(active().filter(e=>e.type==='position').sort(order))?.lesson_id || book.lessons[0].id;
  try {
    const saved=JSON.parse(localStorage.getItem(cursorKey)||'null');
    if(saved && validCursor(saved.cursor)) {cursor=saved.cursor;cloudVersion=saved.version||0;pendingCursor=saved.pending||null;}
  } catch { /* Keep malformed local data untouched; ordinary records still work. */ }
  current = resumePosition();
  function persist(next, changed=true) {
    validate(next);
    if (storageOK) {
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
    const event = {id,at:new Date().toISOString(),revision,type,lesson_id,...extra};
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
    const chapter=span && book.chapters.find(c=>(c.source_spans||[]).some(s=>s.source_id===id && s.start_paragraph<=span.start_paragraph && s.end_paragraph>=span.end_paragraph));
    return chapter?chapter.title:sources.get(id);
  }
  function openSource(id, span) {
    const unit=payload.source_reader?.[id], body=$('source-body'); body.replaceChildren();
    $('source-title').textContent=sourceLabel(id,span);
    if(!unit) body.append(el('p','此包未附原文。请让制作学习包的老师使用本书来源重建并启用原文阅读器。当前定位：'+sources.get(id)));
    else {
      body.append(el('p','原文件定位：'+sources.get(id),'muted'));
      body.append(el('p','以下为原文件抽取文本；段号是抽取定位，不是印刷页码。图片、表格与版式请核对原文件。','muted'));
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
  function cite(ids, spans=[]) {
    const box=el('div',undefined,'source-ref');
    ids.forEach(id=>{
      const targets=spans.filter(s=>s.source_id===id);
      (targets.length?targets:[null]).forEach(span=>box.append(button('查看原文 · '+sourceLabel(id,span)+(span?` · 抽取段 ${span.start_paragraph}–${span.end_paragraph}`:''),()=>openSource(id,span))));
    });
    return box;
  }
  function orientation(root,items=[]) {
    items.forEach(v=>{
      const box=el('section',undefined,'orientation');box.append(el('h3',v.title),el('span',kinds[v.kind],'tag'));
      const flow=el('div',undefined,'visual-flow');
      v.items.forEach(item=>{const node=el('div',undefined,'visual-node');node.append(el('strong',item.label),el('p',item.text),cite(item.source_ids,item.source_spans));flow.append(node);});
      box.append(flow);if(v.basis)box.append(el('p','补充依据：'+v.basis,'muted'));root.append(box);
    });
  }
  function paras(parent,texts) { texts.forEach(t=>parent.append(el('p',t))); }
  function navigate(id) { saveNote?.();interacted=true;current=id;view='lesson';add('position',id);setCursor('lesson-start',0);render();restoreCursor(cursor); }
  function renderNav() {
    const q=$('search').value.trim().toLowerCase();
    const nav=$('lesson-nav'); nav.replaceChildren();
    book.lessons.forEach((l,i)=>{
      if (q && !JSON.stringify(l).toLowerCase().includes(q)) return;
      const b=button(`${String(i+1).padStart(2,'0')} · ${l.title}${last('review',l.id)?.value?' ✓':''}`,()=>navigate(l.id));
      b.setAttribute('aria-current',String(view==='lesson' && current===l.id)); nav.append(b);
    });
    if (!nav.childElementCount) nav.append(el('small','未找到匹配主题，可清空搜索。'));
    const count=book.lessons.filter(l=>last('review',l.id)?.value).length;
    $('progress').textContent=`已阅读 ${count} / ${book.lessons.length} 讲 · 不代表已掌握`;
  }
  function overview(root) {
    root.append(el('span','从整本书出发','kicker'),el('h2','先看清，再深入'),el('p',meta.core_question,'intro'));
    orientation(root,book.orientation);
    root.append(el('h3','这次想学会什么'));
    book.goals.forEach(g=>{
      const card=el('div',undefined,'map-card');
      card.append(el('strong',g.description),el('p','如何观察：'+g.evidence));
      const observations=active().filter(e=>e.type==='observation' && e.goal_id===g.id);
      card.append(el('small',observations.length?`已有 ${observations.length} 条对话观察，详情见「我的记录」`:'尚无理解观察；不影响开始学习。'));
      const actions=el('div',undefined,'lesson-actions');
      g.lesson_ids.forEach(id=>actions.append(button(lessons.get(id).title,()=>navigate(id))));
      card.append(actions); root.append(card);
    });
    root.append(el('h3','原书地图与教学路线'));
    book.chapters.forEach(c=>{
      const card=el('div',undefined,'map-card');
      card.append(el('h3',c.title),el('p',c.role),el('p',({covered:'已覆盖',partial:'部分覆盖',not_covered:'尚未覆盖',reviewed:'已核对（辅助内容）'})[c.coverage]+' · '+c.coverage_note,'muted'),cite(c.source_ids,c.source_spans));
      book.lessons.filter(l=>l.chapter_ids.includes(c.id)).forEach(l=>card.append(button('进入：'+l.title,()=>navigate(l.id))));
      root.append(card);
    });
    root.append(button('开始 / 继续学习',()=>navigate(resumePosition())));
  }
  function lesson(root) {
    const l=lessons.get(current), idx=book.lessons.indexOf(l);
    root.append(el('span',`第 ${idx+1} 讲 / 共 ${book.lessons.length} 讲`,'kicker'),el('h2',l.title),el('p',l.question,'intro'));
    root.querySelector('h2').dataset.readingAnchor='lesson-start';
    root.append(el('p','对应原书：'+l.chapter_ids.map(id=>chapters.get(id).title).join(' · '),'muted'));
    const progressChapters=book.chapters.filter(c=>c.counts_for_progress!==false);
    const positions=l.chapter_ids.map(id=>progressChapters.findIndex(c=>c.id===id)).filter(i=>i>=0);
    if(positions.length){
      const first=Math.min(...positions), end=Math.max(...positions)+1, total=progressChapters.length;
      root.append(el('p',`正文位置：第 ${first+1}${end>first+1?'–'+end:''} / ${total} 章 · 约 ${Math.round(first/total*100)}%–${Math.round(end/total*100)}%（按章节等权估算；不是字数、已读或掌握比例）`,'book-position'));
    }else root.append(el('p','当前为序言、附录或其他辅助内容，不计入正文位置百分比。','book-position'));
    orientation(root,l.orientation);
    l.sections.forEach((s,si)=>{
      const section=el('section'); section.append(el('h3',s.title),el('span',kinds[s.kind],'tag'));
      s.paragraphs.forEach((text,pi)=>{const paragraph=el('p',text);paragraph.dataset.readingAnchor=`section-${si}-paragraph-${pi}`;section.append(paragraph);});section.append(cite(s.source_ids,s.source_spans));
      if(s.basis) section.append(el('p','补充依据：'+s.basis,'muted'));
      root.append(section);
    });
    (l.visuals||[]).forEach(v=>{
      const box=el('section',undefined,'lesson-visual');
      box.append(el('h3',v.title),el('span',kinds[v.kind]||'归属未标注（旧版图解，需回源核对）','tag'));
      const flow=el('div',undefined,'visual-flow');
      v.items.forEach((item,i)=>{ const node=el('div',undefined,'visual-node'); node.append(el('strong',(v.type==='comparison'?'':`${i+1}. `)+item.label),el('p',item.text)); if(v.kind)node.append(cite(item.source_ids,item.source_spans)); flow.append(node); });
      box.append(flow);if(v.basis)box.append(el('p','补充依据：'+v.basis,'muted'));root.append(box);
    });
    (l.examples||[]).forEach(e=>{
      const box=el('section',undefined,'example-box'); box.append(el('span',e.origin==='book'?'原书案例':'老师自拟例子','tag'),el('h3',e.title)); paras(box,e.paragraphs); box.append(cite(e.source_ids)); root.append(box);
    });
    if(l.boundaries.length){root.append(el('h3','什么时候适用，哪里要小心'));paras(root,l.boundaries);}
    const takeaway=el('p',l.takeaway,'takeaway');takeaway.dataset.readingAnchor='takeaway';root.append(takeaway);
    if(l.check){
      const box=el('section',undefined,'check-box');box.append(el('h3','停一小步，想一想'),el('p',l.check.question),el('small','可跳过；查看参考思路不会被记录为已经掌握。'));
      for(const [label,text] of [['给我一点提示',l.check.hint],['展开参考思路',l.check.answer]]){const d=el('details');d.append(el('summary',label),el('p',text));box.append(d);}
      box.append(cite(l.check.source_ids));root.append(box);
    }
    const actions=el('div',undefined,'lesson-actions');
    if(idx>0)actions.append(button('上一讲',()=>navigate(book.lessons[idx-1].id)));
    if(idx<book.lessons.length-1)actions.append(button('下一讲',()=>navigate(book.lessons[idx+1].id)));
    else actions.append(button('回到全书地图',()=>{view='overview';render();}));root.append(actions);
    const note=el('div',undefined,'note-area');
    const review=el('input');review.type='checkbox';review.id='review-check';review.checked=!!last('review',l.id)?.value;
    review.addEventListener('change',()=>{add('review',l.id,{value:review.checked});renderNav();});
    const reviewLabel=el('label');reviewLabel.append(review,document.createTextNode(' 我已读过这一讲（不等于掌握）'));note.append(reviewLabel);
    const label=el('label','我的理解、联想与疑问');label.htmlFor='lesson-note';
    const area=el('textarea');area.id='lesson-note';area.rows=5;
    const previous=last('note',l.id,true);area.value=previous?.text||'';
    note.append(label,area,el('small',previous && previous.revision!==revision?'这里保留了旧版笔记；修改并保存后会新增当前版本记录。':'离开输入框自动保存，也可点击保存。'));
    let savedText=area.value;
    updateNote=text=>{area.value=text;savedText=text;};
    const save=()=>{if(area.value!==savedText){savedText=area.value;add('note',l.id,{text:area.value});if(storageOK)message(cloud?'笔记已保存在本机，正在同步到书屋。':'笔记已保存在此浏览器。交回老师前请导出 JSON。');}};
    saveNote=save;
    area.addEventListener('input',()=>{clearTimeout(noteTimer);noteTimer=setTimeout(save,800);});
    area.addEventListener('change',save);note.append(button('保存笔记',save));root.append(note);
  }
  function recordsView(root){
    root.append(el('h2','留下真实的理解轨迹'),el('p','老师反馈需要回到对话中完成，再将返回的 session.json 导入这里。已阅读、看过答案和独立回答分别记录。','intro'));
    const events=state.events.filter(e=>!['position','review'].includes(e.type)).slice().sort(order).reverse();
    if(!events.length)root.append(el('p','还没有笔记或问题。可以先读一讲，记下自己的联想。','empty'));
    for(const e of events){
      const card=el('article',undefined,'record-card');
      card.append(el('span',e.revision===revision?'当前内容版本':'历史内容版本','tag'),el('h3',names[e.type]+' · '+(lessons.get(e.lesson_id)?.title||e.lesson_id)),el('small',e.at),el('p',e.text));
      if(e.type==='question'){
        if(e.context)card.append(el('p','提问位置：'+e.context.title),el('p',e.context.selected_text||''));
        const answers=state.events.filter(a=>a.type==='answer' && a.reply_to===e.id);
        card.append(el('strong',answers.length?'已收到老师回应':'等待老师回应'));
      }
      if(e.type==='answer'){const q=state.events.find(q=>q.id===e.reply_to);card.append(el('small','回应的问题：'+q.text));}
      if(e.type==='observation')card.append(el('p','作答情况：'+supports[e.support]),el('p','反馈：'+e.feedback),el('p','下一步：'+e.next_step));
      if(lessons.has(e.lesson_id))card.append(button('回到这一讲',()=>navigate(e.lesson_id)));
      root.append(card);
    }
  }
  function render(){saveNote=null;updateNote=null;renderNav();const root=$('content');root.replaceChildren();({overview,lesson,records:recordsView})[view](root);}
  function download(name,text,mime){const url=URL.createObjectURL(new Blob([text],{type:mime}));const a=el('a');a.href=url;a.download=name;document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);}
  function notes(){return '# '+meta.title+' · 学习记录\n\n阅读标记不等于掌握。\n\n'+state.events.filter(e=>e.type!=='position').map(e=>`## ${names[e.type]} · ${lessons.get(e.lesson_id)?.title||e.lesson_id}\n${e.at} · ${e.revision===revision?'当前版本':'历史版本'}\n\n${e.text??e.value??''}\n${e.type==='observation'?`\n${supports[e.support]}\n反馈：${e.feedback}\n下一步：${e.next_step}`:''}`).join('\n\n');}
  $('book-title').textContent=meta.title;$('book-meta').textContent=meta.author+' · '+meta.edition+' · '+meta.genre;
  $('core-question').textContent=meta.core_question;$('scope-note').textContent=meta.scope_note;
  $('overview').onclick=()=>{saveNote?.();interacted=true;view='overview';render();};$('continue').onclick=()=>{saveNote?.();interacted=true;current=resumePosition();view='lesson';render();if(cursor?.lesson_id===current)restoreCursor(cursor);else navigate(current);};$('records').onclick=()=>{saveNote?.();interacted=true;view='records';render();};
  $('search').oninput=renderNav;$('print').onclick=()=>window.print();
  $('sources-toggle').onchange=()=>document.body.classList.toggle('show-sources',$('sources-toggle').checked);
  try{const theme=localStorage.getItem(key+':theme');if([...$('theme').options].some(o=>o.value===theme)){$('theme').value=theme;document.documentElement.dataset.theme=theme;}}catch{}
  $('theme').onchange=()=>{document.documentElement.dataset.theme=$('theme').value;try{localStorage.setItem(key+':theme',$('theme').value);}catch{}};
  $('export').onclick=()=>{saveNote?.();download(meta.id+'-session.json',JSON.stringify({...state,...(cursor?{reading_cursor:cursor}:{})},null,2),'application/json');};
  $('export-md').onclick=()=>download(meta.id+'-notes.md',notes(),'text/markdown;charset=utf-8');
  $('import').onchange=async e=>{try{const file=e.target.files[0];if(!file)return;saveNote?.();const incoming=JSON.parse((await file.text()).replace(/^\uFEFF/,''));persist(merge(state,incoming));if(validCursor(incoming.reading_cursor)){cursor=incoming.reading_cursor;pendingCursor={cursor,base_version:cloudVersion};saveCursor();scheduleSync();}render();if(storageOK)message('记录已合并，重复事件不会重复加入。');}catch(err){message('导入失败，原记录未改变：'+err.message);}finally{e.target.value='';}};
  $('close-source').onclick=()=>{if(typeof $('source-dialog').close==='function')$('source-dialog').close();else $('source-dialog').removeAttribute('open');};
  window.addEventListener('storage',e=>{if(e.key===key && e.newValue){try{state=merge(state,JSON.parse(e.newValue));message('另一页面的记录已同步。正在编辑的笔记会在保存时合并。');renderNav();}catch(err){storageOK=false;message('同步冲突，请先导出当前记录：'+err.message);}}});
  function validCursor(value){return value && typeof value==='object' && typeof value.id==='string' && typeof value.at==='string' && /^[a-f0-9]{64}$/.test(value.revision) && typeof value.lesson_id==='string' && /^(lesson-start|section-\d+-paragraph-\d+|takeaway)$/.test(value.anchor) && Number.isFinite(value.offset) && value.offset>=0 && value.offset<=1;}
  function saveCursor(){try{localStorage.setItem(cursorKey,JSON.stringify({cursor,version:cloudVersion,pending:pendingCursor}));}catch{message('阅读位置暂不能保存在本机，请导出记录备份。');}}
  function setCursor(anchor,offset){
    if(cursor?.revision===revision && cursor.lesson_id===current && cursor.anchor===anchor && Math.abs(cursor.offset-offset)<.02)return;
    cursor={id:uid(),at:new Date().toISOString(),revision,lesson_id:current,anchor,offset};
    pendingCursor={cursor,base_version:cloudVersion};saveCursor();scheduleSync();
  }
  function captureCursor(){
    if(view!=='lesson' || Date.now()<restoringUntil || !scrollIntent)return;
    const blocks=[...$('content').querySelectorAll('[data-reading-anchor]')];
    const top=readingTop();
    const block=tail(blocks.filter(node=>node.getBoundingClientRect().top<=top))||blocks[0];
    if(!block)return;const rect=block.getBoundingClientRect();
    setCursor(block.dataset.readingAnchor,Math.max(0,Math.min(1,(top-rect.top)/Math.max(1,rect.height))));
  }
  function readingTop(){return cloud?$('cloud-tools').getBoundingClientRect().height+12:24;}
  function restoreCursor(value){
    if(!validCursor(value) || value.revision!==revision || !lessons.has(value.lesson_id))return;
    restoringUntil=Date.now()+1200;scrollIntent=false;
    requestAnimationFrame(()=>requestAnimationFrame(()=>{
      const node=[...$('content').querySelectorAll('[data-reading-anchor]')].find(node=>node.dataset.readingAnchor===value.anchor)||$('content');
      const rect=node.getBoundingClientRect();window.scrollTo(0,Math.max(0,window.scrollY+rect.top+rect.height*value.offset-readingTop()));
    }));
  }
  function scheduleSync(){if(!cloud)return;clearTimeout(syncTimer);syncTimer=setTimeout(syncNow,1000);if($('sync-status')){$('sync-status').textContent='本机已保存 · 等待同步';$('sync-status').dataset.state='pending';}}
  function autoResume(remote){
    if(resumeDone || interacted)return;resumeDone=true;
    const target=validCursor(remote)&&remote.revision===revision?remote:cursor;
    if(target?.revision===revision && lessons.has(target.lesson_id)){cursor=target;current=target.lesson_id;view='lesson';render();restoreCursor(target);}
    else if(active().some(e=>e.type==='position')){current=resumePosition();view='lesson';render();$('content').scrollIntoView();}
  }
  function receive(data){
    assert(data.account===payload.storage_namespace,'登录账号已变化，请重新打开本人书籍');
    const oldText=view==='lesson'?(last('note',current,true)?.text||''):'';
    persist(merge(state,data.session),false);
    cloudVersion=data.cursor_version;
    if(!pendingCursor && validCursor(data.cursor))cursor=data.cursor;
    saveCursor();renderNav();
    const area=$('lesson-note');
    if(area && area.value===oldText && document.activeElement!==area){
      const newest=last('note',current,true)?.text||'';
      if(newest!==oldText){updateNote?.(newest);message('已收到其他设备的笔记；打开「我的记录」可查看各次修改。');}
    }
    if(view==='lesson' && $('review-check'))$('review-check').checked=!!last('review',current)?.value;
    if(view==='records')render();
  }
  async function requestSync(method, body){
    const controller=typeof AbortController==='function'?new AbortController():null;
    const timeout=controller?setTimeout(()=>controller.abort(),15000):null;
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
        if(data){receive(data);dirty=state.events.some(e=>!data.session.events.some(remote=>remote.id===e.id));if(!initialized)autoResume(data.cursor);}
        initialized=true;
      }
      let conflict=false;
      if(dirty || pendingCursor){
        const sent=state, position=pendingCursor;
        const data=await requestSync('POST',{session:sent,...(position?{cursor:position.cursor,cursor_version:position.base_version}:{})});
        const newEvents=state.events.some(e=>!sent.events.some(previous=>previous.id===e.id));
        if(position && pendingCursor?.cursor.id===position.cursor.id)pendingCursor=null;
        else if(position && pendingCursor && !data.cursor_conflict)pendingCursor.base_version=data.cursor_version;
        receive(data);dirty=newEvents;conflict=data.cursor_conflict;
      }
      $('sync-status').textContent=dirty||pendingCursor?'本机已保存 · 等待同步':conflict?'笔记已同步 · 另一设备的位置较新，已保留云端位置':'已同步到书屋';
      $('sync-status').dataset.state=dirty||pendingCursor?'pending':'synced';
    }catch(err){
      $('sync-status').textContent='本机记录保留 · 同步未完成：'+(err.name==='AbortError'?'网络超时':err.message);
      $('sync-status').dataset.state='error';if(!initialized)autoResume(null);
    }finally{busy=false;if(dirty||pendingCursor){clearTimeout(syncTimer);syncTimer=setTimeout(syncNow,15000);}}
  }
  window.addEventListener('wheel',()=>{interacted=true;scrollIntent=true;restoringUntil=0;},{passive:true});
  window.addEventListener('pointerdown',()=>{interacted=true;scrollIntent=true;restoringUntil=0;},{passive:true});
  window.addEventListener('touchmove',()=>{interacted=true;scrollIntent=true;restoringUntil=0;},{passive:true});
  window.addEventListener('keydown',e=>{interacted=true;if(['ArrowDown','ArrowUp','PageDown','PageUp','Home','End',' '].includes(e.key)){scrollIntent=true;restoringUntil=0;}});
  window.addEventListener('scroll',()=>{clearTimeout(scrollTimer);scrollTimer=setTimeout(captureCursor,600);},{passive:true});
  document.addEventListener('visibilitychange',()=>{if(document.hidden){saveNote?.();captureCursor();if(dirty||pendingCursor)syncNow();}else if(cloud)syncNow();});
  window.addEventListener('pagehide',()=>{saveNote?.();captureCursor();if(dirty||pendingCursor)syncNow();});
  window.addEventListener('online',()=>{if(cloud)syncNow();});
  render();
  if(cloud){
    $('cloud-tools').hidden=false;$('shelf-link').href=location.pathname.replace(/books\/[^/]+\/$/,'');
    $('edition-label').textContent='Giometry · 几何书屋';
    $('record-help').textContent='同一账号联网自动同步。交回老师或额外备份时仍可导出 JSON。';
    $('sync-now').onclick=()=>{saveNote?.();captureCursor();syncNow();};
    syncNow();setInterval(()=>{if(!document.hidden)syncNow();},30000);
  }
})();
