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
const size = {width:1440, height:900};
const chapters = [];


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
    await page.goto(base+'/');
    const nav = key => click(page.locator('[data-nav='+key+']'));
    async function ask(question) {
      const input = page.locator('#question');
      await input.fill(question);
      await pause(700);
      await click(page.locator('#chat-form button[type=submit]'));
      await page.waitForFunction(() => !document.querySelector('#chat-form button[type=submit]')?.disabled);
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
    await mark('Сигнал по машине автопарка','В проверке ЯМЗ пятьсот тридцать шесть обнаружено отклонение в клапанном механизме.',4,page.locator('.hero'));
    await pause(1100);
    await click(page.locator('#open-chat'));
    await pause(2000);
    const clearance=await ask('Какой тепловой зазор клапанов?');
    await page.getByText(/0,30|0[.,]3[–-]/).last().waitFor();
    await mark('Тепловой зазор по руководству','Помощник находит зазоры клапанов в руководстве этого двигателя и указывает страницу.',4,clearance);
    await pause(2300);
    await nav('sources');
    const source = page.locator('.docgrid article').filter({hasText:'173'}).locator('button[data-source]').first();
    await click(source);
    await page.locator('#source-excerpt').filter({hasText:/клапан|зазор/i}).waitFor();
    await page.locator('#source-excerpt').scrollIntoViewIfNeeded();
    await pause(2500);
    await click(page.locator('#detail-dialog [data-close]'));
    await nav('overview');
    await click(page.locator('#open-instruction'));
    await page.locator('.steps li').first().waitFor();
    await mark('Порядок проверки','Механик открывает инструкцию и готовит по ней черновик заявки.',3,page.locator('#detail-dialog'));
    await pause(1700);
    await page.locator('#instruction-body .steps li').last().scrollIntoViewIfNeeded();
    await pause(1000);
    await click(page.locator('#instruction-prepare-ticket'));
    const urgency=page.locator('#ticket-urgency');
    await urgency.scrollIntoViewIfNeeded();
    await urgency.selectOption('low');
    await mark('Приоритет и качество записи','Механик выбирает приоритет и учитывает предупреждение о помехах.',4,page.locator('.ticket-decision'));
    await pause(1750);
    await click(page.locator('#acknowledge-warning'));
    await pause(1100);
    await click(page.locator('#confirm-ticket'));
    const receipt=page.locator('.delivery').filter({hasText:/TKT-\d+/});
    await receipt.waitFor();
    await receipt.scrollIntoViewIfNeeded();
    console.log('ТОиР:',await receipt.innerText());
    await mark('Квитанция ТОиР','После подтверждения заявки сервис ТОиР возвращает номер.',3,receipt);
    await pause(2800);
    await nav('chat');
    const refusal=await ask('Можно ли своим ходом перегнать машину на базу?');
    await refusal.filter({hasText:/недостаточно|недостаточ/}).waitFor();
    await refusal.scrollIntoViewIfNeeded();
    await mark('Можно ли перегнать машину?','Для решения о перегоне в руководстве недостаточно данных. Нужна дефектовка.',3,refusal);
    await pause(2750);
    await diagnose('P456AT178','S-0003');
    const failed=page.locator('.hero.invalid').filter({hasText:'Сбой проверки'});
    await failed.getByRole('heading',{name:'Запишите двигатель повторно'}).waitFor();
    await mark('Сбой акустической проверки','При плохой записи помощник просит повторить проверку.',3,failed);
    await pause(2600);
    await diagnose('Y652CK98','S-0132');
    const mismatch=page.locator('.hero.invalid').filter({hasText:'Расхождение данных'});
    await mismatch.getByRole('heading',{name:'Сверьте результат с карточкой машины'}).waitFor();
    await mark('Несовместимый результат ML','Для бензинового двигателя вернулся дизельный тип отклонения. Оформление заявки заблокировано.',3,mismatch);
    await pause(2750);
    await nav('fleet');
    await click(page.locator('[data-fleet-filter=quarantine]'));
    await click(page.locator('[data-fleet-history]').first());
    await page.locator('#detail-dialog figure').waitFor();
    await mark('История приоритетной машины','Главный механик открывает машины в карантине и видит историю проверок.',3,page.locator('#detail-dialog figure'));
    await pause(2300);
    await click(page.locator('#detail-dialog [data-close]'));
    if (errors.length) throw Error(errors.join('\n'));
    const video = page.video();
    await context.close();
    const raw = path.join(run,'raw.webm');
    await video.saveAs(raw);
    execFileSync('ffmpeg',['-hide_banner','-loglevel','error','-y','-i',raw,'-map','0:v:0','-c:v','libx264','-crf','17',
      '-preset','fast','-pix_fmt','yuv420p','-movflags','+faststart',path.join(__dirname,'demo.mp4')],{stdio:'inherit'});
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
