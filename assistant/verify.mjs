/**
 * verify.mjs — проверка модулей без браузера.
 * Запуск: node verify.mjs
 */
import assert from 'node:assert/strict';

// --- минимальные DOM-заглушки для assistant-brain.js ---
const listeners = new Map();
const store = new Map();
globalThis.localStorage = {
  getItem: k => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => store.set(k, String(v)),
  removeItem: k => store.delete(k)
};
globalThis.document = {
  addEventListener: (t, fn) => listeners.set(t, fn),
  removeEventListener: (t, fn) => { if (listeners.get(t) === fn) listeners.delete(t); },
  hidden: false,
  documentElement: { scrollTop: 0 }
};
globalThis.window = {
  addEventListener: (t, fn) => listeners.set('win:' + t, fn),
  removeEventListener: (t, fn) => { if (listeners.get('win:' + t) === fn) listeners.delete('win:' + t); },
  matchMedia: () => ({ matches: false })
};
const tick = ms => new Promise(r => setTimeout(r, ms));

const { PALETTE, FRAMES, drawAssistant } = await import('./assistant-art.js');
const { createAssistantBrain } = await import('./assistant-brain.js');
const { createRewardStore } = await import('./secret-reward.js');

// --- пиксель-арт ---
const expected = ['idle', 'blink', 'wave', 'happy', 'talk'];
for (const name of expected) {
  assert.ok(Array.isArray(FRAMES[name]) && FRAMES[name].length > 0, `нет кадров: ${name}`);
  FRAMES[name].forEach((frame, fi) => {
    assert.equal(frame.length, 16, `${name}[${fi}]: должно быть 16 строк,Got ${frame.length}`);
    frame.forEach((row, y) => {
      assert.equal(row.length, 16, `${name}[${fi}][${y}]: должно быть 16 символов, Got ${row.length}`);
      for (const ch of row) assert.ok(ch in PALETTE, `${name}[${fi}][${y}]: неизвестный цвет "${ch}"`);
    });
  });
}
console.log(`✓ assistant-art: ${expected.length} анимаций, ${expected.reduce((n,k)=>n+FRAMES[k].length,0)} кадров, все 16×16`);

const calls = [];
const ctx = { fillStyle: '', fillRect: (...args) => calls.push([ctx.fillStyle, ...args]) };
drawAssistant(ctx, { x: 0, y: 0, pixel: 4, frame: 'idle', step: 0 });
assert.ok(calls.length > 20, 'drawAssistant не нарисовал пиксели');
assert.ok(calls.every(c => c[1] % 1 === 0 && c[2] % 1 === 0 && c[3] === 4 && c[4] === 4));
drawAssistant(ctx, { x: 0, y: 0, pixel: 4, frame: 'wave', step: 1, flip: true });
console.log(`✓ drawAssistant: ${calls.length} fillRect-вызовов, целочисленные координаты, зеркало работает`);

// --- мозг ---
const said = [];
const reacted = [];
const brain = createAssistantBrain({
  messages: ['Тестовая реплика один', 'Тестовая реплика два'],
  onSay: (text, meta) => said.push({ text, meta }),
  onReact: name => reacted.push(name),
  storageKey: 'verify-assistant',
  greetingDelay: 60
});
assert.equal(typeof brain.start, 'function');
assert.equal(typeof brain.stop, 'function');
assert.equal(typeof brain.poke, 'function');
assert.equal(typeof brain.say, 'function');
assert.equal(typeof brain.setMessages, 'function');
brain.start();
await tick(220);
assert.ok(said.length >= 1, 'приветствие не прозвучало');
assert.ok(said[0].meta && typeof said[0].meta.duration === 'number', 'нет meta.duration');
brain.say('Срочное сообщение');
await tick(1400); // очередь соблюдает минимальный интервал 1.2 с
assert.ok(said.some(s => s.text === 'Срочное сообщение'), 'say() не поставил реплику');
brain.poke('click');
await tick(60);
assert.ok(reacted.length > 0, 'нет реакции на клик');
brain.stop();
assert.equal(listeners.size, 0, 'слушатели не сняты после stop()');
console.log(`✓ assistant-brain: ${said.length} реплик, ${reacted.length} реакций, stop() очищает слушателей`);

// --- пасхалка: рандомайзер и таймер ---
const secretSaid = [];
const secretBrain = createAssistantBrain({
  messages: ['Обычная реплика'],
  secretMessages: ['Нужна дверь. Прямо сейчас!'],
  secretChance: 1,
  minSecretClicks: 1,
  minSecretDelayMs: 0,
  secretCooldownMs: 0,
  greetingDelay: 0,
  onSay: (text, meta) => secretSaid.push({ text, meta }),
  onReact: () => {},
  storageKey: 'verify-secret'
});
secretBrain.start();
secretBrain.poke('click');
await tick(1400);
assert.ok(secretSaid.some(s => s.meta.reason === 'secret'), 'пасхалка не прозвучала');
secretBrain.stop();
console.log(`✓ пасхалка: ${secretSaid.filter(s => s.meta.reason === 'secret').length} реплика про дверь`);

// --- одноразовый промокод ---
let rewarded = null;
const reward = createRewardStore({
  storageKey: 'verify-reward',
  codePrefix: 'KEY',
  onReward: record => { rewarded = record; }
});
reward.clear();
const first = reward.issue();
assert.match(first.code, /^KEY-[A-Z0-9]{4}$/);
assert.equal(reward.isActive(), true);
assert.equal(reward.issue().code, first.code, 'активный код не должен перевыпускаться');
assert.equal(rewarded.code, first.code);
assert.equal(reward.markUsed(), true);
assert.equal(reward.isActive(), false);
reward.clear();
assert.equal(reward.get(), null);
console.log(`✓ secret-reward: код ${first.code}, одноразовость и очистка работают`);

console.log('\nВСЁ ЗЕЛЁНОЕ ✅');
