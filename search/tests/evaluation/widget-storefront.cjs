const assert = require("node:assert/strict");
const path = require("node:path");
const { test } = require("node:test");
const { chromium } = require("playwright");

const web = path.resolve(__dirname, "../../searchapp/web");
const origin = "https://catalog-fixture.test";
const sessionId = "6d388878-d235-40e5-8c75-4065145aa841";
const filters = { kind: "software", available: true };
const receipt = "630cc9c6-e061-4afd-b29e-30766acfc9e1";
const expandedReceipt = "26c2dfba-251b-4206-9701-9fd6a52b55da";

function offer(id, title = id) {
  return { offer_id: id, title, price: 1200, currency: "RUB", availability: true,
    vendor: "Тестовый поставщик", url: `https://store.softline.ru/fixture/${id}` };
}

async function storefront(t, handler) {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE,
    args: ["--host-resolver-rules=MAP * ~NOTFOUND"] });
  t.after(() => browser.close());
  const page = await browser.newPage({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
  page.setDefaultTimeout(4000);
  await page.addInitScript(id => sessionStorage.setItem("slw-session-id", id), sessionId);
  await page.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    if (url.origin !== origin) return route.abort();
    if (url.pathname === "/") return route.fulfill({ path: path.join(web, "index.html") });
    if (["/static/widget.css", "/static/widget.js"].includes(url.pathname)) {
      return route.fulfill({ path: path.join(web, path.basename(url.pathname)) });
    }
    if (url.pathname.startsWith("/api/v1/")) return handler(route, url.pathname.split("/api/v1/")[1]);
    return route.fulfill({ status: 404 });
  });
  await page.goto(origin);
  const input = page.getByRole("combobox");
  await input.waitFor();
  const setFilters = (value) => page.locator("#search").evaluate((mount, value) => {
    mount.dispatchEvent(new CustomEvent("softline:filters", { detail: { filters: value } }));
  }, value);
  await setFilters(filters);
  const submit = async (value) => {
    await input.fill(value);
    await Promise.all([page.waitForResponse(origin + "/api/v1/search"), input.press("Enter")]);
  };
  return { page, input, submit, setFilters };
}

test("mobile suggestion tap and Astra family pagination retain scope and receipt", async (t) => {
  const pages = [];
  const searches = [];
  const { page, input } = await storefront(t, (route, endpoint) => {
    const body = route.request().postDataJSON();
    if (endpoint === "suggestions") return route.fulfill({ json: { suggestions: body.query === "Astra Li"
      ? [{ title: "Astra Linux", query: "Astra Linux", kind: "software" }] : [] } });
    if (endpoint === "search") {
      searches.push(body);
      return route.fulfill({ json: { status: "ok", search_id: receipt, event_tracking: true,
        primary: [{ ...offer("astra"), family_id: "121231", family: { title: "Astra Linux Special Edition", offer_count: 11 } }],
        primary_total: 1,
        alternatives: [1, 2, 3].map((id) => ({ ...offer(`alternative-${id}`, `Другой вариант ${id}`), relation: "same_family" })),
        next_limit: null } });
    }
    if (endpoint === "families/121231/offers") {
      pages.push(body);
      const variants = Array.from({ length: body.offset ? 3 : 8 }, (_, index) => {
        const position = body.offset + index + 1;
        return { ...offer(`variant-${position}`, `Вариант ${position}`), event_position: position };
      });
      return route.fulfill({ json: { offers: variants, event_tracking: true, total: 11, next_offset: body.offset ? null : 8 } });
    }
    return route.fulfill({ status: endpoint === "events" ? 200 : 404 });
  });
  await input.fill("Astra Li");
  const choice = page.getByRole("option", { name: "Astra Linux" });
  await choice.waitFor();
  await choice.tap();
  const panel = page.locator(".slw-family-panel");
  const more = panel.getByRole("button", { name: "Показать ещё", exact: true });
  await more.waitFor();
  const summary = page.locator('.slw-summary[data-status="ok"]');
  assert.equal(await summary.getByRole("heading", { level: 2 }).textContent(), "Результаты поиска");
  assert.doesNotMatch(await summary.textContent(), /Подходящих карточек|Поиск завершён/u);
  assert.equal(await page.locator('[data-group="primary"] > h3 .slw-count').textContent(), "1");
  assert.equal(await page.locator('[data-group="alternatives"]').count(), 0);
  assert.equal(await page.locator(".slw-status").textContent(), "Результаты поиска. Подходящие предложения: 1.");
  await page.getByText("11 вариантов", { exact: true }).waitFor();
  assert.equal(await panel.getByRole("heading", { level: 5 }).count(), 8);
  await more.tap();
  await panel.getByRole("heading", { name: "Вариант 11", exact: true }).waitFor();
  assert.equal(await panel.getByRole("heading", { level: 5 }).count(), 11);
  assert.equal(await more.isVisible(), false);
  assert.deepEqual(searches, [{ session_id: sessionId, query: "Astra Linux", filters, limit: 10 }]);
  assert.deepEqual(pages, [0, 8].map((offset) => ({ query: "Astra Linux", filters, refinements: {}, offset,
    limit: 8, search_id: receipt })));
  assert.equal(await page.getByRole("button", { name: "Уточнить с помощником" }).count(), 0);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 390);
});

