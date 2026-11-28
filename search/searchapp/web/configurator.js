"use strict";

const byId = (id) => document.getElementById(id);
const briefForm = byId("brief-form");
const brief = byId("brief");
const requirementsForm = byId("requirements-form");
const selectionForm = byId("selection-form");
const shareButton = byId("share-button");
const quoteButton = byId("quote-button");
const variantList = byId("variant-list");
const fields = requirementsForm.elements;
const slots = {
  host: "Сервер", os: "Операционная система", backup: "Резервное копирование",
  access: "Лицензия доступа", support: "Техническая поддержка",
};
const statusNames = { verified: "Подтверждено", unknown: "Нужно уточнить", conflict: "Конфликт" };
const snippets = {
  host_mode: "Оборудование", host_ref: "Артикул", host_form: "Форм-фактор", rack_units: "Высота",
  architecture: "Архитектура", ram: "ОЗУ", storage: "Диски", os_family: "ОС", os_release: "Выпуск",
  os_edition: "Редакция", backup: "Копирование", backup_gb: "Объём данных", support: "Поддержка",
  access_type: "Тип доступа", access_count: "Количество доступов", rds: "Удалённый рабочий стол",
  windows_basis: "База расчёта", cpu_sockets: "Процессоры", cores_per_cpu: "Ядра", windows_vms: "Виртуальные машины",
  windows_host_role: "Роль хоста", installations: "Инсталляции", organization: "Организация",
};
const numericFields = [
  "rack_units", "installations", "backup_gb", "cpu_sockets", "cores_per_cpu", "windows_vms", "access_count",
];
const example = [
  "Стоечный сервер 1U, артикул IFS 00886, x86-64.",
  "ОЗУ от 32 ГБ, накопители от 2 ТБ.",
  "РЕД ОС 8 стандартная, 1 инсталляция. Коммерческая организация.",
].join("\n");

let variants = [];
let options = {};
let active = 0;
let current = null;
let busy = false;
let dirty = false;
let revision = 0;
let noticeTimer;

function node(tag, className, content) {
  const item = document.createElement(tag);
  if (className) item.className = className;
  if (content !== undefined) item.textContent = content;
  return item;
}

function externalLink(url, label) {
  try {
    const address = new URL(url);
    if (address.protocol === "https:" && !address.username && !address.password) {
      const link = node("a", "", label);
      link.href = address.href;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      return link;
    }
  } catch {
    // A catalog reference can have no public link.
  }
  return null;
}

function announce(message) {
  const area = byId("config-notice");
  clearTimeout(noticeTimer);
  area.textContent = message;
  if (message) noticeTimer = setTimeout(() => { area.textContent = ""; }, 6800);
}

async function post(route, body) {
  const response = await fetch("/api/configurator/" + route, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    cache: "no-store",
    body: JSON.stringify(body),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const text = typeof data.detail === "string" ? data.detail : "Проверьте значения и повторите действие.";
    throw new Error(text);
  }
  return data;
}

async function pending(form, action) {
  if (busy) return;
  busy = true;
  const start = revision;
  form.setAttribute("aria-busy", "true");
  syncActions();
  try {
    await action(() => start === revision);
  } catch (error) {
    if (start === revision) {
      announce(error instanceof TypeError ? "Нет связи с каталогом. Повторите действие." : error.message);
    }
  } finally {
    busy = false;
    form.removeAttribute("aria-busy");
    syncActions();
  }
}

function toggleFields(container, visible) {
  container.hidden = !visible;
  for (const field of container.querySelectorAll("input, select")) field.disabled = !visible;
}

function syncFields() {
  const family = fields.os_family.value;
  const details = !["none", "unspecified", "other"].includes(family);
  for (const field of requirementsForm.querySelectorAll("[data-os-detail]")) toggleFields(field, details);
  for (const option of fields.os_edition.options) {
    option.hidden = Boolean(option.dataset.os && !option.dataset.os.split(" ").includes(family));
    if (option.hidden && option.selected) fields.os_edition.value = "";
  }
  toggleFields(requirementsForm.querySelector("[data-red-os]"), family === "red_os");
  toggleFields(byId("windows-fields"), family === "windows_server");
  toggleFields(byId("existing-config"), fields.host_mode.value === "existing");
  toggleFields(byId("backup-volume"), fields.backup.checked);
}

