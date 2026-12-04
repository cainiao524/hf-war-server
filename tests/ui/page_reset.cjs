// Real-browser integration for the temporary fixture from run_page_reset.py.
const assert = require('node:assert/strict');
const { chromium } = require('playwright');

async function main() {
  const url = new URL(process.env.HF_TEST_URL), token = process.env.HF_TEST_TOKEN;
  if (url.hostname !== '127.0.0.1' || !token) throw Error('Run with the isolated test fixture.');
  const config = async () => {
    const r = await fetch(new URL('/admin/api/config', url), { headers: {'X-Admin-Token': token} });
    assert.equal(r.status, 200); return r.json();
  };
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 }, reducedMotion: 'reduce' });
    const errors = []; page.on('pageerror', e => errors.push(e.message));
    page.on('dialog', d => d.accept());
    await page.goto(new URL('/admin', url).href);
    await page.locator('#tokenInput').fill(token); await page.locator('#loginForm button[type=submit]').click();
    await page.locator('#app').waitFor({ state: 'visible' });
    const tab = t => page.locator(`.tabs [data-tab="${t}"]`).click();
    const apply = page.locator('#dlgBody button', { hasText: '确认恢复默认' });
    const open = async (global = false) => { await page.locator(global ? '#btnDefaultSettings' : '#btnPageDefaults').click(); await apply.waitFor(); };
    const commit = async () => { await apply.click(); await page.locator('#dlg').waitFor({state:'hidden'}); };
    const before = await config();
    const names = page.locator('#nameLanguage');
    await names.selectOption('zh-TW');
    await page.locator('#q').fill('天使探險');
    assert.match(await page.locator('#list .prow').first().innerText(), /#127[\s\S]*天使探險/);
    await page.locator('#list .prow').first().click();
    assert.match(await page.locator('#pName').innerText(), /天使探險/);
    await page.locator('#eq').fill('虛無（特殊 BGM）');
    assert.match(await page.locator('#picker .erow').first().innerText(), /1408[\s\S]*虛無（特殊 BGM）/);
    await names.selectOption('en');
    assert.match(await page.locator('#pName').innerText(), /ANGEL'S VENTURE/);
    assert.match(await page.locator('#picker .erow').first().innerText(), /The Void \(Special BGM\)/);
    await page.reload();
    await page.locator('#app').waitFor({ state: 'visible' });
    assert.equal(await names.inputValue(), 'en');
    await names.selectOption('zh-CN');
    assert.deepEqual(await config(), before, 'name language changes must not write war config');
    await page.locator('#q').fill('97'); await page.locator('#list .prow').first().click();
    await page.locator('#eCustomId').fill('1430'); await page.locator('#btnAddId').click();
    const draftCount = await page.locator('#pCount').innerText();
    await open(); assert(await apply.isEnabled()); await page.locator('#dlgClose').click();
    assert.deepEqual(await config(), before, 'cancel and preview must not write');
    await tab('orders'); await page.locator('#orderList .orow').first().click(); await page.locator('#oNewsMsg').fill('仅草稿的新闻');
    await tab('map'); await open(); await commit();
    let cfg = await config();
    assert(cfg.customPlanets.every(x => !('position' in x || 'hidden' in x)));
    assert.deepEqual(cfg.planets, before.planets);
    assert.deepEqual(cfg.news, before.news);
    const override = cfg.customPlanets.find(x => x.index === 97); assert(override.label && override.regions);
    await tab('orders'); assert.equal(await page.locator('#oNewsMsg').inputValue(), '仅草稿的新闻');
    await tab('list'); assert.equal(await page.locator('#pCount').innerText(), draftCount);
    await open(); await commit(); cfg = await config();
    assert.deepEqual(cfg.planets, []); assert(!('regions' in cfg.customPlanets.find(x => x.index === 97)));
    assert.equal(cfg.customPlanets.find(x => x.index === 97).label, 'Saved label'); assert.deepEqual(cfg.news, before.news);
    assert.equal(await page.locator('#q').inputValue(), '97');
    await open(); assert(await apply.isDisabled()); await page.locator('#dlgClose').click();
    // Scope checks with a narrow screen as well as normal desktop editing.
    await page.setViewportSize({ width: 390, height: 844 });
    for (const t of ['list','map','orders','custom']) {
      await tab(t); const box = await page.locator('#btnPageDefaults').boundingBox(); assert(box && box.x >= 0 && box.x + box.width <= 390);
    }
    await open(); await commit(); cfg = await config();
    assert.deepEqual(cfg.customPlanets, []); assert.deepEqual(cfg.assignments, before.assignments); assert.deepEqual(cfg.news, before.news);
    await tab('orders'); await open(); await commit(); cfg = await config();
    assert.deepEqual(cfg.assignments, []); assert.deepEqual(cfg.news, []);
    assert.equal(cfg.officialAssignments, true); assert.equal(cfg.officialNews, true); assert.equal(cfg.configFirst, false);
    await open(true); await commit(); cfg = await config(); assert.equal(cfg.base,'official'); assert.equal(cfg.gweScope,'all'); assert.equal(cfg.autoPairEffects,false);
    await page.locator('#btnTheme').click(); await page.locator('#segStyle [data-v=glass]').click();
    await page.locator('#btnResetLook').click(); assert.equal(await page.locator('html').getAttribute('data-style'),'mot');
    await page.setViewportSize({ width: 1280, height: 900 });
    await tab('list'); await page.locator('#q').fill('97'); await page.locator('#list .prow').first().click();
    const campaignType = page.locator('#cType');
    assert.deepEqual(await campaignType.locator('option').evaluateAll(options => options.map(o => o.value)), ['0', '1', '2', '3', '4']);
    await page.locator('label:has(#cOn)').click();
    for (const [type, label] of [[1, '侦察战役'], [2, '剧情战役']]) {
      await campaignType.click();
      await page.locator('.combo:not(.hidden)').getByRole('option', { name: label, exact: true }).click();
      const response = page.waitForResponse(res => new URL(res.url()).pathname === '/admin/api/planet' && res.request().method() === 'POST');
      await page.locator('#btnSave').click();
      assert((await response).ok());
      await page.waitForFunction(name => document.querySelector('#cLive').textContent.includes(name), label);
      const snapshot = await (await fetch(new URL('/v1/snapshot', url))).json();
      assert.equal(snapshot.status.campaigns.find(c => c.planetIndex === 97).type, type);
      assert.equal(await campaignType.inputValue(), String(type));
    }
    await page.reload();
    await page.locator('#app').waitFor({ state: 'visible' });
    await page.locator('#q').fill('97'); await page.locator('#list .prow').first().click();
    assert.equal(await campaignType.inputValue(), '2');
    assert.match(await page.locator('#cLive').innerText(), /剧情战役/);
    assert.deepEqual(errors, []);
    console.log('Chromium: name settings, defaults, draft preservation, local appearance, and campaign type edits verified.');
  } finally { await browser.close(); }
}
main().catch(e => { console.error(e); process.exitCode = 1; });
