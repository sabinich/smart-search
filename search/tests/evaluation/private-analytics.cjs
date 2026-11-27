const assert = require("node:assert/strict");
const path = require("node:path");
const { test } = require("node:test");
const { chromium } = require("playwright");

const web = path.resolve(__dirname, "../../searchapp/web");
const url = "https://analytics-private-fixture.test/analytics/private";
const token = "synthetic-read-token";
const period = { from: "2026-11-21T00:00:00Z", to: "2026-11-27T14:00:00Z",
  days: 7, route: "hybrid", filter_use: "with_filters" };
const group = "bought_together";
const offer = { offer_id: "fixture-17", title: "Тестовая карточка", result_group: group, position: 2,
  served_results: 4, searches: 4, impressions: 2, clicks: 2, rendered_clicks: 1, ctr: 0.5,
  quote_requests: 0, linked_purchases: null, searches_with_order_status: 0, payment_search_coverage: 0 };
const counts = { searches: 5, ok: 3, no_match: 1, clarify: 1, errors: 0, latest_search_at: "2026-11-25T12:00:00Z",
  no_match_rate: 0.25, p95_ms: 192, searches_with_results: 4, searches_with_impressions: 2, searches_with_rendered_clicks: 1,
  impressions: 2, clicks: 2, rendered_clicks: 1, ctr: 0.5 };
const event = { ...offer, route: "hybrid", submitted_at: "2026-11-25T12:00:00Z",
  impressed_at: "2026-11-25T12:01:00Z", clicked_at: "2026-11-25T12:02:00Z" };