function fillRequirements(requirements) {
  requirementsForm.reset();
  for (const [key, value] of Object.entries(requirements)) {
    if (value === null) continue;
    if (key === "ram" || key === "storage") {
      fields[key + "_gb"].value = value.gb;
      fields[key + "_operator"].value = value.operator;
    } else if (fields[key]?.type === "checkbox") {
      fields[key].checked = value;
    } else if (fields[key]) {
      fields[key].value = String(value);
    }
  }
  syncFields();
  byId("windows-fields").open = fields.os_family.value === "windows_server";
  requirementsForm.hidden = false;
}

function readRequirements() {
  const data = new FormData(requirementsForm);
  const out = {};
  for (const key of ["host_mode", "host_ref", "host_form", "architecture", "storage_kind", "os_family",
    "os_release", "os_edition", "organization", "windows_basis", "windows_host_role", "access_type"]) {
    const value = data.get(key)?.trim();
    if (value) out[key] = value;
  }
  for (const key of numericFields) {
    if (data.get(key)) out[key] = Number(data.get(key));
  }
  for (const key of ["existing_as_catalogued", "backup", "support", "review_required"]) out[key] = data.has(key);
  for (const key of ["ram", "storage"]) {
    if (data.get(key + "_gb")) {
      out[key] = { gb: Number(data.get(key + "_gb")), operator: data.get(key + "_operator") };
    }
  }
  if (data.get("rds")) out.rds = data.get("rds") === "true";
  return out;
}

function renderExtraction(result) {
  const detail = byId("extracted-evidence");
  const list = byId("extracted-snippets");
  list.replaceChildren();
  for (const [key, text] of Object.entries(result.evidence)) {
    if (snippets[key]) list.append(node("li", "", snippets[key] + " · «" + text + "»"));
  }
  for (const text of result.unresolved) list.append(node("li", "", "Уточнить · «" + text + "»"));
  detail.hidden = list.childElementCount === 0;
  detail.open = result.unresolved.length > 0;
}

function clearTransfers() {
  byId("share-result").hidden = true;
  byId("share-link").value = "";
  byId("quote-result").hidden = true;
  byId("quote-text").value = "";
  byId("open-quote").removeAttribute("href");
}

function forgetLink() {
  if (location.hash.startsWith("#share=")) history.replaceState(null, "", location.pathname + location.search);
}

function edited() {
  revision += 1;
  clearTransfers();
  forgetLink();
  if (current) {
    dirty = true;
    byId("config-status").replaceChildren(pill("unknown", "Нужно проверить изменения"));
  }
  syncActions();
}

function syncActions() {
  for (const form of [briefForm, requirementsForm, selectionForm]) {
    form.querySelector("button[type=submit]").disabled = busy;
  }
  byId("use-example").disabled = busy;
  byId("edit-manually").disabled = busy;
  for (const button of variantList.querySelectorAll("button")) button.disabled = busy;
  shareButton.disabled = busy || dirty || !current?.lines.length;
  quoteButton.hidden = !current?.quote || dirty;
  quoteButton.disabled = busy;
}

function pill(status, label = statusNames[status]) {
  const item = node("span", "cfg-pill", label);
  item.dataset.status = status;
  return item;
}

function money(amount, currency) {
  try {
    return new Intl.NumberFormat("ru-RU", { style: "currency", currency, maximumFractionDigits: 2 })
      .format(Number(amount));
  } catch {
    return amount + " " + currency;
  }
}

function subtotal(pricing) {
  return Object.entries(pricing.known_totals).map(([currency, amount]) => money(amount, currency)).join(" + ");
}

function renderVariants() {
  byId("variant-count").textContent = String(variants.length) + " из каталога";
  variantList.replaceChildren();
  variants.forEach((variant, index) => {
    const button = node("button", "cfg-variant");
    button.type = "button";
    button.setAttribute("aria-pressed", index === active ? "true" : "false");
    button.append(node("span", "", "Вариант " + (index + 1)), pill(variant.status));
    const total = subtotal(variant.pricing);
    if (total) button.append(node("span", "cfg-item-meta", total));
    button.addEventListener("click", () => checkSelection(variant.selection, index, true));
    variantList.append(button);
  });
}

function requestedSlots(requirements) {
  return {
    host: true, os: !["", "none", "unspecified"].includes(requirements.os_family || ""),
    backup: requirements.backup || requirements.backup_gb, access: requirements.access_count || requirements.rds,
    support: requirements.support,
  };
}

