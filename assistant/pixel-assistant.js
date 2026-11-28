/**
 * pixel-assistant.js — Ключик, встраиваемый пиксельный ассистент.
 * Веб-компонент <pixel-assistant>: canvas-анимация + всплывающие реплики.
 * Подключение:
 *   <script type="module" src="/pixel-assistant/pixel-assistant.js"></script>
 *   <pixel-assistant position="bottom-left" chat-selector="#manager-chat"></pixel-assistant>
 */

import { FRAMES, drawAssistant } from './assistant-art.js';
import { createAssistantBrain } from './assistant-brain.js';
import { createRewardStore } from './secret-reward.js';

const DEFAULT_MESSAGES = [
  'Привет, я Ключик. Ищете лицензию или технику? Подскажу, куда идти.',
  'Здесь офисные пакеты Microsoft. Российское ПО лежит в соседнем разделе.',
  'У Касперского есть антивирусы для организаций и для дома, защита информации, сеть и интернет.',
  'Счет можно сформировать прямо в корзине, за пару кликов.',
  'Электронная лицензия приходит на почту. Курьерская доставка по всей России.',
  'Платите как удобно: карта, СБП, SberPay или цифровой рубль.',
  'Документы под ключ: закрывающие, ЭДО, возмещение НДС.',
  'Можно сравнить товары перед покупкой. Нажмите на меня, если нужна помощь.'
];

const GREETINGS = [
  { until: 5,  text: 'Доброй ночи. Я Ключик, подскажу, где лицензия.' },
  { until: 11, text: 'Доброе утро. Я Ключик, начнем с каталога?' },
  { until: 17, text: 'Добрый день. Я Ключик, чем могу помочь?' },
  { until: 22, text: 'Добрый вечер. Я Ключик, подскажу, где что лежит.' },
  { until: 24, text: 'Поздно, но я на связи. Скажите, что ищете.' }
];

const ANIM_DURATION = { idle: 0, blink: 160, wave: 1700, happy: 1200, talk: 1400 };
const MCP_MESSAGE = 'Внешнего ИИ-агента подключают по MCP. Расскажу, как: сервер, инструменты и права.';
const MCP_LINK = { href: '/assistant/mcp.html', text: 'Открыть инструкцию по MCP' };
const GRID = 16;

const STYLE = `
:host {
  --pm-ink: #1b1b2f;
  --pm-paper: #fffdf6;
  --pm-accent: #4f8cff;
  --pm-shadow: 4px 4px 0 var(--pm-ink);
  display: inline-flex;
  z-index: 9000;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  -webkit-font-smoothing: none;
}
:host([hidden]) { display: none; }
:host([position="bottom-right"]) { position: fixed; right: 24px; bottom: 24px; }
:host([position="bottom-left"])  { position: fixed; left: 24px; bottom: 24px; }
:host([position="top-right"])    { position: fixed; right: 24px; top: 24px; }
:host([position="top-left"])     { position: fixed; left: 24px; top: 24px; }
:host([position="inline"])       { position: relative; }

.wrap {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 10px;
}
:host([position$="-left"]) .wrap { align-items: flex-end; }

.bubble {
  position: relative;
  width: max-content;
  min-width: 120px;
  max-width: min(280px, calc(100vw - 48px));
  padding: 12px 34px 12px 14px;
  background: var(--pm-paper);
  color: var(--pm-ink);
  border: 3px solid var(--pm-ink);
  border-radius: 14px;
  box-shadow: var(--pm-shadow);
  font-size: 14px;
  line-height: 1.45;
  letter-spacing: .1px;
  word-break: break-word;
  opacity: 0;
  transform: translateY(8px) scale(.96);
  transform-origin: bottom left;
  transition: opacity .16s steps(3), transform .16s steps(3);
  pointer-events: none;
}
:host([position$="-left"]) .bubble { transform-origin: bottom right; }
.bubble.visible { opacity: 1; transform: translateY(0) scale(1); pointer-events: auto; animation: pm-float 2.4s ease-in-out infinite alternate; }
@keyframes pm-float {
  from { transform: translateY(0) scale(1); }
  to { transform: translateY(-7px) scale(1.02); }
}
.bubble::after {
  content: "";
  position: absolute;
  bottom: -11px;
  left: 22px;
  width: 14px;
  height: 14px;
  background: var(--pm-paper);
  border-right: 3px solid var(--pm-ink);
  border-bottom: 3px solid var(--pm-ink);
  transform: rotate(45deg);
}
:host([position$="-left"]) .bubble::after { left: auto; right: 22px; }

.bubble .caret {
  display: inline-block;
  width: 8px;
  height: 14px;
  margin-left: 2px;
  background: var(--pm-accent);
  vertical-align: -2px;
  animation: pm-blink .7s steps(1) infinite;
}
.bubble .caret.hidden { display: none; }
.bubble .bubble-link {
  display: block;
  margin-top: 6px;
  color: #1b5e20;
  font-weight: 700;
  text-decoration: underline;
  word-break: break-word;
}
.bubble .bubble-link[hidden] { display: none; }
@keyframes pm-blink { 50% { opacity: 0; } }

.close {
  position: absolute;
  top: 6px;
  right: 7px;
  width: 22px;
  height: 22px;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--pm-ink);
  font: 700 16px/20px ui-monospace, monospace;
  cursor: pointer;
  opacity: .55;
}
.close:hover, .close:focus-visible { opacity: 1; outline: none; }

.assistant {
  display: block;
  padding: 0;
  border: 0;
  background: transparent;
  cursor: grab;
  line-height: 0;
  touch-action: none;
  -webkit-tap-highlight-color: transparent;
}
.assistant.dragging { cursor: grabbing; }
.assistant.hinting { filter: drop-shadow(0 0 8px #ffd166); }
.assistant:focus-visible { outline: 3px dashed var(--pm-accent); outline-offset: 4px; }
canvas { display: block; image-rendering: pixelated; image-rendering: crisp-edges; }

.shadow {
  width: 68%;
  height: 6px;
  margin: 2px auto 0;
  background: rgba(27,27,47,.18);
  border-radius: 50%;
  transform: scaleX(var(--pm-shadow-scale, 1));
}
@media (prefers-reduced-motion: reduce) {
  .bubble { transition: none; }
  .bubble.visible { animation: none; }
  .bubble .caret { animation: none; }
}
`;

