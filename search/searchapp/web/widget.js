(() => {
  "use strict";

  const script = document.currentScript;
  const targetSelector = script?.dataset.target || "#search";
  let mount;
  let api;
  try {
    mount = document.querySelector(targetSelector);
    api = new URL(script?.dataset.api || "/api/v1", document.baseURI);
  } catch {
    return;
  }
  if (!mount || !script?.src || !["http:", "https:"].includes(api.protocol)) return;
  const endpoint = (path) => new URL(api.pathname.replace(/\/+$/, "") + "/" + path, api.origin);
  const assistantSelector = script.dataset.assistantTarget;
  const storefront = script.dataset.storefront === "true";

  const filterSpecs = [
    ["kind", "Раздел каталога", [["hardware", "Оборудование"], ["software", "Программное обеспечение"]]],
    ["vendor", "Вендор"],
    ["category_id", "Категория и её подкатегории"],
    ["edition", "Редакция"],
    ["organization_type", "Тип организации"],
    ["license_type", "Тип лицензии"],
    ["platform", "Платформа"],
    ["duration", "Срок лицензии"],
    ["available", "Наличие", [["true", "В наличии"], ["false", "Нет в наличии"]]],
    ["min_price", "Цена от"],
    ["max_price", "Цена до"],
  ];
  const scalarFilters = new Set(["kind", "available", "min_price", "max_price"]);
  const variantFacets = [
    ["edition", "Редакция"], ["duration", "Срок лицензии"], ["organization_type", "Тип организации"],
    ["license_type", "Тип лицензии"], ["platform", "Платформа"],
  ];
  const variantPageSize = 8;
  const searchPageSize = 10;
  const topFourSize = 4;
  const answerLimit = 160;
  const discoveryCategoryLimit = 6;
  const numberLabel = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
  const imageOrigin = "https://img.softline.com";
  const productOrigin = "https://store.softline.ru";
  const groups = [
    ["primary", "Подходящие предложения"],
    ["alternatives", "Альтернативы"],
    ["complements", "Дополнения"],
    ["bought_together", "Покупали вместе"],
    ["suggestions", "Подсказки к запросу"],
  ];
  const taskQueries = [
    ["hardware", "Серверы", "servers"],
    ["software", "Антивирус для организации", "antivirus"],
    ["software", "Резервное копирование", "backup"],
    ["hardware", "Ноутбуки", "laptops"],
    ["hardware", "Коммутаторы", "switches"],
    ["software", "Astra Linux", "astra-linux"],
  ];
  const storefrontTaskLabels = { antivirus: "Антивирус", backup: "Резервные копии" };
  const kindLabels = { hardware: "Оборудование", software: "ПО" };
  const discoveryLabels = { popular: "Популярные товары", catalog: "Из каталога", personalized: "Подборка для вас" };
  const statuses = {
    ok: "Результаты поиска",
    no_match: "Подходящих предложений не найдено",
    clarify: "Уточните запрос",
    navigation: "Найдена страница каталога",
  };
  const assistStatuses = {
    refined: "Помощник уточнил поиск.",
    clarify: "Помощник предложил уточнить запрос.",
    no_match: "После уточнения подходящих предложений не найдено.",
    unchanged: "Помощник оставил результаты без изменений.",
    unavailable: "Помощник сейчас недоступен.",
    busy: "Помощник сейчас занят. Попробуйте позже.",
  };
  const availabilityLabels = {
    true: "В наличии",
    false: "Нет в наличии",
    available: "В наличии",
    in_stock: "В наличии",
    unavailable: "Нет в наличии",
    out_of_stock: "Нет в наличии",
    on_request: "Под заказ",
    preorder: "Предзаказ",
    unknown: "Наличие не указано",
  };
  const reasonLabels = {
    ambiguous: "Запрос допускает несколько толкований.",
    ambiguous_query: "Запрос допускает несколько толкований.",
    ambiguous_sku: "Уточните артикул товара.",
    too_short: "Введите название, артикул или описание задачи.",
    conflicting_constraints: "Сейчас в каталоге нет предложений с таким сочетанием условий.",
    filters_excluded_all: "Сейчас в каталоге нет предложений с таким сочетанием условий.",
    no_named_offer: "В каталоге нет предложений с таким названием.",
    no_eligible_offers: "Сейчас в каталоге нет предложений с таким сочетанием условий.",
    out_of_stock: "Подходящие предложения сейчас недоступны.",
    unsupported_requirement: "Каталог не может подтвердить все условия запроса.",
    low_confidence: "Для точного поиска используйте название товара или уточните условия.",
  };

  function node(tag, className, value) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (value !== undefined) element.textContent = value;
    return element;
  }

  function button(label, className, type = "button") {
    const element = node("button", className, label);
    element.type = type;
    return element;
  }

  function safeUrl(value, trustedOrigin) {
    if (typeof value !== "string" || !value.trim()) return null;
    try {
      const url = trustedOrigin ? new URL(value.trim()) : new URL(value.trim(), api.origin + "/");
      if (url.username || url.password) return null;
      if (trustedOrigin) return url.protocol === "https:" && url.origin === trustedOrigin ? url.href : null;
      if (url.protocol === "https:" || (url.protocol === "http:" && url.origin === api.origin)) return url.href;
    } catch {
      // An invalid catalog URL leaves the offer readable.
    }
    return null;
  }

  function uuid() {
    if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID();
    const bytes = globalThis.crypto.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
    return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join("-");
  }

  let sessionId;
  try {
    const stored = sessionStorage.getItem("slw-session-id");
    sessionId = isSearchId(stored) ? stored : uuid();
    sessionStorage.setItem("slw-session-id", sessionId);
  } catch {
    sessionId = uuid();
  }

  function isSearchId(value) {
    return typeof value === "string" && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(value);
  }

  async function reportEvent(searchId, offerId, eventType, group, position) {
    if (!searchId || offerId === undefined || offerId === null || offerId === "") return false;
    const selection = { search_id: searchId, result_group: group, position, offer_id: offerId, event_type: eventType };
    if (eventType === "click" || eventType === "quote") {
      markEngaged(searchId);
      host.dispatchEvent(new CustomEvent("softline:selection", {
        bubbles: true, composed: true, detail: { ...selection },
      }));
    }
    try {
      const response = await fetch(endpoint("events"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ event_id: uuid(), ...selection }),
        credentials: "same-origin",
        keepalive: true,
      });
      return response.ok;
    } catch {
      return false;
    }
  }

  function markEngaged(searchId) {
    if (searchId && exitTracking?.searchId === searchId) exitTracking.engaged = true;
  }

  function sendExitBeacon() {
    const tracking = exitTracking;
    if (!tracking || tracking.sent) return;
    tracking.sent = true;
    const dwellMs = Math.max(0, Math.min(3600000, Math.round(Date.now() - tracking.startedAt)));
    const payload = JSON.stringify({
      exit_id: uuid(), session_id: sessionId, search_id: tracking.searchId,
      dwell_ms: dwellMs, engaged: tracking.engaged,
    });
    try {
      if (navigator.sendBeacon) {
        const blob = new Blob([payload], { type: "application/json" });
        if (navigator.sendBeacon(endpoint("analytics/exits"), blob)) return;
      }
      fetch(endpoint("analytics/exits"), {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: payload, credentials: "same-origin", keepalive: true,
      }).catch(() => {});
    } catch {
      // Exit tracking is best-effort; search and event reporting stay unaffected.
    }
  }

  function priceLabel(offer) {
    const raw = offer.price;
    if ((typeof raw !== "number" && (typeof raw !== "string" || !raw.trim())) || !Number.isFinite(Number(raw))) {
      return "Цена не указана";
    }
    const price = Number(raw);
    const currency = typeof offer.currency === "string" ? offer.currency.trim() : "";
    if (/^[a-z]{3}$/i.test(currency)) {
      return new Intl.NumberFormat("ru-RU", { style: "currency", currency, maximumFractionDigits: 2 }).format(price);
    }
    return [new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 }).format(price), currency].filter(Boolean).join(" ");
  }

  function availabilityLabel(value) {
    if (value === true) return "В наличии";
    if (value === false) return "Нет в наличии";
    if (typeof value !== "string" || !value.trim()) return "Наличие не указано";
    const key = value.trim().toLowerCase();
    return Object.hasOwn(availabilityLabels, key) ? availabilityLabels[key] : value;
  }

  function cleanFilterValue(key, value) {
    if (key === "available") return typeof value === "boolean" ? value : undefined;
    if (key === "min_price" || key === "max_price") {
      return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : undefined;
    }
    if (key === "category_id" && Number.isSafeInteger(value)) return String(value);
    if (typeof value !== "string" || !value.trim()) return undefined;
    const text = value.trim();
    if (key === "kind" && text !== "hardware" && text !== "software") return undefined;
    return text;
  }

  function cleanFilters(input) {
    const output = {};
    if (!input || typeof input !== "object" || Array.isArray(input)) return output;
    for (const [key] of filterSpecs) {
      if (!Object.hasOwn(input, key)) continue;
      const value = input[key];
      if (Array.isArray(value) && !scalarFilters.has(key)) {
        const choices = [...new Set(value.map((item) => cleanFilterValue(key, item)))].filter((item) => item !== undefined);
        if (choices.length) output[key] = choices;
      } else {
        if (Array.isArray(value) && value.length !== 1) continue;
        const cleaned = cleanFilterValue(key, Array.isArray(value) ? value[0] : value);
        if (cleaned !== undefined) output[key] = cleaned;
      }
    }
    return output;
  }

  function catalogCategoryId(value) {
    const id = typeof value === "string" ? value.trim() : "";
    return /^[A-Za-z0-9_-]{1,64}$/u.test(id) ? id : undefined;
  }

  function discoveryCategories(values) {
    const categories = new Set();
    for (const value of values) {
      const id = catalogCategoryId(value);
      if (!id) continue;
      categories.add(id);
      if (categories.size === discoveryCategoryLimit) break;
    }
    return [...categories];
  }

  let hostFilters = {};
  try {
    hostFilters = cleanFilters(JSON.parse(script.dataset.filters || "null"));
  } catch {
    // An invalid embed attribute leaves search available with its defaults.
  }

  const host = node("div", "slw-host");
  mount.append(host);
  const root = host.attachShadow ? host.attachShadow({ mode: "open" }) : host;
  const style = node("link");
  style.rel = "stylesheet";
  style.href = new URL("widget.css", script.src).href;
  const widget = node("div", "slw");
  if (storefront) widget.classList.add("slw--storefront");
  widget.lang = "ru";
  root.append(style, widget);

  const form = node("form", "slw-form");
  form.setAttribute("aria-label", "Поиск по каталогу");
  form.setAttribute("role", "search");
  const queryLabel = node("label", "slw-label", "Название, артикул или описание задачи");
  const query = node("input", "slw-control slw-query");
  queryLabel.htmlFor = query.id = "slw-query";
  query.type = "text";
  query.inputMode = "search";
  query.enterKeyHint = "search";
  query.name = "query";
  query.required = true;
  query.maxLength = 240;
  query.autocomplete = "off";
  query.placeholder = storefront ? "Например, ноутбук" : "Например, Astra Linux";
  const suggestionList = node("ul", "slw-autocomplete");
  suggestionList.id = query.id + "-suggestions";
  suggestionList.hidden = true;
  suggestionList.setAttribute("role", "listbox");
  suggestionList.setAttribute("aria-label", "Подсказки к поиску");
  query.setAttribute("role", "combobox");
  query.setAttribute("aria-autocomplete", "list");
  query.setAttribute("aria-controls", suggestionList.id);
  query.setAttribute("aria-expanded", "false");
  const queryField = node("div", "slw-query-field");
  const suggestionStatus = node("p", "slw-suggestion-status");
  suggestionStatus.setAttribute("role", "status");
  suggestionStatus.setAttribute("aria-atomic", "true");
  queryField.append(query, suggestionList, suggestionStatus);

  const voiceApi = globalThis.SoftlineVoice;
  let voiceButton;
  let voiceCancel;
  let voiceLive;
  let voiceClose = () => {};
  if (voiceApi?.supported()) {
    voiceButton = node("button", "slw-voice-button");
    voiceButton.type = "button";
    voiceButton.setAttribute("aria-label", "Голосовой ввод");
    voiceButton.setAttribute("aria-pressed", "false");
    voiceButton.title = "Голосовой ввод";
    voiceButton.innerHTML = '<svg class="slw-voice-mic" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><rect x="9" y="2.5" width="6" height="12" rx="3"/><path d="M5.5 11.5a6.5 6.5 0 0 0 13 0M12 18v3.5m-3 0h6"/></svg>'
      + '<span class="slw-voice-wave" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i></span>'
      + '<span class="slw-voice-spinner" aria-hidden="true"></span>'
      + '<svg class="slw-voice-check" width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 6 9 17l-5-5"/></svg>'
      + '<span class="slw-voice-ring" aria-hidden="true"></span>';
    voiceCancel = node("button", "slw-voice-cancel");
    voiceCancel.type = "button";
    voiceCancel.setAttribute("aria-label", "Отменить голосовой ввод");
    voiceCancel.title = "Отменить голосовой ввод";
    voiceCancel.textContent = "×";
    voiceCancel.hidden = true;
    voiceLive = node("span", "slw-voice-live");
    voiceLive.setAttribute("role", "status");
    voiceLive.setAttribute("aria-live", "polite");
    voiceLive.setAttribute("aria-atomic", "true");
    queryField.append(voiceButton, voiceCancel, voiceLive);
  }

  const searchLine = node("div", "slw-search-line");
  searchLine.append(queryField, button("Найти", "slw-button slw-submit", "submit"));
  const draftFeedback = node("p", "slw-feedback");
  draftFeedback.setAttribute("role", "status");

  const filterChips = node("ul", "slw-pills slw-filter-chips");
  filterChips.setAttribute("aria-label", "Применённые фильтры");
  filterChips.setAttribute("role", "list");
  const helper = node("details", "slw-helper");
  const helperSummary = node("summary", "", "Подбор по задаче");
  const helperList = node("ul", "slw-pills");
  helperList.setAttribute("role", "list");
  helper.append(helperSummary, helperList);
  helper.open = !storefront || !window.matchMedia("(max-width: 37rem)").matches;
  form.append(queryLabel, searchLine);
  form.append(draftFeedback, filterChips, helper);
  const status = node("p", "slw-status");
  status.setAttribute("role", "status");
  status.setAttribute("aria-atomic", "true");
  const results = node("div", "slw-results");
  if (storefront && root !== host) {
    const searchArea = node("div", "slw-storefront-search");
    const intro = node("slot");
    intro.name = "intro";
    const introNodes = mount.querySelectorAll(':scope > [slot="intro"]');
    const companionNodes = mount.querySelectorAll(':scope > [slot="companion"]');
    searchArea.classList.toggle("slw-storefront-search--companion", companionNodes.length > 0);
    for (const content of [...introNodes, ...companionNodes]) host.append(content);
    if (companionNodes.length) {
      const companion = node("slot");
      companion.name = "companion";
      searchArea.append(intro, form, companion);
    } else {
      searchArea.append(intro, form);
    }
    widget.append(searchArea);
  } else {
    widget.append(form);
  }
  widget.append(status, results);

  let activeRequest;
  let currentSearch;
  let previousSearchId;
  let exitTracking;
  let discoveryKind;
  let clickedCategories = [];
  let profileCategories = [];
  let resultCategories = [];
  let suggestionTimer;
  let suggestionRequest;
  let suggestionDirection = 0;
  let activeOption = -1;
  let composing = false;
  let familyPanelCount = 0;
  let stopObserving = () => {};
  const familyDisposers = new Set();

  function renderFilterChips() {
    const chips = [];
    for (const [key, label, options] of filterSpecs) {
      if (!Object.hasOwn(hostFilters, key)) continue;
      const values = Array.isArray(hostFilters[key]) ? hostFilters[key] : [hostFilters[key]];
      const labels = values.map((value) => options?.find(([code]) => code === String(value))?.[1]
        ?? (typeof value === "number" ? numberLabel.format(value) : value));
      chips.push(node("li", "", label + ": " + labels.join(" или ")));
    }
    filterChips.replaceChildren(...chips);
    filterChips.hidden = !chips.length;
  }

  function renderTaskChoices() {
    const scoped = hostFilters.kind ? taskQueries.filter(([kind]) => kind === hostFilters.kind) : taskQueries;
    helperList.replaceChildren(...scoped.map(([, label, value]) => {
      const choice = button(storefront ? storefrontTaskLabels[value] ?? label : label, "slw-button slw-outline");
      choice.addEventListener("click", () => {
        const draft = query.value.trim();
        const original = { query: draft };
        const request = { ...original, original, task: value, taskLabel: label };
        void search(request);
      });
      const row = node("li");
      row.append(choice);
      return row;
    }));
  }

  function closeSuggestions() {
    window.clearTimeout(suggestionTimer);
    suggestionTimer = undefined;
    suggestionRequest?.abort();
    suggestionRequest = undefined;
    suggestionDirection = 0;
    activeOption = -1;
    suggestionList.hidden = true;
    suggestionList.replaceChildren();
    suggestionStatus.textContent = "";
    query.setAttribute("aria-expanded", "false");
    query.removeAttribute("aria-activedescendant");
  }

  function suggestionText(value) {
    if (typeof value !== "string") return "";
    const text = value.trim();
    return text.length <= query.maxLength ? text : "";
  }

  function renderSuggestions(items, scope) {
    const hint = !scope && script.dataset.kind;
    if (Object.hasOwn(kindLabels, hint)) {
      items = [...items.filter((item) => item?.kind === hint), ...items.filter((item) => item?.kind !== hint)];
    }
    const seen = new Set();
    const choices = [];
    for (const item of items) {
      const title = suggestionText(item?.title);
      const kind = Object.hasOwn(kindLabels, item?.kind) ? item.kind : undefined;
      if (!title || (scope && kind && scope !== kind)) continue;
      const value = suggestionText(item?.query) || title;
      const key = value.normalize("NFKC").replace(/\s+/gu, " ").toLocaleLowerCase("ru-RU");
      if (seen.has(key)) continue;
      seen.add(key);
      choices.push({ title, kind, value, categoryId: catalogCategoryId(item.category_id) });
      if (choices.length === 6) break;
    }
    if (!choices.length) return;

    const mixed = new Set(choices.map(({ kind }) => kind).filter(Boolean)).size > 1;
    suggestionList.replaceChildren(...choices.map(({ title, kind, value, categoryId }, index) => {
      const option = node("li");
      option.id = suggestionList.id + "-" + index;
      option.dataset.query = value;
      if (categoryId) option.dataset.categoryId = categoryId;
      option.setAttribute("role", "option");
      option.setAttribute("aria-selected", "false");
      const text = node("span", "slw-option-text");
      text.append(node("span", "slw-option-title", title));
      if (mixed && kind) text.append(node("small", "slw-suggestion-kind", kindLabels[kind]));
      option.append(text);
      return option;
    }));
    suggestionList.hidden = false;
    query.setAttribute("aria-expanded", "true");
    suggestionStatus.textContent = "Подсказки: " + choices.length + ". Для выбора используйте стрелки.";
    if (suggestionDirection) moveOption(suggestionDirection);
  }

  function queueSuggestions(delay = 180, direction = 0) {
    closeSuggestions();
    const draft = query.value.trim();
    if (composing || draft.length > 96 || !query.matches(":focus")) return;
    const filters = hostFilters;
    suggestionDirection = direction;

    suggestionTimer = window.setTimeout(async () => {
      suggestionTimer = undefined;
      const controller = new AbortController();
      suggestionRequest = controller;
      const timeout = window.setTimeout(() => controller.abort(), 4000);
      try {
        const response = await fetch(endpoint("suggestions"), {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ query: draft, filters, task: currentSearch?.task }),
          signal: controller.signal,
          credentials: "omit",
          cache: "no-store",
        });
        if (!response.ok) return;
        const data = await response.json();
        if (suggestionRequest !== controller || controller.signal.aborted || !query.matches(":focus")
            || draft !== query.value.trim() || !Array.isArray(data?.suggestions)) return;
        renderSuggestions(data.suggestions, filters.kind);
      } catch {
        // Manual search remains available when the suggestion service is unavailable.
      } finally {
        window.clearTimeout(timeout);
        if (suggestionRequest === controller) suggestionRequest = undefined;
      }
    }, delay);
  }

  function setActiveOption(index) {
    const options = suggestionList.children;
    options[activeOption]?.setAttribute("aria-selected", "false");
    activeOption = index;
    const option = options[index];
    if (!option) {
      query.removeAttribute("aria-activedescendant");
      return;
    }
    option.setAttribute("aria-selected", "true");
    query.setAttribute("aria-activedescendant", option.id);
    option.scrollIntoView({ block: "nearest" });
  }

  function moveOption(direction) {
    const count = suggestionList.childElementCount;
    if (!count) return;
    const index = activeOption < 0 && direction < 0 ? count - 1 : (activeOption + direction + count) % count;
    setActiveOption(index);
  }

  function chooseQuery(value, categoryId) {
    const draft = query.value.trim();
    const selected = Boolean(draft && draft !== value);
    const { task, taskLabel } = currentSearch ?? {};
    const request = { query: value, original: { query: draft || value }, selected, categoryId, task, taskLabel };
    setInputs(request);
    query.focus();
    void search(request);
  }

  function setInputs(request) {
    query.value = request.query;
    query.setCustomValidity("");
    draftFeedback.textContent = "";
  }

  function configText(value) {
    const parts = Array.isArray(value) ? value : [value];
    return [...new Set(parts.flatMap((item) => typeof item === "string" ? item.split("|") : [])
      .map((item) => item.trim()).filter((item) => item && !/^(?:[-–—]|н\/д|нет данных|не определено|не указано|другое или отсутствует|unknown)$/iu.test(item)))].join(", ");
  }

  function appendVariantConfig(card, offer) {
    const attrs = offer.attributes ?? offer.attrs ?? {};
    const fields = [
      ["Редакция", offer.edition, attrs.edition, attrs["Редакция"]],
      ["Срок лицензии", offer.duration, attrs.duration, attrs["Срок действия"]],
      ["Тип организации", offer.organization_type, attrs.organization_type, attrs["Тип организации"]],
      ["Тип лицензии", offer.license_type, attrs.license_type, attrs["Тип лицензии"]],
      ["Платформа", offer.platform, attrs.platform, attrs["Операционная система"]],
      ["Архитектура", offer.architecture, attrs.architecture, attrs["Совместимая архитектура/платформа"]],
      ["Версия", offer.version, attrs.version, attrs["Версия"]],
      ["Артикул", offer.vendor_code],
    ];
    const config = node("dl", "slw-config");
    for (const [label, ...values] of fields) {
      const value = values.map(configText).find(Boolean);
      if (value) config.append(node("dt", "", label), node("dd", "", value));
    }
    if (config.childElementCount) card.append(config);
  }

  function cardFor(offer, key, searchId, position, inventory) {
    const card = node("li", "slw-card");
    const title = typeof offer.title === "string" && offer.title.trim() ? offer.title : "Предложение без названия";
    const titleHeading = node(key === "variants" ? "h5" : "h4", "slw-card-title");
    const productUrl = safeUrl(offer.url, productOrigin);
    const header = node(productUrl ? "a" : "div", "slw-card-heading");
    const name = node("span", "slw-card-heading-text", title);
    header.append(name);
    if (productUrl) {
      const link = header;
      link.classList.add("slw-product-link");
      link.href = productUrl;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.title = "Открыть товар в новой вкладке";
      const openProduct = () => {
        if (Object.hasOwn(kindLabels, offer.kind)) discoveryKind = offer.kind;
        clickedCategories = discoveryCategories([offer.category_id, ...clickedCategories]);
        if (searchId) void reportEvent(searchId, offer.offer_id, "click", key, position);
      };
      link.addEventListener("click", openProduct);
      link.addEventListener("auxclick", (event) => {
        if (event.button === 1) openProduct();
      });
    }
    const meta = [offer.vendor, offer.category].filter((item) => typeof item === "string" && item.trim());
    const imageUrl = safeUrl(offer.image_url, imageOrigin);
    if (imageUrl) {
      const image = node("img", "slw-card-image");
      image.alt = "";
      image.width = 64;
      image.height = 64;
      image.loading = "lazy";
      image.decoding = "async";
      image.referrerPolicy = "no-referrer";
      image.addEventListener("error", () => image.classList.add("slw-card-image-failed"), { once: true });
      image.src = imageUrl;
      header.prepend(image);
    }
    titleHeading.append(header);
    card.append(titleHeading);
    if (meta.length) card.append(node("p", "slw-meta slw-card-meta", meta.join(" · ")));
    const promotionUrl = safeUrl(offer.promotion?.url, productOrigin);
    if (promotionUrl) {
      const promotion = node("a", "slw-promotion", "Акция Softline");
      promotion.href = promotionUrl;
      promotion.target = "_blank";
      promotion.rel = "noopener noreferrer";
      card.append(promotion);
    }
    const license = [offer.license_type, offer.duration, offer.platform]
      .filter((item) => typeof item === "string" && item.trim());
    if (key !== "variants" && license.length) {
      card.append(node("p", "slw-meta slw-license", license.join(" · ").replaceAll("|", ", ")));
    }
    const terms = node("div", "slw-terms");
    const byRequest = (inventory ?? offer.inventory) === "quote";
    const availability = node("span", "slw-availability", byRequest ? "Наличие уточняется" : availabilityLabel(offer.availability));
    if (availability.textContent === availabilityLabels.available) availability.dataset.available = "true";
    terms.append(node("strong", "slw-price", byRequest ? "Цена по запросу" : priceLabel(offer)), availability);
    card.append(terms);
    if (key === "variants") appendVariantConfig(card, offer);
    if (key !== "discovery" && typeof offer.reason === "string" && offer.reason.trim()
        && offer.reason !== "Совпадение по каталогу") {
      card.append(node("p", "slw-reason", offer.reason));
    }
    if (["complements", "bought_together"].includes(key) && offer.anchor?.title) {
      const anchor = node("p", "slw-meta slw-addon-anchor");
      const anchorUrl = safeUrl(offer.anchor.url, productOrigin);
      const anchorTitle = node(anchorUrl ? "a" : "span", "", offer.anchor.title);
      if (anchorUrl) {
        anchorTitle.href = anchorUrl;
        anchorTitle.target = "_blank";
        anchorTitle.rel = "noopener noreferrer";
      }
      anchor.append("К товару ", anchorTitle);
      card.append(anchor);
    }
    if (key === "complements" && typeof offer.version === "string" && offer.version.trim()) {
      card.append(node("p", "slw-meta", offer.version));
    }

    const actions = node("div", "slw-card-actions");
    const evidenceUrl = ["complements", "alternatives", "bought_together"].includes(key)
      ? safeUrl(offer.evidence_url) : null;
    if (evidenceUrl && evidenceUrl !== productUrl) {
      const label = key === "alternatives" ? "У производителя" : "Источник связи";
      const evidence = node("a", "slw-button slw-outline", label);
      evidence.href = evidenceUrl;
      evidence.target = "_blank";
      evidence.rel = "noopener noreferrer";
      evidence.setAttribute("aria-label", label + ": " + title + " (новая вкладка)");
      actions.append(evidence);
    }
    if (storefront && productUrl) {
      const share = button("Поделиться", "slw-button slw-outline slw-share");
      share.setAttribute("aria-label", "Поделиться товаром: " + title);
      share.addEventListener("click", () => mount.dispatchEvent(new CustomEvent("softline:share-offer", {
        detail: { title, url: productUrl },
      })));
      actions.append(share);
    }
    if (searchId && offer.offer_id !== undefined && offer.offer_id !== null && offer.offer_id !== "") {
      const quote = button("Нужно КП", "slw-button slw-quote");
      quote.setAttribute("aria-label", "Нужно КП: " + title);
      quote.title = "Отметить интерес к коммерческому предложению";
      const quoteStatus = node("p", "slw-quote-status");
      quoteStatus.setAttribute("role", "status");
      quote.addEventListener("click", async () => {
        if (quote.getAttribute("aria-disabled") === "true") return;
        quote.setAttribute("aria-disabled", "true");
        quoteStatus.textContent = "Сохраняем…";
        if (await reportEvent(searchId, offer.offer_id, "quote", key, position)) {
          quote.dataset.saved = "true";
          quote.textContent = "Отмечено";
          quote.setAttribute("aria-label", "Интерес к КП отмечен: " + title);
          quoteStatus.textContent = "Интерес к КП отмечен.";
          quoteStatus.classList.add("slw-visually-hidden");
        } else {
          quote.removeAttribute("aria-disabled");
          quoteStatus.textContent = "Не удалось сохранить. Попробуйте ещё раз.";
        }
      });
      actions.append(quote);
      card.append(actions, quoteStatus);
    } else if (actions.childElementCount) {
      card.append(actions);
    }
    return card;
  }

  function observeOffers(searchId, tracked) {
    if (!searchId || !tracked.size || !("IntersectionObserver" in window)) return () => {};
    const threshold = 0.5;
    const observer = new IntersectionObserver((entries) => {
      if (document.visibilityState === "hidden") return;
      for (const entry of entries) {
        const item = tracked.get(entry.target);
        if (!item || !entry.target.isConnected || !entry.isIntersecting || entry.intersectionRatio < threshold) continue;
        observer.unobserve(entry.target);
        tracked.delete(entry.target);
        void reportEvent(searchId, item.offerId, "impression", item.group, item.position);
      }
      if (!tracked.size) stop();
    }, { threshold });
    const observe = () => {
      observer.disconnect();
      if (document.visibilityState !== "hidden") {
        for (const card of tracked.keys()) observer.observe(card);
      }
    };
    const stop = () => {
      observer.disconnect();
      document.removeEventListener("visibilitychange", observe);
    };
    document.addEventListener("visibilitychange", observe);
    observe();
    return stop;
  }

  function familyCardFor(offer, request, filters, searchId, openImmediately, inventory) {
    const card = node("li", "slw-card slw-family-card");
    const heading = node("h4", "slw-card-title", offer.family.title.trim());
    const count = offer.family.offer_count;
    const id = offer.family_id ?? offer.family.id
      ?? (typeof offer.doc_key === "string" && offer.doc_key.startsWith("family:") ? offer.doc_key.slice(7) : undefined);
    const header = node("div", "slw-family-header");
    const familyName = node("div", "slw-family-name");
    familyName.append(heading);
    header.append(familyName);
    card.append(header);
    if (Number.isSafeInteger(count) && count >= 0) {
      const noun = new Intl.PluralRules("ru").select(count);
      const countLabel = { one: "вариант", few: "варианта", many: "вариантов" };
      familyName.append(node("p", "slw-meta", numberLabel.format(count) + " " + (countLabel[noun] ?? "варианта")));
    }
    if (inventory === "quote") familyName.append(node("p", "slw-meta", "Цена по запросу · Наличие уточняется"));
    if (id == null || String(id).trim() === "" || count === 0) return card;

    const toggle = button("Выбрать лицензию", "slw-button slw-outline");
    const panel = node("div", "slw-family-panel");
    panel.id = "slw-family-" + ++familyPanelCount;
    heading.id = panel.id + "-title";
    panel.setAttribute("role", "region");
    panel.setAttribute("aria-labelledby", heading.id);
    panel.hidden = true;
    toggle.setAttribute("aria-controls", panel.id);
    toggle.setAttribute("aria-expanded", "false");
    toggle.setAttribute("aria-label", "Выбрать лицензию: " + heading.textContent);
    header.append(toggle);
    card.append(panel);

    const facets = node("form", "slw-variant-facets");
    facets.setAttribute("aria-label", "Параметры лицензии: " + heading.textContent);
    facets.hidden = true;
    const fields = new Map();
    for (const [key, label] of variantFacets) {
      if (Object.hasOwn(filters, key)) continue;
      const field = node("div", "slw-field");
      const name = node("label", "slw-label", label);
      const select = node("select", "slw-control");
      select.name = key;
      name.htmlFor = select.id = panel.id + "-" + key;
      select.add(new Option("Любой вариант", ""));
      field.hidden = true;
      field.append(name, select);
      fields.set(key, { field, select });
      facets.append(field);
    }
    facets.append(button("Применить параметры", "slw-button slw-outline", "submit"));
    const message = node("p", "slw-variant-status");
    message.setAttribute("role", "status");
    const list = node("ul", "slw-offers slw-variant-offers");
    list.setAttribute("role", "list");
    const more = button("Показать ещё", "slw-button slw-outline slw-more");
    const retry = button("Повторить загрузку", "slw-button slw-outline");
    more.hidden = retry.hidden = true;
    const pages = node("div", "slw-pages");
    pages.append(more, retry);
    panel.append(facets, message, list, pages);

    let localFilters = {};
    let pending;
    let loaded = false;
    let nextOffset;
    let retryOffset;
    const shown = new Set();
    const stopPages = [];

    function clearPages() {
      for (const stop of stopPages.splice(0)) stop();
      list.replaceChildren();
      shown.clear();
    }

    familyDisposers.add(() => {
      pending?.abort();
      pending = undefined;
      clearPages();
    });

    function updateOptions(options) {
      for (const [key, { field, select }] of fields) {
        const values = Array.isArray(options?.[key]) ? options[key] : [];
        const known = new Set(Array.from(select.options, (option) => option.value));
        for (const value of values) {
          if (typeof value !== "string" || !value.trim() || known.has(value)) continue;
          select.add(new Option(value, value));
          known.add(value);
        }
        field.hidden = select.options.length === 1;
      }
      facets.hidden = ![...fields.values()].some(({ field }) => !field.hidden);
    }

    async function loadOffers(offset) {
      pending?.abort();
      const controller = new AbortController();
      pending = controller;
      const focusFirst = offset > 0 && more.getRootNode().activeElement === more;
      const timeout = window.setTimeout(() => controller.abort(), 20000);
      if (offset === 0) {
        clearPages();
        nextOffset = undefined;
        more.hidden = true;
      }
      retry.hidden = true;
      more.setAttribute("aria-disabled", "true");
      list.setAttribute("aria-busy", "true");
      message.textContent = "Загружаем варианты лицензии…";
      try {
        const payload = { query: request.query, filters, refinements: localFilters, offset, limit: variantPageSize };
        if (request.answer) payload.answer = request.answer;
        if (request.task) payload.task = request.task;
        if (inventory === "quote") payload.inventory = inventory;
        if (searchId) payload.search_id = searchId;
        const response = await fetch(endpoint("families/" + encodeURIComponent(id) + "/offers"), {
          method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
          credentials: "same-origin", signal: controller.signal,
        });
        if (!response.ok) throw new Error("Family offers request failed");
        const data = await response.json();
        if (pending !== controller) return;
        if (!Array.isArray(data?.offers)) throw new Error("Unexpected family offers response");
        const tracked = new Map();
        const cards = [];
        for (const variant of data.offers) {
          if (!variant || typeof variant !== "object" || Array.isArray(variant)) continue;
          if (variant.offer_id != null && variant.offer_id !== "") {
            const key = String(variant.offer_id);
            if (shown.has(key)) continue;
            shown.add(key);
          }
          const position = variant.event_position;
          const trackedId = data.event_tracking === true && Number.isSafeInteger(position) && position > 0 ? searchId : undefined;
          const card = cardFor(variant, "variants", trackedId, position, inventory);
          cards.push(card);
          if (trackedId && variant.offer_id != null && variant.offer_id !== "") {
            tracked.set(card, { offerId: variant.offer_id, group: "variants", position });
          }
        }
        list.append(...cards);
        stopPages.push(observeOffers(searchId, tracked));
        if (offset === 0) updateOptions(data.options);
        if (focusFirst && cards.length) {
          const title = cards[0].querySelector("h5");
          title.tabIndex = -1;
          title.focus();
        }
        loaded = true;
        nextOffset = Number.isSafeInteger(data.next_offset) && data.next_offset > offset ? data.next_offset : undefined;
        more.hidden = nextOffset === undefined;
        const visible = list.childElementCount;
        message.textContent = visible
          ? "Показано " + numberLabel.format(visible) + " из " + numberLabel.format(data.total ?? visible)
          : "По этим параметрам варианты лицензии недоступны.";
      } catch {
        if (pending !== controller) return;
        retryOffset = offset;
        more.hidden = true;
        retry.hidden = false;
        message.textContent = "Не удалось загрузить варианты лицензии.";
      } finally {
        window.clearTimeout(timeout);
        if (pending === controller) {
          pending = undefined;
          more.removeAttribute("aria-disabled");
          list.removeAttribute("aria-busy");
        }
      }
    }

    function setExpanded(expanded) {
      card.toggleAttribute("data-expanded", expanded);
      panel.hidden = !expanded;
      toggle.textContent = expanded ? "Свернуть варианты" : "Выбрать лицензию";
      toggle.setAttribute("aria-label", toggle.textContent + ": " + heading.textContent);
      toggle.setAttribute("aria-expanded", String(expanded));
      if (expanded && !loaded && !pending && retry.hidden) void loadOffers(0);
    }

    toggle.addEventListener("click", () => setExpanded(panel.hidden));
    facets.addEventListener("submit", (event) => {
      event.preventDefault();
      localFilters = Object.fromEntries([...fields].filter(([, { field, select }]) => !field.hidden && select.value)
        .map(([key, { select }]) => [key, select.value]));
      void loadOffers(0);
    });
    more.addEventListener("click", () => {
      if (!pending && nextOffset !== undefined) void loadOffers(nextOffset);
    });
    retry.addEventListener("click", () => { void loadOffers(retryOffset); });
    if (openImmediately) setExpanded(true);
    return card;
  }

  function runReplacement(value, request, categoryId) {
    const { task, taskLabel } = request;
    const replacement = { query: value, original: request.original, selected: true, clarificationSelected: true, categoryId, task, taskLabel };
    setInputs(replacement);
    query.focus();
    void search(replacement);
  }

  function guidanceIsCurrent(request) {
    if (query.value.trim() === request.query) return true;
    draftFeedback.textContent = "Запрос изменился. Нажмите «Найти», чтобы получить новое уточнение.";
    query.focus();
    return false;
  }

  function assistantTarget() {
    if (!assistantSelector) return null;
    try {
      const target = document.querySelector(assistantSelector);
      if (!(target instanceof HTMLElement) || target.getAttribute("aria-disabled") === "true") return null;
      return target.matches('pixel-assistant, button[type="button"]:enabled, a[href]') ? target : null;
    } catch {
      return null;
    }
  }

  function openAssistant(request, filters, feedback) {
    feedback.textContent = "";
    const proceed = mount.dispatchEvent(new CustomEvent("softline:assistant-request", {
      bubbles: true, composed: true, cancelable: true, detail: { query: request.query, filters: cleanFilters(filters) },
    }));
    if (!proceed || !assistantSelector) return;

    const target = assistantTarget();
    if (target?.localName === "pixel-assistant") {
      if (target.openChat?.()) return;
    } else if (target) {
      target.click();
      return;
    }
    feedback.textContent = "Чат магазина сейчас недоступен.";
  }

  function combinedAnswer(request, detail) {
    const answer = request.answer && request.answer !== detail ? request.answer + "; " + detail : detail;
    return answer.length <= answerLimit ? answer : "";
  }

  function submitChoice(value, request, data, limit, action) {
    if (!guidanceIsCurrent(request)) return;
    const answer = combinedAnswer(request, value);
    if (!answer) {
      draftFeedback.textContent = "Уточнения не помещаются. Объедините условия в строке поиска.";
      return;
    }
    const previousId = isSearchId(data.search_id) ? data.search_id : undefined;
    void search(request, { limit, action, followUp: { answer, previousId, choice: true } });
  }

  function answerForm(request, data, limit, questionId) {
    const form = node("form", "slw-follow-up");
    form.setAttribute("aria-label", "Уточнение запроса");
    const field = node("div", "slw-field");
    const label = node("label", "slw-label", "Ваше уточнение");
    const input = node("input", "slw-control slw-answer");
    label.htmlFor = input.id = "slw-answer";
    input.type = "text";
    input.name = "answer";
    input.required = true;
    input.maxLength = answerLimit;
    input.enterKeyHint = "search";
    input.setAttribute("aria-describedby", questionId);
    const submit = button("Найти с уточнением", "slw-button slw-submit", "submit");
    field.append(label, input);
    form.append(field, submit);
    input.addEventListener("input", () => {
      input.setCustomValidity("");
      if (activeRequest?.action === submit) cancelPendingSearch();
    });
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const detail = input.value.trim();
      const answer = combinedAnswer(request, detail);
      if (!detail || !answer) {
        input.setCustomValidity(detail ? "Уточнения не помещаются. Объедините условия в строке поиска." : "Введите уточнение.");
        input.reportValidity();
        return;
      }
      if (!guidanceIsCurrent(request)) return;
      const previousId = isSearchId(data.search_id) ? data.search_id : undefined;
      void search(request, { limit, assist: data.assist?.available === true, action: submit, followUp: { answer, previousId } });
    });
    return form;
  }

  function showGuidance(summary, data, request, filters, limit) {
    const { guidance } = data;
    const followUp = guidance?.follow_up === true;
    const question = typeof guidance?.question === "string" ? guidance.question.trim() : "";
    if (!question) return false;
    const section = node("div", "slw-guidance");
    const prompt = node("p", "slw-question", question);
    prompt.id = "slw-guidance-question";
    section.append(prompt);
    const choices = node("ul", "slw-pills");
    let hasSearchChoice = followUp;
    for (const option of Array.isArray(guidance.options) ? guidance.options : []) {
      if (typeof option?.label !== "string" || !option.label.trim()) continue;
      const value = suggestionText(option.query);
      const action = option.action;
      if (followUp && action === "edit") continue;
      if (action !== "edit" && action !== "filters") {
        if (!value) continue;
        hasSearchChoice = true;
      }
      const choice = button(option.label.trim(), "slw-button slw-outline");
      choice.addEventListener("click", () => {
        if (action === "filters") {
          const proceed = mount.dispatchEvent(new CustomEvent("softline:filter-review", {
            bubbles: true, composed: true, cancelable: true,
          }));
          if (proceed) query.focus();
        } else if (action === "edit") {
          query.focus();
        } else if (action === "select" && !request.answer && query.value.trim() === request.query) {
          if (!activeRequest && request === currentSearch) runReplacement(value, request);
        } else {
          submitChoice(value, request, data, limit, choice);
        }
      });
      const row = node("li");
      row.append(choice);
      choices.append(row);
    }
    let assistantFeedback;
    if (script.dataset.assistant === "true" || assistantTarget()) {
      const assistant = button("Помощь с подбором в магазине", "slw-button slw-outline");
      assistantFeedback = node("p", "slw-feedback");
      assistantFeedback.setAttribute("role", "status");
      assistant.addEventListener("click", () => openAssistant(request, filters, assistantFeedback));
      const row = node("li");
      row.append(assistant);
      choices.append(row);
    }
    if (choices.childElementCount) section.append(choices);
    if (followUp) section.append(answerForm(request, data, limit, prompt.id));
    if (assistantFeedback) section.append(assistantFeedback);
    summary.append(section);
    return { hasSearchChoice };
  }

  function catalogSections(discovery, request) {
    if (!Object.hasOwn(discoveryLabels, discovery?.kind) || !Array.isArray(discovery.items)) return null;
    const section = node("section", "slw-catalog-choice");
    section.setAttribute("aria-label", "Разделы каталога");
    section.append(node("p", "slw-question", "Или выберите раздел каталога"));
    const choices = node("ul", "slw-pills");
    const seen = new Set();
    for (const item of discovery.items) {
      const label = suggestionText(item?.category);
      const id = catalogCategoryId(item?.category_id);
      if (!label || !id || seen.has(id) || !safeUrl(item?.url, productOrigin)) continue;
      seen.add(id);
      const row = node("li");
      const choice = button(label, "slw-button slw-outline");
      choice.addEventListener("click", () => {
        if (activeRequest || request !== currentSearch) return;
        if (query.value.trim() === request.query) runReplacement(label, request, id);
        else {
          query.focus();
          draftFeedback.textContent = "Запрос изменился. Нажмите «Найти», чтобы обновить разделы.";
        }
      });
      row.append(choice);
      choices.append(row);
      if (choices.childElementCount === 4) break;
    }
    if (!choices.childElementCount) return null;
    section.append(choices);
    return section;
  }

  function discoverySection(discovery) {
    if (!Object.hasOwn(discoveryLabels, discovery?.kind) || !Array.isArray(discovery.items)) return null;
    const items = discovery.items.filter((offer) => safeUrl(offer?.url, productOrigin));
    if (!items.length) return null;
    const section = node("section", "slw-group slw-discovery");
    section.dataset.discovery = discovery.kind;
    const heading = node("h3", "", discoveryLabels[discovery.kind]);
    heading.id = "slw-discovery-title";
    section.setAttribute("aria-labelledby", heading.id);
    const context = Object.hasOwn(kindLabels, discovery.context) ? kindLabels[discovery.context] + " · " : "";
    const description = discovery.kind === "personalized"
      ? "С учётом интересов в каталоге." : "Другие предложения магазина.";
    const note = node("p", "slw-meta slw-discovery-note", context + description);
    const list = node("ul", "slw-offers");
    list.setAttribute("role", "list");
    list.append(...items.map((offer) => cardFor(offer, "discovery")));
    section.append(heading, note, list);
    return section;
  }

  function familyKey(offer) {
    const family = offer.family_id ?? offer.family?.id;
    return family != null && family !== "" ? `family:${family}` : offer.doc_key;
  }

  function hasVerifiedAddons(key, items) {
    return key === "complements" && items.every(([, offer]) =>
      (offer.programmatically_verified ?? (offer.evidence_kind === "reviewed_catalog_edge")) === true);
  }

  function resultSections(data, suggestions) {
    const sections = new Map(groups.map(([key, label]) => {
      const items = key === "suggestions" ? [...suggestions.entries()]
        : (Array.isArray(data[key]) ? [...data[key].entries()] : []).filter(([, offer]) =>
          offer && typeof offer === "object" && !Array.isArray(offer) && offer.relation !== "same_family");
      return [key, { key, label, items }];
    }));
    if (!Array.isArray(data.top_four)) return [...sections.values()].filter(({ items }) => items.length);

    const featured = [];
    const selectedFamilies = new Set();
    const selectedOffers = new Set();
    for (const ref of data.top_four) {
      if (!Number.isSafeInteger(ref?.position) || ref.position < 1) continue;
      const section = sections.get(ref.result_group);
      const row = section?.items.find(([index]) => index === ref.position - 1);
      const offer = row?.[1];
      if (!offer || typeof offer.doc_key !== "string" || !offer.doc_key || offer.doc_key !== ref.doc_key
          || offer.offer_id == null || ref.offer_id == null || String(offer.offer_id) !== String(ref.offer_id)) continue;
      const family = familyKey(offer);
      const id = String(offer.offer_id);
      if (selectedFamilies.has(family) || selectedOffers.has(id)) continue;
      selectedFamilies.add(family);
      selectedOffers.add(id);
      if (featured.at(-1)?.key !== section.key) {
        featured.push({ key: section.key, label: section.label, items: [], featured: true });
      }
      featured.at(-1).items.push(row);
      if (selectedOffers.size === topFourSize) break;
    }

    const remaining = [...sections.values()].map((section) => {
      if (section.key === "suggestions") return section;
      const items = section.items.filter(([, offer]) => !selectedFamilies.has(familyKey(offer))
        && !selectedOffers.has(String(offer.offer_id)));
      return { ...section, items };
    });
    const visible = new Map();
    for (const section of [...featured, ...remaining]) {
      if (!section.items.length) continue;
      const id = section.key + (hasVerifiedAddons(section.key, section.items) ? "-verified" : "");
      const first = visible.get(id);
      if (first) first.items.push(...section.items);
      else visible.set(id, section);
    }
    return [...visible.values()];
  }

  function render(data, request, filters, limit) {
    const searchId = data.event_tracking === false ? undefined : data.search_id;
    const followUp = data.guidance?.follow_up === true;
    const outcome = data.dialog_complete ? "Подходящих предложений не найдено" : data.related_only ? "Похожие решения" : followUp ? "Уточним задачу" : request.categoryId && data.status === "ok"
      ? "Предложения раздела" : statuses[data.status];
    const fragment = document.createDocumentFragment();
    const summary = node("div", "slw-summary");
    summary.dataset.status = data.status;
    summary.toggleAttribute("data-follow-up", followUp);
    summary.append(node("h2", "slw-outcome", outcome));
    const submitted = node("p", "slw-request");
    submitted.append(node("span", "", "Исходный запрос: "), node("bdi", "", request.original.query));
    if (request.answer) submitted.append(" · Ваше уточнение: ", node("bdi", "", request.answer));
    if (request.original.query || request.answer) summary.append(submitted);
    if (request.task) {
      const selected = node("div", "slw-summary-actions");
      selected.append(node("p", "slw-request", "Подбор: " + request.taskLabel));
      const clear = button("Снять подбор", "slw-button slw-subtle");
      clear.addEventListener("click", () => {
        const value = query.value.trim();
        const original = { query: value };
        if (value) void search({ ...original, original });
        else {
          currentSearch = undefined;
          disposeResults();
          results.replaceChildren();
          status.textContent = "";
          helper.open = true;
          query.focus();
        }
      });
      selected.append(clear);
      summary.append(selected);
    }
    if (typeof data.selection_note === "string" && data.selection_note.trim()) {
      summary.append(node("p", "slw-reason", data.selection_note.trim()));
    } else if (data.related_only) {
      summary.append(node("p", "slw-reason", "В точности такого продукта у нас нет, но, возможно, Вас заинтересуют похожие решения."));
    }
    if (request.selected) {
      const selected = node("p", "slw-request");
      selected.append(node("span", "", request.categoryId ? "Выбранный раздел: " : "Выбранная подсказка: "),
        node("bdi", "", request.query));
      const revert = button("Вернуться к исходному запросу", "slw-button slw-subtle");
      revert.addEventListener("click", () => {
        setInputs(request.original);
        query.focus();
        void search({ ...request.original, original: request.original });
      });
      summary.append(selected, revert);
    }
    if (typeof data.correction?.query === "string" && data.correction.query.trim()) {
      const correction = node("p", "slw-request slw-correction");
      correction.append("Возможно, вы имели в виду «", node("bdi", "", data.correction.query.trim()),
        "». Показаны результаты по этому запросу.");
      summary.append(correction);
    }
    const guided = !data.dialog_complete && showGuidance(summary, data, request, filters, limit);
    if (data.guidance?.browse_catalog === true && !request.answer) {
      const categories = catalogSections(data.discovery, request);
      if (categories) summary.append(categories);
    }
    const suggestions = !guided && Array.isArray(data.suggestions) ? data.suggestions.map(suggestionText).filter(Boolean) : [];
    if (!data.selection_note && !data.related_only && !followUp && (!guided || data.status === "no_match") && Object.hasOwn(reasonLabels, data.reason)) {
      summary.append(node("p", "slw-reason", reasonLabels[data.reason]));
    }
    const actions = node("div", "slw-summary-actions");
    const assistance = data.assist;
    if (!data.dialog_complete && Object.hasOwn(assistStatuses, assistance?.status)) {
      const feedback = node("p", "slw-assist-status", assistStatuses[assistance.status]);
      feedback.setAttribute("role", "status");
      const refinement = suggestionText(assistance.query);
      if (refinement && refinement !== request.query && refinement !== suggestionText(data.correction?.query)
          && assistance.status === "refined") feedback.append(" ", node("bdi", "", refinement));
      summary.append(feedback);
    }
    if (assistance?.available === true && data.status !== "navigation"
        && ["not_requested", "busy", "unavailable"].includes(assistance.status)) {
      const assist = button("Уточнить с помощником", "slw-button slw-outline slw-assist");
      assist.addEventListener("click", () => { void search(request, { limit, assist: true, action: assist }); });
      actions.append(assist);
    }
    if (data.dialog_complete) {
      const edit = button("Изменить запрос", "slw-button slw-outline");
      edit.addEventListener("click", () => { query.focus(); query.select(); });
      actions.append(edit);
    }
    if (!data.dialog_complete && !data.related_only && (data.status === "clarify" || data.status === "no_match") && !guided?.hasSearchChoice
        && (!suggestions.length || data.reason === "too_short")) {
      const entry = button("Начать подбор по задаче", "slw-button slw-outline slw-guide-entry");
      entry.addEventListener("click", () => {
        helper.open = true;
        helperSummary.focus();
      });
      actions.append(entry);
    }
    if (actions.childElementCount) summary.append(actions);
    const navigationUrl = safeUrl(data.navigation?.url ?? data.navigation_url);
    if (navigationUrl) {
      const title = typeof data.navigation?.title === "string" && data.navigation.title.trim()
        ? data.navigation.title : "Открыть найденную страницу";
      const navigation = node("a", "slw-button slw-outline slw-navigation", title);
      navigation.href = navigationUrl;
      navigation.target = "_blank";
      navigation.rel = "noopener noreferrer";
      navigation.setAttribute("aria-label", title + " (новая вкладка)");
      summary.append(navigation);
    }
    fragment.append(summary);

    const tracked = new Map();
    const groupContainer = node("div", "slw-groups");
    const featuredContainer = node("div", "slw-top-four");
    const sections = resultSections(data, suggestions);
    if (sections[0]?.featured) groupContainer.append(featuredContainer);
    const lastPrimary = sections.findLastIndex(({ key }) => key === "primary");
    const primaryCount = sections.reduce((count, { key, items }) => count + (key === "primary" ? items.length : 0), 0);
    const counts = [];
    const headingIds = new Set();
    for (const [sectionIndex, { key, label, items, featured }] of sections.entries()) {
      const isSuggestion = key === "suggestions";
      const verified = hasVerifiedAddons(key, items);
      const groupLabel = verified ? "Подтверждённые дополнения" : label;
      const inventory = key === "primary" && data.inventory === "quote" ? "quote" : undefined;
      const section = node("section", "slw-group");
      section.setAttribute("data-group", key);
      const heading = node("h3", "", groupLabel);
      heading.id = "slw-group-" + key;
      if (headingIds.has(heading.id)) heading.id += "-" + sectionIndex;
      headingIds.add(heading.id);
      section.setAttribute("aria-labelledby", heading.id);
      const catalogTotal = key === "primary" && Number.isSafeInteger(data.primary_total)
        && data.primary_total >= primaryCount ? data.primary_total : null;
      if (key !== "primary" || catalogTotal !== null) {
        const count = catalogTotal ?? items.length;
        heading.append(" ", node("span", "slw-count", count));
        counts.push(groupLabel + ": " + count);
      } else {
        counts.push("Показано " + primaryCount);
      }
      section.append(heading);
      if (key === "primary" && (catalogTotal === null || catalogTotal > primaryCount)) {
        const displayed = catalogTotal === null ? "Показано " + primaryCount : "Показано " + primaryCount + " из " + catalogTotal;
        section.append(node("p", "slw-meta slw-group-note", displayed));
      }
      if (verified) section.append(node("p", "slw-meta slw-group-note", "Связь с найденным товаром проверена."));
      const list = node("ul", isSuggestion ? "slw-pills" : "slw-offers");
      list.setAttribute("role", "list");
      for (const [index, item] of items) {
        if (isSuggestion) {
          const row = node("li");
          if (data.reason === "too_short") {
            row.append(node("p", "slw-empty", item));
          } else {
            const suggestion = button(item, "slw-button slw-outline");
            suggestion.addEventListener("click", () => {
              if (guidanceIsCurrent(request)) runReplacement(item, request);
            });
            row.append(suggestion);
          }
          list.append(row);
        } else if (key === "primary" && item.family?.offer_count !== 1
            && typeof item.family?.title === "string" && item.family.title.trim()) {
          list.append(familyCardFor(item, request, filters, searchId, primaryCount === 1 && item.family.offer_count > 1, inventory));
        } else {
          const position = index + 1;
          const card = cardFor(item, key, searchId, position, inventory);
          if (item.offer_id != null && item.offer_id !== "") tracked.set(card, { offerId: item.offer_id, group: key, position });
          list.append(card);
        }
      }
      section.append(list);
      if (sectionIndex === lastPrimary && Number.isSafeInteger(data.next_limit) && data.next_limit > limit) {
        const pages = node("div", "slw-pages");
        const more = button("Показать ещё", "slw-button slw-outline slw-more");
        more.addEventListener("click", () => {
          void search(request, { limit: data.next_limit, assist: assistance?.status === "refined", expand: true, action: more });
        });
        pages.append(more);
        section.append(pages);
      }
      (featured ? featuredContainer : groupContainer).append(section);
    }
    if ((data.status === "clarify" || data.status === "no_match")
        && !groupContainer.querySelector('[data-group="primary"], [data-group="alternatives"]')) {
      const discovery = discoverySection(data.discovery);
      if (discovery) groupContainer.append(discovery);
    }
    if (groupContainer.childElementCount) fragment.append(groupContainer);
    results.replaceChildren(fragment);
    stopObserving = observeOffers(searchId, tracked);
    status.textContent = [outcome, ...counts].join(". ") + ".";
  }

  function disposeResults() {
    stopObserving();
    for (const dispose of familyDisposers) dispose();
    familyDisposers.clear();
  }

  function clearSearchLoading() {
    delete status.dataset.loading;
    results.removeAttribute("aria-busy");
  }

  function cancelPendingSearch() {
    if (!activeRequest) return;
    const { controller, action } = activeRequest;
    activeRequest = undefined;
    controller.abort();
    action?.removeAttribute("aria-disabled");
    results.querySelector(".slw-search-recovery")?.remove();
    clearSearchLoading();
    status.textContent = "";
  }

  async function search(request, { limit = searchPageSize, assist = false, expand = false, action, followUp } = {}) {
    if (action && (activeRequest || request !== currentSearch)) return;
    currentSearch = request;
    const filters = request.categoryId ? { ...hostFilters, category_id: request.categoryId } : hostFilters;
    draftFeedback.textContent = "";
    closeSuggestions();
    helper.open = false;
    activeRequest?.controller.abort();
    const controller = new AbortController();
    const pending = { controller, action };
    activeRequest = pending;
    const timeout = window.setTimeout(() => controller.abort(), assist ? 20000 : 12000);
    const recovery = node("div", "slw-actions slw-search-recovery");
    const catalog = node("a", "slw-button slw-outline", "Открыть каталог Softline");
    catalog.href = productOrigin + "/";
    catalog.target = "_blank";
    catalog.rel = "noopener noreferrer";
    recovery.append(catalog);
    const slow = action ? null : window.setTimeout(() => {
      if (activeRequest !== pending) return;
      status.textContent = "Каталог отвечает дольше обычного. Можно продолжить поиск в магазине.";
      results.append(recovery);
    }, 3000);
    if (action) {
      action.setAttribute("aria-disabled", "true");
    } else {
      disposeResults();
      results.replaceChildren();
    }
    results.setAttribute("aria-busy", "true");
    status.dataset.loading = "";
    delete status.dataset.error;
    status.textContent = expand ? "Загружаем ещё предложения…" : followUp ? "Ищем с уточнением…"
      : assist ? "Помощник уточняет поиск…" : "Ищем в каталоге…";
    try {
      const payload = { query: request.query, filters, limit, session_id: sessionId };
      if (request.task) payload.task = request.task;
      const answer = followUp?.answer ?? request.answer;
      const previousId = followUp ? followUp.previousId : previousSearchId;
      if (request.clarificationSelected) payload.clarification_selected = true;
      if (answer) payload.answer = answer;
      if (assist || followUp?.choice) payload.assist = assist;
      if (previousId) payload.previous_search_id = previousId;
      if (!filters.category_id) {
        if (!filters.kind && discoveryKind) payload.discovery_kind = discoveryKind;
        const categories = discoveryCategories([...clickedCategories, ...profileCategories, ...resultCategories]);
        if (categories.length) payload.discovery_categories = categories;
      }
      const response = await fetch(endpoint("search"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        credentials: "same-origin",
        signal: controller.signal,
      });
      if (!response.ok) throw new Error("Search request failed");
      const data = await response.json();
      if (!data || !Object.hasOwn(statuses, data.status)) throw new Error("Unexpected search response");
      if (expand && assist && data.assist?.status !== "refined") throw new Error("Refined scope unavailable");
      if (activeRequest === pending) {
        if (data.event_tracking === true && isSearchId(data.search_id)) {
          previousSearchId = data.search_id;
          exitTracking = { searchId: data.search_id, startedAt: Date.now(), engaged: false, sent: false };
        } else {
          exitTracking = undefined;
        }
        if (data.status === "ok" && Array.isArray(data.primary) && data.primary.length) {
          const kinds = new Set(data.primary.map((offer) => offer?.kind).filter((kind) => Object.hasOwn(kindLabels, kind)));
          if (filters.kind || kinds.size === 1) discoveryKind = filters.kind ?? kinds.values().next().value;
          resultCategories = discoveryCategories([...data.primary.map((offer) => offer?.category_id), ...resultCategories]);
        }
        const restoreFocus = action && (root.activeElement === action || (followUp && action.form?.contains(root.activeElement)));
        if (action) disposeResults();
        const renderedRequest = followUp ? { ...request, answer } : request;
        currentSearch = renderedRequest;
        render(data, renderedRequest, filters, limit);
        if (restoreFocus) {
          const focusTarget = followUp ? ".slw-answer" : expand ? '[data-group="primary"] > h3' : ".slw-assist-status";
          const target = results.querySelector(focusTarget)
            ?? results.querySelector(".slw-outcome");
          if (target.tabIndex < 0) target.tabIndex = -1;
          target.focus();
        }
      }
    } catch {
      if (activeRequest !== pending) return;
      status.dataset.error = "";
      if (action) {
        status.textContent = expand ? "Не удалось загрузить ещё предложения. Попробуйте ещё раз."
          : "Не удалось уточнить поиск. Попробуйте ещё раз.";
        return;
      }
      const retry = button("Повторить поиск", "slw-button slw-outline");
      retry.addEventListener("click", () => {
        setInputs(request);
        query.focus();
        void search(request);
      });
      status.textContent = controller.signal.aborted ? "Каталог не успел ответить. Ваш запрос сохранён в строке поиска."
        : "Не удалось получить ответ каталога. Ваш запрос сохранён в строке поиска.";
      recovery.prepend(retry);
      results.replaceChildren(recovery);
    } finally {
      window.clearTimeout(slow);
      window.clearTimeout(timeout);
      if (activeRequest === pending) {
        action?.removeAttribute("aria-disabled");
        clearSearchLoading();
        activeRequest = undefined;
      }
    }
  }

  function bindVoice() {
    if (!voiceApi?.supported() || !voiceButton) return;
    const recorder = new voiceApi.Recorder();
    const errors = {
      "not-allowed": "Доступ к микрофону запрещён. Разрешите его в браузере или введите запрос вручную.",
      "audio-capture": "Микрофон недоступен. Проверьте подключение или введите запрос вручную.",
      "no-speech": "Речь не распознана. Повторите попытку или введите запрос вручную.",
      aborted: "Запись остановлена. Повторите попытку или введите запрос вручную.",
      service: "Сервис распознавания недоступен. Введите запрос вручную.",
      "too-large": "Запись слишком большая. Повторите короче.",
      unsupported: "Голосовой ввод недоступен в этом браузере.",
      recording: "Не удалось записать речь. Повторите попытку.",
    };
    const labels = {
      idle: "Голосовой ввод",
      recording: "Остановить запись",
      transcribing: "Распознаём речь",
      confirm: "Найти по распознанному запросу",
    };
    let phase = "idle";
    let generation = 0;
    let previousQuery = "";

    function announce(message) {
      voiceLive.textContent = message;
    }

    function setPhase(next, message) {
      phase = next;
      voiceButton.dataset.phase = next;
      voiceButton.disabled = next === "transcribing";
      voiceButton.setAttribute("aria-pressed", String(next === "recording" || next === "transcribing"));
      voiceButton.setAttribute("aria-busy", String(next === "transcribing"));
      voiceButton.setAttribute("aria-label", labels[next]);
      voiceButton.title = labels[next];
      voiceCancel.hidden = next !== "confirm";
      if (message) announce(message);
    }

    function setLevel(level) {
      voiceButton.style.setProperty("--voice-level", level.toFixed(2));
    }

    voiceClose = ({ restore = false } = {}) => {
      generation += 1;
      recorder.cancel();
      voiceButton.style.removeProperty("--voice-level");
      if (restore) query.value = previousQuery;
      setPhase("idle");
      announce("");
    };

    async function recognize(blob, mine) {
      setPhase("transcribing", "Распознаём речь…");
      try {
        const text = await voiceApi.transcribe(blob, { endpoint: endpoint("transcribe").href });
        if (mine !== generation) return;
        query.value = text.slice(0, query.maxLength);
        query.setCustomValidity("");
        draftFeedback.textContent = "";
        setPhase("confirm", "Распознано: " + query.value + ". Проверьте запрос и нажмите галочку.");
        query.focus();
        query.select();
      } catch (error) {
        if (mine !== generation) return;
        setPhase("idle", errors[error?.code] || errors.recording);
      }
    }

    async function begin() {
      const mine = ++generation;
      previousQuery = query.value;
      setLevel(0);
      setPhase("recording", "Запись началась. Говорите.");
      try {
        const blob = await recorder.start({ maxMs: 15000, onLevel: setLevel });
        if (mine === generation) await recognize(blob, mine);
      } catch (error) {
        if (mine !== generation) return;
        setPhase("idle", errors[error?.code] || errors.recording);
      }
    }

    function submitVoice() {
      if (!query.value.trim()) {
        query.setCustomValidity("Введите запрос для поиска.");
        query.reportValidity();
        return;
      }
      voiceClose();
      form.requestSubmit();
    }

    voiceButton.addEventListener("click", () => {
      if (phase === "idle") void begin();
      else if (phase === "recording") recorder.stop();
      else if (phase === "confirm") submitVoice();
    });
    voiceCancel.addEventListener("click", () => {
      voiceClose({ restore: true });
      query.focus();
    });
    query.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && phase !== "idle") {
        event.preventDefault();
        voiceClose({ restore: true });
      }
    });
    window.addEventListener("pagehide", () => voiceClose());
  }
  bindVoice();

  renderFilterChips();
  renderTaskChoices();
  helper.addEventListener("toggle", () => {
    if (helper.open) closeSuggestions();
  });
  mount.addEventListener("softline:filters", (event) => {
    if (event.target !== mount || event.detail == null || !Object.hasOwn(event.detail, "filters")) return;
    const previousCategory = hostFilters.category_id;
    hostFilters = cleanFilters(event.detail.filters);
    renderFilterChips();
    renderTaskChoices();
    if (currentSearch?.categoryId && hostFilters.category_id
        && JSON.stringify(previousCategory) !== JSON.stringify(hostFilters.category_id)) {
      const original = currentSearch.original;
      setInputs(original);
      void search({ ...original, original });
    } else if (currentSearch) void search(currentSearch);
    else if (query.matches(":focus")) queueSuggestions();
  });
  mount.addEventListener("softline:discovery-context", (event) => {
    if (event.target === mount && Array.isArray(event.detail?.categories)) {
      profileCategories = discoveryCategories(event.detail.categories);
    }
  });
  if (storefront) {
    mount.addEventListener("softline:storefront-search", (event) => {
      const value = event.detail?.query;
      query.focus();
      if (typeof value === "string" && value.trim()) {
        setInputs({ query: value.trim().slice(0, query.maxLength) });
        form.requestSubmit();
      }
    });
  }
  query.addEventListener("focus", () => queueSuggestions());
  query.addEventListener("blur", closeSuggestions);
  query.addEventListener("compositionstart", () => {
    composing = true;
    closeSuggestions();
  });
  query.addEventListener("compositionend", () => {
    composing = false;
    queueSuggestions();
  });
  query.addEventListener("input", (event) => {
    cancelPendingSearch();
    query.setCustomValidity("");
    draftFeedback.textContent = "";
    if (!event.isComposing && !composing) queueSuggestions();
  });
  suggestionList.addEventListener("mousedown", (event) => event.preventDefault());
  suggestionList.addEventListener("click", (event) => {
    const option = event.target.closest('[role="option"]');
    if (option?.dataset.query) chooseQuery(option.dataset.query, option.dataset.categoryId);
  });
  query.addEventListener("keydown", (event) => {
    if (composing || event.isComposing || (event.key === "Enter" && event.keyCode === 229)) return;
    if (event.key === "Escape" && (!suggestionList.hidden || suggestionTimer || suggestionRequest)) {
      event.preventDefault();
      closeSuggestions();
      return;
    }

    if (!event.altKey && !event.ctrlKey && !event.metaKey && !event.shiftKey
        && (event.key === "ArrowDown" || event.key === "ArrowUp")) {
      if (suggestionList.hidden && query.value.trim().length > 96) return;
      event.preventDefault();
      const direction = event.key === "ArrowDown" ? 1 : -1;
      if (!suggestionList.hidden) moveOption(direction);
      else if (suggestionTimer || suggestionRequest) suggestionDirection = direction;
      else queueSuggestions(0, direction);
      return;
    }

    if (suggestionList.hidden) return;
    if (event.key === "Enter" && activeOption >= 0) {
      event.preventDefault();
      const { query: value, categoryId } = suggestionList.children[activeOption].dataset;
      chooseQuery(value, categoryId);
    } else if (["Home", "End", "ArrowLeft", "ArrowRight"].includes(event.key)) {
      setActiveOption(-1);
    }
  });
  query.addEventListener("invalid", () => {
    if (!query.value.trim()) query.setCustomValidity("Введите запрос для поиска.");
  });
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    voiceClose();
    if (composing) return;
    const value = query.value.trim();
    const { task, taskLabel } = currentSearch ?? {};
    if (!value && !task) {
      query.setCustomValidity("Введите запрос для поиска.");
      query.reportValidity();
      return;
    }
    const original = { query: value };
    void search({ ...original, original, task, taskLabel });
  });
  window.addEventListener("pagehide", sendExitBeacon);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") sendExitBeacon();
  });
})();
