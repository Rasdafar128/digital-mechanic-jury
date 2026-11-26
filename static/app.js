'use strict';

const $ = selector => document.querySelector(selector);
const view = $('#view');
const nav = {overview:'Диагностика',sources:'Руководства',chat:'Диалог',ticket:'Заявка ТОиР'};
const session = {record:null, section:'overview', demo:false, pending:false, pages:null, samplePreset:false};
const tagText = {warning:'Отклонение',normal:'В норме',unknown:'Требует оценки',draft:'Черновик',confirmed:'Подтверждена'};
const esc = value => String(value ?? '').replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const fmt = value => typeof value === 'number' ? value.toLocaleString('ru-RU',{maximumFractionDigits:8}) : (typeof value === 'object' && value !== null ? JSON.stringify(value) : String(value ?? ''));
const list = values => Array.isArray(values) ? values : [];
const current = () => session.record;
const analysis = () => current()?.analysis || {};
const notice = text => { $('#notice').textContent = text; };
const pageName = src => 'с. ' + (src.page ?? '—');
const viewTitle = (title, kicker='') => '<div class="pageheading"><div>'+(kicker?'<p class="kicker">'+esc(kicker)+'</p>':'')+'<h1>'+esc(title)+'</h1></div></div>';
const btn = (id, text, type='primary') => '<button type="button" class="btn '+type+'" id="'+id+'">'+text+'</button>';
const badge = (status,text) => '<span class="tag '+(tagText[status] ? status : 'unknown')+'"><span class="dot"></span>'+esc(text || tagText[status] || 'Требует оценки')+'</span>';
function annotated(value){
  return esc(value).replace(/\[(\d{1,2})\]/g,(token,n)=>{
    const index=Number(n)-1;
    if(!list(analysis().sources)[index]) return token;
    return '<button class="ref" data-source="'+index+'" aria-label="Открыть источник '+n+'">'+token+'</button>';
  });
}
const bullets = (title,items) => list(items).length ? '<div class="block"><h3>'+esc(title)+'</h3><ul class="bullets">'+items.map(i=>'<li>'+annotated(i)+'</li>').join('')+'</ul></div>' : '';

