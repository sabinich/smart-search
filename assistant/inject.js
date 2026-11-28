// inject.js — встраивание Ключика в страницу поиска без правки её исходников.
// Подключается nginx-подстановкой перед </body> через /assistant/inject.js.

import './pixel-assistant.js';

const STYLE = `
#secret-keyhole {
  position:absolute; z-index:9400;
  width:62px; height:62px; border:3px solid #1b1b2f; border-radius:50%;
  background:radial-gradient(circle at 50% 42%, #12142b 0 9px, #d9d5c5 10px 13px, #7a7d93 14px 100%);
  box-shadow:4px 4px 0 #1b1b2f; cursor:pointer;
  transition:transform .15s steps(2), box-shadow .15s;
}
#secret-keyhole::before {
  content:""; position:absolute; left:50%; top:18px; width:12px; height:22px;
  transform:translateX(-50%); background:#12142b;
  clip-path:polygon(50% 100%, 0 0, 100% 0);
}
#secret-keyhole.near { transform:scale(1.12); box-shadow:0 0 0 6px #ffd166, 4px 4px 0 #1b1b2f; }
#secret-keyhole.unlocked { background:radial-gradient(circle at 50% 42%, #ffd166 0 9px, #fffdf6 10px 13px, #ffb3d1 14px 100%); }
#assistant-reward-panel {
  display:none; position:fixed; right:24px; bottom:96px; z-index:9600;
  max-width:280px; padding:14px; background:#fffdf6; border:3px solid #1b1b2f;
  border-radius:12px; box-shadow:5px 5px 0 #1b1b2f;
  font:13px/1.5 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
#assistant-reward-code { font-size:20px; font-weight:700; letter-spacing:2px; color:#1b5e20; margin:6px 0 10px; }
#assistant-copy-code {
  font:inherit; font-size:13px; cursor:pointer; padding:8px 12px;
  background:#fff; color:#1b1b2f; border:3px solid #1b1b2f;
  border-radius:8px; box-shadow:3px 3px 0 #1b1b2f;
}
@media (prefers-reduced-motion: reduce) { #secret-keyhole { transition:none; } }
`;

const style = document.createElement('style');
style.textContent = STYLE;
document.head.appendChild(style);

const assistant = document.createElement('pixel-assistant');
assistant.setAttribute('position', 'bottom-left');
assistant.setAttribute('scale', '6');
assistant.setAttribute('keyhole-selector', '#secret-keyhole');
document.body.appendChild(assistant);

const showKeyhole = () => {
  if (document.getElementById('secret-keyhole')) return;
  const hole = document.createElement('div');
  hole.id = 'secret-keyhole';
  hole.dataset.keyhole = '';
  hole.setAttribute('role', 'img');
  hole.setAttribute('aria-label', 'Замочная скважина');
  document.body.appendChild(hole);

  const docHeight = document.documentElement.scrollHeight;
  const viewHeight = window.innerHeight;
  const lowest = Math.max(0, docHeight - viewHeight - 90);
  const first = Math.min(700, lowest);
  const top = first + Math.floor(Math.random() * Math.max(1, lowest - first + 1));
  const left = 24 + Math.floor(Math.random() * Math.max(1, document.documentElement.clientWidth - 110));
  hole.style.top = `${top}px`;
  hole.style.left = `${left}px`;
};

document.addEventListener('assistant:say', (event) => {
  if (event.detail.reason === 'secret') showKeyhole();
});

const panel = document.createElement('div');
panel.id = 'assistant-reward-panel';
panel.setAttribute('role', 'status');
panel.setAttribute('aria-live', 'polite');
panel.innerHTML = '<div>Тайная дверь открыта. Ваш код:</div>' +
  '<div id="assistant-reward-code"></div>' +
  '<button id="assistant-copy-code" type="button">Скопировать</button>';
document.body.appendChild(panel);

document.addEventListener('assistant:unlock', (event) => {
  document.getElementById('assistant-reward-code').textContent = event.detail.reward?.code ?? '';
  panel.style.display = 'block';
});

document.getElementById('assistant-copy-code').addEventListener('click', async () => {
  const code = document.getElementById('assistant-reward-code').textContent;
  if (!code) return;
  try {
    await navigator.clipboard.writeText(code);
  } catch {
    // Для страницы без доступа к буферу код можно выделить вручную.
  }
});
