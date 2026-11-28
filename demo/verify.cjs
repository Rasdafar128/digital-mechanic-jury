// Run against a test stand with Mock ML and Mock ТОиР. This creates one mock ticket per viewport.
const assert = require('node:assert/strict');
const {readFile} = require('node:fs/promises');
const path = require('node:path');
const {chromium, request} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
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

async function verifySavedTicket(page, receipt) {
  const bookmark=()=>page.evaluate(()=>JSON.parse(sessionStorage.getItem('mechanic.case')));
  const saved=await bookmark();
  const mutations=[];
  const watch=request=>{if(request.method()==='POST')mutations.push(new URL(request.url()).pathname);};
  page.on('request',watch);
  try {
    await page.route('**/api/cases/'+saved.id, route=>route.fulfill({
      status:503,contentType:'application/json',body:JSON.stringify({error:'Временный сбой чтения.'})
    }),{times:1});
    await page.reload();
    await page.locator('#retry').waitFor();
    assert.match(await page.locator('#view').innerText(),/Временный сбой чтения/);
    assert.equal((await bookmark()).id,saved.id);
    await page.locator('#retry').click();
    await page.locator('.delivery').filter({hasText:receipt}).waitFor();
    assert.equal(await page.locator('[aria-current=page]').getAttribute('data-nav'),'ticket');

    await page.goto(base+'/?vehicle=P456AT178&check=S-0063');
    await page.getByRole('link',{name:'К рабочему месту'}).click();
    await page.locator('.delivery').filter({hasText:receipt}).waitFor();
    assert.equal((await bookmark()).id,saved.id);
    assert.deepEqual(mutations,[],'Восстановление сохранённого разбора требует только чтения');
  } finally {
    page.off('request',watch);
  }
}

async function verifyHistoryTicket(page, receipt) {
  const bookmark = () => page.evaluate(() => JSON.parse(sessionStorage.getItem('mechanic.case')));
  const confirmed = await bookmark();
  await page.goto(base+'/?vehicle=O658MX98&check=S-0061');
  await page.locator('.hero').waitFor();
  await page.locator('[data-nav=ticket]').click();
  await page.locator('#prepare-ticket').click();
  await page.locator('#confirm-ticket').waitFor();
  const draft = await bookmark();
  await page.goto(base+'/?vehicle=P456AT178&check=S-0003');
  await page.locator('.hero').waitFor();
  await page.locator('[data-nav=fleet]').click();
  const previous = await bookmark();
  const openHistory = () => page.locator('[data-fleet-history=O658MX98]').click();
  const mutationPaths = [];
  const watch = req => {if(req.method()==='POST')mutationPaths.push(new URL(req.url()).pathname);};
  page.on('request',watch);
  try {
    await openHistory();
    const row = page.locator('#history-orders li').filter({hasText:receipt});
    const open = row.getByRole('button');
    await page.route('**/api/cases/'+confirmed.id, route => route.fulfill({
      status:503, contentType:'application/json', body:JSON.stringify({error:'Временный сбой чтения заявки.'})
    }), {times:1});
    await open.click();
    await row.getByRole('status').filter({hasText:'Временный сбой чтения'}).waitFor();
    assert.equal((await bookmark()).id,previous.id);
    assert(await open.isEnabled());
    await page.locator('#detail-content').evaluate(el=>{el.scrollTop=el.scrollHeight;});
    assert(await page.locator('#detail-dialog [data-close]').evaluate(button=>{
      const box=button.getBoundingClientRect();
      return button.contains(document.elementFromPoint(box.x+box.width/2,box.y+box.height/2));
    }), 'Кнопка закрытия истории остаётся доступной внизу списка.');
    await open.click();
    await page.locator('.delivery').filter({hasText:receipt}).waitFor();
    assert.equal((await bookmark()).id,confirmed.id);
    assert.equal(await page.locator('#detail-dialog').evaluate(el=>el.open),false);
    assert.equal(await page.locator('#deliver-ticket, #confirm-ticket').count(),0);
    const [download] = await Promise.all([
      page.waitForEvent('download'), page.getByRole('link',{name:'Скачать заявку с квитанцией (JSON)'}).click()
    ]);
    const packet = JSON.parse(await readFile(await download.path(),'utf8'));
    assert.equal(packet.body.case_id,confirmed.id);
    assert.equal(packet.toir_payload.session_id,'S-0063');
    assert.equal(packet.delivery.status,'delivered');
    assert.equal(packet.delivery.receipt_id,receipt);
    assert.equal(packet.toir_payload.urgency,'low');
    assert.equal(packet.warning_acknowledged,true);
    await page.locator('[data-nav=fleet]').click();
    await openHistory();
    await page.locator('[data-history-case="'+draft.id+'"]').click();
    await page.locator('#confirm-ticket').waitFor();
    assert.equal((await bookmark()).id,draft.id);
    assert.match(await page.locator('.ticket-fields').innerText(),/S-0061/);
    await page.locator('[data-nav=fleet]').click();
    await openHistory();
    await page.getByRole('button',{name:'Выбрать проверку S-0062',exact:true}).click();
    await page.getByRole('heading',{name:'Выбрана проверка S-0062'}).waitFor();
    assert.equal(await page.locator('#vehicle-select').inputValue(),'O658MX98');
    assert.equal(await page.locator('#inspection-select').inputValue(),'S-0062');
    assert.equal(await page.locator('.hero-verdict, .delivery').count(),0);
    assert.deepEqual(mutationPaths,[],'Просмотр заявок и выбор проверки выполняются без отправки данных.');
    await page.locator('#run-diagnosis').click();
    await page.locator('.hero').filter({hasText:'Сбой проверки'}).waitFor();
    assert.deepEqual(mutationPaths,['/api/diagnose']);
  } finally {
    page.off('request',watch);
  }
}

