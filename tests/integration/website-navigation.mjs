// Called with the disconnection suite's loopback-only Playwright page.
import assert from 'node:assert/strict';

const mobile = { width: 390, height: 844 };

export async function checkExplorer(page, site) {
  const original = page.viewportSize();
  const choice = page.locator('#ve-choice');
  const motion = page.locator('.ve-motion');
  const track = page.locator('.ve-track').first();
  const selected = page.locator('#ve-family [data-identity="reserve"][data-selected]');
  const ink = 'rgb(14, 47, 43)';
  const paper = 'rgb(246, 239, 223)';
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  for (const viewport of [original, mobile]) {
    await page.setViewportSize(viewport);
    await page.goto(site + '/');
    await page.locator('.ve[data-is-ready]').waitFor();
    assert.equal(await choice.locator('option').count(), 20);
    assert.equal(await page.locator('.ve-core[data-selected]').evaluate(el =>
      getComputedStyle(el).outlineColor), 'rgb(245, 206, 126)');
    await motion.click();
    assert.equal(await track.evaluate(el => getComputedStyle(el).animationPlayState), 'paused');
    await motion.click();
    assert.equal(await track.evaluate(el => getComputedStyle(el).animationPlayState), 'running');
    await choice.selectOption('reserve');
    assert.equal(await page.locator('#ve-link').getAttribute('href'), '/flow/reserve/');
    assert.deepEqual(await selected.evaluate(el => {
      const style = getComputedStyle(el);
      return [style.outlineColor, style.backgroundColor, style.color,
        getComputedStyle(el.closest('.ve-inspector')).backgroundColor];
    }), [ink, ink, paper, paper]);
    assert.ok(await selected.evaluate(el => {
      const rect = el.getBoundingClientRect();
      return rect.left >= 0 && rect.right <= innerWidth;
    }), 'selected family control fits the viewport');
    assert.equal(new URL(page.url()).pathname, '/');
    assert.equal(await page.locator('.ve [aria-pressed]').count(), 0);
    await choice.press('Tab');
    assert.ok(await page.locator('#ve-link').evaluate(el =>
      el === document.activeElement && el.matches(':focus-visible')));
    await page.keyboard.press('Tab');
    assert.ok(await selected.evaluate(el => el === document.activeElement && el.matches(':focus-visible') &&
      getComputedStyle(el).outlineWidth === '3px'), 'keyboard focus is distinct from selection');
    await page.keyboard.press('Tab');
    const performanceUrl = site + '/flow/performance/';
    const [response] = await Promise.all([
      page.waitForResponse(res => res.url() === performanceUrl &&
        res.request().isNavigationRequest() && res.request().resourceType() === 'document' &&
        res.frame() === page.mainFrame()),
      page.keyboard.press('Enter')
    ]);
    assert.equal(response.status(), 200, 'Performance document must return HTTP 200');
    await page.waitForURL(performanceUrl);
    const heading = page.getByRole('heading', { level: 1, name: 'Veni Performance', exact: true });
    assert.ok(await heading.isVisible(), 'Veni Performance heading must be visible');
    const flow = page.getByRole('navigation', { name: 'Breadcrumb' })
      .getByRole('link', { name: 'Veni Flow', exact: true });
    assert.ok(await flow.isVisible(), 'Veni Flow breadcrumb must be visible');
    assert.equal(await flow.getAttribute('href'), '/flow/', 'Performance parent must be Veni Flow');
    await page.goBack();
    assert.equal(page.url(), site + '/');
    await page.locator('.ve[data-is-ready]').waitFor();
    await choice.press('Home');
    await choice.press('ArrowDown');
    assert.equal(await choice.inputValue(), 'account');
    assert.ok(await choice.evaluate(el => document.activeElement === el), 'inspection keeps focus');
    assert.equal(await page.locator('#ve-link').getAttribute('href'), '/account/');
    await page.locator('.hero-copy a[href="#veni-reserve"]').click();
    await page.waitForURL(site + '/#veni-reserve');
    assert.equal(await page.locator('#veni-reserve').count(), 1);
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await motion.waitFor({ state: 'hidden' });
    assert.equal(await track.evaluate(el => getComputedStyle(el).animationName), 'none');
    await page.emulateMedia({ reducedMotion: 'no-preference' });
  }
  await page.setViewportSize(original);
  console.log('PASS Explorer at desktop and mobile widths, selection colours, keyboard, pause and reduced motion.');
}

export async function signInFromHub(page, site, credentials) {
  const link = page.locator('#settings-sign-in');
  const destination = async () => new URL(await link.getAttribute('href'), page.url()).searchParams.get('next');
  await page.goto(site + '/account/settings/#connected-applications');
  for (const id of ['connected-platforms', 'connected-applications', 'performance-connection']) {
    const section = page.locator('#' + id);
    assert.equal(await section.count(), 1);
    assert.equal(await section.isVisible(), false);
  }
  assert.equal(await destination(), '/account/settings/#connected-applications');
  await page.goto(site + '/account/settings/#performance-connection');
  await page.waitForFunction(() => new URL(document.querySelector('#settings-sign-in').href)
    .searchParams.get('next') === '/account/settings/#performance-connection');
  await page.goto(site + '/account/settings/#unknown');
  await page.waitForFunction(() => new URL(document.querySelector('#settings-sign-in').href)
    .searchParams.get('next') === '/account/settings/');

  const target = '/account/settings/#connected-platforms';
  await page.goto(site + '/account/');
  await page.locator('a[href="settings/#connected-platforms"]').click();
  await page.waitForURL(site + target);
  assert.equal(await destination(), target);
  await link.click();
  const form = page.locator('[data-sign-in-form][data-sign-in-ready="true"]');
  await form.locator('[name="email"]').fill(credentials.email);
  await form.locator('[name="password"]').fill(credentials.password);
  await form.getByRole('button', { name: 'Sign in', exact: true }).click();
  await page.waitForURL(site + target);

  async function checkHeading() {
    await page.locator('#connected-platforms-title').waitFor();
    for (const card of ['#connected-applications', '#performance-connection']) {
      await page.locator(card + ' [data-connected-badge]').waitFor();
    }
    await page.waitForFunction(() => {
      const top = document.querySelector('#connected-platforms-title').getBoundingClientRect().top;
      return top >= document.querySelector('.site-header').getBoundingClientRect().bottom - 1 && top < innerHeight;
    });
  }
  await checkHeading();
  const original = page.viewportSize();
  await page.setViewportSize(mobile);
  await page.reload();
  await checkHeading();
  await page.setViewportSize(original);
  console.log('PASS signed-out privacy, direct Settings anchors, hub sign-in and visible Connected Platforms heading after mobile reload.');
}
