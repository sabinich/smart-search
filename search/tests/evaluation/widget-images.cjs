const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const { chromium } = require("playwright");

const app = "https://widget-fixture.test";
const imageOrigin = "https://img.softline.com";
const productOrigin = "https://store.softline.ru";
const receipt = "9c01dfd7-d233-43fd-b042-4575a221f536";
const web = path.resolve(__dirname, "../../searchapp/web");

function offer(offer_id, image_url, url = `${productOrigin}/fixture/${offer_id}`) {
  return { offer_id, title: `Товар ${offer_id}`, price: 1200, currency: "RUB", availability: true, image_url, url };
}

test("catalog thumbnails and paid basket placements in Chromium", async (t) => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE });
  t.after(() => browser.close());
  const page = await browser.newPage({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
  page.setDefaultTimeout(3000);

  const imageRequests = [];
  const events = [];
  const productRequests = [];
  let releaseImages;
  const imagesReady = new Promise((resolve) => { releaseImages = resolve; });
  const body = '<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
    + '<div id="search"></div><script defer src="/widget.js"></script></html>';
  const image = '<svg xmlns="http://www.w3.org/2000/svg" width="120" height="36"><path fill="teal" d="M0 0h120v36H0z"/></svg>';

  await page.context().route("**/*", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.origin === app && url.pathname === "/") {
      const policy = url.searchParams.has("block-images") ? "'none'" : imageOrigin;
      return route.fulfill({ contentType: "text/html", body, headers: {
        "Content-Security-Policy": `default-src 'self'; img-src ${policy}`,
      } });
    }
    if (url.origin === app && ["/widget.js", "/widget.css"].includes(url.pathname)) {
      return route.fulfill({ path: path.join(web, path.basename(url.pathname)) });
    }
    if (url.origin === app && url.pathname === "/api/v1/search") {
      const { query } = request.postDataJSON();
      const primary = [offer("основной", `${imageOrigin}/fixture/good.svg`),
        offer("без-фото"), offer("битое-фото", `${imageOrigin}/fixture/missing.svg`),
        offer("чужое-фото", `${productOrigin}/fixture/other.svg`),
        offer("поддомен", `${imageOrigin}.invalid/fixture/other.svg`),
        offer("вход-в-url", "https://user:pass@img.softline.com/fixture/other.svg"),
        offer("http-фото", "http://img.softline.com/fixture/other.svg"),
        offer("blob-фото", `blob:${imageOrigin}/fixture/other.svg`),
        offer("ссылка-на-фото", null, `${imageOrigin}/fixture/other.svg`)];
      return route.fulfill({ json: { status: "ok", search_id: receipt, event_tracking: query !== "без отслеживания",
        primary, primary_total: primary.length, complements: [offer("дополнение")],
        bought_together: query === "без покупок" ? [] : [offer("из-корзины-1"), offer("из-корзины-2")],
      } });
    }
    if (url.origin === app && url.pathname === "/api/v1/events") {
      events.push(request.postDataJSON());
      return route.fulfill({ status: 200 });
    }
    if (url.origin === app && url.pathname === "/api/v1/analytics/exits") {
      return route.fulfill({ status: 200 });
    }
    if (request.resourceType() === "image") {
      imageRequests.push({ url: request.url(), referer: request.headers().referer });
      await imagesReady;
      if (url.origin === imageOrigin && url.pathname === "/fixture/good.svg") {
        return route.fulfill({ contentType: "image/svg+xml", body: image });
      }
      return route.fulfill({ status: 404 });
    }
    if (url.origin === productOrigin) {
      productRequests.push(url.href);
      return route.fulfill({ body: "Каталог" });
    }
    return route.fulfill({ status: 404 });
  });

  const input = page.getByRole("combobox");
  async function search(query) {
    await input.fill(query);
    const [response] = await Promise.all([page.waitForResponse(`${app}/api/v1/search`), input.press("Enter")]);
    assert.equal(response.status(), 200);
    await page.locator('.slw-summary[data-status="ok"]').waitFor().catch(async (error) => {
      throw new Error(`Search did not render: ${await page.locator(".slw-status").textContent()}`, { cause: error });
    });
  }

  const card = (name) => page.locator(".slw-card").filter({ has: page.getByRole("heading", { name: `Товар ${name}`, exact: true }) });
  const photo = card("основной").locator("img");
  const missing = card("битое-фото").locator("img");
  const basket = page.locator('[data-group="bought_together"]');

  await page.goto(app);
  const firstImpression = page.waitForResponse(response => response.url() === `${app}/api/v1/events`
    && response.request().postDataJSON().event_type === "impression");
  await search("каталог");
  assert.equal(await page.locator(".slw-card img").count(), 2);
  assert.equal(await card("ссылка-на-фото").getByRole("link").count(), 0);
  assert.equal(await photo.getAttribute("loading"), "lazy");
  assert.equal(await photo.getAttribute("alt"), "");
  assert.equal(await photo.getAttribute("width"), "64");
  assert.equal(await photo.getAttribute("height"), "64");
  assert.equal(await photo.evaluate((element) => element.naturalWidth), 0);
  const link = card("основной").locator("a.slw-product-link");
  assert.equal(await link.getByText("Товар основной").count(), 1);
  assert.equal(await link.locator("img").count(), 1);
  assert.equal(await link.getAttribute("href"), new URL(`${productOrigin}/fixture/основной`).href);
  const before = await Promise.all([card("основной").boundingBox(), card("битое-фото").boundingBox()]);
  releaseImages();
  await photo.evaluate((element) => element.decode());
  await missing.waitFor({ state: "hidden" });
  assert.deepEqual(await Promise.all([card("основной").boundingBox(), card("битое-фото").boundingBox()]), before);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 390);
  assert.deepEqual(imageRequests.map(({ url }) => url).sort(), [
    `${imageOrigin}/fixture/good.svg`, `${imageOrigin}/fixture/missing.svg`,
  ]);
  assert.ok(imageRequests.every(({ referer }) => referer === undefined));

  await page.getByRole("heading", { name: /Дополнения 1/ }).waitFor();
  async function exit(beacon = page.waitForRequest(`${app}/api/v1/analytics/exits`)) {
    await page.evaluate(() => window.dispatchEvent(new Event("pagehide")));
    return (await beacon).postDataJSON();
  }
  await firstImpression;
  const passiveExit = await exit();
  assert.equal(passiveExit.engaged, false);
  assert.equal(passiveExit.search_id, receipt);
  await search("каталог");

  await basket.getByRole("heading", { name: /Покупали вместе 2/ }).waitFor();
  await page.getByRole("heading", { name: "Подходящие предложения 9", exact: true }).waitFor();
  await page.evaluate(() => document.addEventListener("softline:selection", (event) => {
    window.selected = { detail: event.detail, bubbles: event.bubbles, composed: event.composed };
  }));
  const second = card("из-корзины-2");
  const selection = { search_id: receipt, result_group: "bought_together", position: 2, offer_id: "из-корзины-2" };
  const engagedBeacon = page.waitForRequest(`${app}/api/v1/analytics/exits`);
  const [popup] = await Promise.all([
    page.waitForEvent("popup"), second.locator("a.slw-product-link").tap(),
  ]);
  await popup.waitForLoadState();
  await popup.close();
  assert.ok(productRequests.includes(new URL(`${productOrigin}/fixture/из-корзины-2`).href));
  assert.deepEqual(await page.evaluate(() => window.selected), {
    detail: { ...selection, event_type: "click" }, bubbles: true, composed: true,
  });
  await second.getByRole("button", { name: /Нужно КП/ }).tap();
  await second.getByRole("button", { name: /Интерес к КП отмечен/ }).waitFor();
  assert.equal(await second.locator(".slw-quote").textContent(), "Отмечено");
  assert.deepEqual(await page.evaluate(() => window.selected?.detail), { ...selection, event_type: "quote" });
  for (const event_type of ["impression", "click", "quote"]) {
    const event = events.find((entry) => entry.offer_id === selection.offer_id && entry.event_type === event_type);
    assert.ok(event, `Missing paid basket ${event_type} event`);
    const { event_id, ...detail } = event;
    assert.match(event_id, /^[0-9a-f-]{36}$/i);
    assert.deepEqual(detail, { ...selection, event_type });
  }

  const engagedExit = await exit(engagedBeacon);
  assert.equal(engagedExit.engaged, true);
  assert.equal(engagedExit.session_id, passiveExit.session_id);
  assert.notEqual(engagedExit.exit_id, passiveExit.exit_id);

  await search("без покупок");
  assert.equal(await basket.count(), 0);

  await page.goto(`${app}/?block-images=1`);
  const allowedRequests = imageRequests.length;
  await search("без отслеживания");
  await photo.waitFor({ state: "hidden" });
  await link.waitFor();
  await page.evaluate(() => document.addEventListener("softline:selection", () => { window.selected = true; }));
  assert.equal(await basket.getByRole("button", { name: /Нужно КП/ }).count(), 0);
  const previousBasketEvents = events.filter((event) => event.result_group === "bought_together").length;
  const [untrackedPopup] = await Promise.all([
    page.waitForEvent("popup"), basket.getByRole("link", { name: /Товар из-корзины-2/ }).tap(),
  ]);
  await untrackedPopup.waitForLoadState();
  await untrackedPopup.close();
  assert.equal(await page.evaluate(() => window.selected), undefined);
  assert.equal(events.filter((event) => event.result_group === "bought_together").length, previousBasketEvents);
  assert.equal(imageRequests.length, allowedRequests);
});
