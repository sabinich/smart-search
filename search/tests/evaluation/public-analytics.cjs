const assert = require("node:assert/strict");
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
      await page.locator("#dashboard-form button").click();
      await page.locator("#dashboard").waitFor();
    }
  } else {
    await page.locator("#dashboard").waitFor();
    assert.equal(await page.locator("input").count(), 0);
    const dayReport = page.waitForResponse(r => r.url().includes("/public/dashboard?days=1"));
    const daySales = page.waitForResponse(r => r.url().includes("/public/commerce?days=1"));
    await page.locator("#days").selectOption("1");
    const summary = await (await dayReport).json();
    const sales = await (await daySales).json();
    await page.locator("#dashboard").waitFor();
    assert.equal(Date.parse(summary.period.to) - Date.parse(summary.period.from), 86400000);
    assert.equal(sales.period.to, summary.period.to);
    assert.equal(await page.locator("#daily tbody tr").count(), summary.series.length);
    const numbers = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
    const percent = new Intl.NumberFormat("ru-RU", {style:"percent", maximumFractionDigits:1});
    const m = summary.overview;
    const fmt = (v, printer, unit="") => v == null ? "Нет данных" : printer.format(v) + unit;
    const expected = [fmt(m.searches,numbers),fmt(m.no_match_rate,percent),fmt(m.clarify,numbers),
      fmt(m.impressions,numbers),fmt(m.clicks,numbers),fmt(m.ctr,percent),fmt(m.quote_requests,numbers),
      fmt(m.linked_purchases,numbers),fmt(m.p50_ms,numbers," мс"),fmt(m.p95_ms,numbers," мс")];
    assert.deepEqual(await page.locator("#overview .metric-value").allTextContents(), expected);
    assert.equal(await page.locator("#commerce tbody tr").count(), sales.items.length);
    const reviews = page.waitForResponse(r => r.url().includes("sort=reviews"));
    await page.locator("#sort").selectOption("reviews");
    assert.equal((await reviews).status(), 200);
    await page.locator("#dashboard").waitFor();
    assert.ok(calls.length >= 9);
    for (const call of calls) {
      assert.ok(call.url().includes("/api/v1/analytics/public/"));
      assert.equal((await call.allHeaders()).authorization, undefined);
    }
  }
  assert.deepEqual(errors, []);
});
