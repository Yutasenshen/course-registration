// chat.js — the chatbot panel, shared by the student and instructor pages.
// Sends the user's text to POST /api/chat; the backend's LangGraph agent answers.

// 課號或班號（例如 CS3009 或 CS3009301），在機器人回覆中以等寬粗體顯示
const CODE_RE = /\b([A-Z]{2}[0-9G][0-9]{2}[0-9A-Z](?:[0357][0-9]{2})?)\b/;

function withCodes(text) {
  return text.split(CODE_RE).map((part, i) => (i % 2 ? el('span', { class: 'code' }, part) : part));
}

// 機器人回覆排版：「(1)」「•」開頭的行用懸掛縮排對齊，其餘照原樣換行
function formatReply(text) {
  const lines = text.split('\n');
  const isItem = line => /^\s*(\(\d+\)|•|-)\s+/.test(line);
  const nodes = [];
  lines.forEach((line, i) => {
    const m = line.match(/^\s*(\(\d+\)|•|-)\s+(.*)$/);
    if (m) {
      nodes.push(el('div', { class: 'li' }, el('span', { class: 'mark' }, m[1]), el('span', {}, withCodes(m[2]))));
    } else {
      nodes.push(...withCodes(line));
      if (i < lines.length - 1 && !isItem(lines[i + 1])) nodes.push('\n');
    }
  });
  return nodes;
}

// 初始化聊天面板：顯示問候語、範例按鈕，並處理送出
function initChat({ greeting, examples = [], onReply }) {
  const log = document.getElementById('chat-log');
  const form = document.getElementById('chat-form');
  const input = document.getElementById('chat-input');
  const sendBtn = form.querySelector('button');
  const examplesBox = document.getElementById('chat-examples');

  // 新增一則訊息到聊天紀錄，並捲到最底
  function add(role, text) {
    const node = el('div', { class: 'msg ' + role }, role === 'bot' ? formatReply(text) : text);
    log.append(node);
    log.scrollTop = log.scrollHeight;
    return node;
  }

  add('bot', greeting);
  for (const ex of examples) {
    examplesBox.append(el('button', { type: 'button', class: 'chip', onclick: () => { input.value = ex; input.focus(); } }, ex));
  }
  // 範例按鈕放在問候語下方，送出第一則訊息後收起來
  log.append(examplesBox);

  // 聊天面板收合：標題列的「－」把面板收成右下角的膠囊按鈕；開關狀態記在瀏覽器
  const panel = log.closest('.chat');
  const title = panel.querySelector('.card-head h2').textContent;
  const minBtn = el('button', { type: 'button', class: 'icon-btn', 'aria-label': 'Minimize the assistant', title: 'Minimize' },
    svgIcon([['path', { d: 'M4 8h8', stroke: 'currentColor', 'stroke-width': 1.8, 'stroke-linecap': 'round' }]]));
  panel.querySelector('.card-head').append(el('div', { class: 'chat-head-actions' }, minBtn));
  const fab = el('button', { type: 'button', class: 'chat-fab', 'aria-label': `Open the ${title.toLowerCase()}` },
    el('span', { class: 'fab-icon' }, svgIcon([['path', { d: 'M3 4.5A2.5 2.5 0 0 1 5.5 2h5A2.5 2.5 0 0 1 13 4.5v3A2.5 2.5 0 0 1 10.5 10H7l-3 3v-3.1A2.5 2.5 0 0 1 3 7.5z',
      fill: 'none', stroke: 'currentColor', 'stroke-width': 1.5, 'stroke-linejoin': 'round' }]])), title);
  document.body.append(fab);
  const setOpen = (open) => {
    panel.classList.toggle('collapsed', !open);
    panel.setAttribute('aria-hidden', String(!open));
    fab.classList.toggle('hidden', open);
    document.body.classList.toggle('chat-open', open);
    try { localStorage.setItem('chatOpen', open ? '1' : '0'); } catch (e) { /* storage unavailable */ }
  };
  let startOpen = true;
  try { startOpen = localStorage.getItem('chatOpen') !== '0'; } catch (e) { /* storage unavailable */ }
  setOpen(startOpen);
  minBtn.addEventListener('click', () => setOpen(false));
  fab.addEventListener('click', () => { setOpen(true); input.focus(); });

  // 送出訊息：鎖住輸入框、顯示輸入中動畫，等待後端回覆
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const text = input.value.trim();
    if (!text) return;
    examplesBox.remove();
    add('user', text);
    input.value = '';
    input.disabled = sendBtn.disabled = true;
    // 輸入中的三個點動畫
    const typing = el('div', { class: 'msg bot typing', 'aria-label': 'Thinking' }, el('i'), el('i'), el('i'));
    log.append(typing);
    log.scrollTop = log.scrollHeight;
    try {
      // 只送出文字，身分由後端從 session 判斷
      const res = await api('POST', '/api/chat', { message: text });
      typing.remove();
      add('bot', res.answer);
      if (onReply) onReply();      // e.g. refresh the timetable after "add CS3009301"
    } catch (err) {
      typing.remove();
      add('bot error', errorMessage(err));
    } finally {
      input.disabled = sendBtn.disabled = false;
      input.focus();
    }
  });
}