function renderOffers() {
  const rows = byId("selected-offers");
  const required = requestedSlots(readRequirements());
  rows.replaceChildren();
  for (const [slot, label] of Object.entries(slots)) {
    const wasSelected = current.selection[slot];
    const line = current.lines.find((item) => item.slot === slot);
    const choices = new Map((options[slot] || []).map((offer) => [offer.offer_id, offer]));
    if (line) choices.set(line.offer.offer_id, line.offer);
    if (!required[slot] && !wasSelected && !choices.size) continue;

    const row = node("div", "cfg-item");
    const title = node("div", "");
    const offer = line?.offer;
    if (offer) {
      const link = externalLink(offer.url, offer.title);
      if (link) link.className = "cfg-item-title";
      title.append(link || node("span", "cfg-item-title", offer.title));
      title.append(node("p", "cfg-item-meta", offer.sku));
      const status = line.existing ? "Ваш сервер" : !offer.available ? "Недоступно по снимку" :
        (offer.price ? money(offer.price, offer.currency) + " за единицу" : "Цена по запросу");
      const quantity = line.existing ? "" : line.quantity === null ? " · Количество уточняется" : " · " + line.quantity + " шт.";
      title.append(node("p", "cfg-item-meta", status + quantity));
      if (offer.license_type || offer.duration) {
        title.append(node("p", "cfg-item-meta", [offer.license_type, offer.duration].filter(Boolean).join(" · ")));
      }
    } else {
      title.append(node("span", "cfg-item-meta", wasSelected ? "Сверьте артикул" : "Позиция не выбрана"));
    }

    const field = node("label", "");
    field.append(node("span", "", label));
    const select = node("select", "");
    select.name = slot;
    select.add(new Option("Оставить без позиции", ""));
    for (const option of choices.values()) {
      select.add(new Option(option.sku + " · " + option.title + (option.available ? "" : " (недоступно)"),
        option.offer_id));
    }
    if (wasSelected && !choices.has(wasSelected)) select.add(new Option("Артикул " + wasSelected, wasSelected));
    select.value = wasSelected || "";
    field.append(select);
    row.append(title, field);
    rows.append(row);
  }
}

function renderChecks() {
  const header = byId("config-status");
  header.hidden = false;
  header.replaceChildren(pill(current.status));
  byId("check-intro").hidden = true;
  byId("check-body").hidden = false;
  const list = byId("check-list");
  list.replaceChildren();
  const order = { conflict: 0, unknown: 1, verified: 2 };
  for (const check of [...current.checks].sort((a, b) => order[a.status] - order[b.status])) {
    const item = node("li", "");
    item.append(pill(check.status), node("p", "", check.message));
    if (check.evidence.length) {
      const details = node("details", "");
      details.append(node("summary", "", "Основание проверки"));
      const citations = node("ul", "");
      for (const fact of check.evidence) {
        const label = fact.field + " · " + fact.value;
        const citation = node("li", "");
        citation.append(externalLink(fact.url, label) || document.createTextNode(label));
        citations.append(citation);
      }
      details.append(citations);
      item.append(details);
    }
    list.append(item);
  }
  const total = subtotal(current.pricing);
  const cost = byId("cost");
  cost.replaceChildren();
  if (total) {
    cost.append(node("p", "cfg-hint", current.pricing.pending.length ? "Известный подытог по снимку" : "Подытог по снимку"));
    cost.append(node("p", "cfg-cost-data", total));
  }
  if (current.pricing.pending.length) {
    cost.append(node("p", "cfg-hint", "Стоимость уточняется · " + current.pricing.pending.map((key) => slots[key]).join(", ")));
  }
  syncActions();
}

function showResult() {
  dirty = false;
  clearTransfers();
  byId("result-panel").hidden = false;
  renderVariants();
  renderOffers();
  renderChecks();
}

async function checkSelection(selection, index, focusVariant = false) {
  if (!requirementsForm.reportValidity()) return;
  await pending(selectionForm, async (isCurrent) => {
    const result = await post("validate", { requirements: readRequirements(), selection });
    if (!isCurrent()) return;
    active = index;
    current = result.variant;
    variants[active] = current;
    forgetLink();
    showResult();
    if (focusVariant) {
      // The button was replaced in place. Restore focus after pending releases it.
      requestAnimationFrame(() => variantList.children[active]?.focus({ preventScroll: true }));
    }
    announce(statusNames[current.status]);
  });
}

