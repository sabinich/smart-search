const assert = require("node:assert/strict");
const path = require("node:path");
const { test } = require("node:test");
const { chromium } = require("playwright");

const base = process.env.ANALYTICS_TEST_URL;
test("dashboard uses the configured audience and real aggregate API", { skip: !base, timeout: 40000 }, async t => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE });
  t.after(() => browser.close());
  const page = await browser.newPage();
  page.setDefaultTimeout(7000);
  const url = new URL("analytics", base.endsWith("/") ? base : base + "/");
  const errors = [];
  const calls = [];
  page.on("pageerror", err => errors.push(err.message));
  page.on("request", request => {
    if (request.url().includes("/api/v1/analytics/")) calls.push(request);
  });
  const enabled = process.env.SOFTLINE_PUBLIC_ANALYTICS === "1";
  await page.goto(url.href);
  if (!enabled) {
    await page.locator('input[type="password"]').waitFor();
    assert.equal(new URL(page.url()).pathname, url.pathname + "/private");
    assert.equal(calls.length, 0);
    const res = await page.request.get(new URL("api/v1/analytics/public/dashboard", url).href);
    assert.equal(res.status(), 404);
    if (process.env.ANALYTICS_TEST_READ_TOKEN) {
      assert.ok(["localhost", "127.0.0.1", "[::1]"].includes(url.hostname));
      await page.locator("#token").fill(process.env.ANALYTICS_TEST_READ_TOKEN);
      await page.getByRole("button", { name: "Загрузить отчёт" }).click();
      await page.locator("#dashboard").waitFor();
    }
  } else {
    await page.locator("#dashboard").waitFor();
    assert.equal(await page.locator("input").count(), 0);
    const dayReport = page.waitForResponse(r => r.url().includes("/public/dashboard?days=1"));
    const daySales = page.waitForResponse(r => r.url().includes("/public/commerce?days=1"));
    const dayQueries = page.waitForResponse(r => r.url().includes("/public/search-queries?days=1"));
    await page.locator("#days").selectOption("1");
    const summary = await (await dayReport).json();
    const sales = await (await daySales).json();
    const queries = await (await dayQueries).json();
    await page.locator("#dashboard").waitFor();
    assert.equal(Date.parse(summary.period.to) - Date.parse(summary.period.from), 86400000);
    assert.equal(sales.period.to, summary.period.to);
    assert.equal(await page.locator("#daily tbody tr").count(), summary.series.length);
    const numbers = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
    const percent = new Intl.NumberFormat("ru-RU", {style:"percent", maximumFractionDigits:1});
    const m = summary.overview;
    const fmt = (v, printer, unit="") => v == null ? "Нет данных" : printer.format(v) + unit;
    const expected = [fmt(m.searches,numbers),fmt(m.no_match_rate,percent),fmt(m.bounce_rate,percent),fmt(m.clarify,numbers),
      fmt(m.impressions,numbers),fmt(m.clicks,numbers),fmt(m.ctr,percent),fmt(m.quote_requests,numbers),
      fmt(m.linked_purchases,numbers),fmt(m.p50_ms,numbers," мс"),fmt(m.p95_ms,numbers," мс")];
    assert.deepEqual(await page.locator("#overview .metric-value").allTextContents(), expected);
    assert.equal(await page.locator("#commerce tbody tr").count(), sales.items.length);
    assert.deepEqual(await page.locator("#no-match-queries tbody tr td:first-child").allTextContents(),
      queries.no_match_queries.map(row => row.query));
    assert.deepEqual(await page.locator("#exit-queries tbody tr td:first-child").allTextContents(),
      queries.exit_queries.map(row => row.query));
    const pinned = calls.map(call => new URL(call.url()))
      .filter(url => url.searchParams.get("as_of") === summary.period.to && url.pathname.endsWith("/commerce"));
    assert.ok(pinned.some(url => url.searchParams.get("sort") === "sales"));
    assert.ok(calls.length >= 6);
    for (const call of calls) {
      assert.ok(call.url().includes("/api/v1/analytics/public/"));
      assert.equal((await call.allHeaders()).authorization, undefined);
    }
  }
  assert.deepEqual(errors, []);
});

