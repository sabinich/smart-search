// assistant-brain.js
// Speech queue and context triggers for a pixel assistant.
// No dependencies. ES2020+. No DOM access to assistant elements.

const DEFAULT_MESSAGES = [
  'Привет! Я твой пиксельный помощник.',
  'Я всегда рядом, если что.',
  'Можно кликнуть по мне, я не против.',
  'Интересно, что мы сегодня сделаем?',
  'Я умею ждать. Правда, скучновато.',
  'Ты знал, что пиксели тоже мечтают?',
  'Не забывай иногда отдыхать.',
  'Я тут просто стою и радуюсь.',
  'Что-нибудь случилось? Я слушаю.',
  'Иногда полезно просто помолчать вместе.',
  'Прокрути страницу, вдруг там что-то интересное.',
  'Я слежу за порядком. Ну, пытаюсь.'
];

const RETURN_MESSAGES = [
  'С возвращением! Я тебя ждал.',
  'О, ты снова здесь. Отлично!',
  'Рад видеть тебя снова.',
  'Ты вернулся! Я как раз скучал.'
];

const MIN_GAP = 1200;
const MAX_QUEUE = 3;
const HOVER_COOLDOWN = 40000;
const RECENT_LIMIT = 3;
const IDLE_MIN = 50000;
const IDLE_SPREAD = 30000;

function pickRandom(list) {
  return list[Math.floor(Math.random() * list.length)];
}

function durationFor(text) {
  const length = String(text == null ? '' : text).length;
  return Math.max(2000, Math.min(8000, 1800 + length * 55));
}

function greetingByTime(date) {
  const hour = date.getHours();
  if (hour < 5) return 'Доброй ночи! Не сиди слишком долго.';
  if (hour < 12) return 'Доброе утро! Начнём день бодро.';
  if (hour < 18) return 'Добрый день! Как продвигаются дела?';
  return 'Добрый вечер! Самое время немного отдохнуть.';
}

function readVisit(key) {
  try {
    if (typeof localStorage === 'undefined') return null;
    const raw = localStorage.getItem(key);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === 'object' ? parsed : null;
  } catch (error) {
    return null;
  }
}

function writeVisit(key, value) {
  try {
    if (typeof localStorage === 'undefined') return;
    localStorage.setItem(key, JSON.stringify(value));
  } catch (error) {
    // private mode or quota exceeded, ignore
  }
}