test("ordered top four use distinct families and original offer placements", async (t) => {
  const events = [];
  const family = { ...offer("astra", "Оффер Astra"), doc_key: "family:121231", family_id: "121231",
    family: { title: "Семейство Astra", offer_count: 3 } };
  const first = { ...offer("first", "Прямое совпадение"), doc_key: "offer:first" };
  const extra = { ...offer("extra", "Ещё совпадение"), doc_key: "offer:extra" };
  const variant = { ...offer("legacy", "Вариант того же семейства"), doc_key: family.doc_key, relation: "same_family" };
  const quote = { ...offer("quote", "Альтернативная лицензия"), doc_key: "offer:quote", inventory: "quote", availability: false,
    price: null, reason: "Поддерживает ту же платформу и срок лицензии." };
  const duplicate = { ...offer("duplicate", "Повтор семейства Astra"), doc_key: family.doc_key };
  const unavailable = { ...offer("unavailable", "Архивное предложение"), doc_key: "offer:unavailable", availability: false, price: null };
  const addition = { ...offer("addition", "Проверенное дополнение"), doc_key: "offer:addition", evidence_kind: "reviewed_catalog_edge",
    programmatically_verified: true, evidence_url: "https://store.softline.ru/fixture/evidence",
    anchor: { offer_id: first.offer_id, title: first.title, url: first.url },
    reason: "Расширяет резервное копирование для найденной редакции." };
  const topical = { ...offer("topical", "Тематическая рекомендация"), doc_key: "offer:topical",
    evidence_kind: "reviewed_catalog_edge", programmatically_verified: false, reason: "Тематическая связь." };
  const ref = (result_group, position, item) => ({ result_group, position, offer_id: item.offer_id, doc_key: item.doc_key });
  const { page, submit } = await storefront(t, (route, endpoint) => {
    if (endpoint === "suggestions") return route.fulfill({ json: { suggestions: [] } });
    if (endpoint === "events") {
      events.push(route.request().postDataJSON());
      return route.fulfill({ status: 200 });
    }
    return route.fulfill({ json: { status: "ok", search_id: receipt, event_tracking: true,
      primary: [family, first, extra], alternatives: [variant, quote, duplicate, unavailable], complements: [addition, topical],
      top_four: [ref("primary", 3, first), ref("primary", 2, first), ref("alternatives", 1, variant), ref("alternatives", 2, quote),
        ref("primary", 1, family), ref("alternatives", 3, duplicate), ref("complements", 1, addition),
        ref("alternatives", 4, unavailable)] } });
  });
  await submit("Подбор лицензий и дополнений");
  const top = page.locator(".slw-top-four");
  await top.waitFor();
  assert.deepEqual(await top.getByRole("heading", { level: 4 }).allTextContents(),
    [first.title, family.family.title, extra.title, quote.title, unavailable.title, addition.title]);
  assert.equal(await page.getByRole("heading", { name: variant.title, exact: true }).count(), 0);
  assert.equal(await page.getByRole("heading", { name: duplicate.title, exact: true }).count(), 0);
  assert.equal(await page.getByRole("heading", { name: first.title, exact: true }).count(), 1);
  await page.getByRole("heading", { name: extra.title, exact: true }).waitFor();
  await top.getByRole("button", { name: `Выбрать лицензию: ${family.family.title}` }).waitFor();
  const verified = top.getByRole("region", { name: /Подтверждённые дополнения/ });
  assert.ok((await verified.textContent()).includes(addition.reason));
  assert.match(await verified.textContent(), /связь с найденным товаром/iu);
  assert.equal(await verified.getByRole("link", { name: first.title, exact: true }).getAttribute("href"), first.url);
  assert.equal(await verified.getByRole("link", { name: /Источник связи/ }).getAttribute("href"), addition.evidence_url);
  await page.getByRole("region", { name: "Дополнения 1", exact: true }).getByRole("heading", { name: topical.title }).waitFor();
  const quoteCard = top.locator(".slw-card").filter({ has: page.getByRole("heading", { name: quote.title, exact: true }) });
  assert.equal(await quoteCard.locator(".slw-price").textContent(), "Цена по запросу");
  assert.equal(await quoteCard.locator(".slw-availability").textContent(), "Наличие уточняется");
  assert.ok((await quoteCard.textContent()).includes(quote.reason));
  const archive = page.locator(".slw-card").filter({ has: page.getByRole("heading", { name: unavailable.title, exact: true }) });
  assert.equal(await archive.locator(".slw-price").textContent(), "Цена не указана");
  assert.equal(await archive.locator(".slw-availability").textContent(), "Нет в наличии");
  const interest = quoteCard.getByRole("button", { name: /Нужно КП/ });
  await interest.tap();
  await quoteCard.getByText("Интерес к КП отмечен.", { exact: true }).waitFor();
  assert.ok(events.some((event) => event.search_id === receipt && event.result_group === "alternatives"
    && event.position === 2 && event.offer_id === quote.offer_id && event.event_type === "quote"));
});

