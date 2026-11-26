// Run against a test stand with Mock ML and Mock ТОиР. This creates one mock ticket per viewport.
const assert = require('node:assert/strict');
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const base = process.env.DEMO_APP_URL;
if (!base) throw Error('Укажите DEMO_APP_URL для тестового стенда.');

async function verifyDiagnosisRetry(page) {
  let attempts=0, release;
  const waiting=new Promise(resolve=>{release=resolve;});
  const target='**/api/diagnose';
  await page.route(target, async route=>{
    attempts++;
    if(attempts===1){
      await route.fulfill({status:502, contentType:'application/json', body:JSON.stringify({error:'Нет ответа от учебного ML.'})});
      return;
    }
    await waiting;
    await route.continue();
  });
  try {
    await page.goto(base);
    const retry=page.locator('#retry');
    await retry.waitFor();
    assert.match(await page.locator('#view').innerText(),/Нет ответа от учебного ML/);
    assert.equal(await page.locator('.hero-verdict').count(),0);
    await Promise.all([page.waitForRequest(req=>new URL(req.url()).pathname==='/api/diagnose'),retry.click()]);
    assert(await retry.isDisabled());
    await retry.evaluate(button=>button.click());
    release();
    await page.locator('.hero-verdict').waitFor();
    assert.equal(attempts,2);
  } finally {
    release();
    await page.unroute(target);
  }
}

async function verify(browser, viewport) {
  const context = await browser.newContext({viewport, locale:'ru-RU'});
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  const nav = name => page.locator('[data-nav="' + name + '"]').click();
  async function fits() {
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), page.url());
  }
  try {
    await verifyDiagnosisRetry(page);
    await fits();
    const verdict = await page.locator('.hero-verdict').boundingBox();
    assert(verdict.y + verdict.height < viewport.height, 'Стартовый вердикт должен помещаться на первом экране');
    assert.equal(await page.locator('.signal-readings dd').count(),3);

    await page.locator('#vehicle-select').selectOption('P456AT178');
    await page.locator('#inspection-select').selectOption('S-0003');
    await nav('ticket');
    assert.equal(await page.locator('#prepare-ticket').count(),0,'Предыдущая заявка должна быть недоступна после смены ТС');
    await page.locator('#run-diagnosis').click();
    await page.locator('.verdict').waitFor();
    assert.match(await page.locator('.verdict').innerText(),/запис/i);
    await nav('ticket');
    assert.equal(await page.locator('#prepare-ticket').count(),0);

    for (const [id,expected] of [['S-0001','Норма'], ['S-0003','Сбой проверки'], ['S-0063','Отклонение']]) {
      await page.goto(base + '/demo/');
      await fits();
      await page.locator('.scenarios a[href*="'+ id +'"]').click();
      await page.locator('.verdict').waitFor();
      const text = await page.locator('.verdict').innerText();
      assert(text.includes(id) && text.includes(expected),text);
      await fits();
    }
    await page.getByRole('button',{name:'Какой тепловой зазор клапанов?'}).click();
    const answer = page.locator('.message.assistant').last();
    await answer.waitFor();
    assert.match(await answer.innerText(),/0[,.]3/);
    await answer.locator('[data-chat-source]').first().click();
    await page.locator('#detail-dialog[open]').waitFor();
    const pdf = await page.locator('#detail-content a').getAttribute('href');
    assert.match(pdf,/^\/manuals\/.+#page=\d+$/);
    assert.equal((await context.request.head(base + pdf.split('#')[0])).status(),200);
    await page.locator('#detail-dialog [data-close]').click();
    await page.getByRole('button',{name:'Можно ли своим ходом перегнать машину на базу?'}).click();
    await page.waitForFunction(()=>document.querySelectorAll('.message.assistant').length===2);
    assert.match(await page.locator('.message.assistant').last().innerText(),/недостаточ/i);
    await nav('ticket');
    await page.locator('#prepare-ticket').click();
    await page.locator('#confirm-ticket').click();
    await page.locator('.delivery').filter({hasText:/TKT-\d+/}).waitFor();
    const receipt = (await page.locator('.delivery').innerText()).match(/TKT-\d+/)[0];
    assert.match(await page.locator('.ticket-fields').innerText(),/O658MX98/);
    await fits();
    await nav('chat');
    await page.locator('#question').fill('Какие заявки уже были по машине?');
    await page.locator('#chat-form button[type=submit]').click();
    await page.locator('.message.assistant').filter({hasText:receipt}).waitFor();
    await page.getByRole('button',{name:'Сравни с предыдущей проверкой',exact:true}).click();
    const comparison = page.locator('.message.assistant').filter({hasText:'Для расчёта изменения нужны два измеренных индекса'});
    await comparison.waitFor();
    assert.match(await comparison.innerText(), /S-0063[\s\S]*S-0062 · сбой записи/);
    await fits();
    await nav('fleet');
    for (const [category, count] of [['normal','25'], ['attention','15'], ['quarantine','10']]) {
      assert.equal(await page.locator('[data-fleet-filter='+category+'] strong').textContent(), count);
    }
    await page.locator('[data-fleet-history=O658MX98]').click();
    await page.locator('#history-orders').filter({hasText:receipt}).waitFor();
    assert.match(await page.locator('#history-orders').innerText(),/S-0063.*DM-.*зарегистрирована в ТОиР/);
    assert.deepEqual(await page.locator('.bar-col b').allTextContents(),['0,36','0,63','—','0,77']);
    await page.locator('#detail-dialog [data-close]').click();
    await page.locator('[data-fleet-filter=quarantine]').click();
    assert.equal(await page.locator('[data-fleet-history]').count(),10);
    assert.equal(await page.locator('[data-fleet-history]').first().getAttribute('data-fleet-history'),'A001MC178');
    await page.locator('[data-fleet-history]').first().click();
    await page.locator('#detail-dialog figure').waitFor();
    assert((await page.locator('.bar-col').count()) >= 3);
    assert.deepEqual(errors,[]);
    console.log('PASS',viewport.width+'×'+viewport.height,'— вердикт, выбор ТС, C1–C4, PDF, квитанция и ссылки из видео');
  } finally {
    await context.close();
  }
}
(async()=>{
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_PATH});
  try {
    for (const viewport of [{width:1440,height:900},{width:375,height:812}]) await verify(browser,viewport);
  } finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exitCode=1;});
