// Run against a plain loopback static server. No credentials or external requests.
import assert from 'node:assert/strict';

export async function checkMap(browser, site) {
  assert.equal(new URL(site).hostname, '127.0.0.1');
  assert.equal(new URL(site).origin, site);
  async function setup(width, options = {}) {
    const mobile = width < 600;
    const ctx = await browser.newContext({
      viewport: { width, height: mobile ? 844 : 950 }, isMobile: mobile,
      hasTouch: mobile, reducedMotion: 'reduce', serviceWorkers: 'block', ...options
    });
    // Serve repeated asset reads from a per-context cache. Never cache a document.
    const assets = new Map();
    await ctx.route('**/*', async route => {
      const url = new URL(route.request().url());
      if (url.origin !== site) return route.abort();
      if (!url.pathname.startsWith('/assets/')) return route.continue();
      if (!assets.has(url.href)) assets.set(url.href, route.fetch({maxRedirects: 0}));
      return route.fulfill({ response: await assets.get(url.href) });
    });
    const page = await ctx.newPage();
    page.setDefaultTimeout(6500);
    return page;
  }
  const directory = await setup(390, { javaScriptEnabled: false });
  await directory.goto(site + '/platforms/');
  const anchors = directory.locator('.vn-body a[data-id]');
  assert.equal(await anchors.count(), 20);
  const routes = {};
  for (const a of await anchors.all()) {
    assert.ok(await a.isVisible());
    routes[await a.getAttribute('data-id')] = await a.getAttribute('href');
  }
  assert.equal(new Set(Object.values(routes)).size, 20);
  await directory.locator('[data-id="reserve"]').tap();
  await directory.waitForURL(site + routes.reserve);
  await directory.context().close();
  console.log('PASS 20 visible directory destinations and direct touch without JavaScript');

  const targets = [...Object.values(routes), '/platforms/', '/kids/animals/',
    '/kids/books/', '/kids/freebies/', '/kids/parents-teachers/'];
  const changed = targets.filter(route => ['/','/platforms/'].includes(route) ||
    /^\/(flow|ludus|ars|arcana|capture|sonora|worldframe)\//.test(route));
  for (const width of [390, 1440, 320, 820]) {
    const p = await setup(width);
    const touch = width < 600;
    const activate = el => touch ? el.tap() : el.click();
    const visit = async route => {
      const previous = p.url();
      const res = await p.goto(site + route);
      // Hash navigation within Settings uses the existing document.
      if (res) assert.equal(res.status(), 200, route);
      else {
        assert.ok(route.startsWith('/account/settings/#'));
        assert.equal(previous.split('#')[0], site + '/account/settings/');
      }
      assert.equal(p.url(), site + route);
    };
    const checkWidth = async () => {
      const delta = await p.evaluate(() => document.documentElement.scrollWidth - innerWidth);
      assert.ok(delta <= 1, p.url() + ' overflows at ' + width + ' by ' + delta);
    };
    const decoded = async () => p.evaluate(async () => {
      const imgs = [...document.querySelectorAll('img[src*="/brand/"]')].filter(i => i.getClientRects().length);
      for (const img of imgs) {
        await img.decode();
        if (!img.naturalWidth || !img.naturalHeight) throw Error('Missing ' + img.src);
      }
    });
    for (const route of (width === 320 || width === 820 ? changed : targets)) {
      await visit(route);
      await decoded();
      await checkWidth();
      if (width === 1440 || width === 390) {
        assert.equal((await p.reload()).status(), 200);
        assert.equal(p.url(), site + route);
        await decoded();
        if (route.startsWith('/kids/')) assert.equal(await p.locator('a[href*="/account/"], [data-account-menu]').count(), 0);
      }
    }
    console.log('PASS route layout and visible emblems', width);
    if (width === 320 || width === 820) {
      await p.context().close();
      continue;
    }
    const go = async (selector, route) => {
      const link = p.locator(selector).filter({ visible: true }).first();
      await activate(link);
      await p.waitForURL(site + route);
      await decoded();
    };
    await visit('/');
    const choice = p.locator('#ve-choice');
    for (const [id, route] of Object.entries(routes)) {
      await choice.selectOption(id);
      assert.equal(p.url(), site + '/');
      const dest = id === 'publishing' ? '/platforms/' : route;
      assert.equal(await p.locator('#ve-link').getAttribute('href'), dest);
      const label = await choice.locator('option:checked').textContent();
      assert.equal(await p.locator('#ve-name').textContent(), label);
      assert.equal(await p.locator('#ve-action').textContent(),
        id === 'publishing' ? 'Explore all 20 identities' : 'Explore ' + label);
      assert.equal(await p.locator('#ve-icon').getAttribute('src'),
        await choice.locator('option:checked').getAttribute('data-image'));
      await decoded();
    }
    await choice.selectOption('publishing');
    for (const [id, route] of Object.entries(routes)) {
      await go('.ve [data-identity="' + id + '"]', id === 'publishing' ? '/platforms/' : route);
      await p.goBack();
      await choice.selectOption('publishing');
    }
    console.log('PASS 20 inspections, 20 one-action links and Back', width);
    await choice.selectOption('flow');
    await go('#ve-link', routes.flow);
    await go('.vn-project[data-id="reserve"]', routes.reserve);
    await go('.vn-related [data-id="performance"]', routes.performance);
    await go('.vn-return a:first-child', routes.flow);
    await go('.vn-project[data-id="grid"]', routes.grid);
    await go('.vn-crumb a:last-of-type', routes.flow);
    await go('.vn-return a:last-child', '/platforms/');
    await go('.vn-group [data-id="mythos"]', routes.mythos);
    await go('a[href="version-0-9/"]', routes['version-09']);
    await go('a[href="../"]', routes.mythos);
    await visit(routes.ludus);
    await go('.vn-project[data-id="novem"]', routes.novem);
    await activate(p.locator('summary'));
    assert.match(await p.locator('details p').innerText(), /7 completes/);
    await go('.vn-related [data-id="motus"]', routes.motus);
    await go('.vn-return a:first-child', routes.ludus);
    await visit(routes.worldframe);
    await go('.vn-return a:first-child', '/');
    for (const owner of ['flow', 'ludus']) {
      await visit(routes[owner]);
      for (const project of await p.locator('.vn-project').all()) {
        const url = await project.getAttribute('href');
        await activate(project);
        await p.waitForURL(site + url);
        for (const sibling of await p.locator('.vn-related a').all()) {
          const target = await sibling.getAttribute('href');
          await activate(sibling);
          await p.waitForURL(site + target);
          await p.goBack();
        }
        await go('.vn-return a:first-child', routes[owner]);
      }
    }
    if (touch) {
      await activate(p.locator('[data-menu-button]'));
      await go('#mobile-menu a[href="/platforms/"]', '/platforms/');
    } else {
      await visit('/');
      await p.emulateMedia({ reducedMotion: 'no-preference' });
      const moving = p.locator('[data-identity="flow"]');
      await p.locator('.ve-map').scrollIntoViewIfNeeded();
      const box = await moving.boundingBox();
      await p.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
      const state = () => moving.evaluate(el => [el, el.parentElement].map(e => getComputedStyle(e).animationPlayState));
      assert.deepEqual(await state(), ['paused', 'paused']);
      await p.mouse.move(0,0);
      await p.locator('.ve-core').press('Tab');
      assert.ok(await moving.evaluate(el => el.matches(':focus-visible') && getComputedStyle(el).outlineStyle !== 'none'));
      assert.deepEqual(await state(), ['paused', 'paused']);
      const [tab] = await Promise.all([p.context().waitForEvent('page'), moving.click({ modifiers: ['Control'] })]);
      await tab.waitForURL(site + routes.flow);
      await tab.close();
      await moving.press('Enter');
      await p.waitForURL(site + routes.flow);
      // A 1440 x 950 window at 200% page zoom exposes 720 x 475 CSS pixels.
      await p.setViewportSize({ width: 720, height: 475 });
      for (const route of changed) {
        await visit(route);
        await decoded();
        await checkWidth();
      }
    }
    await p.setViewportSize({ width, height: touch ? 844 : 950 });
    for (const hash of ['connected-platforms', 'connected-applications', 'performance-connection', 'unknown']) {
      await visit('/account/settings/#' + hash);
      for (const section of ['connected-platforms','connected-applications','performance-connection']) {
        const el = p.locator('#' + section);
        assert.equal(await el.count(), 1);
        assert.equal(await el.isVisible(), false);
      }
      const signIn = p.locator('#settings-sign-in');
      await p.waitForFunction(expected => new URL(document.querySelector('#settings-sign-in').href)
        .searchParams.get('next') === expected, '/account/settings/' + (hash === 'unknown' ? '' : '#' + hash));
      const url = new URL(await signIn.getAttribute('href'), p.url());
      assert.equal(url.origin, site);
      assert.equal(url.pathname, '/account/sign-in/');
      assert.equal(url.searchParams.get('next'), '/account/settings/' + (hash === 'unknown' ? '' : '#' + hash));
    }
    console.log('PASS family paths, siblings, independent return, puzzle, signed-out privacy and retained routes', width);
    await p.context().close();
  }
}