const fixture = "https://analytics-fixture.test";
const endpoint = "/api/v1/analytics/public/";
const web = path.resolve(__dirname, "../../searchapp/web");
const tableTitles = page => page.locator("#commerce tbody tr td:first-child").allTextContents();
const afterPaint = page => page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));

function item(offer_id, paid, ratings) {
  return { offer_id, title: offer_id, sku: offer_id,
    sales: paid == null ? null : { paid_orders: paid, net_units: paid, quantity_lines: paid, observed_lines: paid, revenue: [] },
    feedback: ratings == null ? null : { rating_count: ratings, average_rating: 4 },
  };
}

function windowFor(days) {
  const to = new Date(Date.UTC(2026, 10, 27, 10, days));
  const from = new Date(to - days * 86400000);
  return { from: from.toISOString(), to: to.toISOString() };
}

async function fixturePage(t, commerce, { ignoreAbort = false, chartSeries, touch = false } = {}) {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE });
  t.after(() => browser.close());
  const page = await browser.newPage(touch ? { viewport: { width: 390, height: 844 }, hasTouch: true } : {});
  page.setDefaultTimeout(5000);
  const errors = [];
  const calls = [];
  page.on("pageerror", error => errors.push(error.message));
  if (ignoreAbort) {
    await page.addInitScript(() => {
      const fetch = window.fetch.bind(window);
      window.fetch = (url, { signal, ...options }) => fetch(url, options);
    });
  }
  await page.route("**/*", async route => {
    const url = new URL(route.request().url());
    if (url.pathname === "/analytics") return route.fulfill({ path: path.join(web, "public-analytics.html") });
    if (["/static/site.css", "/static/public-analytics.js", "/static/analytics-chart.js", "/static/analytics-chart.css"].includes(url.pathname)) {
      return route.fulfill({ path: path.join(web, path.basename(url.pathname)) });
    }
    if (!url.pathname.startsWith(endpoint)) return route.fulfill({ status: 404 });
    const name = url.pathname.slice(endpoint.length);
    const days = Number(url.searchParams.get("days"));
    const sort = url.searchParams.get("sort");
    const asOf = url.searchParams.get("as_of");
    calls.push({ name, days, sort, asOf });
    const period = windowFor(days);
    if (name === "dashboard") {
      return route.fulfill({ json: { period, overview: { searches: days },
        series: chartSeries?.(days) ?? [{ date: "2026-11-27", searches: days }] } });
    }
    if (name === "products") return route.fulfill({ json: { period, items: [{ title: "Поиск " + days }] } });
    if (name === "search-queries") {
      return route.fulfill({ json: { period, coverage: { status: "unavailable" },
        no_match_queries: [], exit_queries: [] } });
    }
    const items = await commerce(days, sort);
    if (items === null) return route.fulfill({ status: 503 });
    return route.fulfill({ json: { period, items } });
  });
  return { page, calls, errors };
}

test("commerce sort is hidden for empty, single, tied and unavailable rankings", { timeout: 25000 }, async t => {
  const a = item("A", 4, 1), b = item("B", 4, 1);
  const rows = new Map([[7, []], [1, [a]], [30, [a, b]],
    [90, [item("B без отзывов", 5, null), item("A без отзывов", 2, null)]]]);
  const { page, calls, errors } = await fixturePage(t, (days, sort) => {
    const items = rows.get(days);
    return days === 90 && sort === "reviews" ? [...items].reverse() : items;
  });
  await page.goto(fixture + "/analytics");
  for (const [days, items] of rows) {
    const comparison = items.length > 1 && page.waitForResponse(response => {
      const url = new URL(response.url());
      return url.pathname.endsWith("/commerce") && url.searchParams.get("days") === String(days)
        && url.searchParams.get("sort") === "reviews";
    });
    if (days !== 7) await page.locator("#days").selectOption(String(days));
    await page.locator("#ranked").getByText("Поиск " + days, { exact: true }).waitFor();
    if (comparison) await (await comparison).finished();
    await afterPaint(page);
    assert.equal(await page.locator("#sort").isVisible(), false);
    assert.deepEqual(await tableTitles(page), items.map(row => row.title));
    const requests = calls.filter(call => call.days === days && call.name !== "dashboard");
    assert.equal(requests.filter(request => request.name === "commerce").length, comparison ? 2 : 1);
    assert.ok(requests.every(request => request.asOf === windowFor(days).to));
  }
  assert.deepEqual(errors, []);
});

