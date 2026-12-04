// chat.js — the chatbot panel, shared by the student and instructor pages.
// Sends the user's text to POST /api/chat; the backend's LangGraph agent answers.

function initChat({ greeting, examples = [], onReply }) {
  const log = document.getElementById('chat-log');
  const form = document.getElementById('chat-form');
  const input = document.getElementById('chat-input');
  const sendBtn = form.querySelector('button');
  const examplesBox = document.getElementById('chat-examples');

  function add(role, text) {
    const node = el('div', { class: 'msg ' + role }, text);
    log.append(node);
    log.scrollTop = log.scrollHeight;
    return node;
  }

  add('bot', greeting);
  for (const ex of examples) {
    examplesBox.append(el('button', { type: 'button', class: 'chip', onclick: () => { input.value = ex; input.focus(); } }, ex));
  }

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const text = input.value.trim();
    if (!text) return;
    add('user', text);
    input.value = '';
    input.disabled = sendBtn.disabled = true;
    const typing = add('bot typing', 'Thinking…');
    try {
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