class PixelAssistant extends HTMLElement {
  static observedAttributes = ['position', 'scale', 'messages', 'autostart', 'storage-key', 'chat-selector', 'keyhole-selector', 'secret-message', 'hidden'];

  constructor() {
    super();
    this.attachShadow({ mode: 'open' });
    this.shadowRoot.innerHTML = `<style>${STYLE}</style><div class="wrap">
      <div class="bubble" part="bubble" role="status" aria-live="polite">
        <span class="text"></span><span class="caret hidden"></span>
        <a class="bubble-link" href="#" target="_blank" rel="noopener" hidden></a>
        <button class="close" type="button" aria-label="Закрыть реплику">×</button>
      </div>
      <button class="assistant" type="button" aria-label="Ключик, ассистент Store Softline. Нажмите для меню.">
        <canvas></canvas>
        <div class="shadow" aria-hidden="true"></div>
      </button>
    </div>`;

    this.canvas = this.shadowRoot.querySelector('canvas');
    this.ctx = this.canvas.getContext('2d');
    this.bubble = this.shadowRoot.querySelector('.bubble');
    this.bubbleText = this.shadowRoot.querySelector('.bubble .text');
    this.caret = this.shadowRoot.querySelector('.bubble .caret');
    this.bubbleLink = this.shadowRoot.querySelector('.bubble .bubble-link');
    this.button = this.shadowRoot.querySelector('.assistant');
    this.shadowEl = this.shadowRoot.querySelector('.shadow');

    this.anim = 'idle';
    this.animStart = 0;
    this.animUntil = 0;
    this.step = 0;
    this.nextBlink = performance.now() + 2600;
    this.typeTimer = null;
    this.hideTimer = null;
    this.raf = null;
    this.brain = null;
    this.started = false;
    this.drag = null;
    this.offsetX = 0;
    this.offsetY = 0;
    this.suppressClick = false;
    this.reward = null;
    this.speaking = false;
    this.clickCount = 0;
    this.clickResetTimer = null;
    this.reduceMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false;
  }

  connectedCallback() {
    if (!this.hasAttribute('position')) this.setAttribute('position', 'bottom-left');
    this._resize();
    this._bind();
    this._loop();
    if (this.getAttribute('autostart') !== 'false') this.start();
  }

  disconnectedCallback() {
    this.stop();
    cancelAnimationFrame(this.raf);
    clearInterval(this.typeTimer);
    clearTimeout(this.hideTimer);
    clearTimeout(this.hintTimer);
    clearTimeout(this.clickResetTimer);
  }