test("commerce reorders only its table using both rankings from the displayed UTC window", { timeout: 20000 }, async t => {
  const a = item("SKU A", 50, 1), b = item("SKU B", 3, 60), c = item("SKU C", 2, 0);
  const { page, calls, errors } = await fixturePage(t, (_days, sort) => sort === "reviews" ? [b, a] : [a, c]);
  await page.goto(fixture + "/analytics");
  await page.locator("#sort").waitFor();
  assert.deepEqual(await tableTitles(page), ["SKU A", "SKU C"]);
  const snapshot = calls.slice();
  assert.equal(snapshot.length, 5);
  assert.deepEqual(snapshot.filter(call => call.name === "commerce").map(({ sort, asOf }) => [sort, asOf]).sort(),
    [["reviews", windowFor(7).to], ["sales", windowFor(7).to]]);
  const unchanged = ["#period", "#overview .metric", "#public-chart .analytics-chart-mark", "#daily tbody tr", "#ranked tbody tr"];
  const nodes = await Promise.all(unchanged.map(selector => page.locator(selector).first().elementHandle()));
  await page.locator("#dashboard").evaluate(dashboard => {
    window.dashboardVisibility = [];
    new MutationObserver(events => window.dashboardVisibility.push(...events.map(event => event.attributeName)))
      .observe(dashboard, { attributes: true, attributeFilter: ["hidden"] });
  });
  await page.locator("#sort").selectOption("reviews");
  assert.deepEqual(await tableTitles(page), ["SKU B", "SKU A"]);
  await page.locator("#sort").selectOption("sales");
  assert.deepEqual(await tableTitles(page), ["SKU A", "SKU C"]);
  for (const [index, node] of nodes.entries()) {
    assert.ok(await node.evaluate((element, selector) => element === document.querySelector(selector), unchanged[index]));
  }
  assert.deepEqual(await page.evaluate(() => window.dashboardVisibility), []);
  assert.deepEqual(calls, snapshot);
  assert.deepEqual(errors, []);
});

test("an unavailable comparison or late previous ranking leaves the current report intact", { timeout: 25000 }, async t => {
  let finishOldReviews;
  const oldReviews = new Promise(resolve => { finishOldReviews = resolve; });
  t.after(() => finishOldReviews());
  const oldSales = item("Старый период A", 8, 1), oldRating = item("Старый период B", 1, 7);
  const newSales = item("Текущий период A", 11, 2), newRating = item("Текущий период B", 1, 10);
  const { page, calls, errors } = await fixturePage(t, async (days, sort) => {
    if (days === 7) {
      if (sort === "reviews") {
        await oldReviews;
        return [oldRating, oldSales];
      }
      return [oldSales, oldRating];
    }
    return sort === "reviews" ? null : [newSales, newRating];
  }, { ignoreAbort: true });
  const oldResponse = page.waitForResponse(r => r.url().includes("days=7") && r.url().includes("sort=reviews"));
  await page.goto(fixture + "/analytics");
  await page.locator("#commerce").getByText(oldSales.title).waitFor();
  assert.equal(await page.locator("#sort").isVisible(), false);
  const failed = page.waitForResponse(r => r.url().includes("days=1") && r.url().includes("sort=reviews"));
  await page.locator("#days").selectOption("1");
  await page.locator("#commerce").getByText(newSales.title).waitFor();
  assert.equal((await failed).status(), 503);
  finishOldReviews();
  await (await oldResponse).finished();
  await afterPaint(page);
  assert.deepEqual(await tableTitles(page), [newSales.title, newRating.title]);
  assert.equal(await page.locator("#sort").isVisible(), false);
  assert.equal(await page.locator("#status").textContent(), "");
  assert.ok(calls.filter(call => call.name === "commerce").every(call => call.asOf === windowFor(call.days).to));
  assert.deepEqual(errors, []);
});

