/* Record one continuous browser session. UI and API both come from the application. */
const {spawn, execFileSync} = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const readline = require('node:readline');
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');

const root = path.join(__dirname, '..');
const run = fs.mkdtempSync(path.join(os.tmpdir(), 'mechanic-film-'));
const base = process.env.DEMO_APP_URL || 'http://mechanic.test';
const size = {width:1440, height:706};
const chapters = [];
const captions = [];


function localRoutes(context) {
  const api = spawn(process.env.PYTHON || 'python3', ['demo/official_bridge.py'], {
    cwd: root, env: {...process.env, DATA_DIR: path.join(run, 'db')}, stdio:['pipe','pipe','inherit'],
  });
  const replies = [];
  readline.createInterface({input: api.stdout}).on('line', line => replies.shift()?.(JSON.parse(line)));
  const call = (request, pathname) => new Promise(resolve => {
    replies.push(resolve);
    api.stdin.write(JSON.stringify({method:request.method(), path:pathname, payload:request.postDataJSON() || {}})+'\n');
  });
  context.route('http://mechanic.test/**', async route => {
    const pathname = new URL(route.request().url()).pathname;
    if (pathname.startsWith('/api/')) {
      const {status,body} = await call(route.request(),pathname);
      const response = {status,json:body};
      if (pathname.endsWith('/ticket.json')) response.headers = {'content-disposition':'attachment; filename="ticket.json"'};
      await route.fulfill(response);
      return;
    }
    const parts = pathname.split('/').filter(Boolean);
    if (parts.includes('..')) return route.abort();
    const dir = parts[0] === 'economics' ? 'economics' : 'static';
    const name = pathname.endsWith('/') ? 'index.html' : parts.at(-1);
    const source = path.join(root, dir, name);
    if (!fs.existsSync(source)) return route.fulfill({status:404,body:'Not found'});
    await route.fulfill({path:source});
  });
  return api;
}

