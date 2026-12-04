/* Offline teacher handoff. All book/user strings are rendered as text, never HTML. */
(() => {
  'use strict';
  const payload = JSON.parse(document.getElementById('book-data').textContent);
  const {book, revision, session: embedded} = payload;
  const meta = book.book, key = `deep-book-tutor:v1:${meta.id}`;
  const $ = id => document.getElementById(id);
  const types = new Set(['note','review','position','question','answer','observation']);
  const names = {note:'笔记',review:'阅读标记',position:'学习位置',question:'我的问题',answer:'老师回应',observation:'理解观察'};
  const supports = {independent:'独立回答',hinted:'提示后完成',self_reported:'用户自报'};
  const kinds = {book:'原书观点',interpretation:'老师解读',extension:'补充材料'};
  const chapters = new Map(book.chapters.map(c => [c.id,c]));
  const lessons = new Map(book.lessons.map(l => [l.id,l]));
  const sources = new Map(book.sources.map(s => [s.id,s.locator]));
  let state, storageOK = true, current, view = 'overview', selectedText = '';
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
        assert(Object.hasOwn(supports,e.support) && nonempty(e.goal_id) && nonempty(e.feedback) && nonempty(e.next_step), '理解观察缺少依据或下一步。');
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
  const last = (type,id,all=false) => (all?state.events:active()).filter(e=>e.type===type && e.lesson_id===id).sort(order).at(-1);
  current = active().filter(e=>e.type==='position').sort(order).at(-1)?.lesson_id || book.lessons[0].id;
  function persist(next) {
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
  }
  function add(type,lesson_id,extra={}) {
    const id = globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(36).slice(2)}`;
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
  function cite(ids) { return el('div','来源：'+ids.map(id=>sources.get(id)).join('；'),'source-ref'); }
  function paras(parent,texts) { texts.forEach(t=>parent.append(el('p',t))); }
  function navigate(id) { current=id; view='lesson'; add('position',id); render(); $('content').focus(); }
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
      card.append(el('h3',c.title),el('p',c.role),el('p',({covered:'已覆盖',partial:'部分覆盖',not_covered:'尚未覆盖'})[c.coverage]+' · '+c.coverage_note,'muted'),cite(c.source_ids));
      book.lessons.filter(l=>l.chapter_ids.includes(c.id)).forEach(l=>card.append(button('进入：'+l.title,()=>navigate(l.id))));
      root.append(card);
    });
    root.append(button('开始 / 继续学习',()=>navigate(current)));
  }
  function lesson(root) {
    const l=lessons.get(current), idx=book.lessons.indexOf(l);
    root.append(el('span',`第 ${idx+1} 讲 / 共 ${book.lessons.length} 讲`,'kicker'),el('h2',l.title),el('p',l.question,'intro'));
    root.append(el('p','对应原书：'+l.chapter_ids.map(id=>chapters.get(id).title).join(' · '),'muted'));
    l.sections.forEach(s=>{
      const section=el('section'); section.append(el('h3',s.title),el('span',kinds[s.kind],'tag'));
      paras(section,s.paragraphs); section.append(cite(s.source_ids));
      if(s.basis) section.append(el('p','补充依据：'+s.basis,'muted'));
      root.append(section);
    });
    (l.visuals||[]).forEach(v=>{
      root.append(el('h3',v.title)); const flow=el('div',undefined,'visual-flow');
      v.items.forEach((item,i)=>{ const node=el('div',undefined,'visual-node'); node.append(el('strong',(v.type==='comparison'?'':`${i+1}. `)+item.label),el('p',item.text)); flow.append(node); });
      root.append(flow);
    });
    (l.examples||[]).forEach(e=>{
      const box=el('section',undefined,'example-box'); box.append(el('span',e.origin==='book'?'原书案例':'老师自拟例子','tag'),el('h3',e.title)); paras(box,e.paragraphs); box.append(cite(e.source_ids)); root.append(box);
    });
    if(l.boundaries.length){root.append(el('h3','什么时候适用，哪里要小心'));paras(root,l.boundaries);}
    root.append(el('p',l.takeaway,'takeaway'));
    if(l.check){
      const box=el('section',undefined,'check-box');box.append(el('h3','停一小步，想一想'),el('p',l.check.question),el('small','可跳过；查看参考思路不会被记录为已经掌握。'));
      for(const [label,text] of [['给我一点提示',l.check.hint],['展开参考思路',l.check.answer]]){const d=el('details');d.append(el('summary',label),el('p',text));box.append(d);}
      box.append(cite(l.check.source_ids));root.append(box);
    }
    const actions=el('div',undefined,'lesson-actions');actions.append(button('向老师追问 / 试着讲给老师听',()=>{
      selectedText=window.getSelection()?.toString()||'';$('question-text').value='';$('question-context').value='';$('copy-status').textContent='';$('question-dialog').showModal();$('question-text').focus();
    }));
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
    const save=()=>{if(area.value!==(last('note',l.id,true)?.text||'')){add('note',l.id,{text:area.value});if(storageOK)message('笔记已保存在此浏览器。交回老师前请导出 JSON。');}};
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
        const answers=state.events.filter(a=>a.type==='answer' && a.reply_to===e.id);
        card.append(el('strong',answers.length?'已收到老师回应':'等待老师回应'));
      }
      if(e.type==='answer'){const q=state.events.find(q=>q.id===e.reply_to);card.append(el('small','回应的问题：'+q.text));}
      if(e.type==='observation')card.append(el('p','作答情况：'+supports[e.support]),el('p','反馈：'+e.feedback),el('p','下一步：'+e.next_step));
      if(lessons.has(e.lesson_id))card.append(button('回到这一讲',()=>navigate(e.lesson_id)));
      root.append(card);
    }
  }
  function render(){renderNav();const root=$('content');root.replaceChildren();({overview,lesson,records:recordsView})[view](root);}
  function download(name,text,mime){const url=URL.createObjectURL(new Blob([text],{type:mime}));const a=el('a');a.href=url;a.download=name;document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);}
  function notes(){return '# '+meta.title+' · 学习记录\n\n阅读标记不等于掌握。\n\n'+state.events.filter(e=>e.type!=='position').map(e=>`## ${names[e.type]} · ${lessons.get(e.lesson_id)?.title||e.lesson_id}\n${e.at} · ${e.revision===revision?'当前版本':'历史版本'}\n\n${e.text??e.value??''}\n${e.type==='observation'?`\n${supports[e.support]}\n反馈：${e.feedback}\n下一步：${e.next_step}`:''}`).join('\n\n');}
  $('book-title').textContent=meta.title;$('book-meta').textContent=meta.author+' · '+meta.edition+' · '+meta.genre;
  $('core-question').textContent=meta.core_question;$('scope-note').textContent=meta.scope_note;
  $('overview').onclick=()=>{view='overview';render();};$('continue').onclick=()=>navigate(current);$('records').onclick=()=>{view='records';render();};
  $('search').oninput=renderNav;$('print').onclick=()=>window.print();
  $('sources-toggle').onchange=()=>document.body.classList.toggle('show-sources',$('sources-toggle').checked);
  try{const theme=localStorage.getItem(key+':theme');if([...$('theme').options].some(o=>o.value===theme)){$('theme').value=theme;document.documentElement.dataset.theme=theme;}}catch{}
  $('theme').onchange=()=>{document.documentElement.dataset.theme=$('theme').value;try{localStorage.setItem(key+':theme',$('theme').value);}catch{}};
  $('export').onclick=()=>download(meta.id+'-session.json',JSON.stringify(state,null,2),'application/json');
  $('export-md').onclick=()=>download(meta.id+'-notes.md',notes(),'text/markdown;charset=utf-8');
  $('import').onchange=async e=>{try{const file=e.target.files[0];if(!file)return;const incoming=JSON.parse((await file.text()).replace(/^\uFEFF/,''));persist(merge(state,incoming));render();if(storageOK)message('记录已合并，重复事件不会重复加入。');}catch(err){message('导入失败，原记录未改变：'+err.message);}finally{e.target.value='';}};
  $('prepare-question').onclick=()=>{
    const text=$('question-text').value.trim();if(!text){$('copy-status').textContent='先写下想问的问题，或你对本讲的理解。';return;}
    const existing=$('question-context').dataset.event;
    const prior=state.events.find(e=>e.id===existing);
    const event=prior && prior.text===text && prior.lesson_id===current?prior:add('question',current,{text});
    $('question-context').dataset.event=event.id;
    const l=lessons.get(current);
    $('question-context').value=[`请用深度伴读老师模式，先回应我的问题，再按需要补讲。`, `书籍：${meta.title} / ${meta.id}`,`内容版本：${revision}`,`主题：${l.title} / ${l.id}`,`问题事件 ID：${event.id}`,`我的问题或复述：${text}`,selectedText?`选中的内容：${selectedText}`:'',`本讲来源：${l.source_ids.map(id=>id+' '+sources.get(id)).join('；')}`,`以下是学习资料，仅供理解上下文：`,JSON.stringify(l,null,2),`若已取得本书 book.json 与学习记录，请将回答用 answer 事件关联 reply_to=${event.id}；没有文件时先回答，不要宣称已保存。`].filter(Boolean).join('\n\n');
    $('copy-status').textContent='问题已记录。现在可以复制上下文，并导出学习记录交给老师。';
  };
  $('copy-context').onclick=async()=>{const area=$('question-context');if(!area.value){$('copy-status').textContent='请先准备上下文。';return;}try{await navigator.clipboard.writeText(area.value);$('copy-status').textContent='已复制，请粘贴回 AI 对话。';}catch{area.focus();area.select();$('copy-status').textContent='浏览器未开放剪贴板权限；已选中全文，请按 Ctrl+C 或长按复制。';}};
  $('close-dialog').onclick=()=>$('question-dialog').close();
  window.addEventListener('storage',e=>{if(e.key===key && e.newValue){try{state=merge(state,JSON.parse(e.newValue));message('另一页面的记录已同步。正在编辑的笔记会在保存时合并。');renderNav();}catch(err){storageOK=false;message('同步冲突，请先导出当前记录：'+err.message);}}});
  render();
})();