  attributeChangedCallback(name, oldValue, newValue) {
    if (oldValue === newValue || !this.isConnected) return;
    if (name === 'scale') this._resize();
    if (name === 'messages' && this.brain) this.brain.setMessages(this._messages());
    if (name === 'autostart' && newValue === 'false') this.stop();
    if (name === 'autostart' && newValue === 'true' && !this.started) this.start();
  }

  /* ---------- публичный API ---------- */

  start() {
    if (this.started) return;
    this.started = true;
    const hour = new Date().getHours();
    const greeting = GREETINGS.find(g => hour < g.until)?.text ?? GREETINGS[0].text;
    this.brain = createAssistantBrain({
      messages: this._messages(),
      storageKey: this.getAttribute('storage-key') ?? 'pixel-assistant-visits',
      greetingMessages: [greeting],
      secretMessages: [this.getAttribute('secret-message') || 'Нужна дверь. Прямо сейчас!'],
      secretChance: 0,
      minSecretClicks: 2,
      minSecretDelayMs: 12000,
      secretCooldownMs: 60000,
      onSay: (text, meta) => this.say(text, meta),
      onReact: (name) => { if (name !== 'talk') this.play(name); }
    });
    this.brain.start();
    this.dispatchEvent(new CustomEvent('assistant:start', { bubbles: true }));
  }

  stop() {
    this.brain?.stop();
    this.brain = null;
    this.started = false;
  }

  /** Показать реплику. duration — сколько держать после печати. */
  say(text, meta = {}) {
    if (!text) return;
    this.speaking = true;
    this._showBubble(String(text), meta.duration ?? 4200, meta.link);
    if (meta.reason === 'secret') {
      this.button.classList.add('hinting');
      clearTimeout(this.hintTimer);
      this.hintTimer = setTimeout(() => this.button.classList.remove('hinting'), 8000);
    }
    this.dispatchEvent(new CustomEvent('assistant:say', { bubbles: true,
      detail: { text: String(text), reason: meta.reason ?? 'manual', link: meta.link ?? null }
    }));
  }

  /** Проиграть анимацию: idle | blink | wave | happy | talk */
  play(name = 'idle', duration) {
    if (!Object.hasOwn(ANIM_DURATION, name)) return;
    if (name !== 'talk') this.speaking = false;
    this.anim = name;
    this.animStart = performance.now();
    this.animUntil = this.animStart + (duration ?? ANIM_DURATION[name]);
    this.step = 0;
  }

  dismiss() {
    clearInterval(this.typeTimer);
    clearTimeout(this.hideTimer);
    this.speaking = false;
    this.caret.classList.add('hidden');
    this.bubbleLink.hidden = true;
    this.bubble.classList.remove('visible');
    if (this.anim === 'talk') this.play('idle');
  }

  /** Открывает существующий чат страницы, если задан chat-selector. */
  openChat() {
    const selector = this.getAttribute('chat-selector');
    let target = null;
    if (selector) {
      try { target = document.querySelector(selector); } catch { target = null; }
    }
    if (typeof target?.click === 'function') target.click();
    this.dispatchEvent(new CustomEvent('assistant:chat', { bubbles: true,
      detail: { selector: selector || null, opened: Boolean(target) }
    }));
    return Boolean(target);
  }

  /** Вернуть ассистента на исходное место и сбросить пасхалку. */
  resetPosition() {
    this.offsetX = 0;
    this.offsetY = 0;
    this.style.translate = '';
    this.unlocked = false;
    this.reward?.clear();
    this._setNear(null);
    try {
      document.querySelectorAll(this._keyholeSelector()).forEach(el => el.classList.remove('unlocked'));
    } catch { /* неверный селектор */ }
  }

  /* ---------- внутреннее ---------- */

  _messages() {
    try {
      const raw = this.getAttribute('messages');
      if (raw) {
        const parsed = JSON.parse(raw);
        if (Array.isArray(parsed) && parsed.length) return parsed.map(String);
      }
    } catch { /* fallback на дефолт */ }
    return DEFAULT_MESSAGES.slice();
  }

