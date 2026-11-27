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
  let active;
  let commerceRankings;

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
    const cards = [
      ["Поисковые запросы", format(m.searches)],
      ["Доля нулевых результатов", share(m.no_match_rate), m.no_match_rate == null ? "Нет запросов с исходом в выдаче" : format(m.no_match) + " из " + format(m.ok + m.no_match) + " поисков с результатом или без совпадений"],
      ["Отказы", share(m.bounce_rate), m.bounce_rate == null ? "Нет данных об уходах: события ухода не зафиксированы" : format(m.bounces) + " из " + format(m.searches_with_exit ?? m.exits) + " поисков с зафиксированным уходом"],
      ["Уточнения", format(m.clarify)],
      ["Видимые показы", format(m.impressions), "Выдано позиций: " + format(m.served_results)],
      ["Переходы", format(m.clicks), "Позиции, по которым перешли"],
      ["CTR", share(m.ctr), m.ctr == null ? "Нет видимых показов" : format(m.rendered_clicks) + " из " + format(m.impressions) + " видимых показов"],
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
    const max = Math.max(1, ...days.map(day => day.searches));
    get("bars").replaceChildren(...days.map(day => {
      const bar = element("div", null, "chart-bar");
      bar.style.setProperty("--bar-height", (day.searches / max * 100) + "%");
      bar.title = day.date + " · " + format(day.searches);
      return bar;
    }));
    get("axis").replaceChildren(...(days.length ? [element("span", days[0].date), element("span", days.at(-1).date)] : []));
    table(get("daily"), ["Дата (UTC)", "Запросы"], days.map(day => [day.date, format(day.searches)]), "Запросы по дням");
    table(get("ranked"), ["Предложение", "Выдано", "Видимые показы", "Переходы", "Интерес к КП", "Связанные оплаты"],
      (products?.items ?? []).map(p => [p.title || p.sku || p.offer_id, ...["served_results", "impressions", "clicks", "quote_requests", "linked_purchases"].map(k => format(p[k]))]),
      "Товары в поиске", products ? "За период предложения не выдавались." : "Не удалось загрузить товары. Обновите отчёт.");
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
      const samePeriod = data => data?.period?.from === summary.period.from && data?.period?.to === summary.period.to;
      const section = (name, params) => report(name, params, controller.signal)
        .then(data => samePeriod(data) ? data : null).catch(() => null);
      const [products, commerce, searchQueries] = await Promise.all([
        section("products", period),
        section("commerce", { ...period, sort }),
        section("search-queries", period),
      ]);
      if (active !== controller) return;
      renderSearch(summary, products);
      renderCommerce(commerce);
      renderSearchQueries(searchQueries);
      get("dashboard").hidden = false;
      get("status").textContent = "";

      if (!hasRanking(commerce, sort)) return;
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
