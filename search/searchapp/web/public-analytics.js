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
  let active;
  let commerceRankings;

  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function table(container, headings, rows) {
    if (!rows.length) {
      container.replaceChildren(element("p", "За этот период нет данных."));
      return;
    }
    const result = element("table", null, "data-table");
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
    const cards = [
      ["Поисковые запросы", format(m.searches)],
      ["Доля нулевых результатов", share(m.no_match_rate), m.no_match + " из " + (m.ok + m.no_match) + " поисков с результатом или без совпадений"],
      ["Отказы", share(m.bounce_rate), m.bounce_rate == null ? "Нет данных об уходах: события ухода не зафиксированы" : format(m.bounces) + " из " + format(m.exits) + " поисков с зафиксированным уходом"],
      ["Уточнения", format(m.clarify)],
      ["Видимые показы", format(m.impressions), "Выдано позиций: " + format(m.served_results)],
      ["Переходы", format(m.clicks), "Позиции, по которым перешли"],
      ["CTR", share(m.ctr), m.rendered_clicks + " показанных позиций с переходом из " + m.impressions + " видимых показов"],
      ["Интерес к КП", format(m.quote_requests)],
      ["Связанные оплаченные заказы", format(m.linked_purchases), "Связанных заказов с известным статусом: " + format(m.linked_orders)],
      ["Медиана времени поиска (p50)", latency(m.p50_ms)],
      ["95-й процентиль (p95)", latency(m.p95_ms)],
    ];
    get("overview").replaceChildren(...cards.map(([title, value, note]) => {
      const card = element("div", null, "metric");
      card.append(element("dt", title), element("dd", value, "metric-value"));
      if (note) card.append(element("dd", note, "metric-context"));
      return card;
    }));
    const days = summary.series;
    const max = Math.max(1, ...days.map(day => day.searches));
    get("bars").replaceChildren(...days.map(day => {
      const bar = element("div", null, "chart-bar");
      bar.style.setProperty("--bar-height", (day.searches / max * 100) + "%");
      bar.title = day.date + " · " + format(day.searches);
      return bar;
    }));
    get("axis").replaceChildren(element("span", days[0].date), element("span", days.at(-1).date));
    table(get("daily"), ["Дата (UTC)", "Запросы"], days.map(day => [day.date, format(day.searches)]));
    table(get("ranked"), ["Предложение", "Выдано", "Видимые показы", "Переходы", "Интерес к КП", "Связанные оплаты"],
      products.items.map(p => [p.title || p.sku || p.offer_id, ...["served_results", "impressions", "clicks", "quote_requests", "linked_purchases"].map(k => format(p[k]))]));
  }

  function renderCommerce(commerce) {
    table(get("commerce"), ["Предложение", "Оплаченные заказы", "Продано, шт.", "Выручка", "Средняя оценка", "Число оценок"],
      commerce.items.map(p => {
        const sales = p.sales;
        const revenue = sales?.revenue.map(r => {
          const amount = r.net_revenue == null ? "Нет данных" : r.net_revenue.replace(".", ",");
          return amount + " " + r.currency + " (" + r.known_lines + " из " + r.observed_lines + " строк)";
        }).join(" · ");
        const units = sales ? format(sales.net_units) + " (" + sales.quantity_lines + " из " + sales.observed_lines + " строк)" : "Нет данных";
        return [p.title || p.sku || p.offer_id, format(sales?.paid_orders), units, revenue || "Нет данных",
          format(p.feedback?.average_rating), format(p.feedback?.rating_count)];
      }));
  }

  function renderSearchQueries(data) {
    const noMatchContainer = get("no-match-queries");
    const exitContainer = get("exit-queries");
    const coverageNote = get("exit-coverage-note");
    if (!data) {
      noMatchContainer.replaceChildren(element("p", "Не удалось загрузить данные о проблемах с поиском.", "empty-data"));
      exitContainer.replaceChildren();
      coverageNote.hidden = true;
      return;
    }
    table(noMatchContainer, ["Запрос", "Поиски", "Последний"],
      data.no_match_queries.map(q => [q.query, format(q.searches), timestamp.format(new Date(q.last_at))]));
    table(exitContainer, ["Запрос", "Поиски", "Уходы", "Отказы", "Среднее время, мс", "Последний"],
      data.exit_queries.map(q => [
        q.query,
        format(q.searches),
        format(q.exits),
        format(q.bounces),
        q.avg_dwell_ms == null ? "Нет данных" : format(q.avg_dwell_ms),
        timestamp.format(new Date(q.last_at))
      ]));
    coverageNote.hidden = data.coverage?.status !== "unavailable";
  }

  async function report(name, params, signal) {
    const response = await fetch("api/v1/analytics/public/" + name + "?" + new URLSearchParams(params), {
      credentials: "omit", cache: "no-store", referrerPolicy: "no-referrer", redirect: "error", signal,
    });
    if (!response.ok) throw new Error("Report unavailable");
    return response.json();
  }

  function hasRanking(commerce, sort) {
    return commerce.items.length > 1 && commerce.items.some(item =>
      sort === "sales" ? item.sales?.paid_orders > 0 : item.feedback?.rating_count > 0);
  }

  async function load() {
    active?.abort();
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
      const summary = await report("dashboard", { days }, controller.signal);
      if (active !== controller) return;
      const period = { days, as_of: summary.period.to };
      const [products, commerce, searchQueries] = await Promise.all([
        report("products", period, controller.signal),
        report("commerce", { ...period, sort }, controller.signal),
        report("search-queries", period, controller.signal).catch(err => {
          console.warn("search-queries report failed:", err);
          return null;
        }),
      ]);
      if (active !== controller) return;
      renderSearch(summary, products);
      renderCommerce(commerce);
      renderSearchQueries(searchQueries);
      get("dashboard").hidden = false;
      get("status").textContent = "";

      if (!hasRanking(commerce, sort)) return;
      const other = sort === "sales" ? "reviews" : "sales";
      const alternate = await report("commerce", { ...period, sort: other }, controller.signal).catch(() => null);
      if (active !== controller || controller.signal.aborted || !alternate || !hasRanking(alternate, other)) return;
      if (alternate.period.from !== summary.period.from || alternate.period.to !== summary.period.to) return;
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
