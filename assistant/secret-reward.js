// One-time promo code store backed by localStorage.
// No DOM access; only localStorage via globalThis.

const ALPHABET = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789';

function randomCode(prefix) {
  let suffix = '';
  const cryptoObj = globalThis.crypto;
  if (cryptoObj && typeof cryptoObj.getRandomValues === 'function') {
    const bytes = new Uint8Array(4);
    cryptoObj.getRandomValues(bytes);
    for (let i = 0; i < 4; i += 1) {
      suffix += ALPHABET[bytes[i] % ALPHABET.length];
    }
  } else {
    for (let i = 0; i < 4; i += 1) {
      suffix += ALPHABET[Math.floor(Math.random() * ALPHABET.length)];
    }
  }
  return `${prefix}-${suffix}`;
}

export function createRewardStore({
  storageKey = 'assistant-reward',
  codePrefix = 'KEY',
  onReward = () => {},
  maxAgeMs = 86400000
} = {}) {
  function readRaw() {
    try {
      const raw = globalThis.localStorage.getItem(storageKey);
      if (raw == null) return null;
      return raw;
    } catch (err) {
      return null;
    }
  }

  function writeRaw(record) {
    try {
      globalThis.localStorage.setItem(storageKey, JSON.stringify(record));
    } catch (err) {
      // Storage unavailable (quota, privacy mode); record still returned.
    }
  }

  function get() {
    const raw = readRaw();
    if (raw == null) return null;
    let parsed;
    try {
      parsed = JSON.parse(raw);
    } catch (err) {
      return null;
    }
    if (parsed == null || typeof parsed !== 'object' || Array.isArray(parsed)) {
      return null;
    }
    if (typeof parsed.code !== 'string' || parsed.code.length === 0) {
      return null;
    }
    if (typeof parsed.issuedAt !== 'number' || !Number.isFinite(parsed.issuedAt)) {
      return null;
    }
    if (typeof parsed.used !== 'boolean') {
      return null;
    }
    return parsed;
  }

  function isActive() {
    const record = get();
    if (!record) return false;
    if (record.used !== false) return false;
    const now = Date.now();
    if (now - record.issuedAt >= maxAgeMs) return false;
    return true;
  }

  function issue() {
    if (isActive()) {
      return get();
    }
    const record = {
      code: randomCode(codePrefix),
      issuedAt: Date.now(),
      used: false
    };
    writeRaw(record);
    try {
      onReward(record);
    } catch (err) {
      // A broken callback must not break issuing.
    }
    return record;
  }

  function markUsed() {
    const record = get();
    if (!record) return false;
    record.used = true;
    writeRaw(record);
    return true;
  }

  function clear() {
    try {
      globalThis.localStorage.removeItem(storageKey);
    } catch (err) {
      // Ignore storage errors.
    }
  }

  return { issue, get, markUsed, clear, isActive };
}