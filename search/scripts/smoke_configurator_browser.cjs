const assert = require("node:assert/strict");
const { chromium } = require("playwright");

const base = new URL(process.argv[2]);
const isLoopback = ["127.0.0.1", "localhost", "[::1]"].includes(base.hostname);

async function expectStatus(page, text) {
  await page.locator("#config-status").getByText(text, { exact: true }).waitFor();
}

async function run() {
  const browser = await chromium.launch({
    ...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE ?
      { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE } : {}),
  });
  const context = await browser.newContext({
    ignoreHTTPSErrors: isLoopback,
    viewport: { width: 1280, height: 900 },
  });
  try {
    const page = await context.newPage();
    const uncaught = [];
    page.on("pageerror", (error) => uncaught.push(error.message));
    await page.goto(new URL("/", base).href);
    await page.locator('a[href="/configure"], a[href="configure"]').first().click();
    assert.equal(new URL(page.url()).pathname, "/configure");
    await page.getByRole("heading", { name: "Комплект сервера и ПО по ТЗ" }).waitFor();
    await page.getByRole("button", { name: "Подставить пример" }).click();
    await page.getByRole("button", { name: "Разобрать требования" }).click();
    await page.getByRole("heading", { name: "Требования к комплекту" }).waitFor();
    assert.equal(await page.locator("[name=host_ref]").inputValue(), "IFS 00886");
    assert.equal(await page.locator("[name=os_release]").inputValue(), "8");
    assert.equal(await page.locator("[name=storage_gb]").inputValue(), "2000");
    await page.getByRole("button", { name: "Подобрать варианты" }).click();
    await expectStatus(page, "Подтверждено");
    const os = page.locator("#selection-form select[name=os]");
    assert.equal(await os.inputValue(), "499417");

    await page.getByRole("button", { name: "Подготовить запрос КП" }).click();
    await page.getByLabel("Черновик для менеджера").waitFor();
    assert.match(await page.getByLabel("Черновик для менеджера").inputValue(), /REDOS-SRV-STD-UP0-1YE-0126/);
    assert.equal(await page.getByRole("link", { name: "Открыть Softline B2B" }).getAttribute("href"),
      "https://store.softline.ru/b2b/");

    if (base.protocol === "https:") {
      await page.getByRole("button", { name: "Получить ссылку" }).click();
      const shareInput = page.getByLabel("Ссылка на выбранные позиции и параметры");
      await shareInput.waitFor();
      const share = new URL(await shareInput.inputValue());
      assert.equal(share.origin, base.origin);
      assert.equal(share.pathname, "/configure");
      assert.equal(share.search, "");
      assert.ok(share.hash.startsWith("#share=v1."));

      const mobile = await context.newPage();
      await mobile.setViewportSize({ width: 390, height: 844 });
      await mobile.goto(share.href);
      await expectStatus(mobile, "Подтверждено");
      assert.equal(await mobile.locator("#brief").inputValue(), "");
      assert.equal(await mobile.locator("[name=host_ref]").inputValue(), "");
      assert.equal(await mobile.locator("#selection-form select[name=os]").inputValue(), "499417");
      const overflow = await mobile.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
      assert.equal(overflow, false, "mobile configurator should fit within its viewport");
      await mobile.close();
    }

    await os.selectOption("");
    await page.getByRole("button", { name: "Проверить выбранные позиции" }).click();
    await expectStatus(page, "Нужно уточнить");
    await os.selectOption("499417");
    await page.locator("[name=ram_gb]").fill("128");
    await page.getByRole("button", { name: "Проверить выбранные позиции" }).click();
    await expectStatus(page, "Конфликт");
    assert.equal(await page.getByRole("button", { name: "Подготовить запрос КП" }).count(), 0);
    assert.deepEqual(uncaught, []);
    console.log("Browser smoke passed for extraction, checked bundle, quote, replacement and conflict.");
    if (base.protocol === "https:") console.log("HTTPS share and mobile reopen passed.");
  } finally {
    await browser.close();
  }
}

run().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