async function api(path, payload) {
  const options = payload === undefined ? {} : {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)};
  let res;
  try { res = await fetch(path,options); }
  catch { throw new Error('Сервер недоступен. Проверьте соединение и попробуйте ещё раз.'); }
  let data;
  try { data = await res.json(); }
  catch { throw new Error('Сервер вернул нечитаемый ответ.'); }
  if (!res.ok) throw new Error(typeof data.error === 'string' ? data.error : 'Ошибка запроса ('+res.status+').');
  return data;
}
function remember() {
  try { sessionStorage.setItem('mechanic.case',JSON.stringify({id:current().id,demo:session.demo})); } catch {}
}
function acceptCase(record,demo) {
  if (!record?.id || !record.analysis) throw new Error('Сервис не вернул результат разбора.');
  session.record = record;
  session.demo = demo || record.report?.sample === true;
  session.section='overview';
  remember();
  render();
}
function updateNav() {
  document.querySelectorAll('[data-nav]').forEach(el=>{
    if (el.dataset.nav === session.section) el.setAttribute('aria-current','page');
    else el.removeAttribute('aria-current');
  });
  $('#crumb').textContent=nav[session.section];
  document.title=nav[session.section]+' · Цифровой механик';
}
function go(section) {
  if (!(section in nav)) return;
  if (!current()) { openImport(); return; }
  session.section=section;
  notice('');
  render();
  window.scrollTo({top:0,behavior:'instant'});
}
function sourceRow(s,i) {
  return '<button class="source-row" data-source="'+i+'"><span class="fileicon" aria-hidden="true">▤</span><span class="sourceinfo"><strong>'+esc(s.title || s.source || 'Руководство')+'</strong><small>'+'['+(i+1)+'] '+esc(s.source)+' · '+esc(pageName(s))+'</small></span><span class="arr" aria-hidden="true">↗</span></button>';
}
function ticketTeaser() {
  const ticket=current().ticket;
  const existing=ticket?.status==='confirmed'||ticket?.status==='draft';
  return '<section class="card ticket-card"><h2>Заявка ТОиР</h2><p>'+(existing?(ticket.status==='confirmed'?'Заявка на дефектовку подтверждена. Доступен экспорт JSON.':'Черновик готов. Проверьте данные перед подтверждением.'):'Передайте результат разбора на дефектовку. Механик проверяет и подтверждает черновик.')+'</p>'+btn(existing?'open-ticket':'prepare-ticket',existing?'Открыть заявку →':'Подготовить заявку →')+'</section>';
}
function overview(){
  const a=analysis(), sources=list(a.sources), rows=list(a.findings);
  const report=current().report || {};
  const vehicle=typeof report.vehicle==='string' ? report.vehicle : '';
  const reportId=typeof report.report_id==='string' ? report.report_id : '';
  const identifier=[vehicle, reportId].filter(Boolean).map(esc).join(' · ');
  const findings = rows.length ? '<div class="measurements"><table><thead><tr><th>Параметр</th><th>Значение</th><th>Ориентир</th><th>Оценка</th></tr></thead><tbody>'+rows.map(f=>'<tr><td>'+esc(f.label)+'</td><td class="measure">'+esc([fmt(f.value),f.unit].filter(Boolean).join(' '))+'</td><td>'+esc(fmt(f.reference)||'—')+'</td><td>'+badge(f.status)+'</td></tr>').join('')+'</tbody></table></div>' : '<p class="small">В отчёте нет распознанных показаний. Откройте исходный JSON для проверки.</p>';
  return viewTitle('Диагностика двигателя')+
    '<section class="hero"><canvas id="engine-art" class="hero-art" aria-hidden="true"></canvas><div class="hero-content"><p class="kicker">Двигатель'+(identifier?' · '+identifier:'')+'</p><h2>'+esc(a.model||'Модель не указана')+'</h2><div class="hero-meta">'+badge(a.severity)+(session.demo?'<span class="tag demo">Учебный отчёт</span>':'<span class="tag demo">Отчёт пользователя</span>')+'</div><div class="hero-actions">'+btn('open-chat','Спросить механика&nbsp; ↗','lime')+'<button id="show-json" class="hero-link">Исходный JSON</button></div></div></section>'+
    '<div class="layout"><div class="stack"><section class="card"><div class="cardhead"><h2>Заключение по отчёту</h2></div><p class="summary">'+esc(a.summary || 'Заключение отсутствует.')+'</p></section><section class="card"><div class="cardhead"><h2>Показания ML</h2><span class="count">'+rows.length+'</span></div>'+findings+'</section><section class="card"><h2>Разбор отклонений</h2>'+bullets('Возможные причины',a.causes)+bullets('Риски',a.risks)+bullets('Следующие действия',a.actions)+bullets('Ограничения',a.limitations)+'</section></div><div class="stack"><section class="card"><div class="cardhead"><h2>Страницы руководств</h2><span class="count">'+sources.length+'</span></div>'+(sources.length?sources.slice(0,3).map(sourceRow).join(''):'<p class="small">Подходящие страницы не найдены.</p>')+(sources.length>3?btn('all-sources','Все страницы →','text'):'')+'</section>'+ticketTeaser()+'</div></div>';
}
function sourceView(){
  const sources=list(analysis().sources);
  return viewTitle('Руководства',analysis().model)+'<div class="docgrid">'+(sources.length?sources.map((s,i)=>'<article class="card"><span class="pagechip">'+esc(pageName(s))+'</span><h2>'+esc(s.title || s.source)+'</h2><p class="small">'+esc(s.source)+' · '+esc(s.model || analysis().model)+'</p><p>'+esc((s.text||'').slice(0,175))+((s.text||'').length>175?'…':'')+'</p><button data-source="'+i+'" class="btn neutral">Открыть страницу ↗</button></article>').join(''):'<article class="card"><h2>Страницы не найдены</h2><p>Для поиска по своей документации загрузите отчёт вместе со страницами руководства.</p>'+btn('add-report','Загрузить отчёт','neutral')+'</article>')+'</div>';
}
function showDetail(title,html){
  $('#detail-title').textContent=title;
  $('#detail-content').innerHTML=html;
  $('#detail-dialog').showModal();
}
function showSource(s){
  if(!s) return;
  const url=s.url || s.source_url;
  let link='';
  if(typeof url==='string' && /^https?:\/\//i.test(url)){
    link='<a target="_blank" rel="noopener noreferrer" class="btn neutral" href="'+esc(url)+'">Открыть оригинал ↗</a>';
  }
  showDetail(s.title||'Страница руководства','<p class="intro">'+esc(s.source)+' · '+esc(pageName(s))+'</p><div class="docquote">'+esc(s.text||'Текст страницы недоступен.')+'</div><p class="small">'+esc(s.model||analysis().model)+'</p>'+link);
}
function messages(){
  return list(current().messages).flatMap(m=>{
    if(m.role) return [{role:m.role,text:m.text||m.content||'',sources:m.sources}];
    const result=[];
    if(m.question) result.push({role:'user',text:m.question});
    if(m.answer||m.text) result.push({role:'assistant',text:m.answer?.text||m.answer||m.text,sources:m.sources||m.answer?.sources});
    return result;
  });
}
function chatView(){
  const history=messages(), qs=['Какие причины возможны?','Какие проверки провести?','Что указано в руководстве?'];
  return viewTitle('Диалог с механиком',analysis().model)+'<section class="card"><div class="cardhead"><h2>Обсуждение отчёта</h2></div><div class="chatlog" aria-live="polite">'+(history.length?history.map((m,i)=>'<div class="message '+(m.role==='user'?'user':'assistant')+'"><b>'+(m.role==='user'?'Ваш вопрос':'Цифровой механик')+'</b><p>'+esc(m.text)+'</p>'+list(m.sources).map((s,j)=>'<button class="btn text" data-chat-source="'+i+','+j+'">'+esc(s.source)+' · '+esc(pageName(s))+' ↗</button>').join('')+'</div>').join(''):'<p class="small">Задайте вопрос по результатам проверки или руководству для этого двигателя.</p>')+'</div><div class="quick">'+qs.map(q=>'<button data-prompt="'+esc(q)+'">'+esc(q)+'</button>').join('')+'</div><form id="chat-form" class="chatform"><label><span class="vh">Вопрос по отчёту</span><textarea id="question" required maxlength="2000" rows="2" placeholder="Что проверить механику?"></textarea></label><button class="btn primary" type="submit" '+(session.pending?'disabled':'')+'>'+(session.pending?'Ищем ответ…':'Отправить ↑')+'</button></form></section>';
}
function ticketView(){
  const t=current().ticket;
  if(!t) return viewTitle('Заявка ТОиР',analysis().model)+'<section class="card ticketbody"><h2>Заявка на дефектовку</h2><p>Соберите черновик из текущего отчёта, проверьте основание и действия.</p>'+btn('prepare-ticket','Подготовить заявку →')+'</section>';
  const b=t.body||{};
  const fields=[['Двигатель',b.model||analysis().model],['Машина',b.asset_id],['Отчёт ML',b.source_report_id]].filter(([,value])=>value && ['string','number'].includes(typeof value));
  const metadata='<dl class="ticket-fields">'+fields.map(([name,value])=>'<div><dt>'+esc(name)+'</dt><dd>'+esc(value)+'</dd></div>').join('')+'</dl>';
  const sources=list(b.sources).map(s=>typeof s==='string'?s:(s.source+' · '+pageName(s)));
  const action=t.status==='confirmed'?'<a class="btn primary" download href="/api/cases/'+encodeURIComponent(current().id)+'/ticket.json">Скачать заявку JSON ↓</a>':btn('confirm-ticket','Подтвердить заявку ✓');
  return viewTitle('Заявка ТОиР',analysis().model)+'<section class="card"><div class="cardhead"><h2>Дефектовка двигателя</h2>'+badge(t.status)+'</div><p class="small">'+esc(t.id)+'</p>'+metadata+'<div class="block"><h3>Основание</h3><p>'+esc(b.reason)+'</p></div>'+bullets('Риски',b.risks)+bullets('Назначенные проверки',b.actions)+bullets('Основания в документации',sources)+'<div class="spaced">'+action+'</div></section>';
}
function render(){
  updateNav();
  if(!current()) return;
  view.innerHTML=({overview,sources:sourceView,chat:chatView,ticket:ticketView})[session.section]();
  const canvas=$('#engine-art');
  if(canvas) requestAnimationFrame(()=>drawEngine(canvas));
}
async function prepareTicket(button) {
  const record=current();
  button.disabled=true;
  try{
    const result=await api('/api/cases/'+encodeURIComponent(record.id)+'/draft',{});
    if(current()!==record)return;
    record.ticket=result.ticket;
    go('ticket');
  }catch(error){notice(error.message);}
  finally{button.disabled=false;}
}
async function confirmTicket(button) {
  const record=current();
  button.disabled=true;
  try{
    const result=await api('/api/cases/'+encodeURIComponent(record.id)+'/confirm',{ticket_id:record.ticket.id});
    if(current()!==record)return;
    record.ticket=result.ticket;
    render();
    notice('Заявка подтверждена. Файл готов к выгрузке.');
  }catch(error){notice(error.message);}
  finally{button.disabled=false;}
}
async function ask(q){
  const record=current();
  const question=q.trim();
  if(session.pending||!question) return;
  session.pending=true;
  const prev=record.messages;
  record.messages=[...messages(),{role:'user',text:question}];
  render(); notice('');
  try{
    const result=await api('/api/cases/'+encodeURIComponent(record.id)+'/chat',{question});
    if(current()!==record)return;
    record.messages.push({role:'assistant',text:result.text,sources:result.sources,mode:result.mode});
  }catch(error){
    if(current()===record){record.messages=prev;notice(error.message);}
    return;
  }finally{
    session.pending=false;
    if(current()===record){render(); if(session.section==='chat'){if(record.messages===prev) $('#question').value=question;$('#question').focus({preventScroll:true});}}
  }
}
function openImport(){
  $('#import-form').reset(); $('#import-error').textContent='';
  session.samplePreset=false;
  $('#import-dialog').showModal();
}
async function readJSONFile(file){
  if(!file) return undefined;
  if(file.size>1024*1024)throw new Error('Размер JSON-файла превышает 1 МБ.');
  return file.text();
}
$('#report-file').onchange=async event=>{
  try{$('#report-json').value=await readJSONFile(event.target.files[0])||'';session.samplePreset=false;$('#import-error').textContent='';}
  catch(error){$('#import-error').textContent=error.message;}
};
$('#report-json').oninput=()=>{session.samplePreset=false;};
$('#load-demo').onclick=async event=>{
  const button=event.currentTarget;
  button.disabled=true;
  try{
    const {report}=await api('/api/demo');
    $('#report-json').value=JSON.stringify(report,null,2);
    $('#report-file').value=''; session.samplePreset=true;$('#import-error').textContent='';
  }catch(error){$('#import-error').textContent=error.message;}
  finally{button.disabled=false;}
};
$('#import-form').onsubmit=async event=>{
  event.preventDefault();
  const button=event.submitter;
  button.disabled=true;$('#import-error').textContent='';
  try{
    let report,pages;
    try {report=JSON.parse($('#report-json').value);} catch {throw new Error('Проверьте формат JSON в поле «Данные проверки».');}
    if(!report||typeof report!=='object'||Array.isArray(report))throw new Error('Отчёт должен быть JSON-объектом.');
    const rawPages=await readJSONFile($('#pages-file').files[0]);
    if(rawPages!==undefined){
      try{pages=JSON.parse(rawPages);}catch{throw new Error('В файле руководства некорректный JSON.');}
      if(!Array.isArray(pages))throw new Error('Ожидается массив страниц руководства.');
    }
    const result=await api('/api/cases',{report,...(pages?{pages}:{})});
    acceptCase(result,session.samplePreset);
    $('#import-dialog').close();
    notice('');
  }catch(error){$('#import-error').textContent=error.message;}
  finally{button.disabled=false;}
};
document.addEventListener('click',event=>{
  const el=event.target.closest('button,a');
  if(!el)return;
  if(el.hasAttribute('data-close')){el.closest('dialog')?.close();return;}
  if(el.dataset.nav){go(el.dataset.nav);return;}
  if(el.dataset.source!==undefined){showSource(list(analysis().sources)[Number(el.dataset.source)]);return;}
  if(el.dataset.chatSource){const [i,j]=el.dataset.chatSource.split(',').map(Number);showSource(list(messages()[i]?.sources)[j]);return;}
  if(el.dataset.prompt){ask(el.dataset.prompt);return;}
  switch(el.id){
    case 'new-report': case 'add-report': openImport();break;
    case 'open-chat':go('chat');$('#question')?.focus({preventScroll:true});break;
    case 'all-sources':go('sources');break;
    case 'open-ticket':go('ticket');break;
    case 'prepare-ticket':prepareTicket(el);break;
    case 'confirm-ticket':confirmTicket(el);break;
    case 'show-json':showDetail('Исходный JSON','<pre>'+esc(JSON.stringify(current().report,null,2))+'</pre>');break;
    case 'retry':start();break;
  }
});
document.addEventListener('submit',e=>{if(e.target.id==='chat-form'){e.preventDefault();ask($('#question').value);}});
async function start(){
  let saved;
  try {saved=JSON.parse(sessionStorage.getItem('mechanic.case') || 'null');}catch{}
  notice('');
  try{
    if(saved?.id){
      try{acceptCase(await api('/api/cases/'+encodeURIComponent(saved.id)),saved.demo);return;}catch{}
    }
    const {report}=await api('/api/demo');
    const result=await api('/api/cases',{report});
    acceptCase(result,true);
  }catch(error){
    view.innerHTML=viewTitle('Диагностика двигателя')+'<section class="card"><h2>Не удалось открыть отчёт</h2><p class="intro">'+esc(error.message)+'</p>'+btn('retry','Повторить')+'</section>';
  }
}