  _resize() {
    const scale = Math.max(2, Math.min(10, Number(this.getAttribute('scale')) || 6));
    const dpr = Math.min(window.devicePixelRatio || 1, 3);
    const cssSize = GRID * scale;
    this.canvas.style.width = `${cssSize}px`;
    this.canvas.style.height = `${cssSize}px`;
    this.canvas.width = Math.round(cssSize * dpr);
    this.canvas.height = Math.round(cssSize * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    this.ctx.imageSmoothingEnabled = false;
    this._scale = scale;
  }

  _bind() {
    this.button.addEventListener('click', () => {
      if (this.suppressClick) { this.suppressClick = false; return; }
      this.clickCount += 1;
      clearTimeout(this.clickResetTimer);
      this.clickResetTimer = setTimeout(() => { this.clickCount = 0; }, 1800);

      if (this.clickCount === 1) {
        this.play('happy', 1100);
      } else if (this.clickCount === 2) {
        this.say(MCP_MESSAGE, { reason: 'mcp', duration: 12000, link: MCP_LINK });
        this.dispatchEvent(new CustomEvent('assistant:mcp', { bubbles: true, detail: { message: MCP_MESSAGE, href: MCP_LINK.href } }));
      } else if (this.clickCount >= 3) {
        const secret = this.getAttribute('secret-message') || 'Нужна дверь. Прямо сейчас!';
        this.play('wave', 1400);
        this.say(secret, { reason: 'secret', duration: 7000 });
        this.clickCount = 0;
        clearTimeout(this.clickResetTimer);
      }
    });
    this.button.addEventListener('pointerdown', (e) => {
      if (e.pointerType === 'mouse' && e.button !== 0) return;
      this.drag = {
        id: e.pointerId,
        startX: e.clientX,
        startY: e.clientY,
        ox: this.offsetX,
        oy: this.offsetY,
        moved: false
      };
      this.button.setPointerCapture?.(e.pointerId);
      this.button.classList.add('dragging');
    });

    this.button.addEventListener('pointermove', (e) => {
      if (!this.drag || e.pointerId !== this.drag.id) return;
      const dx = e.clientX - this.drag.startX;
      const dy = e.clientY - this.drag.startY;
      if (!this.drag.moved && Math.hypot(dx, dy) > 6) this.drag.moved = true;
      if (!this.drag.moved) return;
      this.offsetX = this.drag.ox + dx;
      this.offsetY = this.drag.oy + dy;
      this.style.translate = `${this.offsetX}px ${this.offsetY}px`;
      this._setNear(this._findKeyhole(e.clientX, e.clientY));
    });

    const finishDrag = (e) => {
      if (!this.drag || e.pointerId !== this.drag.id) return;
      const moved = this.drag.moved;
      const keyhole = moved ? this._findKeyhole(e.clientX, e.clientY) : null;
      this.button.releasePointerCapture?.(e.pointerId);
      this.button.classList.remove('dragging');
      this.drag = null;
      this._setNear(null);
      if (moved) {
        this.suppressClick = true;
        if (keyhole) this._unlock(keyhole);
      }
    };
    this.button.addEventListener('pointerup', finishDrag);
    this.button.addEventListener('pointercancel', finishDrag);

    this.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') this.dismiss();
    });
    this.bubble.addEventListener('click', (e) => {
      if (!e.target.closest('.close')) this.dismiss();
    });
    this.shadowRoot.querySelector('.close').addEventListener('click', (e) => {
      e.stopPropagation();
      this.dismiss();
    });
  }

  _keyholeSelector() {
    return this.getAttribute('keyhole-selector') || '#secret-keyhole';
  }

  _findKeyhole(x, y) {
    const selector = this._keyholeSelector();
    const stack = document.elementsFromPoint?.(x, y) ?? [];
    for (const el of stack) {
      if (el === this || this.contains(el)) continue;
      if (el.matches?.(selector)) return el;
      const owner = el.closest?.(selector);
      if (owner) return owner;
    }
    try {
      const hole = document.querySelector(selector);
      if (!hole) return null;
      const r = hole.getBoundingClientRect();
      const cx = r.left + r.width / 2;
      const cy = r.top + r.height / 2;
      return Math.hypot(x - cx, y - cy) <= 64 ? hole : null;
    } catch {
      return null;
    }
  }

  _setNear(keyhole) {
    try {
      document.querySelectorAll(this._keyholeSelector()).forEach(el => el.classList.remove('near'));
    } catch { /* неверный селектор */ }
    keyhole?.classList.add('near');
  }

  _unlock(keyhole) {
    if (this.unlocked) return;
    this.unlocked = true;
    keyhole?.classList.add('unlocked');
    this.play('happy', 2200);
    this.say('Дверь открыта! Держи код.', { reason: 'reward', duration: 8000 });
    if (!this.reward) {
      this.reward = createRewardStore({
        storageKey: 'assistant-secret-reward',
        codePrefix: 'KEY',
        onReward: (record) => this.dispatchEvent(new CustomEvent('assistant:reward', { bubbles: true, detail: record }))
      });
    }
    const record = this.reward.issue();
    this.dispatchEvent(new CustomEvent('assistant:unlock', { bubbles: true,
      detail: { reward: record, keyhole: keyhole?.id || null }
    }));
  }

  _showBubble(text, duration, link = null) {
    clearInterval(this.typeTimer);
    clearTimeout(this.hideTimer);
    this.bubbleText.textContent = '';
    this.bubbleLink.hidden = true;
    this.bubble.classList.add('visible');
    const chars = Array.from(text);
    const finish = () => {
      this.caret.classList.add('hidden');
      if (link?.href) {
        this.bubbleLink.textContent = link.text || 'Открыть страницу';
        this.bubbleLink.href = link.href;
        this.bubbleLink.hidden = false;
      }
    };

    if (this.reduceMotion) {
      this.bubbleText.textContent = text;
      finish();
      this._hideAfter(duration);
      return;
    }

    this.caret.classList.remove('hidden');
    const speed = Math.max(26, Math.min(55, Math.round(1500 / Math.max(chars.length, 1))));
    let i = 0;
    this.typeTimer = setInterval(() => {
      i += 1;
      this.bubbleText.textContent = chars.slice(0, i).join('');
      if (i >= chars.length) {
        clearInterval(this.typeTimer);
        finish();
        this._hideAfter(Math.max(1200, duration - chars.length * speed));
      }
    }, speed);
  }

  _hideAfter(ms) {
    clearTimeout(this.hideTimer);
    this.hideTimer = setTimeout(() => this.dismiss(), ms);
  }

  _loop = (now = performance.now()) => {
    this.raf = requestAnimationFrame(this._loop);

    if (this.anim !== 'idle' && now >= this.animUntil) {
      this.anim = 'idle';
      this.animStart = now;
      this.nextBlink = now + 2200 + Math.random() * 3200;
    }
    if (this.anim === 'idle' && !this.reduceMotion && !this.speaking && now >= this.nextBlink) {
      this.play('blink');
      this.nextBlink = now + 3000 + Math.random() * 4000;
    }

    const frames = FRAMES[this.anim] ?? FRAMES.idle;
    if (this.speaking) {
      this.step = 0;
    } else {
      this.step = Math.floor((now - this.animStart) / 130) % frames.length;
    }

    let dy = 0;
    if (!this.reduceMotion && !this.speaking) {
      if (this.anim === 'idle') dy = Math.round(Math.sin(now / 420) * 2);
      if (this.anim === 'happy') dy = -Math.abs(Math.round(Math.sin((now - this.animStart) / 110) * 7));
      if (this.anim === 'wave') dy = -2;
    }

    const size = GRID * this._scale;
    this.ctx.clearRect(0, 0, size, size);
    drawAssistant(this.ctx, {
      x: 0,
      y: dy,
      pixel: this._scale,
      frame: this.anim,
      step: this.step,
      flip: false
    });
    this.shadowEl.style.setProperty('--pm-shadow-scale', this.anim === 'happy' ? '.72' : '1');
  };
}