test("private analyst follows a filtered snapshot to a placement and loses access across panels on revocation",
  { timeout: 35000 }, async t => {
    const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE });
    t.after(() => browser.close());
    const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
    page.setDefaultTimeout(5000);
    const requests = [];
    const errors = [];
    let revoked = false;
    page.on("pageerror", error => errors.push(error.message));
    await page.route("**/*", async request => {
      const parsed = new URL(request.request().url());
      if (parsed.pathname === "/analytics/private") return request.fulfill({ path: path.join(web, "analytics.html") });
      if (["/static/site.css", "/static/analytics.js"].includes(parsed.pathname)) {
        return request.fulfill({ path: path.join(web, path.basename(parsed.pathname)) });
      }
      const name = parsed.pathname.split("/").at(-1);
      const params = Object.fromEntries(parsed.searchParams);
      const auth = request.request().headers().authorization;
      requests.push({ name, params, auth });
      if (auth !== "Bearer " + token || revoked) return request.fulfill({ status: 401, json: {} });
      switch (name) {
        case "dashboard": {
          const empty = params.days === "14";
          return request.fulfill({ json: {
            period: { ...period, days: +params.days },
            overview: empty ? { searches: 0, impressions: 0, ok: 0, no_match: 0, clarify: 0, errors: 0 } : counts,
            products: empty ? [] : [offer],
            product_positions: empty ? [] : [offer],
            placement_groups: empty ? [] : [{ ...offer, result_group: "primary" }, offer],
            series: empty ? [] : [0, 2, 0, 0, 3, 0, 0].map((searches, day) =>
              ({ date: "2026-11-" + (21 + day), searches })),
            routes: empty ? [] : [{ route: "hybrid", ...counts }],
            reasons: empty ? [] : [{ status: "no_match", reason: "filters_excluded_all", route: "hybrid", searches: 1 },
              { status: "clarify", reason: "ambiguous", route: "hybrid", searches: 1 }],
            chart_options: { routes: ["hybrid"] },
            conversion: { stages: [{ stage: "search", searches: 5 }] },
          } });
        }
        case "products":
          return request.fulfill({ json: { period, view: params.view, sort: params.sort,
            low_sample_threshold: 10, items: [params.view === "position" ? offer : { ...offer, result_group: null, position: null }] } });
        case "commerce":
          return request.fulfill({ status: 503 });
        case "journeys":
          return request.fulfill({ json: { period, items: params.stage === "paid" ? [] : [event],
            next_offset: params.stage === "click" && params.offset === "0" ? 15 : null } });
        default:
          return request.fulfill({ status: 404 });
      }
    });

    await page.goto(url);
    assert.equal(requests.length, 0);
    await page.locator("#route").selectOption("hybrid");
    await page.locator("#filter-use").selectOption("with_filters");
    await page.locator("#days").selectOption("14");
    await page.locator("#token").fill("incorrect");
    await page.getByRole("button", { name: "Загрузить отчёт" }).click();
    await page.getByText("Доступ отклонён.", { exact: false }).waitFor();
    assert.equal(await page.locator("#token").inputValue(), "");

    await page.locator("#token").fill(token);
    await page.getByRole("button", { name: "Загрузить отчёт" }).click();
    await page.locator("#report-empty").waitFor();
    assert.equal(await page.locator("#search-losses .loss-strip").count(), 0);

    await page.locator("#days").selectOption("7");
    await page.getByRole("button", { name: "Загрузить отчёт" }).click();
    await page.locator("#products").getByRole("button", { name: offer.title }).waitFor();
    assert.match(await page.locator("#report-period").textContent(), /UTC.*Гибридный поиск.*С фильтрами/);
    assert.match(await page.locator("#freshness").textContent(), /Более суток/);
    assert.deepEqual(await page.locator(".loss-list strong").allTextContents(), ["1", "2", "1", "1"]);
    await page.locator("#reason-status").selectOption("no_match");
    assert.match(await page.locator("#reasons").textContent(), /Все предложения исключены фильтрами/);
    assert.doesNotMatch(await page.locator("#reasons").textContent(), /Неоднозначный запрос/);

    await page.locator("#placement-groups").getByRole("button", { name: "Покупали вместе" }).click();
    assert.equal(await page.locator("#product-group").inputValue(), group);
    await page.locator("#product-view").selectOption("position");
    const productButton = page.locator("#products").getByRole("button", { name: offer.title });
    await productButton.click();
    await page.locator("#placement-rows tbody tr").first().waitFor();
    assert.equal(await page.evaluate(() => document.activeElement.id), "placement-detail-heading");
    await page.locator("#placement-more").click();
    await page.waitForFunction(() => document.querySelectorAll("#placement-rows tbody tr").length === 2);
    await page.locator("#placement-stage").selectOption("paid");
    await page.getByText("На этом этапе событий за период нет.", { exact: false }).waitFor();
    assert.equal(await page.locator("#placement-rows tbody tr").count(), 0);
    const details = requests.filter(entry => entry.name === "journeys");
    assert.deepEqual(details.map(({ params }) => [params.stage, params.offset]), [["click", "0"], ["click", "15"], ["paid", "0"]]);
    for (const { params, auth } of details) {
      assert.equal(auth, "Bearer " + token);
      assert.deepEqual([params.route, params.filter_use, params.as_of, params.offer_id, params.result_group, params.position],
        ["hybrid", "with_filters", period.to, offer.offer_id, group, "2"]);
    }
    await page.getByRole("button", { name: "Продажи и отзывы по товару" }).click();
    await page.getByText("Не удалось загрузить продажи и отзывы.", { exact: false }).waitFor();
    const commerce = requests.filter(entry => entry.name === "commerce").at(-1).params;
    assert.equal(commerce.offer_id, offer.offer_id);
    assert.equal(commerce.as_of, period.to);
    assert.equal(commerce.route, undefined);
    assert.equal(commerce.filter_use, undefined);
    await page.getByRole("button", { name: "Закрыть детализацию" }).click();
    assert.equal(await productButton.evaluate(node => node === document.activeElement), true);

    const screenshots = process.env.ANALYTICS_FIXTURE_SCREENSHOTS;
    if (screenshots) {
      await page.evaluate(() => scrollTo(0, 0));
      await page.screenshot({ path: path.join(screenshots, "analytics-desktop.png"), fullPage: true });
    }
    await page.setViewportSize({ width: 390, height: 844 });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 390);
    const scroll = page.locator("#products .table-scroll");
    assert.equal(await scroll.evaluate(node => node.tabIndex === 0 && node.scrollWidth > node.clientWidth), true);
    if (screenshots) await page.screenshot({ path: path.join(screenshots, "analytics-mobile.png"), fullPage: true });

    revoked = true;
    await page.locator("#product-sort").selectOption("ctr");
    await page.getByText("Доступ отклонён.", { exact: false }).waitFor();
    assert.equal(await page.locator("#dashboard").isVisible(), false);
    assert.equal(await page.locator("#overview").textContent(), "");
    assert.equal(await page.locator("#token").inputValue(), "");
    assert.deepEqual(await page.evaluate(() => [localStorage.length, sessionStorage.length]), [0, 0]);
    assert.equal(page.url(), url);
    assert.deepEqual(errors, []);
  });