brief.addEventListener("input", () => {
  edited();
  if (!byId("extracted-evidence").hidden) {
    byId("extracted-evidence").hidden = true;
    announce("Разберите изменённый текст, чтобы обновить поля.");
  }
});
byId("use-example").addEventListener("click", () => {
  brief.value = example;
  brief.dispatchEvent(new Event("input"));
  brief.focus();
});
byId("edit-manually").addEventListener("click", () => {
  if (requirementsForm.hidden) fillRequirements({});
  byId("requirements-heading").focus();
});
briefForm.addEventListener("submit", (event) => {
  event.preventDefault();
  pending(briefForm, async (isCurrent) => {
    const response = await post("extract", { text: brief.value });
    if (!isCurrent()) return;
    edited();
    fillRequirements(response.requirements);
    renderExtraction(response);
    byId("requirements-heading").focus();
    announce("Проверьте распознанные значения.");
  });
});
requirementsForm.addEventListener("input", () => {
  syncFields();
  edited();
});
requirementsForm.addEventListener("submit", (event) => {
  event.preventDefault();
  pending(requirementsForm, async (isCurrent) => {
    const response = await post("variants", { requirements: readRequirements() });
    if (!isCurrent()) return;
    ({ variants, options } = response);
    active = 0;
    current = variants[0];
    forgetLink();
    showResult();
    byId("result-heading").focus();
    announce(statusNames[current.status]);
  });
});
selectionForm.addEventListener("input", edited);
selectionForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const selection = Object.fromEntries([...new FormData(selectionForm)].filter(([, value]) => value));
  checkSelection(selection, active);
});

shareButton.addEventListener("click", () => {
  if (location.protocol !== "https:") {
    announce("Для ссылки откройте конфигуратор по HTTPS.");
    return;
  }
  pending(shareButton, async (isCurrent) => {
    const result = await post("share", { requirements: readRequirements(), selection: current.selection });
    if (!isCurrent()) return;
    const link = new URL(result.path, location.origin);
    if (link.origin !== location.origin || link.pathname !== "/configure") throw new Error("Ссылка недоступна.");
    byId("share-link").value = link.href;
    byId("share-result").hidden = false;
    byId("share-link").focus();
    announce("Ссылка подготовлена.");
  });
});

function quoteText(variant) {
  const text = ["Черновик запроса КП", "Статус комплекта · " + statusNames[variant.status], ""];
  for (const { slot, offer, quantity, existing } of variant.lines) {
    const count = existing ? "имеется" : quantity === null ? "количество уточняется" : quantity + " шт.";
    text.push(slots[slot] + " · " + offer.title + " · " + offer.sku + " · " + count);
    if (offer.url) text.push(offer.url);
  }
  const known = subtotal(variant.pricing);
  if (known) text.push("", "Известный подытог по снимку · " + known);
  const open = variant.checks.filter((check) => check.status === "unknown");
  if (open.length) text.push("", "Нужно уточнить", ...open.map((check) => "• " + check.message));
  const sources = new Set();
  for (const check of variant.checks) {
    for (const fact of check.evidence) {
      if (fact.url && fact.source !== "catalog") sources.add(fact.url);
    }
  }
  if (sources.size) text.push("", "Источники проверок", ...sources);
  return text.join("\n");
}

quoteButton.addEventListener("click", () => {
  if (!current?.quote || dirty) return;
  pending(quoteButton, async (isCurrent) => {
    const result = await post("validate", { requirements: readRequirements(), selection: current.selection });
    if (!isCurrent()) return;
    current = result.variant;
    variants[active] = current;
    showResult();
    const link = externalLink(current.quote?.url, "");
    if (!link) {
      announce("Состав изменился. Проверьте позиции и открытые вопросы.");
      return;
    }
    byId("quote-text").value = quoteText(current);
    byId("open-quote").href = link.href;
    byId("quote-result").hidden = false;
    byId("quote-text").focus();
    announce("Черновик КП готов.");
  });
});

async function copyFrom(id) {
  const field = byId(id);
  try {
    await navigator.clipboard.writeText(field.value);
    announce("Скопировано.");
  } catch {
    field.focus();
    field.select();
    announce("Скопируйте выделенный текст.");
  }
}
byId("copy-link").addEventListener("click", () => copyFrom("share-link"));
byId("copy-quote").addEventListener("click", () => copyFrom("quote-text"));

const shareToken = new URLSearchParams(location.hash.slice(1)).get("share");
if (shareToken) {
  pending(requirementsForm, async (isCurrent) => {
    const response = await post("resolve", { token: shareToken });
    if (!isCurrent()) return;
    fillRequirements(response.requirements);
    ({ options, variant: current } = response);
    variants = [current];
    showResult();
    byId("result-heading").focus();
    announce("Комплект заново проверен по текущему каталогу.");
  });
}

