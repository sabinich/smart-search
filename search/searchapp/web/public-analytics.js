import { dayPoint, renderAnalyticsChart } from "./analytics-chart.js";
import { createHourlyActivity } from "./analytics-hourly.js";

(() => {
  const get = id => document.getElementById(id);
  const number = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
  const format = value => value == null ? "Нет данных" : number.format(value);
  const percent = new Intl.NumberFormat("ru-RU", { style: "percent", maximumFractionDigits: 1 });
  const share = value => value == null ? "Нет данных" : percent.format(value);
  const latency = value => value == null ? "Нет данных" : format(value) + " мс";
  const timestamp = new Intl.DateTimeFormat("ru-RU", {
    day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit", timeZone: "UTC",
  });
  const date = new Intl.DateTimeFormat("ru-RU", { day: "numeric", month: "long", timeZone: "UTC" });
  const hourly = createHourlyActivity();
  const query = new URLSearchParams(location.search);
  const demo = query.get("demo") === "1";
  let active;
  let commerceRankings;

  if (demo) {
    document.title = "Демо аналитики каталога — Softline";
    get("analytics-live-link").removeAttribute("aria-current");
    get("analytics-demo-link").setAttribute("aria-current", "page");
    get("public-intro").hidden = true;
    get("analytics-demo-note").hidden = false;
    get("commerce-panel").hidden = true;
    get("public-report-source").textContent = "Источник данных — учебные поисковые запросы, действия с карточками и связанные демо-заказы.";
    get("ranked-note").textContent = "Демо-оплата связана с конкретной позицией выдачи. Конверсия предложения — доля поисков с оплатой среди поисков с этим предложением и известным статусом демо-заказа.";
    for (const [key, id] of [["days", "days"], ["timezone", "hourly-timezone"], ["metric", "hourly-metric"]]) {
      const control = get(id);
      const saved = query.get(key);
      if (Array.from(control.options).some(option => option.value === saved)) control.value = saved;
      control.addEventListener("change", () => {
        const url = new URL(location.href);
        url.searchParams.set(key, control.value);
        history.replaceState(history.state, "", url);
      });
    }
  }

  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function table(container, headings, rows, title, emptyMessage = "За этот период нет данных.") {
    if (!rows.length) {
      container.replaceChildren(element("p", emptyMessage, "empty-data"));
      container.removeAttribute("tabindex");
      container.removeAttribute("role");
      container.removeAttribute("aria-label");
      return;
    }
    container.tabIndex = 0;
    container.setAttribute("role", "region");
    container.setAttribute("aria-label", title);
    const result = element("table", null, "data-table");
    result.createCaption().textContent = title;
    const header = result.createTHead().insertRow();
    for (const title of headings) {
      const cell = element("th", title);
      cell.scope = "col";
      header.append(cell);
    }
    const body = result.createTBody();
    for (const values of rows) {
      const row = body.insertRow();
      for (const value of values) row.insertCell().textContent = value;
    }
    container.replaceChildren(result);
  }

  function renderSearch(summary, products) {
    get("period").textContent = [summary.period.from, summary.period.to]
      .map(value => timestamp.format(new Date(value))).join(" — ") + " UTC";
    const m = summary.overview;
    const days = summary.series;
    const lastDay = days.findLast(row => row.searches > 0)?.date;
    const today = summary.period.to.slice(0, 10);
    const freshness = get("public-freshness");
    freshness.toggleAttribute("data-stale", Boolean(lastDay && lastDay < today));
    freshness.textContent = lastDay ? "Последний день с запросами — " + date.format(new Date(lastDay)) + " UTC" : "";
    get("public-empty").hidden = m.searches !== 0;
    const paid = demo
      ? ["Доля поисков с оплатой (демо)", share(m.paid_search_rate),
        format(m.searches_with_linked_purchase) + " из " + format(m.searches) + " демо-запросов · "
        + format(m.linked_purchases) + " оплат по позициям выдачи"]
      : ["Связанные оплаченные заказы", format(m.linked_purchases), "Связанных заказов с известным статусом: " + format(m.linked_orders)];
    const cards = [
      ["Поисковые запросы", format(m.searches)],
      ...(demo ? [paid] : []),
      ["Доля нулевых результатов", share(m.no_match_rate), m.no_match_rate == null ? "Нет запросов с исходом в выдаче" : format(m.no_match) + " из " + format(m.ok + m.no_match) + " поисков с результатом или без совпадений"],
      ["Отказы", share(m.bounce_rate), m.bounce_rate == null ? "Нет зарегистрированных уходов" : format(m.bounces) + " из " + format(m.searches_with_exit) + " поисков с зафиксированным уходом"],
      ["Уточнения", format(m.clarify)],
      ["Видимые показы", format(m.impressions), "Выдано позиций: " + format(m.served_results)],
      ["Переходы", format(m.clicks), "Позиции, по которым перешли"],
      ["CTR", share(m.ctr), m.ctr == null ? "Нет видимых показов" : "Переходы с тех же позиций — " + format(m.rendered_clicks)
        + " из " + format(m.impressions) + " видимых показов"],
      ["Интерес к КП", format(m.quote_requests), m.quote_search_rate == null ? "Позиции с нажатием на кнопку запроса КП"
        : share(m.quote_search_rate) + " поисков с таким действием (" + format(m.searches_with_quote_requests)
          + " из " + format(m.searches) + ")"],
      ...(demo ? [] : [paid]),
      ["Медиана времени поиска (p50)", latency(m.p50_ms)],
      ["95-й процентиль (p95)", latency(m.p95_ms)],
    ];
    get("overview").replaceChildren(...cards.map(([title, value, note]) => {
      const card = element("div", null, "metric");
      card.append(element("dt", title), element("dd", value, "metric-value"));
      if (note) card.append(element("dd", note, "metric-context"));
      return card;
    }));
    const points = days.map((row) => ({
      ...dayPoint(row.date, summary.period), value: row.searches ?? null,
    }));
    renderAnalyticsChart(get("public-chart"), points, { metric: "Запросы", unit: "count", daily: true });
    table(get("daily"), ["Дата (UTC)", "Запросы"], days.map(day => [day.date, format(day.searches)]), "Запросы по дням");
    const headings = ["Предложение", "Выдано", "Видимые показы", "Переходы", "Интерес к КП"];
    headings.push(...(demo ? ["Оплаты (демо)", "Конверсия в оплату (демо)"] : ["Связанные оплаты"]));
    const rows = (products?.items ?? []).map(product => {
      const row = [product.title || product.sku || product.offer_id,
        ...["served_results", "impressions", "clicks", "quote_requests", "linked_purchases"].map(key => format(product[key]))];
      if (demo) {
        const sample = format(product.searches_with_linked_purchase) + " из " + format(product.searches_with_order_status);
        row.push(share(product.paid_conversion) + " · " + sample);
      }
      return row;
    });
    table(get("ranked"), headings, rows, "Товары в поиске",
      products ? "За период предложения не выдавались." : "Не удалось загрузить товары. Обновите отчёт.");
  }

  function renderCommerce(commerce) {
    table(get("commerce"), ["Предложение", "Оплаченные заказы", "Продано, шт.", "Выручка", "Средняя оценка", "Число оценок"],
      (commerce?.items ?? []).map(p => {
        const sales = p.sales;
        const revenue = sales?.revenue.map(r => {
          const amount = r.net_revenue == null ? "Нет данных" : r.net_revenue.replace(".", ",");
          return amount + " " + r.currency + " (" + r.known_lines + " из " + r.observed_lines + " строк)";
        }).join(" · ");
        const units = sales ? format(sales.net_units) + " (" + sales.quantity_lines + " из " + sales.observed_lines + " строк)" : "Нет данных";
        return [p.title || p.sku || p.offer_id, format(sales?.paid_orders), units, revenue || "Нет данных",
          format(p.feedback?.average_rating), format(p.feedback?.rating_count)];
      }), "Продажи и отзывы магазина", commerce ? "За период нет данных о продажах и подтверждённых отзывах."
        : "Не удалось загрузить продажи и отзывы. Обновите отчёт.");
  }

  function renderSearchQueries(data) {
    const noMatchContainer = get("no-match-queries");
    const exitContainer = get("exit-queries");
    const coverageNote = get("exit-coverage-note");
    table(noMatchContainer, ["Термин", "Запросы", "Последний день"],
      (data?.no_match_queries ?? []).map(q => [q.query, format(q.searches), date.format(new Date(q.last_at))]),
      "Термины без совпадений", data ? "Ни один термин не достиг порога публикации." :
        "Не удалось загрузить данные о проблемах поиска. Обновите отчёт.");
    table(exitContainer, ["Термин", "Запросы", "Сигналы ухода", "Отказы", "Среднее время, мс", "Последний день"],
      (data?.exit_queries ?? []).map(q => [
        q.query, format(q.searches), format(q.exits), format(q.bounces),
        format(q.avg_dwell_ms), date.format(new Date(q.last_at)),
      ]), "Термины с наблюдаемым уходом", data?.coverage?.status === "observed"
        ? "Ни один термин не достиг порога публикации." : "События ухода недоступны за выбранный период.");
    coverageNote.hidden = !data;
    coverageNote.textContent = data?.overview?.exit_coverage == null ? "" :
      "Доля запросов с зарегистрированным уходом — " + share(data.overview.exit_coverage) + ".";
  }

  async function report(name, params, signal) {
    const response = await fetch("api/v1/analytics/public/" + name + "?" + new URLSearchParams(params), {
      credentials: "omit", cache: "no-store", referrerPolicy: "no-referrer", redirect: "error", signal,
    });
    if (!response.ok) throw new Error("Report unavailable");
    return response.json();
  }

  function hasRanking(commerce, sort) {
    return commerce?.items.length > 1 && commerce.items.some(item =>
      sort === "sales" ? item.sales?.paid_orders > 0 : item.feedback?.rating_count > 0);
  }

  async function load() {
    active?.abort();
    hourly.clear();
    const controller = new AbortController();
    active = controller;
    commerceRankings = undefined;
    get("commerce-sort").hidden = true;
    const timeout = setTimeout(() => controller.abort(), 15000);
    const days = get("days").value;
    const sort = get("sort").value;
    get("dashboard").hidden = true;
    get("status").textContent = "Загружаем отчёт…";
    try {
      const timezone = hourly.timezone;
      const summary = await report(demo ? "demo" : "dashboard", demo ? { days, timezone } : { days }, controller.signal);
      if (active !== controller) return;
      if (demo && summary.source !== "demo") throw new Error("Demo report unavailable");
      const period = { days, as_of: summary.period.to };
      const samePeriod = data => data?.period?.from === summary.period.from && data?.period?.to === summary.period.to;
      const section = (name, params) => report(name, params, controller.signal)
        .then(data => samePeriod(data) ? data : null).catch(() => null);
      const [products, commerce, searchQueries] = demo ? [summary.products, null, summary.search_queries] : await Promise.all([
        section("products", period),
        section("commerce", { ...period, sort }),
        section("search-queries", period),
      ]);
      if (active !== controller) return;
      renderSearch(summary, products);
      if (!demo) renderCommerce(commerce);
      renderSearchQueries(searchQueries);
      get("dashboard").hidden = false;
      get("status").textContent = "";
      hourly.setSource(async (timezone, signal) => {
        const data = demo ? await report("demo", { days, timezone }, signal)
          : await report("hourly", { ...period, timezone }, signal);
        if (!samePeriod(data) || (demo && data.source !== "demo")) throw new Error("Unexpected activity snapshot");
        return demo ? data.hourly : data;
      }, demo ? summary.hourly : undefined);

      if (demo || !hasRanking(commerce, sort)) return;
      const other = sort === "sales" ? "reviews" : "sales";
      const alternate = await section("commerce", { ...period, sort: other });
      if (active !== controller || controller.signal.aborted || !hasRanking(alternate, other)) return;
      const sameOrder = commerce.items.length === alternate.items.length
        && commerce.items.every((item, index) => item.offer_id === alternate.items[index].offer_id);
      if (sameOrder) return;
      commerceRankings = { [sort]: commerce, [other]: alternate };
      get("commerce-sort").hidden = false;
    } catch {
      if (active === controller) get("status").textContent = "Не удалось загрузить отчёт. Нажмите «Обновить», чтобы повторить.";
    } finally {
      clearTimeout(timeout);
    }
  }

  get("days").addEventListener("change", load);
  get("sort").addEventListener("change", event => {
    const commerce = commerceRankings?.[event.target.value];
    if (commerce) renderCommerce(commerce);
  });
  get("period-form").addEventListener("submit", event => { event.preventDefault(); load(); });
  load();
})();