test("quote search keeps quote inventory and answer on tracked family pages only", async (t) => {
  const pages = [];
  const query = "Лицензия для команды";
  const family = { ...offer("quote-family"), availability: false, price: null, doc_key: "family:121231", family_id: "121231",
    family: { title: "Лицензия по запросу", offer_count: 11 } };
  const { page, submit } = await storefront(t, (route, endpoint) => {
    const body = route.request().postDataJSON();
    if (endpoint === "suggestions") return route.fulfill({ json: { suggestions: [] } });
    if (endpoint === "events") return route.fulfill({ status: 200 });
    if (endpoint === "families/121231/offers") {
      pages.push(body);
      return route.fulfill({ json: { offers: [{ ...offer(`quote-${body.offset}`, `Вариант ${body.offset + 1}`),
        availability: false, price: null, event_position: body.offset + 1 }], event_tracking: true,
        next_offset: body.offset === 0 ? 8 : null, total: 11 } });
    }
    if (!body.answer) return route.fulfill({ json: { status: "clarify", search_id: expandedReceipt,
      guidance: { follow_up: true, question: "Сколько лицензий нужно?" } } });
    return route.fulfill({ json: { status: "ok", inventory: "quote", search_id: receipt, event_tracking: true, primary: [family],
      top_four: [{ result_group: "primary", position: 1, offer_id: family.offer_id, doc_key: family.doc_key }] } });
  });
  await submit(query);
  const answer = page.getByRole("textbox", { name: "Ваше уточнение" });
  await answer.fill("11 лицензий");
  await answer.press("Enter");
  const panel = page.locator(".slw-family-panel");
  const more = panel.getByRole("button", { name: "Показать ещё", exact: true });
  await more.waitFor();
  await more.tap();
  await panel.getByRole("heading", { name: "Вариант 9", exact: true }).waitFor();
  assert.deepEqual(pages, [0, 8].map((offset) => ({ query, filters, refinements: {}, offset, limit: 8, answer: "11 лицензий",
    inventory: "quote", search_id: receipt })));
  assert.deepEqual(await panel.locator(".slw-price").allTextContents(), ["Цена по запросу", "Цена по запросу"]);
  assert.deepEqual(await panel.locator(".slw-availability").allTextContents(), ["Наличие уточняется", "Наличие уточняется"]);
});

test("primary expansion rerenders all server groups and uses the new receipt", async (t) => {
  const searches = [];
  const events = [];
  const { page, submit } = await storefront(t, (route, endpoint) => {
    const body = route.request().postDataJSON();
    if (endpoint === "suggestions") return route.fulfill({ json: { suggestions: [] } });
    if (endpoint === "events") {
      events.push(body);
      return route.fulfill({ status: 200 });
    }
    searches.push(body);
    const expanded = body.limit === 12;
    return route.fulfill({ json: { status: "ok", search_id: expanded ? expandedReceipt : receipt, event_tracking: true,
      primary: expanded ? [offer("second", "Второй товар"), offer("first", "Первый товар")] : [offer("first", "Первый товар")],
      complements: [offer(expanded ? "new" : "old", expanded ? "Новое дополнение" : "Прежнее дополнение")],
      bought_together: [offer("basket", "Из корзины")], next_limit: 12,
      assist: { available: true, status: "not_requested" } } });
  });
  await submit("Тестовый поиск");
  const more = page.locator('[data-group="primary"]').getByRole("button", { name: "Показать ещё", exact: true });
  const old = page.getByRole("heading", { name: "Прежнее дополнение" });
  await old.waitFor();
  await more.tap();
  await page.getByRole("heading", { name: "Новое дополнение" }).waitFor();
  assert.equal(await old.count(), 0);
  assert.equal(await more.count(), 0);
  assert.equal(await page.getByRole("heading", { name: "Первый товар", exact: true }).count(), 1);
  assert.equal(await page.getByRole("heading", { name: "Из корзины", exact: true }).count(), 1);
  const quote = page.getByRole("button", { name: "Нужно КП: Первый товар" });
  await Promise.all([page.waitForResponse(origin + "/api/v1/events"), quote.tap()]);
  assert.deepEqual(searches, [{ session_id: sessionId, query: "Тестовый поиск", filters, limit: 10 },
    { session_id: sessionId, query: "Тестовый поиск", filters, limit: 12, previous_search_id: receipt }]);
  assert.ok(events.some((e) => e.event_type === "quote" && e.search_id === expandedReceipt
    && e.result_group === "primary" && e.position === 2 && e.offer_id === "first"));
});

