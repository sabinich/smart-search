(() => {
  "use strict";

  const get = (id) => document.getElementById(id);
  const form = get("dashboard-form");
  const token = get("token");
  const days = get("days");
  const route = get("route");
  const compare = get("compare");
  const status = get("dashboard-status");
  const dashboard = get("dashboard");
  const chart = get("chart");
  const chartGroup = get("chart-group");
  const chartContent = get("chart-content");
  const segmentBy = get("segment-by");
  const productView = get("product-view");
  const productSort = get("product-sort");
  const productsMore = get("products-more");
  const productsStatus = get("products-status");
  const commerceFilter = get("commerce-filter");
  const commerceStatus = get("commerce-status");
  const commerceProducts = get("commerce-products");
  const orderDetail = get("order-detail");
  const orderFilter = get("order-filter");
  const orderOffer = get("order-offer");
  const ordersMore = get("orders-more");
  const unknown = "Нет данных";

  const decimal = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 1 });
  const percentage = new Intl.NumberFormat("ru-RU", { style: "percent", maximumFractionDigits: 1 });
  const dateFormat = new Intl.DateTimeFormat("ru-RU", { day: "numeric", month: "short", timeZone: "UTC" });
  const timeFormat = new Intl.DateTimeFormat("ru-RU", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "UTC" });
  const ratioKeys = new Set(["no_match_rate", "ctr", "impression_coverage", "search_ctr", "quote_search_rate", "paid_search_rate"]);
  const metrics = {
    searches: "Запросы",
    ok: "Успешные ответы",
    no_match: "Без совпадений",
    no_match_rate: "Доля запросов без совпадений",
    clarify: "Уточнения",
    navigation: "Переходы к страницам",
    reformulations: "Переформулировки",
    recovered_searches: "Найдены предложения после уточнения или отсутствия совпадений",
    errors: "Ошибки",
    p50_ms: "Медианная задержка",
    p95_ms: "Задержка p95",
    served_results: "Выдано предложений",
    impressions: "Видимые показы",
    clicks: "Переходы в карточки",
    ctr: "Доля показов с переходом",
    impression_coverage: "Охват выдач видимыми показами",
    quote_requests: "Сигналы интереса к КП",
    linked_purchases: "Связанные покупки",
    search_ctr: "Доля поисков с переходом после показа",
    quote_search_rate: "Доля поисков с интересом к КП",
    paid_search_rate: "Доля поисков со связанной оплатой",
  };
  const chartKeys = [
    "searches", "no_match", "no_match_rate", "clarify", "navigation", "reformulations", "recovered_searches",
    "errors", "p50_ms", "p95_ms",
    "served_results", "impressions", "impression_coverage", "clicks", "ctr", "quote_requests", "linked_purchases",
    "search_ctr", "quote_search_rate", "paid_search_rate",
  ];
  const statusLabels = {
    ok: "Найдены предложения", no_match: "Без совпадений", clarify: "Нужно уточнение",
    navigation: "Переход к странице", error: "Сбой",
  };
  const routeLabels = {
    exact: "Точный артикул",
    lexical: "Текстовый поиск",
    adaptive: "Адаптивный поиск",
    hybrid: "Гибридный поиск",
    semantic: "Поиск по смыслу",
    catalog_title: "По названию в каталоге",
    catalog_glossary: "По словарю каталога",
    catalog_capability: "По задаче покупателя",
    graph: "Связанные предложения",
    fallback: "Резервный поиск",
    navigation: "Переход к странице",
    clarify: "Уточнение",
    error: "Сбой",
    other: "Другой маршрут",
  };
  const reasons = {
    ambiguous: "Неоднозначный запрос",
    ambiguous_query: "Неоднозначный запрос",
    ambiguous_sku: "Неоднозначный артикул",
    missing_constraints: "Не указаны обязательные условия",
    missing_required_attribute: "Нет нужного атрибута",
    conflicting_constraints: "Условия противоречат друг другу",
    filters_excluded_all: "Все предложения исключены фильтрами",
    no_eligible_offers: "Нет предложений, отвечающих условиям",
    no_candidates: "Нет кандидатов",
    no_named_offer: "Нет предложений с таким названием",
    no_match: "Нет совпадений",
    too_short: "Короткий запрос",
    out_of_stock: "Предложения недоступны",
    unsupported_requirement: "Условия требуют проверки",
    catalog_gap: "Пробел каталога",
    low_confidence: "Недостаточная уверенность",
    timeout: "Превышено время ожидания",
    technical_error: "Техническая ошибка",
    unspecified: "Причина не указана",
  };
  const stages = {
    search: "Отправили запрос",
    searches: "Отправили запрос",
    served: "Получили предложения",
    served_result: "Получили предложения",
    impression: "Увидели предложения",
    rendered_impression: "Увидели предложения",
    click: "Перешли в карточку",
    quote: "Отметили интерес к КП",
    quote_request: "Отметили интерес к КП",
    linked_purchase: "Связаны с оплаченным заказом",
  };
  const placementLabels = {
    primary: "Подходящие предложения", alternatives: "Альтернативы", complements: "Дополнения",
    variants: "Варианты лицензии", bought_together: "Покупали вместе",
  };
  const paymentLabels = { paid: "Оплачен", completed: "Завершён после оплаты" };
  const warningLabels = {
    no_baseline: "Нет данных базового периода для сравнения.",
    observational_comparison: "На различия между периодами могут влиять состав запросов и объём трафика.",
    no_customer_counts: "Нет данных о числе уникальных покупателей.",
    no_purchase_data: "Нет подтверждённых данных о связанных покупках.",
    client_event_coverage: "Показы, переходы и интерес к КП измеряются по событиям браузера. Этапы наблюдаются независимо.",
    linked_purchases_only: "Связанные покупки включают только оплаченные или завершённые заказы с установленной связью с поиском.",
  };

  let activeRequest;
  let orderRequest;
  let productRequest;
  let commerceRequest;
  let reportParams;
  let ordersLoaded = false;
  let loadedOrderOffer = "";
  let nextOrderOffset;
  let orderRows = [];
  let chartRows = { day: [], route: [], status: [] };
  let productRows = [];
  let productRanking;
  let expandedProducts = false;
  const chartGroups = {
    day: { label: "Дата", title: "по дням", key: "date", format: day },
    route: { label: "Маршрут", title: "по маршрутам", key: "route", format: (value) => label(routeLabels, value) },
    status: { label: "Исход", title: "по исходам", key: "status", format: (value) => label(statusLabels, value) },
  };

  function element(tag, content, className) {
    const item = document.createElement(tag);
    if (content !== undefined) item.textContent = content;
    if (className) item.className = className;
    return item;
  }

  function displayText(value, fallback = unknown) {
    if (typeof value === "string" && value.trim()) return value;
    if (typeof value === "number" && Number.isFinite(value)) return String(value);
    return fallback;
  }

  function numeric(value) {
    if (typeof value === "string" && value.trim()) value = Number(value);
    return typeof value === "number" && Number.isFinite(value) ? value : null;
  }

  function format(value, key) {
    const number = numeric(value);
    if (number === null) return "—";
    if (ratioKeys.has(key)) return percentage.format(number);
    return decimal.format(number) + (key === "p95_ms" || key === "p50_ms" ? " мс" : "");
  }

  function label(labels, key) {
    return typeof key === "string" && Object.hasOwn(labels, key) ? labels[key] : displayText(key);
  }

  function records(value) {
    return Array.isArray(value) ? value.filter((row) => row && typeof row === "object" && !Array.isArray(row)) : [];
  }

  function empty(container, message = "За выбранный период данных нет.") {
    container.replaceChildren(element("p", message, "empty-data"));
  }

  function table(container, name, rows, columns, sortKey) {
    if (!rows.length) {
      empty(container);
      return;
    }
    const scroll = element("div", undefined, "table-scroll");
    scroll.tabIndex = 0;
    scroll.setAttribute("role", "region");
    scroll.setAttribute("aria-label", name);
    const table = element("table", undefined, "data-table");
    table.createCaption().textContent = name;
    const headings = table.createTHead().insertRow();
    for (const [title, , isNumber, field] of columns) {
      const heading = element("th", title, isNumber ? "numeric" : undefined);
      heading.scope = "col";
      if (sortKey && field === sortKey) heading.setAttribute("aria-sort", "descending");
      headings.append(heading);
    }
    const body = table.createTBody();
    for (const row of rows) {
      const line = body.insertRow();
      for (const [index, [, value, isNumber]] of columns.entries()) {
        const cell = element(index === 0 ? "th" : "td", undefined, isNumber ? "numeric" : undefined);
        if (index === 0) cell.scope = "row";
        cell.append(value(row));
        line.append(cell);
      }
    }
    scroll.append(table);
    container.replaceChildren(scroll);
  }

  function labeledCell(text, detail) {
    const cell = document.createDocumentFragment();
    cell.append(text);
    if (detail) cell.append(element("small", detail));
    return cell;
  }

  function fraction(numerator, denominator, noun = "") {
    if (numeric(numerator) === null || numeric(denominator) === null) return "";
    return [format(numerator) + " из " + format(denominator), noun].filter(Boolean).join(" ");
  }

  function resolvedSearches(data) {
    const matched = numeric(data.ok);
    const unmatched = numeric(data.no_match);
    return matched === null || unmatched === null ? null : matched + unmatched;
  }

  function reportDates(period) {
    const from = typeof period?.from === "string" ? day(period.from.slice(0, 10)) : "";
    const to = typeof period?.to === "string" ? day(period.to.slice(0, 10)) : "";
    return from && to ? [from, ...(from === to ? [] : [to])].join(" — ") + " (UTC)" : "";
  }

  function overviewDenominators(data) {
    const resolved = resolvedSearches(data);
    const impressions = numeric(data.impressions);
    return {
      no_match_rate: resolved > 0 ? fraction(data.no_match, resolved, "завершённых поисков") : "Нет поисков с исходом в выдаче",
      ctr: impressions > 0 ? fraction(data.rendered_clicks, impressions, "видимых показов") : "Нет видимых показов",
    };
  }

  function renderOverview(data, period, comparison, compareRequested) {
    const list = get("overview");
    list.replaceChildren();
    const routeName = period?.route ? label(routeLabels, period.route) : "Все маршруты";
    get("report-period").textContent = [reportDates(period), routeName].filter(Boolean).join(" · ");
    const earlier = compareRequested ? comparison?.overview : undefined;
    const comparisonPeriod = get("comparison-period");
    comparisonPeriod.hidden = !compareRequested;
    comparisonPeriod.textContent = earlier
      ? ["Предыдущий период", reportDates(comparison.period)].filter(Boolean).join(" · ")
      : "Данные за предыдущий период недоступны.";
    const denominators = overviewDenominators(data);
    const earlierDenominators = earlier ? overviewDenominators(earlier) : {};
    const metricsToShow = [
      ["searches", "Запросы", numeric(data.searches) === 0 ? "За выбранный период" : "Все отправленные запросы"],
      ["no_match_rate", "Без совпадений", denominators.no_match_rate],
      ["ctr", "Показы с переходом", denominators.ctr],
      ["p95_ms", "Задержка p95", "95% запросов обработано за это время или быстрее"],
    ];
    for (const [key, title, explanation] of metricsToShow) {
      const item = element("div", undefined, "metric");
      const value = numeric(data[key]);
      const count = element("dd", value === null ? unknown : format(value, key), "metric-value");
      if (value === null) count.dataset.missing = "";
      item.append(element("dt", title), count);
      if (explanation) item.append(element("dd", explanation, "metric-context"));
      if (earlier) {
        const previous = element("dd", undefined, "metric-previous");
        const earlierValue = numeric(earlier[key]);
        previous.append(element("span", "Ранее"), element("strong", earlierValue === null ? unknown : format(earlierValue, key)));
        if (earlierDenominators[key]) previous.append(element("small", earlierDenominators[key]));
        item.append(previous);
      }
      list.append(item);
    }
    get("report-empty").hidden = numeric(data.searches) !== 0;
  }

  function renderWarnings(warnings) {
    const messages = Array.isArray(warnings) ? warnings.map((warning) => {
      if (typeof warning === "string") return label(warningLabels, warning);
      if (!warning || typeof warning !== "object") return "";
      const { code, message } = warning;
      return typeof code === "string" && Object.hasOwn(warningLabels, code)
        ? warningLabels[code]
        : displayText(message, displayText(code, ""));
    }).filter(Boolean) : [];
    const list = get("warnings");
    list.replaceChildren(...messages.map((message) => element("li", message)));
    get("coverage").hidden = !messages.length;
  }

  function renderFunnel(rows, overview) {
    const container = get("funnel");
    const total = numeric(overview.searches);
    if (total === 0) {
      empty(container, "Этапы появятся после первого поискового запроса в периоде.");
      return;
    }
    if (!rows.length) {
      empty(container, "Путь запроса появится после сбора событий выдачи.");
      return;
    }
    const list = element("dl", undefined, "funnel-list");
    for (const row of rows) {
      const value = numeric(row.searches ?? row.count);
      const item = element("div", undefined, "funnel-row");
      const number = element("dd", undefined, "funnel-value");
      number.append(element("span", value === null ? unknown : (fraction(value, total) || format(value))));
      if (value !== null && total > 0) number.append(element("strong", percentage.format(value / total)));
      item.append(element("dt", label(stages, row.stage ?? row.label)), number);
      if (value !== null && total > 0) {
        const visual = element("dd", undefined, "funnel-visual");
        const bar = element("meter", undefined, "funnel-meter");
        bar.max = total;
        bar.value = Math.min(value, total);
        visual.setAttribute("aria-hidden", "true");
        visual.append(bar);
        item.append(visual);
      }
      list.append(item);
    }
    container.replaceChildren(list);
  }

  function breakdown(container, rows, titles, emptyMessage, limit = 6) {
    if (!rows.length) {
      empty(container, emptyMessage);
      return;
    }
    const listOf = (items) => {
      const list = element("ul", undefined, "breakdown");
      list.setAttribute("role", "list");
      for (const row of items) {
        const [title, subtitle] = titles(row);
        const item = element("li", undefined, "breakdown-row");
        const name = element("span", undefined, "breakdown-name");
        name.append(labeledCell(title, subtitle));
        const amount = element("span", format(row.searches), "breakdown-count");
        item.append(name, amount);
        list.append(item);
      }
      return list;
    };
    container.replaceChildren(listOf(rows.slice(0, limit)));
    if (rows.length > limit) {
      const more = element("details", undefined, "data-disclosure");
      more.append(element("summary", "Показать ещё " + format(rows.length - limit)), listOf(rows.slice(limit)));
      container.append(more);
    }
  }

  function renderSegments() {
    const by = segmentBy.value;
    const rows = [...(chartRows[by] ?? [])].sort((a, b) => (numeric(b.searches) ?? 0) - (numeric(a.searches) ?? 0));
    breakdown(get("segments"), rows, (row) => {
      const resolved = resolvedSearches(row);
      const description = by === "route" && resolved > 0 ? fraction(row.no_match, resolved, "без совпадений") : "";
      return [label(by === "route" ? routeLabels : statusLabels, row[by]), description];
    }, "За выбранный период запросов в этих сегментах нет.");
  }

  function productRate(value, numerator, denominator, noun, threshold) {
    if (numeric(value) === null) return unknown;
    const cell = labeledCell(percentage.format(value), fraction(numerator, denominator, noun));
    if (threshold !== undefined && denominator > 0 && denominator < threshold) {
      cell.append(element("small", "Малая выборка", "low-sample"));
    }
    return cell;
  }

  function renderProducts() {
    const rows = records(productRanking?.items);
    const byPosition = productRanking?.view === "position";
    const threshold = productRanking?.low_sample_threshold;
    get("products-scroll-hint").hidden = !rows.length;
    productsMore.hidden = rows.length <= 6;
    productsMore.setAttribute("aria-expanded", String(expandedProducts));
    productsMore.textContent = expandedProducts ? "Свернуть список" : "Показать ещё " + format(rows.length - 6);
    if (!rows.length) {
      empty(get("products"), "В выбранном периоде поисковые предложения не выдавались.");
      return;
    }
    const columns = [
      ["Предложение", (row) => {
        const detail = byPosition ? label(placementLabels, row.result_group) + " · позиция " + format(row.position)
          : (row.title ? displayText(row.offer_id, "") : "");
        return labeledCell(displayText(row.title, displayText(row.offer_id)), detail);
      }],
      ["Видимые показы", (row) => labeledCell(format(row.impressions), "из " + format(row.served_results) + " выданных"), true, "impressions"],
      ["Переходы", (row) => format(row.clicks), true, "clicks"],
      ["CTR", (row) => productRate(row.ctr, row.rendered_clicks, row.impressions, "показов", threshold), true, "ctr"],
      ["Интерес к КП", (row) => format(row.quote_requests), true, "quote_requests"],
      ["Оплаченные заказы", (row) => numeric(row.linked_purchases) === null ? unknown : format(row.linked_purchases), true, "linked_purchases"],
      ["Конверсия в оплату", (row) => productRate(row.paid_conversion, row.searches_with_linked_purchase,
        row.searches_with_order_status, "со статусом", threshold), true, "paid_conversion"],
      ["Охват статусов", (row) => productRate(row.payment_search_coverage, row.searches_with_order_status,
        row.searches, "поисков"), true],
    ];
    table(get("products"), "Популярность и эффективность предложений", expandedProducts ? rows : rows.slice(0, 6),
      columns, productRanking.sort);
  }

  async function loadProducts() {
    if (!reportParams || !productRows.length) return;
    productRequest?.abort();
    const controller = new AbortController();
    productRequest = controller;
    const timeout = window.setTimeout(() => controller.abort(), 20000);
    const params = new URLSearchParams(reportParams);
    params.set("view", productView.value);
    params.set("sort", productSort.value);
    params.set("limit", productView.value === "position" ? "100" : "30");
    const container = get("products");
    container.replaceChildren();
    container.setAttribute("aria-busy", "true");
    productsMore.hidden = true;
    get("products-scroll-hint").hidden = true;
    productsStatus.textContent = "Загружаем показатели предложений…";
    try {
      const response = await getReport("products", params, token.value.trim(), controller.signal);
      if (productRequest !== controller) return;
      if (response.status === 401 || response.status === 403) {
        productsStatus.textContent = "Введите токен доступа снова и загрузите отчёт.";
        return;
      }
      if (!response.ok) throw new Error("Product ranking request failed");
      const data = await response.json();
      if (productRequest !== controller) return;
      if (!Array.isArray(data?.items)) throw new Error("Unexpected product ranking response");
      productRanking = data;
      expandedProducts = false;
      renderProducts();
      productsStatus.textContent = data.has_more ? "Первые " + format(data.items.length) + " по выбранной сортировке."
        : data.items.length ? "Показатели обновлены." : "";
    } catch {
      if (productRequest === controller) {
        productsStatus.textContent = "Не удалось загрузить показатели предложений. Повторите загрузку отчёта.";
      }
    } finally {
      window.clearTimeout(timeout);
      if (productRequest === controller) {
        productRequest = undefined;
        container.removeAttribute("aria-busy");
      }
    }
  }

  function revenueLabel(amount, currency) {
    if (typeof amount !== "string" || !/^\d+(?:\.\d{1,6})?$/.test(amount)) return unknown;
    const [whole, part] = amount.split(".");
    return decimal.format(BigInt(whole)) + (part ? "," + part : "") + " " + currency;
  }

  function renderCommerce(data) {
    const rows = records(data.items);
    if (!rows.length) {
      empty(commerceProducts, "За выбранный период нет данных о продажах или подтверждённых отзывов.");
      return;
    }
    const columns = [
      ["Предложение", (row) => labeledCell(displayText(row.title, row.offer_id), displayText(row.sku, ""))],
      ["Оплаченные заказы", (row) => row.sales ? format(row.sales.paid_orders) : unknown, true, "sales"],
      ["Продано, шт.", (row) => row.sales ? labeledCell(
        numeric(row.sales.net_units) === null ? unknown : format(row.sales.net_units),
        fraction(row.sales.quantity_lines, row.sales.observed_lines, "строк с количеством"),
      ) : unknown, true],
      ["Выручка", (row) => {
        if (!row.sales || !Array.isArray(row.sales.revenue)) return unknown;
        const totals = document.createDocumentFragment();
        for (const entry of records(row.sales.revenue)) {
          const currency = displayText(entry.currency, "");
          const amount = revenueLabel(entry.net_revenue, currency);
          const label = amount === unknown && currency ? unknown + " · " + currency : amount;
          const cell = element("div");
          cell.append(labeledCell(label, fraction(entry.known_lines, entry.observed_lines, "строк с суммой")));
          totals.append(cell);
        }
        return totals;
      }, true],
      ["Оценка и число отзывов", (row) => {
        if (!row.feedback) return unknown;
        const rating = labeledCell(format(row.feedback.average_rating) + " из " + format(data.rating_scale?.[1]),
          "Оценок: " + format(row.feedback.rating_count));
        if (row.feedback.rating_count < data.low_sample_threshold) rating.append(element("small", "Малая выборка"));
        return rating;
      }, true, "reviews"],
    ];
    table(commerceProducts, "Продажи и подтверждённые отзывы", rows, columns, data.sort);
  }

  async function loadCommerce() {
    if (!reportParams) return;
    commerceRequest?.abort();
    const controller = new AbortController();
    commerceRequest = controller;
    const timeout = window.setTimeout(() => controller.abort(), 20000);
    const params = new URLSearchParams(reportParams);
    params.delete("route");
    params.set("sort", get("commerce-sort").value);
    const offer = get("commerce-offer").value.trim();
    if (offer) params.set("offer_id", offer);
    commerceProducts.replaceChildren();
    commerceProducts.setAttribute("aria-busy", "true");
    commerceStatus.textContent = "Загружаем продажи и отзывы…";
    try {
      const response = await getReport("commerce", params, token.value.trim(), controller.signal);
      if (commerceRequest !== controller) return;
      if (response.status === 401 || response.status === 403) {
        commerceStatus.textContent = "Введите токен доступа снова и загрузите отчёт.";
        return;
      }
      if (!response.ok) throw new Error("Commerce report request failed");
      const data = await response.json();
      if (commerceRequest !== controller) return;
      if (!Array.isArray(data?.items)) throw new Error("Unexpected commerce response");
      renderCommerce(data);
      commerceStatus.textContent = data.has_more ? "Первые " + format(data.items.length) + " по выбранной сортировке." : "";
    } catch {
      if (commerceRequest === controller) commerceStatus.textContent = "Не удалось загрузить продажи и отзывы. Повторите запрос.";
    } finally {
      window.clearTimeout(timeout);
      if (commerceRequest === controller) {
        commerceRequest = undefined;
        commerceProducts.removeAttribute("aria-busy");
      }
    }
  }

  function day(value) {
    const raw = displayText(value);
    if (!/^\d{4}-\d{2}-\d{2}$/.test(raw)) return raw;
    const parsed = new Date(raw + "T00:00:00Z");
    return Number.isNaN(parsed.getTime()) ? raw : dateFormat.format(parsed);
  }

  function timestamp(value) {
    if (typeof value !== "string" || !value) return "—";
    const parsed = new Date(value);
    return Number.isNaN(parsed.getTime()) ? "—" : timeFormat.format(parsed) + " UTC";
  }

  function getReport(resource, params, bearer, signal) {
    return fetch("../api/v1/analytics/" + resource + "?" + params, {
      headers: { Authorization: "Bearer " + bearer, Accept: "application/json" },
      cache: "no-store", credentials: "omit", redirect: "error", signal,
    });
  }

  function outcomeMetric(list, title, value, note) {
    const item = element("div", undefined, "outcome-metric");
    item.append(element("dt", title), element("dd", value === null ? unknown : format(value), "outcome-value"));
    if (note) item.append(element("dd", note, "section-note"));
    list.append(item);
  }

  function renderOrders(data, overview) {
    orderDetail.open = false;
    orderRows = [];
    ordersLoaded = false;
    nextOrderOffset = undefined;
    loadedOrderOffer = "";
    get("order-rows").replaceChildren();
    get("order-rows").removeAttribute("aria-busy");
    get("order-status").textContent = "";
    ordersMore.hidden = true;
    ordersMore.removeAttribute("aria-disabled");
    const paid = data.payment_coverage?.status === "unavailable" ? null : numeric(overview.linked_purchases);
    const crmCount = numeric(overview.linked_crm_records);
    const crmStatus = data.crm_coverage?.status;
    const crm = crmStatus !== "unavailable" && (crmCount > 0 || crmStatus === "observed") ? crmCount : null;
    const list = element("dl", undefined, "order-summary");
    const orderNote = paid === null ? "За период нет связанных заказов с наблюдаемым статусом оплаты."
      : fraction(paid, data.payment_coverage?.linked_orders ?? overview.linked_orders, "связанных заказов со статусом");
    outcomeMetric(list, "Оплаченные заказы, связанные с поиском", paid, orderNote);
    outcomeMetric(list, "Связанные записи CRM", crm,
      crm === null ? "Данные CRM недоступны за этот период." : "Записи отражают работу с клиентом и учитываются отдельно от оплат.");
    get("order-summary").replaceChildren(list);
    orderDetail.hidden = !(paid > 0 && data.payment_coverage?.status === "observed");
    const offers = productRows.filter((row) => row.offer_id != null && String(row.offer_id).trim());
    orderOffer.replaceChildren(new Option("Все предложения", ""), ...offers.map((row) => (
      new Option(displayText(row.title, String(row.offer_id)), String(row.offer_id))
    )));
    orderOffer.disabled = !offers.length;
  }

  async function loadOrders(offset, offerId) {
    if (!reportParams || orderDetail.hidden) return;
    orderRequest?.abort();
    const controller = new AbortController();
    orderRequest = controller;
    const timeout = window.setTimeout(() => controller.abort(), 20000);
    const params = new URLSearchParams(reportParams);
    params.set("stage", "paid");
    params.set("offset", offset);
    params.set("limit", 10);
    if (offerId) params.set("offer_id", offerId);
    const message = get("order-status");
    message.textContent = "Загружаем оплаченные заказы…";
    const container = get("order-rows");
    const firstNewRow = orderRows.length;
    const focusNewRow = offset !== 0 && ordersMore.matches(":focus");
    if (offset === 0) ordersMore.hidden = true;
    ordersMore.setAttribute("aria-disabled", "true");
    container.setAttribute("aria-busy", "true");
    if (offset === 0) {
      orderRows = [];
      get("order-rows").replaceChildren();
    }
    try {
      const response = await getReport("journeys", params, token.value.trim(), controller.signal);
      if (orderRequest !== controller) return;
      if (response.status === 401 || response.status === 403) {
        message.textContent = "Введите токен доступа снова, чтобы открыть детализацию.";
        return;
      }
      if (!response.ok) throw new Error("Order detail request failed");
      const data = await response.json();
      if (orderRequest !== controller) return;
      if (!Array.isArray(data?.items)) throw new Error("Unexpected order detail response");
      ordersLoaded = true;
      loadedOrderOffer = offerId;
      orderRows = [...orderRows, ...records(data.items)];
      nextOrderOffset = Number.isSafeInteger(data.next_offset) && data.next_offset > offset ? data.next_offset : undefined;
      ordersMore.hidden = nextOrderOffset === undefined;
      message.textContent = orderRows.length ? "Показано заказов: " + format(orderRows.length) : "";
      if (!orderRows.length) {
        empty(container, "В выбранном сегменте оплаченных заказов нет.");
        return;
      }
      table(container, "Связанные оплаченные заказы", orderRows, [
        ["Заказ", (row) => labeledCell(displayText(row.order?.order_id), label(paymentLabels, row.order?.status))],
        ["Предложение", (row) => labeledCell(displayText(row.title, displayText(row.offer_id)), displayText(row.sku, ""))],
        ["Позиция в выдаче", (row) => labeledCell(label(placementLabels, row.result_group), "Позиция " + format(row.position))],
        ["Время статуса", (row) => timestamp(row.order?.occurred_at)],
      ]);
      const firstNewHeading = container.querySelectorAll("tbody th")[firstNewRow];
      if (focusNewRow && firstNewHeading) {
        firstNewHeading.tabIndex = -1;
        firstNewHeading.focus();
      }
    } catch {
      if (orderRequest !== controller) return;
      message.textContent = "Не удалось загрузить детализацию. Повторите загрузку.";
      ordersMore.hidden = offset === 0;
    } finally {
      window.clearTimeout(timeout);
      if (orderRequest === controller) {
        orderRequest = undefined;
        ordersMore.removeAttribute("aria-disabled");
        container.removeAttribute("aria-busy");
      }
    }
  }

  function renderChart() {
    const key = chart.value;
    const group = chartGroups[chartGroup.value];
    const points = chartRows[chartGroup.value].map((row) => ({
      label: group.format(row[group.key]), value: numeric(row[key]),
    }));
    if (!key || !points.some((point) => point.value !== null)) {
      empty(chartContent, "Этот показатель пока недоступен для выбранной группировки.");
      return;
    }
    const maximum = Math.max(0, ...points.map((point) => point.value ?? 0));
    const graph = element("div");
    graph.setAttribute("aria-hidden", "true");
    const bars = element("div", undefined, "chart-bars");
    for (const point of points) {
      const bar = element("div", undefined, "chart-bar");
      const height = maximum > 0 && point.value !== null ? Math.max(0, point.value / maximum) * 100 : 0;
      bar.style.setProperty("--bar-height", height + "%");
      bar.title = point.label + " · " + format(point.value, key);
      bars.append(bar);
    }
    const axis = element("div", undefined, "chart-axis");
    axis.append(element("span", points[0].label));
    if (points.length > 1) axis.append(element("span", points[points.length - 1].label));
    graph.append(element("p", maximum === 0 ? "Все значения — 0" : "Шкала от 0 до " + format(maximum, key), "chart-caption"), bars, axis);

    const data = element("details", undefined, "data-disclosure");
    data.open = chartContent.querySelector("details")?.open ?? false;
    const values = element("div");
    data.append(element("summary", "Значения " + group.title), values);
    table(values, metrics[key] + " " + group.title, points, [
      [group.label, (point) => point.label],
      [metrics[key], (point) => format(point.value, key), true],
    ]);
    chartContent.replaceChildren(graph, data);
  }

  function setChartOptions() {
    const previous = chart.value;
    const rows = chartRows[chartGroup.value] ?? [];
    const available = chartKeys.filter((key) => rows.some((row) => numeric(row[key]) !== null));
    chart.replaceChildren(...available.map((key) => new Option(metrics[key], key)));
    chart.disabled = !available.length;
    if (!available.length) chart.append(new Option(unknown, ""));
    if (available.includes(previous)) chart.value = previous;
    renderChart();
  }

  function render(data, compareRequested) {
    const overview = data.overview && typeof data.overview === "object" ? data.overview : {};
    renderOverview(overview, data.period, data.comparison, compareRequested);
    renderWarnings(data.warnings);
    renderFunnel(records(data.conversion?.stages ?? data.funnel), overview);
    const reasonRows = records(data.reasons).map((row) => ({ ...row, searches: row.searches ?? row.count }));
    breakdown(get("reasons"), reasonRows, (row) => [
      label(reasons, row.reason),
      [row.status && label(statusLabels, row.status), row.route && label(routeLabels, row.route)].filter(Boolean).join(" · "),
    ], "За период не зафиксировано запросов без совпадений, уточнений или ошибок.");
    productRows = records(data.products);
    const hasPositions = records(data.product_positions).length > 0;
    get("product-view-field").hidden = !hasPositions;
    get("product-sort-field").hidden = !productRows.length;
    if (!hasPositions) productView.value = "offer";
    productRanking = undefined;
    expandedProducts = false;
    productsStatus.textContent = "";
    if (productRows.length) void loadProducts();
    else renderProducts();
    void loadCommerce();
    renderOrders(data, overview);
    const terms = records(data.terms);
    get("terms-panel").hidden = !terms.length;
    table(get("terms"), "Термины запросов", terms, [
      ["Термин", (row) => displayText(row.term)],
      ["Запросы", (row) => format(row.searches), true],
      ["Без совпадений", (row) => format(row.no_match), true],
      ["Уточнения", (row) => format(row.clarify), true],
    ]);

    chartRows = { day: records(data.series), route: records(data.routes), status: records(data.statuses) };
    const routeChoices = Array.isArray(data.chart_options?.routes) ? data.chart_options.routes : [];
    const selected = route.value;
    route.replaceChildren(new Option("Все маршруты", ""), ...routeChoices.filter((value) => typeof value === "string")
      .map((value) => new Option(label(routeLabels, value), value)));
    if (routeChoices.includes(selected)) route.value = selected;
    get("route-field").hidden = !routeChoices.length;
    renderSegments();
    setChartOptions();
  }

  function announce(message, error = false) {
    status.toggleAttribute("data-error", error);
    status.textContent = message;
  }

  chart.addEventListener("change", renderChart);
  chartGroup.addEventListener("change", setChartOptions);
  segmentBy.addEventListener("change", renderSegments);
  productView.addEventListener("change", loadProducts);
  productSort.addEventListener("change", loadProducts);
  commerceFilter.addEventListener("submit", (event) => {
    event.preventDefault();
    void loadCommerce();
  });
  productsMore.addEventListener("click", () => {
    expandedProducts = !expandedProducts;
    renderProducts();
  });
  orderDetail.addEventListener("toggle", () => {
    if (orderDetail.open && !orderDetail.hidden && !orderRequest && !ordersLoaded) void loadOrders(0, "");
  });
  orderFilter.addEventListener("submit", (event) => {
    event.preventDefault();
    void loadOrders(0, orderOffer.value);
  });
  ordersMore.addEventListener("click", () => {
    if (!orderRequest && nextOrderOffset !== undefined) void loadOrders(nextOrderOffset, loadedOrderOffer);
  });
  token.addEventListener("input", () => token.setCustomValidity(""));
  token.addEventListener("invalid", () => {
    if (!token.value.trim()) token.setCustomValidity("Введите токен доступа.");
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const bearer = token.value.trim();
    if (!bearer) {
      token.setCustomValidity("Введите токен доступа.");
      token.reportValidity();
      return;
    }
    activeRequest?.abort();
    orderRequest?.abort();
    productRequest?.abort();
    commerceRequest?.abort();
    orderRequest = undefined;
    productRequest = undefined;
    commerceRequest = undefined;
    get("products").removeAttribute("aria-busy");
    commerceProducts.removeAttribute("aria-busy");
    reportParams = undefined;
    const controller = new AbortController();
    activeRequest = controller;
    const period = days.value;
    const params = new URLSearchParams({ days: period });
    if (route.value) params.set("route", route.value);
    if (compare.checked) params.set("compare", "previous");
    const timeout = window.setTimeout(() => controller.abort(), 20000);
    dashboard.hidden = true;
    dashboard.setAttribute("aria-busy", "true");
    announce("Загружаем отчёт…");
    try {
      const response = await getReport("dashboard", params, bearer, controller.signal);
      if (activeRequest !== controller) return;
      if (response.status === 401 || response.status === 403) {
        announce("Доступ отклонён. Проверьте токен и повторите загрузку.", true);
        return;
      }
      if (!response.ok) throw new Error("Dashboard request failed");
      const data = await response.json();
      if (activeRequest !== controller) return;
      if (!data || typeof data !== "object" || Array.isArray(data)) throw new Error("Unexpected dashboard response");
      reportParams = new URLSearchParams(params);
      reportParams.delete("compare");
      if (typeof data.period?.to === "string" && !Number.isNaN(Date.parse(data.period.to))) {
        reportParams.set("as_of", data.period.to);
      }
      render(data, params.has("compare"));
      dashboard.hidden = false;
      announce("Отчёт за " + period + " дней загружен.");
    } catch {
      if (activeRequest === controller) {
        announce(controller.signal.aborted ? "Загрузка заняла слишком много времени. Повторите попытку."
          : "Не удалось загрузить отчёт. Повторите попытку.", true);
      }
    } finally {
      window.clearTimeout(timeout);
      if (activeRequest === controller) {
        dashboard.removeAttribute("aria-busy");
        activeRequest = undefined;
      }
    }
  });
})();
