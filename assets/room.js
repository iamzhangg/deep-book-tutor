(() => {
  'use strict';
  for (const button of document.querySelectorAll('.reveal')) {
    const input = button.previousElementSibling;
    const label = input.labels[0].textContent;
    button.hidden = false;
    button.addEventListener('click', () => {
      const show = input.type === 'password';
      input.type = show ? 'text' : 'password';
      button.setAttribute('aria-label', (show ? '隐藏' : '显示') + label);
      button.classList.toggle('visible', show);
    });
  }

  const confirmation = document.querySelector('#confirmation');
  if (confirmation) {
    const password = document.querySelector('#password');
    const check = () => confirmation.setCustomValidity(
      confirmation.value && confirmation.value !== password.value ? '两次输入的密码不一致' : '');
    confirmation.addEventListener('input', check);
    password.addEventListener('input', check);
  }

  for (const button of document.querySelectorAll('.snippet button')) {
    const prompt = button.previousElementSibling;
    const status = button.querySelector('span');
    button.hidden = false;
    button.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(prompt.textContent);
        status.textContent = '已复制';
      } catch {
        const range = document.createRange();
        range.selectNodeContents(prompt);
        const selection = getSelection();
        selection.removeAllRanges();
        selection.addRange(range);
        status.textContent = '请手动复制';
      }
      setTimeout(() => { status.textContent = '复制'; }, 2500);
    });
  }

  for (const list of document.querySelectorAll('.resource-list')) {
    const input = list.querySelector('input[type=search]');
    const rows = Array.from(list.querySelectorAll('li'));
    if (!rows.length) continue;
    input.hidden = false;
    input.addEventListener('input', () => {
      const query = input.value.trim().toLowerCase();
      for (const row of rows) row.hidden = !row.textContent.toLowerCase().includes(query);
      list.querySelector('.no-rows').hidden = rows.some(row => !row.hidden);
    });
  }

  for (const form of document.querySelectorAll('.policy-form')) {
    const fields = form.elements;
    function update() {
      const mode = fields.mode.value;
      for (const section of form.querySelectorAll('[data-mode]')) {
        section.hidden = !section.dataset.mode.split(' ').includes(mode);
      }
      for (const input of form.querySelectorAll('.policy-fields input')) {
        input.disabled = Boolean(input.closest('[hidden]'));
        input.required = !input.disabled && ['allowed', 'limit', 'basis', 'confirm'].includes(input.name);
      }
    }
    fields.mode.addEventListener('change', () => {
      if (fields.mode.value === 'review' && !fields.limit.validity.valid) fields.limit.value = '1';
      fields.live.checked = false;
      fields.confirm.checked = false;
      update();
    });
    update();
  }

  const filters = document.querySelector('.filters');
  if (!filters) return;
  const books = document.querySelector('.books');
  const none = document.querySelector('.nothing');
  const count = document.querySelector('.tools [role=status]');
  const search = filters.querySelector('input');
  const sort = filters.querySelector('select');
  const buttons = filters.querySelectorAll('button');
  const normalize = str => str.normalize('NFKC').toLowerCase().replace(/\s/g, '');
  const items = Array.from(books.children, el => {
    const title = el.querySelector('h3').textContent;
    const time = el.querySelector('time');
    if (time) {
      const date = new Date(time.dateTime);
      time.textContent = date.toLocaleDateString('zh-CN', {
        year: 'numeric', month: '2-digit', day: '2-digit'
      }).replaceAll('/', '.');
    }
    return { el, title, stars: Number(el.dataset.stars), key: normalize(title + (el.dataset.search || '')), recent: Number(el.dataset.read) };
  });
  function filter() {
    const term = normalize(search.value);
    let visible = 0;
    for (const item of items) {
      item.el.hidden = !item.key.includes(term);
      if (!item.el.hidden) visible++;
    }
    count.textContent = visible + ' 本';
    none.hidden = visible > 0;
  }
  function order() {
    const sorted = items.slice();
    if (sort.value === 'name') sorted.sort((a,b) => a.title.localeCompare(b.title, 'zh-CN'));
    if (sort.value === 'stars') sorted.sort((a,b) => b.stars - a.stars);
    if (sort.value === 'recent') sorted.sort((a,b) => b.recent - a.recent);
    books.replaceChildren(...sorted.map(item => item.el));
  }
  function view(list) {
    books.classList.toggle('list', list);
    buttons[0].setAttribute('aria-pressed', String(!list));
    buttons[1].setAttribute('aria-pressed', String(list));
  }
  buttons.forEach((button, i) => button.addEventListener('click', () => {
    view(i === 1);
    try { localStorage.setItem('giometry:shelf-view', String(i)); } catch {}
  }));
  try { view(localStorage.getItem('giometry:shelf-view') === '1'); } catch {}
  search.addEventListener('input', filter);
  sort.addEventListener('change', order);
  none.querySelector('button').addEventListener('click', () => {
    search.value = '';
    filter();
    search.focus();
  });
  filters.hidden = false;
  filter();
})();