test("expanding refined results repeats assistance and retains the visible scope on a busy response", async (t) => {
  const searches = [];
  let expandedAttempts = 0;
  const { page, input, submit } = await storefront(t, (route, endpoint) => {
    if (endpoint === "suggestions") return route.fulfill({ json: { suggestions: [] } });
    const body = route.request().postDataJSON();
    searches.push(body);
    const fallback = { status: "ok", event_tracking: false, primary: [offer("ordinary", "Обычная выдача")] };
    if (!body.assist) return route.fulfill({ json: { ...fallback, assist: { available: true, status: "not_requested" } } });
    const expanded = body.limit === 18;
    if (expanded && ++expandedAttempts === 1) {
      return route.fulfill({ json: { ...fallback, assist: { available: true, status: "busy" } } });
    }
    return route.fulfill({ json: { status: "ok", event_tracking: false,
      primary: [offer("refined", "Подобранный товар"), ...(expanded ? [offer("more", "Ещё один подбор")] : [])],
      next_limit: expanded ? null : 18,
      assist: { available: true, status: "refined", query: "Уточнённая формулировка" } } });
  });
  const query = "Исходная формулировка";
  await submit(query);
  await page.getByRole("button", { name: "Уточнить с помощником" }).tap();
  const more = page.getByRole("button", { name: "Показать ещё", exact: true });
  await more.tap();
  await page.getByText("Не удалось загрузить ещё предложения. Попробуйте ещё раз.", { exact: true }).waitFor();
  assert.equal(await page.getByRole("heading", { name: "Подобранный товар" }).count(), 1);
  assert.equal(await page.getByRole("heading", { name: "Обычная выдача" }).count(), 0);
  await more.tap();
  await page.getByRole("heading", { name: "Ещё один подбор" }).waitFor();
  assert.equal(await input.inputValue(), query);
  assert.deepEqual(searches, [
    { session_id: sessionId, query, filters, limit: 10 }, { session_id: sessionId, query, filters, limit: 10, assist: true },
    { session_id: sessionId, query, filters, limit: 18, assist: true }, { session_id: sessionId, query, filters, limit: 18, assist: true },
  ]);
});

test("local assistant is explicit, shows its outcome and cancels a stale request", async (t) => {
  const searches = [];
  let release;
  const delayed = new Promise((resolve) => { release = resolve; });
  const { page, input, submit, setFilters } = await storefront(t, async (route, endpoint) => {
    if (endpoint === "suggestions") return route.fulfill({ json: { suggestions: [] } });
    const body = route.request().postDataJSON();
    searches.push(body);
    const known = { event_tracking: false, assist: { available: true, status: "not_requested" } };
    if (body.assist && body.query === "Черновик") await delayed;
    if (body.assist) return route.fulfill({ json: { ...known, status: "ok", primary: [offer("refined", "Уточнённый товар")],
      assist: { available: true, status: "refined", query: "Уточнённая формулировка" } } }).catch(() => {});
    if (body.query === "Нет совпадений") return route.fulfill({ json: { ...known, status: "no_match", primary: [] } });
    return route.fulfill({ json: { ...known, status: "ok", primary: [offer("initial", "Исходный товар")] } });
  });
  const assist = page.getByRole("button", { name: "Уточнить с помощником", exact: true });
  await submit("Нет совпадений");
  await assist.tap();
  await page.getByRole("heading", { name: "Уточнённый товар" }).waitFor();
  assert.equal(await input.inputValue(), "Нет совпадений");
  assert.equal(await assist.count(), 0);
  assert.ok((await page.locator(".slw-assist-status").textContent()).includes("Уточнённая формулировка"));
  assert.deepEqual(searches.slice(0, 2), [{ session_id: sessionId, query: "Нет совпадений", filters, limit: 10 },
    { session_id: sessionId, query: "Нет совпадений", filters, limit: 10, assist: true }]);

  await submit("Черновик");
  const started = page.waitForRequest((request) => request.url().endsWith("/search")
    && request.postDataJSON()?.query === "Черновик" && request.postDataJSON()?.assist === true);
  await assist.tap();
  await started;
  assert.equal(await page.getByRole("heading", { name: "Исходный товар" }).count(), 1);
  const aborted = page.waitForEvent("requestfailed", (request) => request.postDataJSON()?.assist === true);
  await setFilters({ ...filters, available: false });
  await aborted;
  release();
  await page.getByRole("heading", { name: "Исходный товар" }).waitFor();
  await assist.waitFor();
  assert.equal(await page.getByRole("heading", { name: "Уточнённый товар" }).count(), 0);
  assert.deepEqual(searches.at(-1), { session_id: sessionId, query: "Черновик", filters: { ...filters, available: false }, limit: 10 });
});