async function record() {
  const browser = await chromium.launch({
    executablePath:process.env.CHROMIUM_PATH || undefined,
    args:['--no-sandbox','--single-process','--disable-breakpad'],
  });
  const context = await browser.newContext({viewport:size,locale:'ru-RU',recordVideo:{dir:run,size}});
  const api = process.env.DEMO_APP_URL ? null : localRoutes(context);
  let page;
  try {
    page = await context.newPage();
    page.setDefaultTimeout(9000);
    const errors=[];
    page.on('pageerror', e => errors.push(e.message));
    page.on('response', r => {if (r.url().includes('/api/') && r.status() >= 400) errors.push(r.url()+' '+r.status());});
    const clock = Date.now();
    const pause = ms => page.waitForTimeout(Math.round(ms * (Number(process.env.DEMO_PACE) || 1)));
    function cue(stage, text) {
      const start=captions.length ? (Date.now()-clock)/1000 : 0;
      captions.push({start, stage, text});
      console.log(start.toFixed(1),stage);
    }
    async function read(stage, text, ms) {
      cue(stage, text);
      await pause(ms);
    }
    async function mark(heading,narration,seconds,focus) {
      if (focus) await focus.scrollIntoViewIfNeeded();
      chapters.push({heading,narration,seconds,capture:'raw.webm',start:(Date.now()-clock)/1000,
        clip_seconds:focus ? 1.5 : seconds,focus:focus ? await focus.boundingBox() : undefined});
    }
    async function click(locator) {
      await locator.scrollIntoViewIfNeeded();
      await locator.hover();
      await pause(500);
      await locator.click();
    }
    cue('Диагностика', 'У механика на посту МАЗ с двигателем ЯМЗ-536. Что проверить до следующего рейса?');
    await page.goto(base+'/?vehicle=O658MX98&check=S-0063');
    const nav = key => click(page.locator('[data-nav='+key+']'));
    async function ask(question) {
      const input = page.locator('#question');
      await input.click();
      await input.pressSequentially(question,{delay:38});
      await pause(700);
      await click(page.locator('#chat-form button[type=submit]'));
      await page.waitForFunction(() => !document.querySelector('#chat-form button[type=submit]')?.disabled, null, {timeout:65000});
      return page.locator('.message.assistant').last();
    }
    async function diagnose(vehicle, inspection) {
      await nav('overview');
      await page.locator('#vehicle-select').selectOption(vehicle);
      await page.locator('#inspection-select').selectOption(inspection);
      await pause(950);
      await click(page.locator('#run-diagnosis'));
      await page.locator('.hero').filter({hasText:inspection}).waitFor();
    }
    await page.locator('.hero-verdict').waitFor();
    // Begin the single take once the selected vehicle has actually painted.
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    captions[0].start=(Date.now()-clock)/1000;
    await mark('Сигнал по машине автопарка','В проверке ЯМЗ пятьсот тридцать шесть обнаружено отклонение в клапанном механизме.',4,page.locator('.hero'));
    await pause(5000);
    await read('Диагностика','В проверке S-0063 система отметила клапанный механизм. Механик начинает с карты двигателя.',6200);
    cue('Поиск нормы','Какой зазор нужен у клапанов ЯМЗ-536?');
    await click(page.locator('#open-chat'));
    const clearance=await ask('Какой тепловой зазор клапанов?');
    await page.getByText(/0,30|0[.,]3[–-]/).last().waitFor();
    await clearance.scrollIntoViewIfNeeded();
    await mark('Тепловой зазор по руководству','Помощник находит зазоры клапанов в руководстве этого двигателя и указывает страницу.',4,clearance);
    await read('Поиск нормы','Ответ можно проверить. Рядом с числом механик видит ссылку на руководство ЯМЗ-536.',5700);
    cue('Первоисточник','Откроем выдержку, из которой взяты значения.');
    await nav('sources');
    await pause(2800);
    const source = page.locator('.docgrid article').filter({hasText:'173'}).locator('button[data-source]').first();
    await click(source);
    const excerpt=page.locator('#source-excerpt').filter({hasText:/клапан|зазор/i});
    await excerpt.waitFor();
    await excerpt.scrollIntoViewIfNeeded();
    await read('Первоисточник','Лист 173. Здесь можно сверить значения для впускных и выпускных клапанов.',6300);
    await click(page.locator('#detail-dialog [data-close]'));
    cue('Порядок работ','Теперь нужна последовательность действий для механика на посту.');
    await nav('overview');
    await click(page.locator('#open-instruction'));
    await page.locator('.steps li').first().waitFor();
    await mark('Порядок проверки','Механик открывает инструкцию и готовит по ней черновик заявки.',3,page.locator('#detail-dialog'));
    await pause(4500);
    const language=page.locator('#instruction-language');
    cue('Порядок работ','Для коллеги в смене переключим инструкцию на узбекский.');
    await language.selectOption('uz');
    await page.locator('.steps li p[lang=uz]').first().waitFor();
    await pause(4700);
    await read('Порядок работ','Под переводом сохранён русский оригинал. Формулировку можно сверить прямо на посту.',5000);
    await language.selectOption('ru');
    await page.locator('#instruction-body .steps li').last().scrollIntoViewIfNeeded();
    await pause(2500);
    cue('Заявка в ТОиР','Из инструкции механик открывает черновик. Перед отправкой можно изменить приоритет.');
    await click(page.locator('#instruction-prepare-ticket'));
    const urgency=page.locator('#ticket-urgency');
    await urgency.scrollIntoViewIfNeeded();
    await pause(2500);
    await urgency.selectOption('low');
    await mark('Приоритет и качество записи','Механик выбирает приоритет и учитывает предупреждение о помехах.',4,page.locator('.ticket-decision'));
    await pause(3200);
    await read('Заявка в ТОиР','В записи есть помехи. Для передачи заявки механик должен подтвердить, что учёл предупреждение.',5200);
    await click(page.locator('#acknowledge-warning'));
    await pause(2300);
    cue('Заявка в ТОиР','Механик подтверждает отправку в ТОиР.');
    await click(page.locator('#confirm-ticket'));
    const receipt=page.locator('.delivery').filter({hasText:/TKT-\d+/});
    await receipt.waitFor();
    await receipt.scrollIntoViewIfNeeded();
    const ticket=(await receipt.innerText()).match(/TKT-\d+/)[0];
    console.log('ТОиР:',ticket);
    await mark('Квитанция ТОиР','После подтверждения заявки сервис ТОиР возвращает номер.',3,receipt);
    await pause(1700);
    await read('Квитанция',`ТОиР вернула номер ${ticket}. Эту же заявку увидит главный механик в истории машины.`,5600);
    cue('Решение о выезде','Водитель спрашивает, можно ли перегнать МАЗ на базу.');
    await nav('chat');
    const refusal=await ask('Можно ли своим ходом перегнать машину на базу?');
    await refusal.filter({hasText:/недостаточ/}).waitFor();
    await refusal.scrollIntoViewIfNeeded();
    await mark('Можно ли перегнать машину?','Для решения о перегоне в руководстве недостаточно данных. Нужна дефектовка.',3,refusal);
    await read('Решение о выезде','В документации недостаточно данных для разрешения на перегон. Решение остаётся за механиком.',6400);
    cue('История машины','Главный механик открывает парк и находит тот же МАЗ.');
    await nav('fleet');
    await pause(3300);
    const history=page.locator('[data-fleet-history=O658MX98]');
    await click(history);
    const chart=page.locator('#detail-dialog figure');
    await chart.waitFor();
    await chart.scrollIntoViewIfNeeded();
    await read('История машины','В истории четыре проверки. У третьей сбой записи, поэтому на графике пропуск.',5700);
    const order=page.locator('#history-orders').filter({hasText:ticket});
    await order.waitFor();
    await order.scrollIntoViewIfNeeded();
    await read('История машины',`Под графиком — та самая заявка ${ticket} и проверка S-0063. Смена может вернуться к разбору.`,5300);
    await click(page.locator('#detail-dialog [data-close]'));
    cue('Сбой записи','S-0003. Можно ли разобрать запись?');
    await diagnose('P456AT178','S-0003');
    const failed=page.locator('.hero.invalid').filter({hasText:'Сбой проверки'});
    await failed.getByRole('heading',{name:'Запишите двигатель повторно'}).waitFor();
    await mark('Сбой акустической проверки','При плохой записи помощник просит повторить проверку.',3,failed);
    await read('Сбой записи','Система просит записать двигатель повторно. У механика есть конкретный следующий шаг.',5800);
    cue('Сверка двигателя','S-0132. Совпадает ли тип двигателя?');
    await diagnose('Y652CK98','S-0132');
    const mismatch=page.locator('.hero.invalid').filter({hasText:'Расхождение данных'});
    await mismatch.getByRole('heading',{name:'Сверьте результат с карточкой машины'}).waitFor();
    await mark('Несовместимый результат ML','Для бензинового двигателя вернулся дизельный тип отклонения. Оформление заявки заблокировано.',3,mismatch);
    await read('Сверка двигателя','На бензиновой машине найден признак дизельного двигателя. Заявка заблокирована до сверки.',6000);
    cue('Передача смены','Какие машины проверить следующей смене?');
    await nav('fleet');
    await click(page.locator('[data-fleet-filter=quarantine]'));
    await pause(3400);
    await click(page.locator('[data-fleet-history]').first());
    await page.locator('#detail-dialog figure').waitFor();
    await mark('История приоритетной машины','Главный механик открывает машины в карантине и видит историю проверок.',3,page.locator('#detail-dialog figure'));
    await read('Передача смены','Из списка карантина открывается история любой машины. Следующая смена видит, с чего начать.',5300);
    if (errors.length) throw Error(errors.join('\n'));
    const video = page.video();
    await context.close();
    const raw = path.join(run,'raw.webm');
    await video.saveAs(raw);
    const cuesPath=path.join(run,'captions.json');
    fs.writeFileSync(cuesPath,JSON.stringify(captions,null,2));
    execFileSync(process.env.PYTHON || 'python3',[path.join(__dirname,'caption_take.py'),raw,cuesPath,
      process.env.DEMO_OUTPUT || path.join(__dirname,'demo.mp4')],{stdio:'inherit'});
    const story = [{lines:['Цифровой','механик'],subtitle:'От проверки двигателя до заявки в ТОиР',
      seconds:2.8,narration:'Цифровой механик.'},...chapters];
    fs.writeFileSync(path.join(run,'story.json'),JSON.stringify(story,null,2));
    console.log('Запись сохранена. Материалы короткой версии:',path.join(run,'story.json'));
  } finally {
    await browser.close();
    api?.stdin.end();
    api?.kill();
  }
}

record().catch(err=>{console.error(err);process.exitCode=1});