test("public search remains available if the commerce feed fails", { timeout: 15000 }, async t => {
  const { page, calls, errors } = await fixturePage(t, () => null);
  await page.goto(fixture + "/analytics");
  await page.locator("#ranked").getByText("Поиск 7", { exact: true }).waitFor();
  await page.getByText("Не удалось загрузить продажи и отзывы.", { exact: false }).waitFor();
  assert.equal(await page.locator("#dashboard").isVisible(), true);
  assert.equal(await page.locator("#sort").isVisible(), false);
  assert.equal(await page.locator("#status").textContent(), "");
  assert.deepEqual(calls.map(call => call.name).sort(), ["commerce", "dashboard", "products", "search-queries"]);
  assert.deepEqual(errors, []);
});

test("public chart previews with a mouse and selects with touch or the keyboard in the loaded UTC period", { timeout: 20000 }, async t => {
  const chartSeries = days => {
    const values = days === 1 ? [4, 6] : days === 7 ? [0, 17, 2] : Array.from({ length: days }, (_, index) => index % 8);
    const last = Date.parse("2026-11-27");
    return values.map((searches, index) => ({
      date: new Date(last - (values.length - index - 1) * 86400000).toISOString().slice(0, 10), searches,
    }));
  };
  const { page, calls, errors } = await fixturePage(t, () => [], { chartSeries, touch: true });
  await page.goto(fixture + "/analytics");
  const graph = page.locator("#public-chart");
  const marks = graph.locator(".analytics-chart-mark");
  const points = graph.getByRole("radio");
  const detail = graph.locator(".analytics-chart-readout");
  const value = detail.locator(".analytics-chart-value strong");
  await detail.waitFor();
  assert.equal(await points.last().isChecked(), true);
  assert.match(await detail.textContent(), /27 ноября.*00:00–10:07 UTC/);
  assert.deepEqual(await graph.locator(".analytics-chart-scale span").allTextContents(), ["0", "5", "10", "15", "20"]);
  assert.equal(await graph.evaluate(node => {
    const labels = node.querySelectorAll(".analytics-chart-scale span");
    const lines = node.querySelectorAll(".analytics-chart-grid span");
    return Array.from(labels).every((label, index) => {
      const { top, height } = label.getBoundingClientRect();
      return Math.abs(top + height / 2 - lines[index].getBoundingClientRect().top) < 2;
    });
  }), true);
  const snapshot = calls.slice();

  await marks.nth(1).hover();
  assert.equal(await value.textContent(), "17");
  assert.equal(await points.last().isChecked(), true);
  await page.locator("#public-chart-heading").hover();
  assert.equal(await value.textContent(), "2");
  await page.getByRole("button", { name: "Обновить" }).focus();
  await page.keyboard.press("Tab");
  assert.equal(await points.last().evaluate(node => node === document.activeElement), true);
  assert.equal(await marks.last().evaluate(node => getComputedStyle(node).outlineStyle), "solid");
  await page.keyboard.press("ArrowLeft");
  assert.equal(await points.nth(1).isChecked(), true);
  await marks.first().tap();
  assert.equal(await points.first().isChecked(), true);
  assert.equal(await value.textContent(), "0");
  await graph.getByRole("button", { name: "Следующая точка" }).tap();
  assert.equal(await points.nth(1).isChecked(), true);
  assert.equal(await value.textContent(), "17");
  assert.deepEqual(calls, snapshot);
  if (process.env.ANALYTICS_FIXTURE_SCREENSHOTS) {
    await graph.screenshot({ path: path.join(process.env.ANALYTICS_FIXTURE_SCREENSHOTS, "analytics-public-chart.png") });
  }

  await page.locator("#days").selectOption("1");
  await detail.getByText(/00:00–10:01 UTC/).waitFor();
  assert.equal(await value.textContent(), "6");
  await marks.first().tap();
  assert.match(await detail.textContent(), /26 ноября.*10:01–24:00 UTC/);

  await page.locator("#days").selectOption("90");
  await detail.getByText(/00:00–11:30 UTC/).waitFor();
  const scroller = graph.locator(".analytics-chart-scroll");
  await page.waitForFunction(() => document.querySelector(".analytics-chart-scroll").scrollLeft > 0);
  assert.equal(await points.count(), 90);
  assert.equal(await points.last().isChecked(), true);
  assert.equal(await scroller.evaluate(node => node.scrollWidth > node.clientWidth), true);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 390);
  assert.ok((await marks.last().boundingBox()).width >= 24);
  await marks.nth(88).tap();
  assert.equal(await points.nth(88).isChecked(), true);
  assert.deepEqual(errors, []);
});