test("follow-up answers keep the original query, scoped filters, and question receipt", async (t) => {
  const searches = [];
  const variants = [];
  const { page, input, submit } = await storefront(t, (route, endpoint) => {
    const body = route.request().postDataJSON();
    if (endpoint === "suggestions") return route.fulfill({ json: { suggestions: [] } });
    if (endpoint === "events") return route.fulfill({ status: 200 });
    if (endpoint === "families/121231/offers") {
      variants.push(body);
      return route.fulfill({ json: { offers: [offer("variant", "Лицензия для команды")], next_offset: null, total: 2 } });
    }
    searches.push(body);
    if (body.answer && body.assist) return route.fulfill({ json: { status: "ok", search_id: expandedReceipt, event_tracking: true,
      primary: [{ ...offer("answered"), family_id: "121231", family: { title: "Результат уточнения", offer_count: 2 } }],
      next_limit: body.limit === 10 ? 18 : null, assist: { available: true, status: "refined", query: "Лицензия на 15 сотрудников" } } });
    if (body.answer) return route.fulfill({ json: { status: "ok", event_tracking: false,
      primary: [offer("answered", "Результат уточнения")] } });
    if (body.query === "Неизвестный артикул") return route.fulfill({ json: { status: "no_match", primary: [],
      guidance: { question: "Проверьте артикул.", options: [{ label: "Проверить артикул", action: "edit" }] } } });
    const specific = body.query === "Лицензия для отдела";
    const question = specific ? "Для скольких сотрудников нужна лицензия?"
      : "Не нашли подходящих предложений. Укажите название, производителя, артикул или задачу для подбора.";
    return route.fulfill({ json: { status: specific ? "clarify" : "no_match", search_id: receipt, event_tracking: false,
      guidance: { question, follow_up: true, options: [{ label: "Уточнить запрос", action: "edit" },
        { label: "Проверить условия витрины", action: "filters" }] },
      assist: { available: body.query === "Лицензия для отдела", status: "not_requested" } } });
  });
  for (const [query, assisted] of [["Лицензия для отдела", true], ["Программа для филиала", false]]) {
    await submit(query);
    const answer = page.getByRole("textbox", { name: "Ваше уточнение", exact: true });
    await answer.waitFor();
    await page.getByRole("heading", { name: "Уточним задачу", exact: true }).waitFor();
    assert.equal(await page.getByRole("button", { name: "Уточнить запрос", exact: true }).count(), 0);
    assert.equal(await page.getByRole("button", { name: "Проверить условия витрины", exact: true }).count(), 1);
    assert.equal(await page.locator(".slw-question").textContent(), assisted ? "Для скольких сотрудников нужна лицензия?"
      : "Не нашли подходящих предложений. Укажите название, производителя, артикул или задачу для подбора.");
    assert.equal(await answer.getAttribute("maxlength"), "160");
    const send = page.getByRole("button", { name: "Найти с уточнением", exact: true });
    await answer.fill("   ");
    await send.tap();
    assert.equal(searches.at(-1).answer, undefined);
    await answer.fill("  На 15 сотрудников  ");
    await answer.press("Enter");
    await page.getByRole("heading", { name: "Результат уточнения", exact: true }).waitFor();
    assert.equal(await input.inputValue(), query);
    assert.ok((await page.locator(".slw-request").first().textContent()).includes(query));
    assert.deepEqual(searches.at(-1), { session_id: sessionId, query, filters, limit: 10, answer: "На 15 сотрудников",
      previous_search_id: receipt, ...(assisted ? { assist: true } : {}) });
    if (assisted) {
      await page.getByRole("heading", { name: "Лицензия для команды", exact: true }).waitFor();
      assert.deepEqual(variants.at(-1), { query, filters, limit: 8, offset: 0, refinements: {},
        answer: "На 15 сотрудников", search_id: expandedReceipt });
      const more = page.locator('[data-group="primary"] > .slw-pages').getByRole("button", { name: "Показать ещё" });
      await Promise.all([page.waitForResponse(origin + "/api/v1/search"), more.tap()]);
      await more.waitFor({ state: "hidden" });
      assert.deepEqual(searches.at(-1), { session_id: sessionId, query, filters, limit: 18, answer: "На 15 сотрудников",
        previous_search_id: expandedReceipt, assist: true });
    }
  }
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 390);
  await submit("Неизвестный артикул");
  await page.getByRole("button", { name: "Проверить артикул", exact: true }).tap();
  assert.equal(await input.evaluate((element) => element.getRootNode().activeElement === element), true);
  assert.equal(await page.getByRole("textbox", { name: "Ваше уточнение" }).count(), 0);
});