export function createAssistantBrain({
  messages = [],
  onSay = () => {},
  onReact = () => {},
  storageKey = 'pixel-assistant',
  greetingDelay = 900,
  greetingMessages = [],
  secretMessages = ['Нужна дверь. Прямо сейчас!'],
  secretChance = 0.18,
  minSecretClicks = 2,
  minSecretDelayMs = 12000,
  secretCooldownMs = 60000
} = {}) {
  let pool = normalize(messages);
  let customPool = hasCustom(messages);
  let started = false;
  let spokenCount = 0;
  let lastSpoken = null;
  let lastSpokenAt = 0;
  const queue = [];
  let recent = [];
  let greetingTimer = null;
  let idleTimer = null;
  let drainTimer = null;
  let secretTimer = null;
  let startedAt = 0;
  let clickCount = 0;
  let lastSecretAt = 0;
  let lastHoverAt = 0;
  let firstScrollSeen = false;
  let wasHidden = false;
  let bound = false;

  function hasCustom(next) {
    return Array.isArray(next) && next.some((item) => typeof item === 'string' && item.trim().length > 0);
  }

  function normalize(next) {
    const list = hasCustom(next)
      ? next.filter((item) => typeof item === 'string' && item.trim().length > 0).map((item) => item.trim())
      : [];
    return list.length ? list : DEFAULT_MESSAGES.slice();
  }

  function nowMs() {
    return Date.now();
  }

  function isVisible() {
    if (typeof document === 'undefined') return true;
    return document.visibilityState !== 'hidden';
  }

  function remember(text) {
    recent.push(text);
    while (recent.length > RECENT_LIMIT) recent.shift();
  }

  function chooseMessage() {
    const fresh = pool.filter((item) => item !== lastSpoken && recent.indexOf(item) === -1);
    if (fresh.length) return pickRandom(fresh);
    const notLast = pool.filter((item) => item !== lastSpoken);
    if (notLast.length) return pickRandom(notLast);
    return pickRandom(pool);
  }

  function scheduleDrain() {
    if (drainTimer !== null) return;
    if (!queue.length) return;
    const wait = Math.max(0, MIN_GAP - (nowMs() - lastSpokenAt));
    drainTimer = setTimeout(drain, wait);
  }

  function drain() {
    drainTimer = null;
    while (queue.length && queue[0].text === lastSpoken) {
      queue.shift();
    }
    if (!queue.length) return;
    const item = queue.shift();
    lastSpoken = item.text;
    lastSpokenAt = nowMs();
    remember(item.text);
    spokenCount += 1;
    try {
      onSay(item.text, { duration: item.meta.duration, reason: item.meta.reason });
    } catch (error) {
      // listener errors must not break the queue
    }
    if (queue.length) scheduleDrain();
  }

  function enqueue(text, reason, priority) {
    const clean = typeof text === 'string' ? text.trim() : '';
    if (!clean) return;
    const item = { text: clean, meta: { duration: durationFor(clean), reason: reason } };
    if (priority) {
      queue.unshift(item);
      while (queue.length > MAX_QUEUE) queue.pop();
    } else {
      if (queue.length >= MAX_QUEUE) return;
      queue.push(item);
    }
    scheduleDrain();
  }

  function react(name) {
    try {
      onReact(name);
    } catch (error) {
      // ignore listener errors
    }
  }

  function greet() {
    greetingTimer = null;
    if (!started) return;
    const visit = readVisit(storageKey);
    const returning = Boolean(visit);
    const greetings = Array.isArray(greetingMessages)
      ? greetingMessages.filter((item) => typeof item === 'string' && item.trim())
      : [];
    const text = returning
      ? (customPool ? chooseMessage() : pickRandom(RETURN_MESSAGES))
      : (greetings.length ? pickRandom(greetings) : greetingByTime(new Date()));
    enqueue(text, returning ? 'return' : 'greeting', true);
    const visits = visit && typeof visit.visits === 'number' && isFinite(visit.visits) ? visit.visits : 0;
    writeVisit(storageKey, { visits: visits + 1, lastVisit: nowMs() });
  }

  function scheduleIdle() {
    if (idleTimer !== null) clearTimeout(idleTimer);
    const delay = IDLE_MIN + Math.floor(Math.random() * (IDLE_SPREAD + 1));
    idleTimer = setTimeout(() => {
      idleTimer = null;
      if (!started) return;
      if (isVisible()) enqueue(chooseMessage(), 'idle', false);
      scheduleIdle();
    }, delay);
  }

  function trySecret() {
    const stamp = nowMs();
    if (started && stamp - startedAt < minSecretDelayMs) return;
    if (clickCount < minSecretClicks) return;
    if (stamp - lastSecretAt < secretCooldownMs) return;
    if (Math.random() >= secretChance) return;
    const pool = Array.isArray(secretMessages)
      ? secretMessages.filter((item) => typeof item === 'string' && item.trim())
      : [];
    if (!pool.length) return;
    lastSecretAt = stamp;
    clickCount = 0;
    say(pickRandom(pool), { reason: 'secret', duration: 5000 });
    react('wave');
  }

  function scheduleSecret() {
    if (secretTimer !== null) return;
    secretTimer = setInterval(() => {
      trySecret();
    }, 7000);
  }

  function handleScroll() {
    if (firstScrollSeen) return;
    firstScrollSeen = true;
    if (typeof window !== 'undefined' && window.removeEventListener) {
      window.removeEventListener('scroll', handleScroll);
    }
    enqueue(chooseMessage(), 'scroll', false);
  }

  function handleVisibility() {
    if (typeof document === 'undefined') return;
    if (document.visibilityState === 'hidden') {
      wasHidden = true;
      return;
    }
    if (wasHidden) {
      wasHidden = false;
      enqueue(chooseMessage(), 'return', true);
    }
  }

  function bind() {
    if (bound) return;
    if (typeof window !== 'undefined' && window.addEventListener) {
      window.addEventListener('scroll', handleScroll, { passive: true });
    }
    if (typeof document !== 'undefined' && document.addEventListener) {
      document.addEventListener('visibilitychange', handleVisibility);
    }
    bound = true;
  }

  function unbind() {
    if (typeof window !== 'undefined' && window.removeEventListener) {
      window.removeEventListener('scroll', handleScroll);
    }
    if (typeof document !== 'undefined' && document.removeEventListener) {
      document.removeEventListener('visibilitychange', handleVisibility);
    }
    bound = false;
  }

  function start() {
    if (started) return;
    started = true;
    startedAt = nowMs();
    clickCount = 0;
    bind();
    const numericDelay = Number(greetingDelay);
    const delay = isFinite(numericDelay) ? Math.max(0, numericDelay) : 900;
    greetingTimer = setTimeout(greet, delay);
    scheduleIdle();
    scheduleSecret();
  }

  function stop() {
    started = false;
    if (greetingTimer !== null) {
      clearTimeout(greetingTimer);
      greetingTimer = null;
    }
    if (idleTimer !== null) {
      clearTimeout(idleTimer);
      idleTimer = null;
    }
    if (drainTimer !== null) {
      clearTimeout(drainTimer);
      drainTimer = null;
    }
    if (secretTimer !== null) {
      clearInterval(secretTimer);
      secretTimer = null;
    }
    unbind();
  }

  function poke(type) {
    if (type === 'click') {
      react('happy');
      clickCount += 1;
      enqueue(chooseMessage(), 'click', true);
      trySecret();
      return;
    }
    if (type === 'hover') {
      const stamp = nowMs();
      if (stamp - lastHoverAt < HOVER_COOLDOWN) return;
      lastHoverAt = stamp;
      react('wave');
      enqueue(chooseMessage(), 'hover', true);
      return;
    }
    if (type === 'talk') {
      react('talk');
      return;
    }
    if (type === 'happy') {
      react('happy');
    }
  }

  function say(text, meta = {}) {
    const clean = typeof text === 'string' ? text.trim() : '';
    if (!clean) return;
    const reason = typeof meta.reason === 'string' && meta.reason ? meta.reason : 'manual';
    const duration = typeof meta.duration === 'number' && isFinite(meta.duration)
      ? meta.duration
      : durationFor(clean);
    queue.unshift({ text: clean, meta: { duration: duration, reason: reason } });
    while (queue.length > MAX_QUEUE) queue.pop();
    scheduleDrain();
  }

  function setMessages(next) {
    pool = normalize(next);
    customPool = hasCustom(next);
    recent = recent.filter((item) => pool.indexOf(item) !== -1);
    if (lastSpoken !== null && pool.indexOf(lastSpoken) === -1) lastSpoken = null;
  }

  return {
    start,
    stop,
    poke,
    say,
    setMessages,
    get state() {
      return { started: started, spokenCount: spokenCount, queueLength: queue.length };
    }
  };
}
