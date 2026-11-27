const assert = require('node:assert/strict');
const path = require('node:path');
const { test } = require('node:test');
const { chromium } = require('playwright');

const web = path.resolve(__dirname, '../../searchapp/web');
test('agent setup copies each configuration and explains manual selection when clipboard is blocked', async (t) => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE });
  t.after(() => browser.close());
  const page = await browser.newPage();
  await page.route('**/*', async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname === '/ai') return route.fulfill({ path: path.join(web, 'ai.html'), contentType: 'text/html' });
    if (url.pathname === '/static/ai.js') return route.fulfill({ path: path.join(web, 'ai.js'), contentType: 'text/javascript' });
    return route.fulfill({ body: '', contentType: 'text/javascript' });
  });
  await page.addInitScript(() => {
    customElements.define('pixel-assistant', class extends HTMLElement { say(message) { this.textContent = message; } });
    Object.defineProperty(navigator, 'clipboard', { value: { writeText: async (value) => {
      if (window.blockCopy) throw new Error('Clipboard blocked');
      window.copied = value;
    } } });
  });
  await page.goto('https://storefront.test/ai');
  for (const button of await page.locator('[data-copy-target]').all()) {
    const id = await button.getAttribute('data-copy-target');
    await button.click();
    assert.equal(await page.evaluate(() => window.copied), (await page.locator('#' + id).textContent()).trim());
  }
  await page.locator('#ask-keychik').click();
  assert.match(await page.locator('#keychik').textContent(), /скопирован/);
  await page.evaluate(() => { window.blockCopy = true; });
  await page.locator('#ask-keychik').click();
  assert.equal(await page.evaluate(() => getSelection().toString()), 'https://forge.sabini.ch/mcp');
  assert.match(await page.locator('#keychik').textContent(), /выделен/);
});