test("category actions narrow the catalog while preserving the storefront filters", async (t) => {
  const searches = [];
  const scope = { kind: "hardware", category_id: "equipment", max_price: 14000, available: true };
  const monitor = { ...offer("monitor", "Монитор из каталога"), category: "Мониторы",
    category_id: "80843", kind: "hardware" };
  const { page, input, submit, setFilters } = await storefront(t, (route, endpoint) => {
    const body = route.request().postDataJSON();
    if (endpoint === "suggestions") return route.fulfill({ json: { suggestions: body.query === "Мон"
      ? [{ title: "Мониторы", query: "Мониторы", kind: "hardware", category_id: "80843" }] : [] } });
    searches.push(body);
    if (body.query === "Мониторы") return route.fulfill({ json: { status: "ok", primary: [monitor], event_tracking: false } });
    return route.fulfill({ json: { status: "no_match", primary: [], event_tracking: false,
      guidance: { question: "Что нужно подобрать?", follow_up: true, browse_catalog: true },
      discovery: { kind: "catalog", items: [monitor] } } });
  });
  await setFilters(scope);
  await submit("qzxvjk qvvvwx");
  const directories = page.getByRole("region", { name: "Разделы каталога", exact: true });
  const choice = directories.getByRole("button", { name: "Мониторы", exact: true });
  await choice.waitFor();
  await page.getByRole("region", { name: "Из каталога", exact: true }).getByText(monitor.title, { exact: true }).waitFor();
  assert.equal(await page.locator('[data-group="primary"]').count(), 0);
  await choice.press("Enter");
  await page.getByRole("heading", { name: "Предложения раздела", exact: true }).waitFor();
  assert.deepEqual(searches.at(-1), { session_id: sessionId, query: "Мониторы", filters: { ...scope, category_id: "80843" }, limit: 10, clarification_selected: true });

  await input.fill("Мон");
  await input.focus();
  await page.getByRole("option", { name: "Мониторы", exact: true }).tap();
  await page.getByRole("heading", { name: "Предложения раздела", exact: true }).waitFor();
  assert.deepEqual(searches.at(-1), { session_id: sessionId, query: "Мониторы", filters: { ...scope, category_id: "80843" }, limit: 10 });

  const newScope = { ...scope, category_id: "storage" };
  await Promise.all([page.waitForResponse(origin + "/api/v1/search"), setFilters(newScope)]);
  assert.deepEqual(searches.at(-1), { session_id: sessionId, query: "Мон", filters: newScope, limit: 10 });
});

test("structured clarification clicks keep earlier answers and the original filters", async (t) => {
  const searches = [];
  const query = "Оборудование для офиса до 18 000 рублей";
  const scope = { kind: "hardware", available: true, max_price: 20000 };
  const { page, input, submit, setFilters } = await storefront(t, (route, endpoint) => {
    if (endpoint === "suggestions") return route.fulfill({ json: { suggestions: [] } });
    const body = route.request().postDataJSON();
    searches.push(body);
    if (body.answer === "Без HDMI; Мониторы") return route.fulfill({ json: { status: "ok", search_id: expandedReceipt,
      primary: [offer("screen", "Подобранный монитор")], event_tracking: false } });
    return route.fulfill({ json: { status: "clarify", search_id: receipt, primary: [], event_tracking: false,
      guidance: { question: "Что именно нужно?", follow_up: true, options: body.answer ? [
        { label: "Мониторы", query: "Мониторы", action: "answer" },
      ] : [] } } });
  });
  await setFilters(scope);
  await submit(query);
  const answer = page.getByRole("textbox", { name: "Ваше уточнение", exact: true });
  await answer.fill("Без HDMI");
  await answer.press("Enter");
  await page.getByRole("button", { name: "Мониторы", exact: true }).tap();
  await page.getByRole("heading", { name: "Подобранный монитор", exact: true }).waitFor();
  assert.equal(await input.inputValue(), query);
  assert.deepEqual(searches.at(-1), { session_id: sessionId, query, filters: scope, limit: 10, answer: "Без HDMI; Мониторы",
    assist: false, previous_search_id: receipt });
});

