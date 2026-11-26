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
const question = process.env.DEMO_QUESTION || 'Какие проверки провести?';

function localRoutes(context) {
  const api = spawn(process.env.PYTHON || 'python3', ['tools/browser_bridge.py'], {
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
    const mark = (heading,narration,seconds) => chapters.push({heading,narration,seconds,
      capture:'raw.webm',start:(Date.now()-clock)/1000,clip_seconds:seconds});
    async function click(locator) {
      await locator.scrollIntoViewIfNeeded();
      await locator.hover();
      await pause(500);
      await locator.click();
    }
    await page.goto(base+'/');
    await page.locator('#open-chat').waitFor();
    mark('Отчёт внешней ML-системы',process.env.DEMO_INTRO || 'В учебном отчёте по двигателю есть сигнал о стуке клапанного механизма.',4);
    await pause(3200);
    await click(page.locator('#new-report'));
    const file = process.env.DEMO_REPORT;
    if (file) {
      await page.locator('#report-file').setInputFiles(file);
    } else {
      await click(page.locator('#load-demo'));
    }
    if (process.env.DEMO_PAGES) {
      await click(page.locator('#import-form details summary'));
      await page.locator('#pages-file').setInputFiles(process.env.DEMO_PAGES);
    }
    await pause(2300);
    await click(page.locator('#import-form button[type=submit]'));
    await page.locator('#import-dialog').waitFor({state:'hidden'});
    await pause(2800);
    await click(page.locator('[data-nav=sources]'));
    mark('Обоснование по руководству','Механик открывает руководство для этой модели и сверяет гипотезу с конкретной страницей.',4);
    await pause(2300);
    await click(page.locator('[data-source="0"]').first());
    await page.locator('#detail-dialog').waitFor();
    await pause(3300);
    await click(page.locator('#detail-dialog [data-close]'));
    await demoSteps({page,click,mark,pause});
    if (errors.length) throw Error(errors.join('\n'));
    const video = page.video();
    await context.close();
    const raw = path.join(run,'raw.webm');
    await video.saveAs(raw);
    execFileSync('ffmpeg',['-hide_banner','-loglevel','error','-y','-i',raw,'-map','0:v:0','-c:v','libx264','-crf','17',
      '-preset','fast','-pix_fmt','yuv420p','-movflags','+faststart',path.join(__dirname,'demo.mp4')],{stdio:'inherit'});
    const story = [{lines:['Цифровой','механик'],subtitle:'От ML-отчёта до заявки на дефектовку',
      seconds:2.8,narration:'Цифровой механик.'},...chapters];
    fs.writeFileSync(path.join(run,'story.json'),JSON.stringify(story,null,2));
    console.log('Запись сохранена. Материалы короткой версии:',path.join(run,'story.json'));
  } finally {
    await browser.close();
    api?.stdin.end();
    api?.kill();
  }
}

async function demoSteps({page,click,mark,pause}) {
  await click(page.locator('[data-nav=chat]'));
  const input = page.locator('main textarea, main input[type=text]').first();
  await click(input);
  await input.pressSequentially(question, {delay:45});
  mark('Уточнение по текущему двигателю','Вопрос привязан к тому же отчёту. Ответ показывает, что проверить и где искать обоснование.',5);
  await click(page.locator('main form button[type=submit]'));
  await pause(4700);
  await click(page.locator('[data-nav=ticket]'));
  await click(page.locator('#prepare-ticket'));
  await page.locator('#confirm-ticket').waitFor();
  mark('Решение подтверждает механик','Из результатов разбора получается черновик заявки. Её подтверждает специалист.',5);
  await pause(2300);
  await click(page.locator('#confirm-ticket'));
  await page.getByRole('link',{name:'Скачать заявку JSON'}).waitFor();
  const exportLink = page.getByRole('link',{name:'Скачать заявку JSON'});
  await exportLink.hover();
  const exported = await exportLink.evaluate(async link => {
    const response = await fetch(link.href);
    if (!response.ok) throw Error('Export failed: '+response.status);
    return response.json();
  });
  if (exported.status !== 'confirmed') throw Error('Export did not contain a confirmed ticket');
  await page.evaluate(()=>window.scrollTo({top:0,behavior:'smooth'}));
  await pause(3000);
  await click(page.getByRole('link',{name:'Экономика'}));
  await page.locator('#netCash').waitFor();
  mark('Экономика пилота','При шестистах отчётах в месяц расчёт даёт девяносто часов и тридцать семь тысяч рублей. Это гипотеза пилота.',5);
  await pause(3000);
  const reports = page.locator('#reports');
  await click(reports);
  await reports.fill('600');
  await reports.press('Tab');
  await page.evaluate(()=>window.scrollTo({top:0,behavior:'smooth'}));
  await pause(3700);
}

record().catch(err=>{console.error(err);process.exitCode=1});