async function verifyFleetSearch(page) {
  const search=page.getByRole('searchbox',{name:'Поиск по парку'});
  const ids=()=>page.locator('[data-fleet-history]').evaluateAll(nodes=>nodes.map(node=>node.dataset.fleetHistory));
  const fixture=JSON.parse(await readFile(path.join(__dirname,'..','fixtures','vehicles.json'),'utf8'));
  for(const {vehicle_id} of fixture.vehicles){
    const registration=vehicle_id.replace(/[A-Z]/g,letter=>'АВЕКМНОРСТУХ'['ABEKMHOPCTYX'.indexOf(letter)])
      .replace(/^(.)(\d{3})(..)(\d+)$/,'$1 $2 $3 $4');
    await search.fill(registration);
    assert.deepEqual(await ids(),[vehicle_id],registration);
  }
  for(const query of ['о658мх98','O 658 МХ 98','658‑МХ','г117','Г – 117']){
    await search.fill(query);
    assert.deepEqual(await ids(),['O658MX98'],query);
  }
  const historyRead = page.waitForRequest(req=>new URL(req.url()).pathname==='/api/fleet/O658MX98/history');
  await page.getByRole('button',{name:'История',exact:true}).click();
  assert.equal((await historyRead).method(),'GET');
  await page.locator('#detail-dialog [data-close]').click();
  for (const query of ['О658МХ99','0 658 МХ 98','%%%']){
    await search.fill(query);
    assert.deepEqual(await ids(),[],query);
  }
  await page.getByRole('button',{name:'Сбросить поиск и фильтры'}).click();
  assert.equal(await search.inputValue(),'');
  assert.equal((await ids()).length,50);
  await search.fill('ямз-536');
  assert.equal((await ids()).length,12);
  await page.locator('[data-fleet-filter=quarantine]').click();
  await search.fill('О658МХ98');
  assert.deepEqual(await ids(),[]);
  await search.fill('А 001 МС 178');
  assert.deepEqual(await ids(),['A001MC178']);
  await search.fill('');
  assert.equal((await ids()).length,10);
  await page.locator('[data-fleet-filter=all]').click();
  assert.equal((await ids()).length,50);
}