const voiceApi = globalThis.SoftlineVoice;
const briefVoice = byId("brief-voice");
if (voiceApi?.supported() && briefVoice) {
  const recorder = new voiceApi.Recorder();
  const voiceCancel = byId("brief-voice-cancel");
  const voiceStatus = byId("brief-voice-status");
  const errors = {
    "not-allowed": "Доступ к микрофону запрещён. Разрешите его или введите ТЗ вручную.",
    "audio-capture": "Микрофон недоступен. Проверьте подключение или введите ТЗ вручную.",
    "no-speech": "Речь не распознана. Повторите попытку.",
    aborted: "Запись остановлена без распознавания.",
    service: "Сервис распознавания недоступен. Введите ТЗ вручную.",
    "too-large": "Запись слишком большая. Повторите короче.",
    unsupported: "Голосовой ввод недоступен в этом браузере.",
    recording: "Не удалось записать речь. Повторите попытку.",
  };
  const labels = {
    idle: "Голосовой ввод ТЗ",
    recording: "Остановить запись",
    transcribing: "Распознаём речь",
    confirm: "Подтвердить распознанное ТЗ",
  };
  let phase = "idle";
  let generation = 0;
  let previousText = "";
  briefVoice.hidden = false;

  function setPhase(next, message) {
    phase = next;
    briefVoice.dataset.phase = next;
    briefVoice.disabled = next === "transcribing";
    briefVoice.setAttribute("aria-pressed", String(next === "recording" || next === "transcribing"));
    briefVoice.setAttribute("aria-busy", String(next === "transcribing"));
    briefVoice.setAttribute("aria-label", labels[next]);
    briefVoice.title = labels[next];
    voiceCancel.hidden = next !== "confirm";
    if (message) voiceStatus.textContent = message;
  }

  function setLevel(level) {
    briefVoice.style.setProperty("--voice-level", level.toFixed(2));
  }

  function reset() {
    generation += 1;
    recorder.cancel();
    briefVoice.style.removeProperty("--voice-level");
    setPhase("idle");
    voiceStatus.textContent = "";
  }

  function cancelVoice() {
    const wasConfirm = phase === "confirm";
    reset();
    if (wasConfirm) {
      brief.value = previousText;
      brief.dispatchEvent(new Event("input", { bubbles: true }));
    }
    brief.focus();
  }

  async function recognize(blob, mine) {
    setPhase("transcribing", "Распознаём речь…");
    try {
      const text = await voiceApi.transcribe(blob);
      if (mine !== generation) return;
      const start = Number.isInteger(brief.selectionStart) ? brief.selectionStart : brief.value.length;
      const end = Number.isInteger(brief.selectionEnd) ? brief.selectionEnd : start;
      const room = brief.maxLength - (brief.value.length - Math.max(0, end - start));
      const insert = text.slice(0, Math.max(0, room));
      if (typeof brief.setRangeText === "function") brief.setRangeText(insert, start, end, "end");
      else brief.value = (brief.value.slice(0, start) + insert + brief.value.slice(end)).slice(0, brief.maxLength);
      brief.dispatchEvent(new Event("input", { bubbles: true }));
      setPhase("confirm", "Распознано: " + insert + ". Проверьте ТЗ в поле и нажмите галочку.");
      brief.focus();
    } catch (error) {
      if (mine !== generation) return;
      reset();
      voiceStatus.textContent = errors[error?.code] || errors.recording;
    }
  }

  async function begin() {
    const mine = ++generation;
    previousText = brief.value;
    setLevel(0);
    setPhase("recording", "Запись началась. Назовите требования и нажмите кнопку ещё раз.");
    try {
      const blob = await recorder.start({ maxMs: 20000, onLevel: setLevel });
      if (mine === generation) await recognize(blob, mine);
    } catch (error) {
      if (mine !== generation) return;
      reset();
      voiceStatus.textContent = errors[error?.code] || errors.recording;
    }
  }

  briefVoice.addEventListener("click", () => {
    if (phase === "idle") void begin();
    else if (phase === "recording") recorder.stop();
    else if (phase === "confirm") {
      reset();
      voiceStatus.textContent = "Текст добавлен в ТЗ. Проверьте его перед разбором.";
      brief.focus();
    }
  });
  voiceCancel.addEventListener("click", cancelVoice);
  brief.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && phase !== "idle") {
      event.preventDefault();
      cancelVoice();
    }
  });
}