// Isometric schematic, drawn from the same projection for every viewport.
function drawEngine(canvas){
  if(!canvas.isConnected)return;
  const box=canvas.getBoundingClientRect(), ctx=canvas.getContext('2d');
  if(!ctx||!box.width||!box.height)return;
  const dpr=Math.min(devicePixelRatio||1,2);
  canvas.width=Math.round(box.width*dpr);
  canvas.height=Math.round(box.height*dpr);
  ctx.setTransform(dpr,0,0,dpr,0,0);
  const scale=Math.min(box.width/390,box.height/182);
  const ox=box.width*.52,oy=box.height*.82;
  const project=([x,y,z])=>[ox+(x*.91-y*.68)*scale,oy+(x*.25+y*.37-z*.94)*scale];
  const pale='#b5cf9a', edge='#839f80', dark='#2c483b', light='#47654e';
  ctx.lineJoin='round';ctx.lineCap='round';
  function path(points,color,width=1,fill=null,closed=false){
    ctx.beginPath();points.map(project).forEach(([x,y],i)=>i?ctx.lineTo(x,y):ctx.moveTo(x,y));
    if(closed)ctx.closePath();
    if(fill){ctx.fillStyle=fill;ctx.fill();}
    ctx.strokeStyle=color;ctx.lineWidth=width*scale;ctx.stroke();
  }
  function cube(x,y,z,w,d,h){
    path([[x,y+d,z],[x+w,y+d,z],[x+w,y+d,z+h],[x,y+d,z+h]],edge,.9,dark,true);
    path([[x+w,y,z],[x+w,y+d,z],[x+w,y+d,z+h],[x+w,y,z+h]],edge,.9,'#263f34',true);
    path([[x,y,z+h],[x+w,y,z+h],[x+w,y+d,z+h],[x,y+d,z+h]],pale,.85,light,true);
  }
  function ring(x,y,z,r,plane='top',color=pale,width=1,fill=null){
    const points=Array.from({length:49},(_,i)=>{
      const t=i*Math.PI/24;
      return plane==='end'?[x,y+r*Math.cos(t),z+r*Math.sin(t)]:[x+r*Math.cos(t),y+r*Math.sin(t),z];
    });
    path(points,color,width,fill,true);
  }
  // Ground-plane grid and draft registration marks.
  for(let i=-280;i<=280;i+=20){
    path([[i,-200,-3],[i,200,-3]],'#48614e',.42);
    path([[-280,i,-3],[280,i,-3]],'#48614e',.42);
  }
  cube(-98,-31,8,182,56,13);
  cube(-77,-26,18,150,46,19);
  cube(-100,-33,36,186,65,44);
  for(let i=-91;i<84;i+=17)path([[i,32,40],[i,32,72],[i+5,32,77]],edge,.95);
  cube(-106,-35,81,198,70,6);
  cube(-100,-31,88,187,62,12);
  for(let x=-94;x<79;x+=29){
    cube(x,-26,102,23,49,6);
    for(const y of [-16,13]){ring(x+11,y,109,5.5,'top',pale,.85,'#314e3c');ring(x+11,y,109,2.4,'top',edge,.7);}
    path([[x+11,22,105],[x+11,32,97],[x+11,36,85]],pale,1.4);
  }
  // Bank of manifold runners and return pipe on the visible side.
  for(let x=-83;x<80;x+=29) path([[x,30,87],[x,40,85],[x+3,46,77],[x+11,46,67]],pale,2);
  cube(-82,43,61,164,7,7);
  for(let z=42;z<78;z+=7) path([[87,-24,z],[87,20,z]],edge,.8);
  // Belt end, flywheel rim, bearing and fan blades.
  ring(92,-1,54,25,'end',pale,1.6,'#324d3d');
  ring(94,-1,54,21.5,'end',edge,.9);
  for(let i=0;i<9;i++){
    const t=i*2*Math.PI/9;
    const fl=(r,a)=>[95,-1+r*Math.cos(a),54+r*Math.sin(a)];
    path([fl(5,t),fl(18,t-.18),fl(21,t+.04),fl(9,t+.33)],edge,.7,'#587051',true);
  }
  ring(96,-1,54,5.7,'end',pale,1,'#2c4938');
  for(const side of [-88,66])cube(side,28,4,22,17,6);
}
let resizeTimer;
window.addEventListener('resize',()=>{clearTimeout(resizeTimer);resizeTimer=setTimeout(()=>{const art=$('#engine-art');if(art)drawEngine(art);},100);});
start();