test("budgeted ambiguity searches the selected branch without asking again", async (t) => {
  const searches = [];
  const query = "Нужна веб-камера для созвонов или монитор для офиса до 15000 рублей";
  const selected = "монитор для офиса до 15000 рублей";
  const { page, submit, setFilters } = await storefront(t, (route, endpoint) => {
    if (endpoint === "suggestions") return route.fulfill({ json: { suggestions: [] } });
    const body = route.request().postDataJSON();
    searches.push(body);
    return route.fulfill({ json: body.query === selected ? { status: "ok", primary: [offer("monitor", "Монитор")], event_tracking: false }
      : { status: "clarify", primary: [], guidance: { question: "Что нужно подобрать?", follow_up: true,
        options: [{ label: "Мониторы", query: selected, action: "select" }] } } });
  });
  const scope = { kind: "hardware", available: true, max_price: 40000 };
  await setFilters(scope);
  await submit(query);
  await page.getByRole("button", { name: "Мониторы", exact: true }).tap();
  await page.getByRole("heading", { name: "Монитор", exact: true }).waitFor();
  assert.deepEqual(searches.at(-1), { session_id: sessionId, query: selected, filters: scope, limit: 10, clarification_selected: true });
  assert.ok((await page.locator(".slw-request").first().textContent()).includes(query));
});

test("catalog discovery stays separate, rejects unsafe links, and uses only page-memory context", async (t) => {
  const searches = [];
  const events = [];
  const featured = { ...offer("discovery", "Товар для просмотра"), kind: "hardware", category_id: "hw-display", reason: "Подходит по запросу" };
  const { page, submit, setFilters } = await storefront(t, (route, endpoint) => {
    const body = route.request().postDataJSON();
    if (endpoint === "suggestions") return route.fulfill({ json: { suggestions: [] } });
    if (endpoint === "events") {
      events.push(body);
      return route.fulfill({ status: 200 });
    }
    searches.push(body);
    if (body.query === "Обычный поиск") return route.fulfill({ json: { status: "ok", search_id: receipt, event_tracking: true,
      primary: [{ ...offer("relevant", "Найденный товар"), kind: "software", category_id: "soft-office" }],
      discovery: { kind: "popular", items: [featured], context: "hardware" } } });
    const popular = body.query === "Первый пустой поиск";
    return route.fulfill({ json: { status: popular ? "no_match" : "clarify", search_id: receipt, event_tracking: true, primary: [],
      discovery: { kind: popular ? "popular" : body.query === "Персональная подборка" ? "personalized" : "catalog", context: "hardware",
        items: [featured, { ...offer("unsafe", "Небезопасная ссылка"), url: "javascript:alert(1)" }] } } });
  });
  await page.context().route("https://store.softline.ru/**", (route) => route.fulfill({ body: "Каталог" }));
  const setProfile = (categories) => page.locator("#search").evaluate((mount, categories) => {
    mount.dispatchEvent(new CustomEvent("softline:discovery-context", { detail: { categories } }));
  }, categories);
  await setFilters({});
  await setProfile([" host-a ", "invalid space", "host-a", "host-b"]);
  await submit("Обычный поиск");
  await page.getByRole("heading", { name: "Найденный товар", exact: true }).waitFor();
  assert.equal(await page.getByRole("region", { name: "Популярные товары" }).count(), 0);
  await submit("Первый пустой поиск");
  const popular = page.getByRole("region", { name: "Популярные товары" });
  await popular.waitFor();
  assert.equal(searches.at(-1).discovery_kind, "software");
  assert.deepEqual(searches.at(-1).discovery_categories, ["host-a", "host-b", "soft-office"]);
  assert.equal(await page.locator('[data-group="primary"]').count(), 0);
  assert.equal(await popular.locator(".slw-card").count(), 1);
  assert.doesNotMatch(await popular.textContent(), /Подходит по запросу|Небезопасная ссылка/u);
  assert.equal(await popular.getByRole("button", { name: /Нужно КП/ }).count(), 0);
  const link = popular.locator("a.slw-product-link");
  assert.equal(await link.getAttribute("href"), featured.url);
  await page.evaluate(() => document.addEventListener("softline:selection", () => { window.selectionSent = true; }));
  const [popup] = await Promise.all([page.waitForEvent("popup"), link.tap()]);
  await popup.close();
  assert.equal(await page.evaluate(() => Boolean(window.selectionSent)), false);
  assert.ok(events.every((event) => event.offer_id !== featured.offer_id));

  await submit("Другой пустой поиск");
  await page.getByRole("region", { name: "Из каталога" }).waitFor();
  assert.equal(searches.at(-1).discovery_kind, "hardware");
  assert.deepEqual(searches.at(-1).discovery_categories, ["hw-display", "host-a", "host-b", "soft-office"]);
  await setProfile(["host-a", "host-b", "host-c", "host-d", "host-e", "host-f", "host-g"]);
  await submit("Персональная подборка");
  await page.getByRole("region", { name: "Подборка для вас" }).waitFor();
  assert.deepEqual(searches.at(-1).discovery_categories, ["hw-display", "host-a", "host-b", "host-c", "host-d", "host-e"]);
  await setProfile([]);
  await submit("Другой пустой поиск");
  assert.deepEqual(searches.at(-1).discovery_categories, ["hw-display", "soft-office"]);
  const explicit = { available: true, category_id: "selected-taxonomy" };
  await Promise.all([page.waitForResponse(origin + "/api/v1/search"), setFilters(explicit)]);
  assert.equal(searches.at(-1).discovery_kind, undefined);
  assert.equal(searches.at(-1).discovery_categories, undefined);
  assert.deepEqual(searches.at(-1).filters, explicit);
});