async function prepareFromInstruction(page) {
  const writes = [];
  const track = request => {
    const path = new URL(request.url()).pathname;
    if (request.method() === 'POST' && /\/(draft|confirm|deliver)$/.test(path)) writes.push(path.split('/').pop());
  };
  page.on('request',track);
  const dialog = page.locator('#detail-dialog[open]');
  const open = async () => {
    await page.locator('[data-nav=overview]').click();
    await page.locator('#open-instruction').click();
    await dialog.locator('#instruction-body .steps li').first().waitFor();
  };
  try {
    await open();
    const prepare = dialog.locator('#instruction-prepare-ticket');
    const scroll=dialog.locator('.instruction-scroll');
    const reachable=()=>prepare.evaluate(button=>{
      const rect=button.getBoundingClientRect();
      return rect.bottom<=innerHeight&&rect.top>=0&&button.contains(document.elementFromPoint(rect.x+rect.width/2,rect.y+rect.height/2));
    });
    assert(await reachable(),'Кнопка черновика доступна при открытии инструкции.');
    assert.equal(await scroll.evaluate(el=>el.scrollTop),0);
    await scroll.evaluate(el=>{el.scrollTop=el.scrollHeight;});
    assert(await reachable(),'Последний шаг не перекрывает кнопку.');
    const lastStep=dialog.locator('.steps li').last();
    assert((await lastStep.boundingBox()).y+(await lastStep.boundingBox()).height<=(await prepare.boundingBox()).y);
    await scroll.evaluate(el=>{el.scrollTop=0;});
    const language = dialog.locator('#instruction-language');
    assert.deepEqual(await language.locator('option').evaluateAll(options=>options.map(option=>option.value)),['ru','tg','uz','hi']);
    await language.selectOption('uz');
    await dialog.locator('.steps li p[lang=uz]').first().waitFor();
    await dialog.locator('.steps li .original p[lang=ru]').first().waitFor();
    await language.selectOption('ru');
    await dialog.locator('.steps li p[lang=ru]').first().waitFor();
    for(const [n,physical] of [[2,173],[1,215],[3,162]]){
      const link=dialog.locator('.instruction-refs a').filter({hasText:'['+n+']'});
      assert.equal(await link.count(),1);
      assert((await link.getAttribute('href')).endsWith('#page='+physical));
      const [reader]=await Promise.all([page.context().waitForEvent('page'),link.click()]);
      await reader.locator('#page').filter({hasText:'Страница PDF '+physical}).waitFor();
      await reader.waitForFunction(()=>document.querySelector('#quote')?.textContent.trim().length>0);
      await reader.close();
    }
    await page.route('**/draft',route=>route.fulfill({status:503,json:{error:'Временный сбой подготовки.'}}),{times:1});
    await prepare.click();
    await dialog.getByRole('alert').filter({hasText:'Временный сбой подготовки'}).waitFor();
    assert(await prepare.isEnabled());
    writes.length = 0;
    await prepare.click();
    await page.locator('#confirm-ticket').waitFor();
    await open();
    await dialog.locator('#instruction-open-ticket').click();
    await page.locator('#confirm-ticket').waitFor();
    assert.deepEqual(writes,['draft'],'Открытие инструкции и возврат к черновику не должны передавать заявку');
  } finally {
    page.off('request',track);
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
    const confidence=page.locator('.hero .case-confidence');
    const quality=page.locator('.hero .quality-warning');
    assert.match(await confidence.innerText(),/Уверенность ML\s+53%/);
    const confidenceBox=await confidence.boundingBox(),qualityBox=await quality.boundingBox(), graph=await page.locator('.monitor .trend').boundingBox();
    assert(confidenceBox.y+confidenceBox.height<viewport.height && qualityBox.y+qualityBox.height<viewport.height);
    if(viewport.width<=375)assert(qualityBox.y+qualityBox.height<graph.y);
    assert.equal(await page.locator('.signal-readings dd').count(),2);

    await page.locator('#vehicle-select').selectOption('P456AT178');
    await page.locator('#inspection-select').selectOption('S-0003');
    await page.reload();
    await page.getByRole('heading',{name:'Выбрана проверка S-0003'}).waitFor();
    assert.equal(await page.locator('#vehicle-select').inputValue(),'P456AT178');
    assert.equal(await page.locator('.hero-verdict').count(),0);
    await nav('ticket');
    assert.equal(await page.locator('#prepare-ticket').count(),0,'Предыдущая заявка должна быть недоступна после смены ТС');
    await page.locator('#run-diagnosis').click();
    await page.locator('.hero').waitFor();
    assert.match(await page.locator('.hero').innerText(),/запис/i);
    await nav('ticket');
    assert.equal(await page.locator('#prepare-ticket').count(),0);

    await page.goto(base+'/?vehicle=Y652CK98&check=S-0132');
    await page.locator('.hero.invalid').filter({hasText:'Расхождение данных'}).waitFor();
    assert.equal(await page.locator('.hero .fault-code, #open-instruction').count(),0);
    await nav('ticket');
    await page.getByRole('heading',{name:'Заявка недоступна'}).waitFor();
    assert.equal(await page.locator('#prepare-ticket, #confirm-ticket, #deliver-ticket').count(),0);
    await page.goto(base+'/?vehicle=M739BA198&check=S-0103');
    await page.getByRole('heading',{name:'Повторите запись двигателя'}).waitFor();
    assert.match(await page.locator('.hero .case-confidence').innerText(),/48%/);
    assert.equal(await page.locator('.hero .fault-code, #open-instruction').count(),0);
    await nav('ticket');
    await page.getByRole('heading',{name:'Заявка недоступна'}).waitFor();

    for (const [id,expected] of [['S-0001','Норма'], ['S-0003','Сбой проверки'], ['S-0063','Отклонение']]) {
      await page.goto(base+'/?vehicle='+(id==='S-0063'?'O658MX98':'P456AT178')+'&check='+id);
      await page.locator('.hero').waitFor();
      const text = await page.locator('.hero').innerText();
      assert(text.includes(id) && text.includes(expected),text);
      await fits();
    }
    await page.locator('#open-chat').click();
    await page.getByRole('button',{name:'Какой тепловой зазор клапанов?'}).click();
    const answer = page.locator('.message.assistant').last();
    await answer.waitFor();
    assert.match(await answer.innerText(),/0[,.]3/);
    await answer.locator('[data-chat-source]').first().click();
    await page.locator('#detail-dialog[open]').waitFor();
    const sourceLink=page.getByRole('link',{name:'Сверить с руководством'});
    const href=await sourceLink.getAttribute('href');
    const ref=href.match(/^\/manuals\/([a-z0-9-]+)\.pdf\?case=([0-9a-f]{16})#page=(\d+)$/);
    assert(ref,href);
    const endpoint='/api/cases/'+ref[2]+'/citation/'+ref[1]+'/'+ref[3];
    const quoted=await context.request.get(base+endpoint);
    assert.equal(quoted.status(),200);
    const citation=await quoted.json();
    assert(citation.quote.length>0 && citation.quote.length<=600);
    assert.equal(citation.pdf_page,Number(ref[3]));
    await page.waitForFunction(quote=>document.querySelector('#source-excerpt')?.textContent===quote,citation.quote);
    const [reader]=await Promise.all([context.waitForEvent('page'),sourceLink.click()]);
    await reader.waitForFunction(quote=>document.body.innerText.replace(/\s+/g,' ').includes(quote.replace(/\s+/g,' ')),citation.quote);
    await reader.close();
    const fresh=await browser.newContext();
    try {
      const direct=await fresh.request.get(base+'/manuals/'+ref[1]+'.pdf',{headers:{Range:'bytes=0-2047'}});
      assert([403,404,416].includes(direct.status())||['text/html','text/html; charset=utf-8'].includes(direct.headers()['content-type']));
      assert(!(await direct.body()).subarray(0,5).equals(Buffer.from('%PDF-')));
      assert.equal((await fresh.request.get(base+endpoint)).status(),404);
    }finally{await fresh.close();}
    await page.locator('#detail-dialog [data-close]').click();
    await page.getByRole('button',{name:'Можно ли своим ходом перегнать машину на базу?'}).click();
    await page.waitForFunction(()=>document.querySelectorAll('.message.assistant').length===2);
    assert.match(await page.locator('.message.assistant').last().innerText(),/недостаточ/i);
    await prepareFromInstruction(page);
    const draftId = await page.evaluate(()=>JSON.parse(sessionStorage.getItem('mechanic.case')).id);
    // Restore the saved order alongside a differently sorted report. Citations
    // in the order must still point to the pages the mechanic is reviewing.
    await page.route('**/api/cases/'+draftId, async route=>{
      const response = await route.fetch({maxRetries:2});
      const record = await response.json();
      const pages = record.analysis.sources;
      record.analysis.sources = pages.slice(1).concat(pages[0]);
      await route.fulfill({response,json:record});
    },{times:1});
    await page.reload();
    const references = page.getByRole('heading',{name:'Основания в документации'}).locator('..');
    const risk = page.getByRole('heading',{name:'Риски',exact:true}).locator('..');
    for (const button of [risk.locator('button.ref').first(),references.locator('button').filter({hasText:'PDF с. 173'})]) {
      await button.click();
      await page.locator('#detail-dialog[open]').waitFor();
      assert.equal(await page.locator('#detail-content a').getAttribute('href'),'/manuals/ymz536-re.pdf?case='+draftId+'#page=173');
      await page.locator('#detail-dialog [data-close]').click();
    }
    const confirm=page.locator('#confirm-ticket');
    assert(await confirm.isDisabled());
    assert.equal(await page.locator('#acknowledge-warning').isChecked(),false);
    await page.locator('.quality-warning').filter({hasText:'Запись с помехами'}).waitFor();
    const urgency=page.locator('#ticket-urgency');
    for(const [level,meaning] of [['high','до выпуска'],['medium','ближайшем ТО'],['low','следующей проверке']]){
      await urgency.selectOption(level);
      assert((await page.locator('#urgency-meaning').innerText()).includes(meaning));
      assert.equal(JSON.parse(await page.locator('#ticket-wire').textContent()).urgency,level);
    }
    await page.locator('#acknowledge-warning').check();
    await page.route('**/deliver',route=>route.fulfill({status:202,json:{delivery:{status:'not_sent',
      message:'Соединение с ТОиР отклонено до отправки.',receipt_id:null}}}),{times:1});
    const [confirmation]=await Promise.all([page.waitForResponse(r=>new URL(r.url()).pathname.endsWith('/confirm')), confirm.click()]);
    assert.equal(confirmation.request().postDataJSON().urgency,'low');
    assert.equal(confirmation.request().postDataJSON().acknowledge_warning,true);
    await page.locator('.delivery').getByRole('heading',{name:'Заявка сохранена'}).waitFor();
    assert.match(await page.locator('.delivery').innerText(),/отклонено до отправки/);
    await page.getByRole('button',{name:'Повторить передачу'}).click();
    await page.locator('.delivery').filter({hasText:/TKT-\d+/}).waitFor();
    const receipt = (await page.locator('.delivery').innerText()).match(/TKT-\d+/)[0];
    await verifySavedTicket(page,receipt);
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
    await verifyFleetSearch(page);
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
    await verifyHistoryTicket(page,receipt);
    await nav('fleet');
    await page.getByRole('searchbox',{name:'Поиск по парку'}).fill('о 658 мх 98');
    await page.locator('[data-fleet-open]').click();
    assert.equal(await page.locator('#vehicle-select').inputValue(),'O658MX98');
    assert.equal(await page.locator('#inspection-select').inputValue(),'S-0063');
    const [diagnosis]=await Promise.all([
      page.waitForResponse(r=>new URL(r.url()).pathname==='/api/diagnose'),
      page.locator('#run-diagnosis').click()
    ]);
    assert.deepEqual(diagnosis.request().postDataJSON(),{vehicle_id:'O658MX98',session_id:'S-0063'});
    assert.equal((await diagnosis.json()).report.anomaly_type,'F01');
    assert.equal(await page.locator('nav a[href*="economics"],a[href*="/demo/"]').count(),0);
    assert.deepEqual(errors,[]);
    console.log('PASS',viewport.width+'×'+viewport.height,'— C1–C4, PDF, квитанция, история заявок и выбор прежней проверки');
  } finally {
    await context.close();
  }
}
async function verifyPublicDownloads() {
  const client = await request.newContext({baseURL:base});
  try {
    for (const file of ['submission/solution.pdf', 'economics/request-cost.xlsx']) {
      const response = await client.get('/'+file);
      assert.equal(response.status(), 200, file);
      const expected = await readFile(path.join(__dirname, '..', file));
      assert.ok((await response.body()).equals(expected), file);
    }
  } finally {
    await client.dispose();
  }
  console.log('PASS — описание и форма стоимости скачаны без авторизации и совпали с выпуском');
}

(async()=>{
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_PATH});
  try {
    for (const viewport of [{width:1440,height:900},{width:375,height:812}]) await verify(browser,viewport);
  } finally { await browser.close(); }
  await verifyPublicDownloads();
})().catch(error=>{console.error(error);process.exitCode=1;});
