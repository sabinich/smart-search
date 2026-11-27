import { chartValue, dayPoint, renderAnalyticsChart } from "./analytics-chart.js";
import { createHourlyActivity } from "./analytics-hourly.js";

(() => {
  "use strict";

  const get = (id) => document.getElementById(id);
  const form = get("dashboard-form");
  const token = get("token");
  const days = get("days");
  const route = get("route");
  const filterUse = get("filter-use");
  const closeReport = get("close-report");
  const reasonStatus = get("reason-status");
  const productGroup = get("product-group");
  const placementDetail = get("placement-detail");
  const placementStage = get("placement-stage");
  const placementMore = get("placement-more");
  const compare = get("compare");
  const status = get("dashboard-status");
  const dashboard = get("dashboard");
  const chart = get("chart");
  const chartGroup = get("chart-group");
  const chartContent = get("chart-content");
  const hourly = createHourlyActivity();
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
  const timeFormat = new Intl.DateTimeFormat("ru-RU", {
    day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", timeZone: "UTC",
  });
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
    other: "Другая причина",
    empty_query: "Пустой запрос", invalid_filters: "Недопустимые фильтры",
    ambiguous_recovery: "Несколько вариантов уточнения",
    semantic_unavailable: "Семантический поиск недоступен",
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
  const filterLabels = { with_filters: "С фильтрами", without_filters: "Без фильтров" };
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
  let placementRequest;
  let selectedPlacement;
  let placementOrigin;
  let placementRows = [];
  let nextPlacementOffset;
  let reasonRows = [];
  let activeOverview;
  let orderRequest;
  let productRequest;
  let commerceRequest;
  let reportParams;
  let ordersLoaded = false;
  let loadedOrderOffer = "";
  let nextOrderOffset;
  let orderRows = [];
  let chartPeriod;
  let chartRows = { day: [], route: [], status: [] };
  let productRows = [];
  let productRanking;
  let expandedProducts = false;
  const chartGroups = {
    day: { label: "Дата (UTC)", title: "по дням" },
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
    return period?.from && period?.to ? timestamp(period.from, false) + " — " + timestamp(period.to) : "";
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
    const filterName = filterLabels[period?.filter_use] ?? "Все запросы";
    get("report-period").textContent = [reportDates(period), routeName, filterName].filter(Boolean).join(" · ");
    const latest = Date.parse(data.latest_search_at);
    const stale = Date.parse(period?.to) - latest >= 86400000;
    const freshness = get("freshness");
    freshness.toggleAttribute("data-stale", stale);
    freshness.textContent = Number.isFinite(latest)
      ? "Последний запрос в выборке " + timestamp(data.latest_search_at) + (stale ? " · Более суток до конца периода" : "")
      : "";
    const earlier = compareRequested ? comparison?.overview : undefined;
    const comparisonPeriod = get("comparison-period");
    comparisonPeriod.hidden = !compareRequested;
    comparisonPeriod.textContent = earlier
      ? ["Предыдущий период", reportDates(comparison.period)].filter(Boolean).join(" · ")
      : "Данные за предыдущий период недоступны.";
    const denominators = overviewDenominators(data);
    const earlierDenominators = earlier ? overviewDenominators(earlier) : {};
    const metricsToShow = [
      ["searches", "Запросы", "Зарегистрированные запросы"],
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

  function renderLosses(overview) {
    const container = get("search-losses");
    const total = numeric(overview.searches);
    if (!total) {
      empty(container, "Нет запросов по выбранным условиям. Измените период или сбросьте фильтры.");
      return;
    }
    const served = overview.searches_with_results;
    const seen = overview.searches_with_impressions;
    const paired = overview.searches_with_rendered_clicks;
    if ([served, seen, paired].some((value) => numeric(value) === null)) {
      empty(container, "Нет данных об охвате выдачи.");
      return;
    }
    const groups = [
      ["Без выданных карточек", total - served, "no-results"],
      ["Карточки выданы, показ не зафиксирован", served - seen, "unseen"],
      ["Есть показ, переход с показанной позиции не зафиксирован", seen - paired, "no-click"],
      ["Есть показ и переход на той же позиции", paired, "clicked"],
    ];
    const bar = element("div", undefined, "loss-strip");
    bar.setAttribute("aria-hidden", "true");
    const list = element("dl", undefined, "loss-list");
    for (const [title, count, tone] of groups) {
      if (count > 0) {
        const segment = element("span", undefined, tone);
        segment.style.flexGrow = count;
        bar.append(segment);
      }
      const row = element("div", undefined, tone);
      const value = element("dd", undefined);
      value.append(element("strong", format(count)), element("span", percentage.format(count / total)));
      row.append(element("dt", title), value);
      list.append(row);
    }
    container.replaceChildren(bar, list);
    const unpaired = overview.clicks - overview.rendered_clicks;
    if (unpaired > 0) {
      container.append(element("p", "Позиции с переходом без зарегистрированного показа — " + format(unpaired) + ".",
        "section-note"));
    }
    if (served && !seen) {
      container.append(element("p", "В этой выборке видимые показы не зарегистрированы.", "section-note"));
    }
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

  function renderReasons() {
    const selected = reasonStatus.value;
    const statusKey = selected === "error" ? "errors" : selected;
    const total = selected ? activeOverview?.[statusKey] :
      (activeOverview?.no_match ?? 0) + (activeOverview?.clarify ?? 0) + (activeOverview?.errors ?? 0);
    const rows = reasonRows.filter((row) => !selected || row.status === selected);
    get("reason-scope").textContent = numeric(total) === null ? "" :
      fraction(rows.reduce((sum, row) => sum + row.searches, 0), total, "запросов в списке причин");
    breakdown(get("reasons"), rows, (row) => [
      label(reasons, row.reason),
      [label(statusLabels, row.status), label(routeLabels, row.route)].join(" · "),
    ], total > 0 ? "Этот исход за пределами списка частых причин." : "За период таких исходов нет.");
  }

  function detailButton(title, callback) {
    const button = element("button", title, "report-link");
    button.type = "button";
    button.addEventListener("click", callback);
    return button;
  }

  function renderPlacementGroups(rows) {
    get("placement-scroll-hint").hidden = !rows.length;
    table(get("placement-groups"), "Эффективность групп карточек", rows, [
      ["Группа", (row) => detailButton(label(placementLabels, row.result_group), () => {
        productGroup.value = row.result_group;
        get("products-heading").focus();
        void loadProducts();
      })],
      ["Видимые показы", (row) => labeledCell(format(row.impressions), "из " + format(row.served_results) + " позиций"), true],
      ["CTR", (row) => productRate(row.ctr, row.rendered_clicks, row.impressions, "показов", 10), true],
      ["Интерес к КП", (row) => format(row.quote_requests), true],
      ["Связанные оплаты", (row) => numeric(row.linked_purchases) === null ? unknown :
        labeledCell(format(row.linked_purchases), "из " + format(row.linked_orders) + " заказов со статусом"), true],
    ]);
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
      empty(get("products"), productGroup.value ? "В этой группе за период нет предложений." :
        "За период в выбранной выборке нет выданных предложений.");
      return;
    }
    const columns = [
      ["Предложение", (row) => {
        const detail = byPosition ? label(placementLabels, row.result_group) + " · позиция " + format(row.position)
          : (row.title ? displayText(row.offer_id, "") : "");
        const title = displayText(row.title, displayText(row.offer_id));
        const cell = document.createDocumentFragment();
        cell.append(detailButton(title, (event) => openPlacement(row, event.currentTarget)));
        if (detail) cell.append(element("small", detail));
        return cell;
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
    closePlacement();
    productRequest?.abort();
    const controller = new AbortController();
    productRequest = controller;
    const timeout = window.setTimeout(() => controller.abort(), 20000);
    const params = new URLSearchParams(reportParams);
    if (productGroup.value) params.set("result_group", productGroup.value);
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
      if (productRequest !== controller || rejectAccess(response)) return;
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
    params.delete("filter_use");
    params.set("sort", get("commerce-sort").value);
    const offer = get("commerce-offer").value.trim();
    if (offer) params.set("offer_id", offer);
    commerceProducts.replaceChildren();
    commerceProducts.setAttribute("aria-busy", "true");
    commerceStatus.textContent = "Загружаем продажи и отзывы…";
    try {
      const response = await getReport("commerce", params, token.value.trim(), controller.signal);
      if (commerceRequest !== controller || rejectAccess(response)) return;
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

  function timestamp(value, timezone = true) {
    if (typeof value !== "string" || !value) return "—";
    const parsed = new Date(value);
    return Number.isNaN(parsed.getTime()) ? "—" : timeFormat.format(parsed) + (timezone ? " UTC" : "");
  }

  function getReport(resource, params, bearer, signal) {
    return fetch("../api/v1/analytics/" + resource + "?" + params, {
      headers: { Authorization: "Bearer " + bearer, Accept: "application/json" },
      cache: "no-store", credentials: "omit", referrerPolicy: "no-referrer", redirect: "error", signal,
    });
  }

  function closePlacement(restoreFocus = false) {
    placementRequest?.abort();
    placementRequest = undefined;
    selectedPlacement = undefined;
    placementRows = [];
    nextPlacementOffset = undefined;
    placementDetail.hidden = true;
    get("placement-rows").replaceChildren();
    get("placement-rows").removeAttribute("aria-busy");
    get("placement-context").textContent = "";
    get("placement-status").textContent = "";
    placementMore.hidden = true;
    placementMore.removeAttribute("aria-disabled");
    if (restoreFocus) (placementOrigin?.isConnected ? placementOrigin : get("products-heading")).focus();
    placementOrigin = undefined;
  }

  function openPlacement(row, origin) {
    closePlacement();
    selectedPlacement = { offer: row.offer_id, group: row.result_group ?? productGroup.value, position: row.position };
    placementOrigin = origin;
    const group = selectedPlacement.group;
    get("placement-context").textContent = [displayText(row.title, row.offer_id), "ID " + row.offer_id,
      group ? label(placementLabels, group) : "Все группы",
      row.position ? "Позиция " + format(row.position) : "",
      "Срез на " + timestamp(reportParams.get("as_of"))].filter(Boolean).join(" · ");
    placementStage.value = row.clicks > 0 ? "click" : row.impressions > 0 ? "impression" : "served_result";
    placementDetail.hidden = false;
    get("placement-detail-heading").focus();
    void loadPlacement(0);
  }

  async function loadPlacement(offset) {
    if (!reportParams || !selectedPlacement) return;
    placementRequest?.abort();
    const controller = new AbortController();
    placementRequest = controller;
    const timeout = window.setTimeout(() => controller.abort(), 15000);
    const params = new URLSearchParams(reportParams);
    params.set("offer_id", selectedPlacement.offer);
    if (selectedPlacement.group) params.set("result_group", selectedPlacement.group);
    if (selectedPlacement.position) params.set("position", selectedPlacement.position);
    params.set("stage", placementStage.value);
    params.set("limit", "15");
    params.set("offset", String(offset));
    const container = get("placement-rows");
    const message = get("placement-status");
    const focusNewRow = offset > 0 && placementMore.matches(":focus");
    const firstNewRow = placementRows.length;
    if (offset === 0) {
      container.replaceChildren();
      placementRows = [];
      nextPlacementOffset = undefined;
      placementMore.hidden = true;
    }
    placementMore.setAttribute("aria-disabled", "true");
    container.setAttribute("aria-busy", "true");
    message.textContent = "Загружаем события…";
    try {
      const response = await getReport("journeys", params, token.value.trim(), controller.signal);
      if (placementRequest !== controller || rejectAccess(response)) return;
      if (!response.ok) throw new Error("Placement report request failed");
      const data = await response.json();
      if (placementRequest !== controller) return;
      if (!Array.isArray(data?.items)) throw new Error("Unexpected placement report");
      placementRows.push(...data.items);
      nextPlacementOffset = numeric(data.next_offset) ?? undefined;
      placementMore.hidden = nextPlacementOffset === undefined;
      if (placementRows.length) {
        const columns = [
          ["Время запроса", (row) => timestamp(row.submitted_at)],
          ["Группа и позиция", (row) => labeledCell(label(placementLabels, row.result_group), "Позиция " + format(row.position))],
          ["Маршрут", (row) => label(routeLabels, row.route)],
          ["Выдача", (row) => timestamp(row.served_at)],
          ["Показ", (row) => timestamp(row.impressed_at)],
          ["Переход", (row) => timestamp(row.clicked_at)],
          ["Интерес к КП", (row) => timestamp(row.quoted_at)],
        ];
        if (placementStage.value === "paid") columns.push(["Оплата", (row) => timestamp(row.order?.paid_at)]);
        table(container, "События предложения", placementRows, columns);
        const nextRow = container.querySelectorAll("tbody th")[firstNewRow];
        if (focusNewRow && nextRow) {
          nextRow.tabIndex = -1;
          nextRow.focus();
        }
      }
      message.textContent = placementRows.length ? "Строк в списке: " + format(placementRows.length)
        : "На этом этапе событий за период нет. Выберите другой этап.";
    } catch {
      if (placementRequest === controller) message.textContent = "Не удалось загрузить события. Повторите попытку.";
    } finally {
      window.clearTimeout(timeout);
      if (placementRequest === controller) {
        placementRequest = undefined;
        placementMore.removeAttribute("aria-disabled");
        container.removeAttribute("aria-busy");
      }
    }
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
      if (orderRequest !== controller || rejectAccess(response)) return;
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

  function chartDenominator(row, key) {
    if (!ratioKeys.has(key)) return "";
    const definitions = {
      no_match_rate: [row.no_match, resolvedSearches(row), "запросов с исходом в выдаче"],
      ctr: [row.rendered_clicks, row.impressions, "видимых показов"],
      impression_coverage: [row.searches_with_impressions, row.searches_with_results, "запросов с карточками"],
      search_ctr: [row.searches_with_rendered_clicks, row.searches_with_impressions, "запросов с видимым показом"],
      quote_search_rate: [row.searches_with_quote_requests, row.searches, "запросов"],
      paid_search_rate: [row.searches_with_linked_purchase, row.searches, "запросов"],
    };
    const parts = definitions[key];
    return parts && numeric(parts[1]) > 0 ? fraction(...parts) : "";
  }

  function renderChart() {
    const key = chart.value;
    const grouping = chartGroup.value;
    const group = chartGroups[grouping];
    const daily = grouping === "day";
    const unit = ratioKeys.has(key) ? "ratio" : key.endsWith("_ms") ? "ms" : "count";
    const points = chartRows[grouping].map((row) => {
      const label = daily ? null : group.format(row[group.key]);
      return {
        ...(daily ? dayPoint(row.date, chartPeriod) : { label, axisLabel: label }),
        value: numeric(row[key]),
        detail: chartDenominator(row, key),
      };
    });
    const tableWasOpen = chartContent.querySelector("details")?.open ?? false;
    const graph = element("div");
    graph.id = "private-chart";
    renderAnalyticsChart(graph, points, { metric: metrics[key], unit, daily });
    chartContent.replaceChildren(graph);
    if (!points.some((point) => point.value !== null)) return;

    const data = element("details", undefined, "data-disclosure");
    data.open = tableWasOpen;
    const values = element("div");
    data.append(element("summary", "Значения " + group.title), values);
    table(values, metrics[key] + " " + group.title, points, [
      [group.label, (point) => point.label],
      [metrics[key], (point) => chartValue(point.value, unit), true],
    ]);
    chartContent.append(data);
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
    renderLosses(overview);
    activeOverview = overview;
    reasonRows = records(data.reasons).map((row) => ({ ...row, searches: row.searches ?? row.count }));
    renderReasons();
    productRows = records(data.products);
    const byGroup = new Map(records(data.placement_groups).map((row) => [row.result_group, row]));
    const groups = Object.keys(placementLabels).map((group) => byGroup.get(group)).filter(Boolean);
    const groupChoice = productGroup.value;
    productGroup.replaceChildren(new Option("Все группы", ""), ...groups.map((row) =>
      new Option(label(placementLabels, row.result_group), row.result_group)));
    if (groups.some((row) => row.result_group === groupChoice)) productGroup.value = groupChoice;
    get("product-group-field").hidden = !groups.length;
    renderPlacementGroups(groups);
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

    chartPeriod = data.period;
    chartRows = { day: records(data.series), route: records(data.routes), status: records(data.statuses) };
    setRoutes(data.chart_options?.routes);
    renderSegments();
    setChartOptions();
  }

  function setRoutes(values = Object.keys(routeLabels)) {
    const routeChoices = Array.isArray(values) ? values : Object.keys(routeLabels);
    const selected = route.value;
    route.replaceChildren(new Option("Все маршруты", ""), ...routeChoices.filter((value) => typeof value === "string")
      .map((value) => new Option(label(routeLabels, value), value)));
    if (routeChoices.includes(selected)) route.value = selected;
    get("route-field").hidden = !routeChoices.length;
  }

  function announce(message, error = false) {
    status.toggleAttribute("data-error", error);
    status.textContent = message;
  }

  function clearReport(preserveCommerceFilter = false) {
    hourly.clear();
    activeRequest?.abort();
    orderRequest?.abort();
    productRequest?.abort();
    commerceRequest?.abort();
    activeRequest = orderRequest = productRequest = commerceRequest = undefined;
    reportParams = activeOverview = productRanking = undefined;
    chartPeriod = undefined;
    chartRows = { day: [], route: [], status: [] };
    reasonRows = productRows = orderRows = [];
    closePlacement();
    closeReport.hidden = dashboard.hidden = true;
    dashboard.removeAttribute("aria-busy");
    for (const id of ["overview", "report-period", "comparison-period", "freshness", "search-losses",
      "funnel", "chart-content", "reason-scope", "reasons", "terms", "segments", "placement-groups",
      "products", "products-status", "commerce-status", "commerce-products", "order-summary",
      "order-status", "order-rows", "warnings", "order-offer"]) {
      const node = get(id);
      node.replaceChildren();
      node.removeAttribute("aria-busy");
    }
    if (!preserveCommerceFilter) get("commerce-offer").value = "";
  }

  function rejectAccess(response) {
    if (response.status !== 401 && response.status !== 403) return false;
    clearReport();
    token.value = "";
    announce("Доступ отклонён. Введите действующий токен и загрузите отчёт.", true);
    token.focus();
    return true;
  }

  setRoutes();
  chart.addEventListener("change", renderChart);
  chartGroup.addEventListener("change", setChartOptions);
  segmentBy.addEventListener("change", renderSegments);
  reasonStatus.addEventListener("change", renderReasons);
  productGroup.addEventListener("change", loadProducts);
  placementStage.addEventListener("change", () => void loadPlacement(0));
  get("reload-placement").addEventListener("click", () => void loadPlacement(0));
  placementMore.addEventListener("click", () => {
    if (!placementRequest && nextPlacementOffset !== undefined) void loadPlacement(nextPlacementOffset);
  });
  get("close-placement").addEventListener("click", () => closePlacement(true));
  get("placement-commerce").addEventListener("click", () => {
    if (!selectedPlacement) return;
    get("commerce-offer").value = selectedPlacement.offer;
    get("commerce-heading").focus();
    void loadCommerce();
  });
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
  closeReport.addEventListener("click", () => {
    clearReport();
    token.value = "";
    announce("Отчёт закрыт.");
    token.focus();
  });
  token.addEventListener("input", () => {
    token.setCustomValidity("");
    if (reportParams || activeRequest) {
      clearReport();
      announce("Загрузите отчёт с новым токеном.");
    }
  });
  window.addEventListener("pagehide", () => {
    clearReport();
    token.value = "";
    announce("");
  });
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
    clearReport(true);
    const controller = new AbortController();
    activeRequest = controller;
    const period = days.value;
    const params = new URLSearchParams({ days: period });
    if (route.value) params.set("route", route.value);
    if (filterUse.value) params.set("filter_use", filterUse.value);
    if (compare.checked) params.set("compare", "previous");
    const timeout = window.setTimeout(() => controller.abort(), 20000);
    dashboard.hidden = true;
    dashboard.setAttribute("aria-busy", "true");
    announce("Загружаем отчёт…");
    try {
      const response = await getReport("dashboard", params, bearer, controller.signal);
      if (activeRequest !== controller || rejectAccess(response)) return;
      if (!response.ok) throw new Error("Dashboard request failed");
      const data = await response.json();
      if (activeRequest !== controller) return;
      if (!data?.overview || !Number.isFinite(Date.parse(data.period?.to))) throw new Error("Unexpected dashboard response");
      reportParams = new URLSearchParams(params);
      reportParams.delete("compare");
      reportParams.set("as_of", data.period.to);
      render(data, params.has("compare"));
      dashboard.hidden = false;
      closeReport.hidden = false;
      announce("Отчёт загружен.");
      const snapshot = new URLSearchParams(reportParams);
      hourly.setSource(async (timezone, signal) => {
        const activityParams = new URLSearchParams(snapshot);
        activityParams.set("timezone", timezone);
        const response = await getReport("hourly", activityParams, bearer, signal);
        if (signal.aborted || rejectAccess(response) || !response.ok) throw new Error("Hourly activity unavailable");
        const activity = await response.json();
        if (activity.period?.from !== data.period.from || activity.period?.to !== data.period.to) {
          throw new Error("Unexpected activity snapshot");
        }
        return activity;
      });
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