test("slow catalog request preserves the draft and gives an independent route to the shop", async t => {
  let attempts = 0;
  const { page, input } = await storefront(t, (route, endpoint) => {
    if (endpoint !== "search") return route.fulfill({ json: { suggestions: [] } });
    attempts++;
    if (attempts === 1) return;
    return route.fulfill({ json: { status: "clarify", primary: [], guidance: {
      question: "На какой системе будет работать программа?", options: [], follow_up: true,
    } } });
  });
  await page.clock.install();
  const query = "личный ассистент на ПК (не линукс)";
  await input.fill(query);
  await Promise.all([page.waitForRequest(origin + "/api/v1/search"), input.press("Enter")]);
  await page.clock.runFor(3100);
  const shop = page.getByRole("link", { name: "Открыть каталог Softline" });
  assert.equal(await shop.getAttribute("href"), "https://store.softline.ru/");
  await page.clock.runFor(9000);
  const retry = page.getByRole("button", { name: "Повторить поиск" });
  await retry.waitFor();
  assert.equal(await input.inputValue(), query);
  await retry.click();
  await page.getByText("На какой системе будет работать программа?").waitFor();
  assert.equal(await shop.count(), 0);
  assert.equal(attempts, 2);
});

test("an unsuccessful answer closes the dialog and lets the buyer edit the original query", async (t) => {
  const { page, input, submit } = await storefront(t, (route, endpoint) => {
    if (endpoint !== "search") return route.fulfill({ json: { suggestions: [] } });
    const { answer } = route.request().postDataJSON();
    return route.fulfill({ json: answer
      ? { status: "no_match", reason: "no_eligible_offers", dialog_complete: true, primary: [] }
      : { status: "clarify", guidance: { follow_up: true, question: "Какой разъём нужен?" }, primary: [] } });
  });
  await submit("Кабель для крейдла");
  const answer = page.getByRole("textbox", { name: "Ваше уточнение", exact: true });
  await answer.fill("фирменный 12-контактный");
  await answer.press("Enter");
  await page.getByRole("heading", { name: "Подходящих предложений не найдено" }).waitFor();
  assert.equal(await answer.count(), 0);
  assert.match(await page.locator(".slw-request").textContent(), /фирменный 12-контактный/);
  await page.getByRole("button", { name: "Изменить запрос", exact: true }).tap();
  assert.equal(await input.evaluate(el => el.getRootNode().activeElement === el), true);
});

test("one full-width results grid shows the catalog count and keeps the original receipt positions", async (t) => {
  const primary = Array.from({ length: 8 }, (_, i) => ({ ...offer(String(i + 1)), doc_key: "offer:" + (i + 1) }));
  const { page, submit } = await storefront(t, (route, endpoint) => {
    if (endpoint === "suggestions") return route.fulfill({ json: { suggestions: [] } });
    return route.fulfill({ json: { status: "ok", event_tracking: false, primary, primary_total: 384,
      top_four: primary.slice(0, 4).map((offer, i) => ({
        offer_id: offer.offer_id, doc_key: offer.doc_key, position: i + 1, result_group: "primary",
      })) } });
  });
  await page.setViewportSize({ width: 1400, height: 900 });
  await submit("коммутаторы");
  const results = page.locator('[data-group="primary"]');
  await results.getByRole("heading", { name: /Подходящие предложения 384/ }).waitFor();
  assert.equal(await results.count(), 1);
  assert.equal(await results.locator(".slw-card").count(), 8);
  await results.getByText("Показано 8 из 384").waitFor();
  const boxes = await results.locator(".slw-card").evaluateAll((items) =>
    items.slice(0, 4).map((item) => [item.offsetTop, item.offsetLeft]));
  assert.equal(new Set(boxes.map(([top]) => top)).size, 1);
  assert.equal(new Set(boxes.map(([, left]) => left)).size, 4);
});
