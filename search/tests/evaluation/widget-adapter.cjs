const assert = require("node:assert/strict");
const { createHash } = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const { chromium } = require("playwright");

const project = path.resolve(__dirname, "../..");
const web = path.join(project, "searchapp/web");
const pm = path.resolve(project, "../assistant");
const origin = "https://store-fixture.test";
const sessionId = "6d388878-d235-40e5-8c75-4065145aa841";
const filters = { kind: "hardware", available: true };
const hardQuery = "сервер до 180 000 ₽, без Windows, с 64 ГБ ОЗУ";
const unknown = "неизвестный сервер только с 64 ГБ";
const subtype = "стоечный сервер";
const helpName = "Помощь с подбором в магазине";

test("storefront guidance and Keychik adapter in Chromium", async (t) => {
  const pmSource = fs.readFileSync(path.join(pm, "pixel-assistant.js"), "utf8");
  const pmStyle = pmSource.match(/const STYLE = `([\s\S]+?)`;/u)?.[1];
  assert.ok(pmStyle, "Could not find the saved PM component's CSP style source");
  const styleHash = createHash("sha256").update(pmStyle).digest("base64");
  const docs = fs.readFileSync(path.join(project, "docs/integration.md"), "utf8");
  const pmSnippet = [...docs.matchAll(/```html\n([\s\S]+?)\n```/gu)]
    .map(([, html]) => html).find((html) => html.includes('data-assistant-target="#keychik"'));
  assert.ok(pmSnippet, "The documented Keychik adapter is missing");

  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE,
    args: ["--host-resolver-rules=MAP * ~NOTFOUND"] });
  t.after(() => browser.close());
  const context = await browser.newContext({ serviceWorkers: "block", viewport: { width: 390, height: 844 },
    isMobile: true, hasTouch: true, reducedMotion: "reduce" });
  context.setDefaultTimeout(4500);
  const searches = [];
  const blocked = [];
  const errors = [];
  const modules = new Set();
  await context.routeWebSocket("**/*", (socket) => { blocked.push(socket.url()); socket.close(); });
  await context.route("**/*", (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.origin === origin && url.pathname === "/") {
      const mode = url.searchParams.get("mode");
      const attributes = new Map([["direct", 'data-assistant-target="#manager-chat"'],
        ["missing", 'data-assistant-target="#missing"'], ["legacy", 'data-assistant="true"']]);
      const embed = mode === "keychik" ? pmSnippet : `<div id="catalog-search"></div>
        <script defer src="/static/widget.js" data-target="#catalog-search" ${attributes.get(mode) || ""}></script>`;
      return route.fulfill({ contentType: "text/html; charset=utf-8", headers: {
        "Content-Security-Policy": `default-src 'self'; style-src 'self' 'sha256-${styleHash}'`,
      }, body: `<!doctype html><html lang="ru"><meta charset="utf-8">
        <meta name="viewport" content="width=device-width,initial-scale=1">
        <button type="button" id="manager-chat">Тестовый чат</button>${embed}</html>` });
    }
    if (url.origin === origin && ["/static/widget.js", "/static/widget.css"].includes(url.pathname)) {
      return route.fulfill({ path: path.join(web, path.basename(url.pathname)) });
    }
    if (url.origin === origin && /^\/assistant\/(pixel-assistant|assistant-art|assistant-brain|secret-reward)\.js$/u.test(url.pathname)) {
      modules.add(path.basename(url.pathname));
      return route.fulfill({ path: path.join(pm, path.basename(url.pathname)), contentType: "application/javascript" });
    }
    if (url.origin === origin && url.pathname === "/api/v1/suggestions") {
      return route.fulfill({ json: { suggestions: [] } });
    }
    if (url.origin === origin && url.pathname === "/api/v1/search") {
      const body = request.postDataJSON();
      searches.push(body);
      const common = { status: "ok", primary: [], event_tracking: false };
      if (body.answer === subtype || body.task === "servers") return route.fulfill({ json: common });
      if (body.query === unknown) return route.fulfill({ json: { ...common, status: "no_match", reason: "no_named_offer",
        guidance: { question: "Уточните модель", options: [{ label: "Изменить запрос", action: "edit" }] },
      } });
      return route.fulfill({ json: { ...common, status: "clarify", guidance: {
        question: "Какой сервер нужен?", options: [{ label: "Стоечный", query: subtype }],
      } } });
    }
    blocked.push(`${request.method()} ${url.origin}${url.pathname}`);
    return route.abort("blockedbyclient");
  });

  const page = await context.newPage();
  await page.addInitScript(id => sessionStorage.setItem("slw-session-id", id), sessionId);
  page.on("pageerror", (error) => errors.push(error.message));
  const input = page.getByRole("combobox");
  const help = page.getByRole("button", { name: helpName, exact: true });
  const scope = page.getByRole("button", { name: "Стоечный", exact: true });

  async function load(mode = "") {
    await page.goto(`${origin}/?mode=${mode}`);
    await input.waitFor();
    await page.evaluate((filters) => {
      const mount = document.querySelector("#catalog-search");
      mount.dispatchEvent(new CustomEvent("softline:filters", { detail: { filters } }));
      window.integration = { clicks: 0, handoffs: [], opens: [], policy: [] };
      document.querySelector("#manager-chat").addEventListener("click", () => { window.integration.clicks++; });
      document.addEventListener("softline:assistant-request", (event) => window.integration.handoffs.push({
        detail: event.detail, bubbles: event.bubbles, composed: event.composed, cancelable: event.cancelable,
      }));
      document.querySelector("pixel-assistant")?.addEventListener("assistant:chat", ({ detail }) => window.integration.opens.push(detail));
      document.addEventListener("securitypolicyviolation", (event) => window.integration.policy.push(event.violatedDirective));
    }, filters);
  }

  async function submit(text) {
    await input.fill(text);
    await input.press("Enter");
    await scope.waitFor();
  }

  await load();
  await submit(hardQuery);
  await scope.tap();
  await page.locator('.slw-summary[data-status="ok"]').waitFor();
  assert.equal(await input.inputValue(), hardQuery);
  assert.deepEqual(searches.at(-1), { session_id: sessionId, query: hardQuery, answer: subtype, assist: false, filters, limit: 10 });
  assert.equal(await help.count(), 0);

  await submit("сервер");
  await scope.tap();
  await page.locator('.slw-summary[data-status="ok"]').waitFor();
  assert.equal(searches.at(-1).query, "сервер");
  assert.equal(searches.at(-1).answer, subtype);

  await submit("сервер");
  await input.fill(hardQuery);
  const beforeEdited = searches.length;
  await scope.tap();
  await page.getByText(/Запрос изменился/).waitFor();
  assert.equal(searches.length, beforeEdited);
  assert.equal(await input.inputValue(), hardQuery);

  const capped = "Ж".repeat(240);
  await submit(capped);
  await scope.tap();
  await page.locator('.slw-summary[data-status="ok"]').waitFor();
  assert.equal(await input.inputValue(), capped);
  assert.equal(searches.at(-1).query, capped);
  assert.equal(searches.at(-1).answer, subtype);

  await input.fill(unknown);
  await input.press("Enter");
  await page.getByRole("button", { name: "Начать подбор по задаче" }).tap();
  const beforeTask = searches.length;
  await page.getByRole("button", { name: "Серверы", exact: true }).tap();
  await page.getByText("Подбор: Серверы", { exact: true }).waitFor();
  assert.equal(searches.length, beforeTask + 1);
  assert.equal(await input.inputValue(), unknown);
  assert.deepEqual(searches.at(-1), { session_id: sessionId, query: unknown, task: "servers", filters, limit: 10 });
  await page.getByRole("button", { name: "Снять подбор", exact: true }).tap();
  await page.getByRole("button", { name: "Начать подбор по задаче" }).waitFor();
  assert.equal(searches.at(-1).task, undefined);

  await load("missing");
  await submit(hardQuery);
  assert.equal(await help.count(), 0);

  await load("direct");
  await submit(hardQuery);
  await help.tap();
  assert.equal(await page.evaluate(() => window.integration.clicks), 1);
  await page.evaluate(() => document.addEventListener("softline:assistant-request", (event) => event.preventDefault(), { once: true }));
  await help.tap();
  assert.equal(await page.evaluate(() => window.integration.clicks), 1);

  await load("legacy");
  await submit(hardQuery);
  await help.tap();
  assert.deepEqual(await page.evaluate(() => [window.integration.handoffs.length, window.integration.clicks]), [1, 0]);

  await load("keychik");
  const assistant = page.locator("pixel-assistant");
  await assistant.locator("canvas").waitFor();
  assert.equal(await assistant.evaluate((node) => getComputedStyle(node).position), "fixed");
  await submit(hardQuery);
  const searchesBeforeChat = searches.length;
  await help.tap();
  assert.deepEqual(await page.evaluate(() => window.integration), {
    clicks: 1, handoffs: [{ detail: { query: hardQuery, filters }, bubbles: true, composed: true, cancelable: true }],
    opens: [{ selector: "#manager-chat", opened: true }], policy: [],
  });
  assert.equal(searches.length, searchesBeforeChat);
  await page.locator("#manager-chat").evaluate((node) => node.remove());
  await help.tap();
  await page.getByText("Чат магазина сейчас недоступен.", { exact: true }).waitFor();
  assert.equal(await page.evaluate(() => window.integration.clicks), 1);
  assert.deepEqual([...modules].sort(), ["assistant-art.js", "assistant-brain.js", "pixel-assistant.js", "secret-reward.js"]);
  assert.deepEqual(blocked, []);
  assert.deepEqual(errors, []);
});