if (!customElements.get('pixel-assistant')) customElements.define('pixel-assistant', PixelAssistant);

/** Удобный глобальный API для страницы. */
window.PixelAssistant = {
  define: () => customElements.get('pixel-assistant'),
  say(text, meta) {
    const el = document.querySelector('pixel-assistant');
    if (!el) throw new Error('На странице нет <pixel-assistant>');
    el.say(text, meta);
  },
  play(name) {
    document.querySelectorAll('pixel-assistant').forEach(el => el.play(name));
  },
  openChat() {
    const el = document.querySelector('pixel-assistant');
    if (!el) throw new Error('На странице нет <pixel-assistant>');
    return el.openChat();
  },
  reset() {
    document.querySelectorAll('pixel-assistant').forEach(el => el.resetPosition());
  },
  hint(text) {
    const el = document.querySelector('pixel-assistant');
    if (!el) throw new Error('На странице нет <pixel-assistant>');
    el.say(text || 'Нужна дверь. Прямо сейчас!', { reason: 'secret', duration: 6000 });
  },
  create({ text, position = 'bottom-left', scale = 6, chatSelector } = {}) {
    const el = document.createElement('pixel-assistant');
    el.setAttribute('position', position);
    el.setAttribute('scale', String(scale));
    if (text) el.setAttribute('messages', JSON.stringify([text]));
    if (chatSelector) el.setAttribute('chat-selector', chatSelector);
    document.body.appendChild(el);
    return el;
  }
};

export { PixelAssistant };
