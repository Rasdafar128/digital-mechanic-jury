'use strict';

const $ = selector => document.querySelector(selector);
const view = $('#view');
const nav = {overview:'Диагностика',fleet:'Автопарк',sources:'Руководства',chat:'Диалог',ticket:'Заявка ТОиР'};
const session = {record:null, section:'overview', demo:false, pending:false, samplePreset:false, language:'ru'};
const languages = {
  ru:{name:'Русский',locale:'ru-RU'},
  tg:{name:'Тоҷикӣ · таджикский',locale:'tg-TJ'},
  uz:{name:'O‘zbekcha · узбекский',locale:'uz-UZ'},
  hi:{name:'हिन्दी · хинди',locale:'hi-IN'}
};
try {const saved=sessionStorage.getItem('mechanic.language');if(Object.hasOwn(languages,saved))session.language=saved;}catch{}
let activeRecognition=null;
let speakingButton=null;
let instructionSequence=0;
const tagText = {warning:'Отклонение',normal:'В норме',unknown:'Требует оценки',draft:'Черновик',confirmed:'Подтверждена'};
const esc = value => String(value ?? '').replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const fmt = value => typeof value === 'number' ? value.toLocaleString('ru-RU',{maximumFractionDigits:8}) : (typeof value === 'object' && value !== null ? JSON.stringify(value) : String(value ?? ''));
const list = values => Array.isArray(values) ? values : [];
const current = () => session.record;
const analysis = () => current()?.analysis || {};
const notice = text => { $('#notice').textContent = text; };
const pageName = src => {
  const pdf=src.pdf_page ?? String(src.url||'').match(/#page=(\d+)/)?.[1];
  const printed=src.printed_page ?? (pdf && Number(src.page)!==Number(pdf)?src.page:null);
  return [pdf?'PDF с. '+pdf:'',printed!=null?'печ. с. '+printed:''].filter(Boolean).join(' · ') || ('с. '+(src.page??'—'));
};
let vehicles=[],selectedVehicle='',selectedInspection='',selectionDirty=false;
const statuses={normal:'Норма',anomaly:'Отклонение',check_failed:'Сбой проверки'};
const recordML=()=>current()?.report?.ml_result||current()?.report||{};
const assetId=()=>recordML().vehicle_id||current()?.report?.vehicle_id||'';
const vehicleById=id=>vehicles.find(v=>v.vehicle_id===id);
function statusOf(){return recordML().status || '';}
function allowsTicket(){return !['normal','check_failed'].includes(statusOf());}
function sessionList(v){return list(v?.sessions).slice().sort((a,b)=>String(b.checked_at).localeCompare(String(a.checked_at)));}
function fleetSelection(vehicleId,inspectionId){
  const v=vehicleById(vehicleId);
  const check=v?.sessions?.find(item=>item.session_id===inspectionId);
  return check ? {v,check} : null;
}
function shortDate(date){const d=new Date(date);return isNaN(d.getTime())?'':d.toLocaleDateString('ru-RU',{day:'2-digit',month:'2-digit',year:'2-digit',timeZone:'Europe/Moscow'});}
function mostRelevant(){
  const all=vehicles.flatMap(v=>sessionList(v).map(check=>({v,check})));
  return all.find(x=>x.v.engine_model==='ЯМЗ-536' && x.check.anomaly_type==='F01')||all.find(x=>x.check.anomaly_type==='F01')||all.find(x=>x.v.engine_model==='ЯМЗ-536')||all[0];
}
function selectors(){
  if(!vehicles.length)return '';
  const options=vehicles.map(v=>'<option value="'+esc(v.vehicle_id)+'" '+(v.vehicle_id===selectedVehicle?'selected':'')+'>'+esc([v.vehicle_id,v.model||v.make,v.engine_model].filter(Boolean).join(' · '))+'</option>').join('');
  const checks=sessionList(vehicleById(selectedVehicle)).map(c=>'<option value="'+esc(c.session_id)+'" '+(c.session_id===selectedInspection?'selected':'')+'>'+esc([shortDate(c.checked_at),statuses[c.status],c.session_id].filter(Boolean).join(' · '))+'</option>').join('');
  return '<section class="selectors"><label>Транспортное средство<select id="vehicle-select">'+options+'</select></label><label>Проверка<select id="inspection-select">'+checks+'</select></label>'+btn('run-diagnosis','Получить результат диагностики →','primary')+'</section>';
}
async function diagnoseVehicle(button,openChat=true){
  if(!selectedVehicle || !selectedInspection) return;
  if(button)button.disabled=true;
  const vehicleId=selectedVehicle, inspection=selectedInspection;
  try{
    const row=await api('/api/diagnose',{vehicle_id:vehicleId,session_id:inspection});
    if(vehicleId!==selectedVehicle || inspection!==selectedInspection || session.section!=='overview' || (button && !button.isConnected))return;
    acceptCase(row,false);if(openChat)go('chat');
  }catch(e){notice(e.message);}finally{if(button)button.disabled=false;}
}
function chooseVehicle(vehicle,inspection){
  if(!vehicle)return;
  selectedVehicle=vehicle.vehicle_id;selectedInspection=inspection?.session_id||sessionList(vehicle)[0]?.session_id||'';
  selectionDirty=true;go('overview');
}
function trend(vehicle){
  const checks=sessionList(vehicle).slice(0,5).reverse();
  if(!checks.length)return '';
  return '<figure class="trend"><figcaption>Индекс аномалии · последние проверки</figcaption><div class="bars">'+checks.map(c=>{
    const numeric=typeof c.anomaly_score==='number' && Number.isFinite(c.anomaly_score);
    const pct=numeric?Math.round(Math.max(0,Math.min(1,c.anomaly_score))*100):0;
    return '<div class="bar-col"><b>'+esc(numeric?fmt(c.anomaly_score):'—')+'</b><div class="track"><i class="'+(c.status==='anomaly'?'warn':numeric?'':'missing')+'" style="height:'+pct+'%"></i></div><span>'+esc(shortDate(c.checked_at))+'</span></div>';
  }).join('')+'</div><p class="hint">Шкала 0–1. Пропуск означает сбой записи.</p></figure>';
}
function reportHistory(vehicle){
  return sessionList(vehicle).map(c=>{
    const label=esc(shortDate(c.checked_at))+' · <span>'+esc(c.session_id)+'</span>';
    const choose='<button type="button" class="history-check" data-history-vehicle="'+esc(vehicle.vehicle_id)+'" data-history-check="'+esc(c.session_id)+'" aria-label="Выбрать проверку '+esc(c.session_id)+'">'+label+'</button>';
    return '<li><div class="history-head">'+choose+badge(c.status==='normal'?'normal':c.status==='anomaly'?'warning':'unknown',statuses[c.status]||c.status)+'</div><p>'+esc(c.anomaly_title || c.description)+'</p></li>';
  }).join('');
}
async function fleetHistory(v){
  const history=reportHistory(v);
  showDetail('История '+v.vehicle_id,trend(v)+'<ol class="history">'+history+'</ol><div id="history-orders"><p class="small">Загружаем заявки…</p></div>');
  const record=current();
  if(!record)return;
  const endpoint='/api/fleet/'+encodeURIComponent(v.vehicle_id)+'/history';
  const host=$('#history-orders');
  try{
    const data=await api(endpoint);
    if(host.isConnected){
      const tickets=list(data.cases).filter(row=>row.ticket_status);
      const items=tickets.map(t=>{
        const summary=[shortDate(t.ticket_created_at||t.created_at),t.session_id,t.ticket_id,t.ticket_state_label||tagText[t.ticket_status],t.receipt_id].filter(Boolean).map(esc).join(' · ');
        return '<li><span>'+summary+'</span><button type="button" class="btn neutral" data-history-case="'+esc(t.id)+'" data-ticket-id="'+esc(t.ticket_id)+'" aria-label="Открыть заявку '+esc(t.ticket_id)+'">Открыть заявку</button><span role="status" class="small"></span></li>';
      });
      host.innerHTML='<h3>Заявки этой сессии</h3>'+(items.length?'<ul class="history-tickets">'+items.join('')+'</ul>':'<p class="small">Заявок по машине ещё нет.</p>');
    }
  }catch{if(host.isConnected)host.innerHTML='<p class="small">История заявок недоступна.</p>';}
}
async function openHistoryTicket(button){
  const origin=current();
  const dialog=button.closest('dialog');
  const buttons=dialog.querySelectorAll('[data-history-case]');
  const feedback=button.parentElement.querySelector('[role="status"]');
  buttons.forEach(control=>{control.disabled=true;});
  feedback.textContent='Открываем заявку…';
  try{
    const saved=await api('/api/cases/'+encodeURIComponent(button.dataset.historyCase));
    if(current()!==origin || !dialog.open || !button.isConnected)return;
    if(saved.id!==button.dataset.historyCase || !saved.analysis || saved.ticket?.id!==button.dataset.ticketId){
      throw new Error('Не удалось сверить номер заявки с историей машины.');
    }
    acceptCase(saved,false,'ticket');
    dialog.close();
    $('#main').focus({preventScroll:true});
    window.scrollTo({top:0,behavior:'instant'});
  }catch(error){
    if(dialog.open && button.isConnected)feedback.textContent=error.message;
  }finally{
    buttons.forEach(control=>{control.disabled=false;});
  }
}
const viewTitle = (title, kicker='') => '<div class="pageheading"><div>'+(kicker?'<p class="kicker">'+esc(kicker)+'</p>':'')+'<h1>'+esc(title)+'</h1></div></div>';
const btn = (id, text, type='primary') => '<button type="button" class="btn '+type+'" id="'+id+'">'+text+'</button>';
const badge = (status,text) => '<span class="tag '+(tagText[status] ? status : 'unknown')+'"><span class="dot"></span>'+esc(text || tagText[status] || 'Требует оценки')+'</span>';
function viewSources(){
  return list(session.section==='ticket'?current()?.ticket?.body?.sources:analysis().sources);
}
function annotated(value){
  return esc(value).replace(/\[(\d{1,2})\]/g,(token,n)=>{
    const index=Number(n)-1;
    const source=viewSources()[index];
    if(!source || typeof source!=='object')return token;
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
  if (!res.ok) {
    const error=new Error(typeof data?.error==='string' ? data.error : 'Ошибка запроса ('+res.status+').');
    error.status=res.status;
    throw error;
  }
  return data;
}
function remember() {
  const pending=selectionDirty ? {vehicle:selectedVehicle,check:selectedInspection} : null;
  try { sessionStorage.setItem('mechanic.case',JSON.stringify({id:current().id,demo:session.demo,section:session.section,pending})); } catch {}
}
function acceptCase(record,demo,section='overview',pending=null) {
  if (!record?.id || !record.analysis) throw new Error('Сервис не вернул результат разбора.');
  stopVoice();
  session.record = record;
  const vehicle=vehicleById(assetId());
  if(vehicle){selectedVehicle=vehicle.vehicle_id;selectedInspection=recordML().session_id||sessionList(vehicle)[0]?.session_id||'';}
  selectionDirty=Boolean(pending);
  if(pending){selectedVehicle=pending.v.vehicle_id;selectedInspection=pending.check.session_id;}
  session.demo = demo || record.report?.sample === true;
  session.section=section;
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
  stopVoice();
  if (!(section in nav)) return;
  if (!current()) { openImport(); return; }
  const needsDiagnosis=selectionDirty && section!=='overview' && section!=='fleet';
  session.section=needsDiagnosis?'overview':section;
  remember();
  notice(needsDiagnosis?'Сначала получите результат диагностики для '+selectedVehicle+' · '+selectedInspection+'.':'');
  render();
  window.scrollTo({top:0,behavior:'instant'});
  if(needsDiagnosis)$('#run-diagnosis')?.focus({preventScroll:true});
}
function sourceRow(s,i) {
  return '<button class="source-row" data-source="'+i+'"><span class="fileicon" aria-hidden="true">▤</span><span class="sourceinfo"><strong>'+esc(s.title || s.source || 'Руководство')+'</strong><small>'+'['+(i+1)+'] '+esc(s.source)+' · '+esc(pageName(s))+'</small></span><span class="arr" aria-hidden="true">↗</span></button>';
}
function canRegister(){
  return !(statusOf()==='anomaly' && vehicleById(assetId()) && !list(analysis().sources).some(s=>Number(s.pdf_page)>0));
}
function ticketTeaser() {
  if(!canRegister())return '<section class="card"><h2>Заявка ТОиР</h2><p class="small spaced">Для этого отклонения нет подтверждённой страницы руководства. Требуется очная дефектовка. Передача в ТОиР возможна после проверки источника.</p></section>';
  if(!allowsTicket())return '<section class="card"><h2>Заявка ТОиР</h2><p class="small spaced">'+(statusOf()==='normal'?'Проверка в норме. Продолжайте эксплуатацию.':'Повторите запись. Данных для дефектовки нет.')+'</p></section>';
  const ticket=current().ticket;
  const existing=ticket?.status==='confirmed'||ticket?.status==='draft';
  return '<section class="card ticket-card"><h2>Заявка ТОиР</h2><p>'+(existing?(ticket.status==='confirmed'?'Заявка на дефектовку подтверждена. Доступен экспорт JSON.':'Черновик готов. Проверьте данные перед подтверждением.'):'Передайте результат разбора на дефектовку. Механик проверяет и подтверждает черновик.')+'</p>'+btn(existing?'open-ticket':'prepare-ticket',existing?'Открыть заявку →':'Подготовить заявку →')+'</section>';
}
function mlReadings(ml) {
  const quality={good:'Хорошее',warning:'С замечаниями',bad:'Плохое'};
  const readings=[
    ['Индекс аномалии',typeof ml.anomaly_score==='number'?fmt(ml.anomaly_score)+' / 1':null],
    ['Уверенность ML',typeof ml.confidence==='number'?Math.round(ml.confidence*100)+'%':null],
    ['Качество записи',quality[ml.signal_quality]||ml.signal_quality]
  ].filter(([,value])=>value!=null);
  return readings.length ? '<dl class="signal-readings">'+readings.map(([name,value])=>
    '<div><dt>'+esc(name)+'</dt><dd>'+esc(value)+'</dd></div>').join('')+'</dl>' : '';
}
function overview(){
  if(selectionDirty)return viewTitle('Диагностика двигателя')+selectors()+'<section class="card"><h2>Выбрана проверка '+esc(selectedInspection)+'</h2><p class="small spaced">Нажмите «Получить результат диагностики», чтобы получить вердикт для '+esc(selectedVehicle)+'.</p></section>';
  const a=analysis(), sources=list(a.sources), rows=list(a.findings);
  const report=current().report || {};
  const vehicle=assetId() || (typeof report.vehicle==='string' ? report.vehicle : '');
  const reportId=recordML().session_id || (typeof report.report_id==='string' ? report.report_id : '');
  const identifier=[vehicle, reportId].filter(Boolean).map(esc).join(' · ');
  const signal = statuses[statusOf()] && mlReadings(recordML());
  const findings = signal || (rows.length ? '<div class="measurements"><table><thead><tr><th>Параметр</th><th>Значение</th><th>Ориентир</th><th>Оценка</th></tr></thead><tbody>'+rows.map(f=>'<tr><td>'+esc(f.label)+'</td><td class="measure">'+esc([fmt(f.value),f.unit].filter(Boolean).join(' '))+'</td><td>'+esc(fmt(f.reference)||'—')+'</td><td>'+badge(f.status)+'</td></tr>').join('')+'</tbody></table></div>' : '<p class="small">В отчёте нет распознанных показаний. Откройте исходный JSON для проверки.</p>');
  return viewTitle('Диагностика двигателя')+selectors()+
    '<section class="hero"><canvas id="engine-art" class="hero-art" aria-hidden="true"></canvas><div class="hero-content"><p class="kicker">Двигатель'+(identifier?' · '+identifier:'')+'</p><h2>'+esc(a.model||'Модель не указана')+'</h2><div class="hero-meta">'+badge(statusOf()==='check_failed'?'unknown':a.severity,statuses[statusOf()])+(assetId()&&vehicleById(assetId())?'<span class="tag demo">Проверка из парка</span>':session.demo?'<span class="tag demo">Учебный отчёт</span>':'<span class="tag demo">Отчёт пользователя</span>')+'</div><p class="hero-verdict">'+esc(a.summary||'Заключение отсутствует.')+'</p><div class="hero-actions">'+btn('open-chat','Спросить механика&nbsp; ↗','lime')+'<button id="show-json" class="hero-link">Исходный JSON</button><button id="show-history" class="hero-link">История машины</button></div></div></section>'+
    '<div class="layout"><div class="stack"><section class="card"><div class="cardhead"><h2>Показания ML</h2></div>'+findings+'</section>'+(vehicleById(assetId())?'<section class="card">'+trend(vehicleById(assetId()))+'</section>':'')+'<section class="card"><h2>Разбор отклонений</h2>'+bullets('Возможные причины',a.causes)+bullets('Риски',a.risks)+bullets('Следующие действия',a.actions)+bullets('Ограничения',a.limitations)+'</section></div><div class="stack"><section class="card"><div class="cardhead"><h2>Страницы руководств</h2><span class="count">'+sources.length+'</span></div>'+(sources.length?sources.slice(0,3).map(sourceRow).join(''):'<p class="small">Подходящие страницы не найдены.</p>')+(sources.length>3?btn('all-sources','Все страницы →','text'):'')+'</section><section class="card"><h2>Инструкция механику</h2><p class="small spaced">Проверки по руководству с привязкой к страницам и оригиналом на русском.</p><div class="spaced">'+btn('open-instruction','Открыть инструкцию →','neutral')+'</div></section>'+ticketTeaser()+'</div></div>';
}
function sourceView(){
  const sources=list(analysis().sources);
  return viewTitle('Руководства',analysis().model)+'<div class="docgrid">'+(sources.length?sources.map((s,i)=>'<article class="card"><span class="pagechip">'+esc(pageName(s))+'</span><h2>'+esc(s.title || s.source)+'</h2><p class="small">'+esc(s.source)+' · '+esc(s.model || analysis().model)+'</p><p>'+esc((s.text||'').slice(0,175))+((s.text||'').length>175?'…':'')+'</p><button data-source="'+i+'" class="btn neutral">Открыть страницу ↗</button></article>').join(''):'<article class="card"><h2>Страницы не найдены</h2><p>Для поиска по своей документации загрузите отчёт вместе со страницами руководства.</p>'+btn('add-report','Загрузить отчёт','neutral')+'</article>')+'</div>';
}
function showDetail(title,html){
  $('#detail-title').textContent=title;
  $('#detail-content').innerHTML=html;
  $('#detail-dialog').showModal();
  $('#detail-content').scrollTop=0;
}
function allowedDocumentURL(url){
  return typeof url==='string' && (/^https?:\/\//i.test(url)||/^\/manuals\/[a-z0-9_-]+\.pdf(?:#page=\d+)?$/i.test(url));
}
function showSource(s){
  if(!s) return;
  const url=s.url || s.source_url;
  let link='';
  if(allowedDocumentURL(url)){
    link='<a target="_blank" rel="noopener noreferrer" class="btn neutral" href="'+esc(url)+'">Открыть оригинал ↗</a>';
  }
  showDetail(s.title||'Страница руководства','<p class="intro">'+esc(s.source)+' · '+esc(pageName(s))+'</p><div class="docquote">'+esc(s.text||'Текст страницы недоступен.')+'</div><p class="small">'+esc(s.model||analysis().model)+'</p>'+link);
}
function messages(){
  return list(current().messages).flatMap(m=>{
    if(m.role) return [{...m,text:m.text||m.content||''}];
    const result=[];
    if(m.question) result.push({role:'user',text:m.question});
    if(m.answer||m.text) result.push({...m,...(typeof m.answer==='object'?m.answer:{}),role:'assistant',text:m.answer?.text||m.answer||m.text});
    return result;
  });
}
function languageSelect(id,title){
  const options=Object.entries(languages).map(([key,lang])=>'<option value="'+key+'" '+(key===session.language?'selected':'')+'>'+esc(lang.name)+'</option>').join('');
  return '<label class="lang-control">'+esc(title)+' <select id="'+id+'">'+options+'</select></label>';
}
function setLanguage(lang){
  if(!Object.hasOwn(languages,lang))return;
  stopVoice();
  session.language=lang;
  try{sessionStorage.setItem('mechanic.language',lang);}catch{}
}
function canSpeak(){
  return !!(window.speechSynthesis && window.SpeechSynthesisUtterance);
}
function recognitionClass(){
  return window.isSecureContext && (window.SpeechRecognition || window.webkitSpeechRecognition);
}
function displayMessage(m,i){
  if(m.role==='user')return '<div class="message user"><b>Ваш вопрос</b><p>'+esc(m.text)+'</p></div>';
  const translation=m.translation || {};
  const lang=m.language||translation.language||'ru';
  const original=m.original_text||translation.original_text;
  const status=translation.status||'original';
  const label=lang==='ru'?'':(status==='translated'?'Перевод':status==='partial'?'Частичный перевод':'Доступен русский оригинал');
  const originalLine=original && original!==m.text ? '<details><summary>Русский оригинал</summary><p lang="ru">'+esc(original)+'</p></details>':'';
  const sources=list(m.sources).map((s,j)=>'<button class="btn text" data-chat-source="'+i+','+j+'">['+(j+1)+'] '+esc(s.source)+' · '+esc(pageName(s))+' ↗</button>').join('');
  let nextAction='';
  if(m.ticket?.id && m.ticket.id===current().ticket?.id){
    nextAction='<button class="btn neutral" data-chat-ticket>Открыть заявку →</button>';
  }else if(m.tool==='diagnose' && m.case_id && m.case_id!==current().id){
    nextAction='<button class="btn neutral" data-chat-case="'+esc(m.case_id)+'">Открыть результат диагностики →</button>';
  }
  const read=canSpeak()?'<button class="voice-btn" data-speak="'+i+'">▷ '+(status==='partial'?'Озвучить оригинал':'Озвучить ответ')+'</button>':'';
  return '<div class="message assistant"><b>Цифровой механик</b>'+(label?'<span class="mode-label">'+label+'</span>':'')+'<p lang="'+esc(status==='original'?'ru':lang)+'">'+esc(m.text)+'</p>'+originalLine+'<div class="answer-refs">'+sources+'</div>'+nextAction+read+'</div>';
}
function chatView(){
  const prompts={ru:['Какие причины возможны?','Какие проверки провести?','Чем это опасно?'],tg:['Сабабҳои эҳтимолӣ кадоманд?','Кадом санҷишҳоро гузаронам?','Ин чӣ хатар дорад?'],uz:['Qanday sabablar boʻlishi mumkin?','Qanday tekshiruvlar oʻtkazish kerak?','Bu nimasi bilan xavfli?'],hi:['संभावित कारण क्या हैं?','कौन सी जाँच करनी चाहिए?','इसमें क्या जोखिम है?']};
  const history=messages(), qs=[...(prompts[session.language]||prompts.ru)];
  if(session.language==='ru' && statusOf()==='anomaly'){
    if(recordML().anomaly_type==='F01')qs[0]='Какой тепловой зазор клапанов?';
    qs[2]='Можно ли своим ходом перегнать машину на базу?';
  }
  const checks=sessionList(vehicleById(assetId()));
  const index=checks.findIndex(check=>check.session_id===recordML().session_id);
  if(session.language==='ru' && index>=0 && index+1<checks.length)qs.push('Сравни с предыдущей проверкой');
  const pending=session.pending===current();
  const chatlog=history.length?history.map(displayMessage).join(''):'<p class="small">Задайте вопрос по результатам проверки или руководству для этого двигателя.</p>';
  const quick=qs.map(q=>'<button data-prompt="'+esc(q)+'" '+(pending?'disabled':'')+'>'+esc(q)+'</button>').join('');
  const voice=recognitionClass()?btn('dictate','● Диктовать','neutral'):'<span class="small voice-hint">Голосовой ввод недоступен в этом браузере или соединении.</span>';
  return viewTitle('Диалог с механиком',analysis().model)+'<section class="card verdict"><div class="cardhead"><h2>Вердикт диагностики</h2>'+badge(statusOf()==='check_failed'?'unknown':analysis().severity,statuses[statusOf()])+'</div><p>'+esc(analysis().summary)+'</p>'+bullets('Риски',list(analysis().risks).slice(0,1))+bullets(statusOf()==='check_failed'?'Повторная запись':'Рекомендация',list(analysis().actions).slice(0,1))+ (assetId()?'<p class="small">'+esc(assetId())+' · '+esc(recordML().session_id)+'</p>':'')+'</section><section class="card"><div class="cardhead chathead"><h2>Обсуждение отчёта</h2>'+languageSelect('chat-language','Язык ответа')+'</div><div class="chatlog" aria-live="polite">'+chatlog+'</div><div class="quick">'+quick+'</div><form id="chat-form"><label><span class="vh">Вопрос по отчёту</span><textarea id="question" required maxlength="2000" rows="2" '+(pending?'disabled':'')+' placeholder="Что проверить механику?"></textarea></label><div class="chat-actions">'+voice+'<button class="btn primary" type="submit" '+(pending?'disabled':'')+'>'+(pending?'Ищем ответ…':'Отправить ↑')+'</button></div><p id="voice-state" class="small" role="status"></p></form></section>';
}
function stopVoice(){
  if(activeRecognition){const rec=activeRecognition;activeRecognition=null;try{rec.abort();}catch{}}
  if(speakingButton){window.speechSynthesis?.cancel();resetSpeaker();}
}
function resetSpeaker(){
  if(speakingButton){speakingButton.textContent=speakingButton.dataset.originalLabel;speakingButton=null;}
}
function dictate(){
  const input=$('#question'), button=$('#dictate'), info=$('#voice-state');
  if(!input||input.disabled)return;
  if(activeRecognition){try{activeRecognition.stop();}catch{}return;}
  const Constructor=recognitionClass();if(!Constructor)return;
  const rec=new Constructor();
  const initial=input.value.trim();
  rec.lang=languages[session.language].locale;
  rec.interimResults=false;rec.continuous=false;
  rec.onresult=e=>{
    if(activeRecognition!==rec || !input.isConnected)return;
    const words=Array.from(e.results).filter(r=>r.isFinal).map(r=>r[0]?.transcript||'').join(' ').trim();
    if(words)input.value=[initial,words].filter(Boolean).join(' ').slice(0,2000);
    info.textContent=words?'Проверьте распознанный вопрос и нажмите «Отправить».':'Речь не распознана.';
  };
  rec.onerror=e=>{
    if(activeRecognition!==rec)return;
    info.textContent=({'not-allowed':'Браузер не дал доступ к микрофону. Вопрос можно ввести с клавиатуры.','no-speech':'Речь не распознана. Можно повторить запись.','language-not-supported':'Распознавание выбранного языка недоступно в этом браузере.'})[e.error] || 'Не удалось распознать речь. Введите вопрос с клавиатуры.';
  };
  rec.onend=()=>{
    if(activeRecognition===rec)activeRecognition=null;
    if(button.isConnected){button.textContent='● Диктовать';button.setAttribute('aria-pressed','false');if(info.textContent==='Идёт запись вопроса…')info.textContent='Запись завершена.';}
  };
  try{
    activeRecognition=rec;rec.start();button.textContent='■ Остановить';button.setAttribute('aria-pressed','true');info.textContent='Идёт запись вопроса…';
  }catch{
    activeRecognition=null;info.textContent='Запуск микрофона недоступен. Введите вопрос с клавиатуры.';
  }
}
function speak(button,text,lang){
  if(!canSpeak() || !text)return;
  const same=speakingButton===button;
  stopVoice();
  if(same)return;
  const synth=window.speechSynthesis, locale=languages[lang]?.locale||'ru-RU';
  const utterance=new window.SpeechSynthesisUtterance(text);
  const voices=synth.getVoices(), voice=voices.find(v=>v.lang.toLowerCase().split(/[-_]/)[0]===locale.slice(0,2));
  if(!voice && voices.length){notice('Для выбранного языка в браузере не установлен голос.');return;}
  utterance.lang=locale;if(voice)utterance.voice=voice;
  button.dataset.originalLabel=button.textContent;button.textContent='■ Остановить чтение';speakingButton=button;
  utterance.onend=()=>{if(button===speakingButton)resetSpeaker();};
  utterance.onerror=e=>{if(button===speakingButton){resetSpeaker();if(e.error!=='canceled' && e.error!=='interrupted')notice('Браузер не смог озвучить текст на выбранном языке.');}};
  try{synth.speak(utterance);}catch{resetSpeaker();notice('Озвучивание недоступно в этом браузере.');}
}
function renderDelivery(ticket,delivery){
  if(ticket.status!=='confirmed'||!ticket.toir_payload)return '';
  if(delivery?.status==='delivered'){
    return '<div class="delivery"><h3>Заявка доставлена</h3><p>'+esc(delivery.target==='demo'?'Учебная система ТОиР':'Сервис ТОиР по HTTP')+'</p><p class="small">Квитанция '+esc(delivery.receipt_id||'без номера')+'</p></div>';
  }
  const pending=delivery?.status==='pending';
  if(delivery?.status==='rejected')return '<div class="delivery"><h3>Система отклонила заявку</h3><p>'+esc(delivery.message||'Уточните поля заявки.')+'</p>'+btn('deliver-ticket','Повторить передачу','neutral')+'</div>';
  return '<div class="delivery"><h3>Передача в ТОиР</h3><p class="small">'+(pending?esc(delivery.message||'Ожидаем квитанцию от ТОиР.'):'После передачи здесь появятся система-получатель и квитанция.')+'</p>'+btn('deliver-ticket',pending?'Обновить статус':'Передать в ТОиР →','primary')+'</div>';
}
function ticketView(){
  if(!allowsTicket() || !canRegister())return viewTitle('Заявка ТОиР',analysis().model)+ticketTeaser();
  const t=current().ticket;
  if(!t) return viewTitle('Заявка ТОиР',analysis().model)+'<section class="card ticketbody"><h2>Заявка на дефектовку</h2><p>Соберите черновик из текущего отчёта, проверьте основание и действия.</p>'+btn('prepare-ticket','Подготовить заявку →')+'</section>';
  const b=t.body||{};
  const fields=[['Двигатель',b.model||analysis().model],['Машина',b.asset_id],['Отчёт ML',b.source_report_id||t.toir_payload?.session_id]].filter(([,value])=>value && ['string','number'].includes(typeof value));
  const metadata='<dl class="ticket-fields">'+fields.map(([name,value])=>'<div><dt>'+esc(name)+'</dt><dd>'+esc(value)+'</dd></div>').join('')+'</dl>';
  const packet=t.toir_payload;
  const payloadPreview=packet?'<details><summary>Данные для ТОиР · '+esc(packet.anomaly_type)+'</summary><p class="small spaced">Приоритет: '+esc(({low:'низкий',medium:'средний',high:'высокий'})[packet.urgency]||packet.urgency)+'. Запчасти: '+esc(list(packet.spare_parts).join(', ')||'не назначены')+'.</p><pre>'+esc(JSON.stringify(packet,null,2))+'</pre></details>':'';
  const sources=list(b.sources);
  const references=sources.length?'<div class="block"><h3>Основания в документации</h3>'+sources.map((source,i)=>
    source && typeof source==='object'?sourceRow(source,i):'<p class="small">'+esc(source)+'</p>').join('')+'</div>':'';
  const delivery=current().delivery||t.delivery;
  const exportLabel=delivery?.status==='delivered'?'Скачать заявку с квитанцией (JSON)':'Скачать заявку (JSON)';
  const action=t.status==='confirmed'?'<a class="btn primary" download href="/api/cases/'+encodeURIComponent(current().id)+'/ticket.json">'+exportLabel+' ↓</a>':btn('confirm-ticket',t.toir_payload?'Подтвердить и передать →':'Подтвердить заявку ✓');
  return viewTitle('Заявка ТОиР',analysis().model)+'<section class="card"><div class="cardhead"><h2>Дефектовка двигателя</h2>'+badge(t.status)+'</div><p class="small">'+esc(t.id)+'</p>'+metadata+'<div class="block"><h3>Основание</h3><p>'+esc(b.reason)+'</p></div>'+bullets('Риски',b.risks)+bullets('Назначенные проверки',b.actions)+references+payloadPreview+'<div class="spaced">'+action+'</div>'+renderDelivery(t,delivery)+'</section>';
}
function render(){
  updateNav();
  if(!current()) return;
  window.FleetConsole?.unmount();
  if(session.section==='fleet'){
    view.innerHTML=viewTitle('Состояние автопарка','Главный механик')+'<div id="fleet-root"></div>';
    if(window.FleetConsole)window.FleetConsole.mount($('#fleet-root'),{vehicles,openVehicle:chooseVehicle,showHistory:fleetHistory});
    else $('#fleet-root').textContent='Не удалось загрузить панель парка. Обновите страницу.';
    return;
  }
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
    if(record.ticket.toir_payload)await deliverTicket($('#deliver-ticket')||button);
    else notice('Заявка подтверждена. Файл доступен для выгрузки.');
  }catch(error){notice(error.message);}
  finally{button.disabled=false;}
}
async function openChatDiagnosis(caseId,record){
  try{
    const snapshot=await api('/api/cases/'+encodeURIComponent(caseId));
    if(current()!==record || session.section!=='chat')return;
    acceptCase(snapshot,false,'chat');
    window.scrollTo({top:0,behavior:'instant'});
    notice('Повторная диагностика завершена. Открыт новый разбор.');
  }catch(error){
    if(current()===record)notice(error.message);
  }
}
async function ask(q){
  const record=current();
  const question=q.trim();
  if(session.pending===record||!question) return;
  stopVoice();
  session.pending=record;
  const prev=record.messages;
  record.messages=[...messages(),{role:'user',text:question}];
  render(); notice('');
  try{
    const result=await api('/api/cases/'+encodeURIComponent(record.id)+'/chat',{question,language:session.language});
    if(current()!==record)return;
    record.messages.push({...result,role:'assistant'});
    if(result.ticket){
      record.ticket=result.ticket;
      if(session.section==='chat')go('ticket');
    }else if(result.tool==='diagnose' && result.case_id && result.case_id!==record.id && session.section==='chat'){
      await openChatDiagnosis(result.case_id,record);
    }
  }catch(error){
    if(current()===record){record.messages=prev;notice(error.message);}
    return;
  }finally{
    if(session.pending===record)session.pending=false;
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
  if(el.hasAttribute('data-history-case')){openHistoryTicket(el);return;}
  if(el.hasAttribute('data-history-check')){
    const item=fleetSelection(el.dataset.historyVehicle,el.dataset.historyCheck);
    if(item){
      el.closest('dialog').close();
      chooseVehicle(item.v,item.check);
      $('#run-diagnosis')?.focus({preventScroll:true});
    }
    return;
  }
  if(el.dataset.nav){go(el.dataset.nav);return;}
  if(el.dataset.source!==undefined){showSource(viewSources()[Number(el.dataset.source)]);return;}
  if(el.dataset.chatSource){const [i,j]=el.dataset.chatSource.split(',').map(Number);showSource(list(messages()[i]?.sources)[j]);return;}
  if(el.hasAttribute('data-chat-ticket')){go('ticket');return;}
  if(el.dataset.chatCase){openChatDiagnosis(el.dataset.chatCase,current());return;}
  if(el.dataset.prompt){ask(el.dataset.prompt);return;}
  if(el.dataset.speak!==undefined){
    const message=messages()[Number(el.dataset.speak)];
    if(message){const translated=message.translation?.status==='translated';speak(el,translated?message.text:(message.original_text||message.text),translated?message.language:'ru');}
    return;
  }
  switch(el.id){
    case 'new-report': case 'add-report': openImport();break;
    case 'dictate':dictate();break;
    case 'deliver-ticket':deliverTicket(el);break;
    case 'open-instruction':openInstruction();break;
    case 'run-diagnosis':diagnoseVehicle(el);break;
    case 'show-history':if(vehicleById(assetId()))fleetHistory(vehicleById(assetId()));else showHistory(el);break;
    case 'open-chat':go('chat');$('#question')?.focus({preventScroll:true});break;
    case 'all-sources':go('sources');break;
    case 'open-ticket':go('ticket');break;
    case 'prepare-ticket':prepareTicket(el);break;
    case 'confirm-ticket':confirmTicket(el);break;
    case 'show-json':showDetail('Исходный JSON','<pre>'+esc(JSON.stringify(current().report,null,2))+'</pre>');break;
    case 'retry':
    case 'start-new-case':
      view.querySelectorAll('#retry,#start-new-case').forEach(button=>{button.disabled=true;});
      if(el.id==='start-new-case'){
        try{sessionStorage.removeItem('mechanic.case');}catch{}
      }
      el.textContent='Открываем отчёт…';
      start();
      break;
  }
});
document.addEventListener('change',event=>{
  if(event.target.id==='vehicle-select'){chooseVehicle(vehicleById(event.target.value));}
  if(event.target.id==='inspection-select'){selectedInspection=event.target.value;selectionDirty=true;remember();render();}
  if(event.target.id==='chat-language'){const draft=$('#question').value;setLanguage(event.target.value);render();$('#question').value=draft;}
  if(event.target.id==='instruction-language'){setLanguage(event.target.value);loadInstruction();}
});
document.addEventListener('submit',e=>{if(e.target.id==='chat-form'){e.preventDefault();ask($('#question').value);}});
async function showHistory(button){
  const record=current();button.disabled=true;
  try{
    const data=await api('/api/cases/'+encodeURIComponent(record.id)+'/history');
    if(current()!==record)return;
    const items=list(data.cases).map(item=>{
      const date=new Date(item.created_at);
      const time=isNaN(date.getTime())?'':date.toLocaleString('ru-RU',{dateStyle:'medium',timeStyle:'short'});
      const status=tagText[item.ticket_status] || 'Без заявки';
      return '<li><div class="history-head"><strong>'+esc(time)+'</strong><span class="tag unknown">'+esc(item.id===record.id?'Текущий отчёт':status)+'</span></div><p>'+esc(item.summary)+'</p></li>';
    }).join('');
    showDetail('История машины','<p class="intro">'+esc(data.asset_id?'Машина '+data.asset_id+' · проверки в вашей сессии':'В отчёте не указан идентификатор машины.')+'</p>'+(items?'<ol class="history">'+items+'</ol>':'<p class="small">Связанные проверки отсутствуют.</p>'));
  }catch(e){notice(e.message);}finally{button.disabled=false;}
}
async function deliverTicket(button){
  const record=current();button.disabled=true;
  try{
    const data=await api('/api/cases/'+encodeURIComponent(record.id)+'/deliver',{});
    if(current()!==record)return;
    record.delivery=data.delivery;
    render();
  }catch(e){notice(e.message);}finally{button.disabled=false;}
}
function openInstruction(){
  showDetail('Инструкция механику',languageSelect('instruction-language','Язык инструкции')+'<div id="instruction-body" aria-live="polite"></div>');
  loadInstruction();
}
async function loadInstruction(){
  const record=current(), language=session.language, sequence=++instructionSequence, body=$('#instruction-body');
  if(!body)return;
  body.textContent='Открываем инструкцию…';
  try{
    const result=await api('/api/cases/'+encodeURIComponent(record.id)+'/instruction',{language});
    if(sequence!==instructionSequence || current()!==record || !body.isConnected)return;
    const steps=list(result.steps).map(step=>{
      const sourceLine=list(step.sources).map(source=>{
        if(typeof source!=='object')return '<small>'+esc(source)+'</small>';
        const url=source.url || source.source_url;
        const title=esc(source.source)+' · '+esc(pageName(source));
        return allowedDocumentURL(url)?'<a href="'+esc(url)+'" target="_blank" rel="noopener noreferrer">'+title+' ↗</a>':'<span>'+title+'</span>';
      }).join('');
      const lang=step.translated?language:'ru';
      const original=step.translated && step.original && step.original!==step.text?'<div class="original"><small>Русский оригинал</small><p lang="ru">'+esc(step.original)+'</p></div>':'';
      return '<li><p lang="'+lang+'">'+esc(step.text)+'</p>'+original+'<div class="instruction-refs">'+sourceLine+'</div></li>';
    }).join('');
    const status=language==='ru'?'':({translated:'Перевод с русского',partial:'Часть шагов доступна на русском',original:'Для этих шагов доступен русский оригинал'}[result.status]||'');
    body.innerHTML=(status?'<p class="small spaced">'+status+'</p>':'')+(steps?'<ol class="steps">'+steps+'</ol>':'<p class="small spaced">В руководстве нет подтверждённых шагов для этой проверки.</p>');
  }catch(e){if(body.isConnected && sequence===instructionSequence)body.textContent=e.message;}
}
async function start(){
  let saved;
  try {saved=JSON.parse(sessionStorage.getItem('mechanic.case') || 'null');}catch{}
  notice('');
  try{
    const fleet=await api('/api/fleet');
    vehicles=list(fleet.vehicles);
    const params=new URLSearchParams(window.location.search);
    const linked=fleetSelection(params.get('vehicle'),params.get('check'));
    if((params.has('vehicle') || params.has('check')) && !linked){
      startError('В ссылке должна быть указана машина и одна из её проверок.','<a class="btn neutral" href="/">К рабочему месту</a>');
      return;
    }
    const initial=linked || mostRelevant();
    if(initial){selectedVehicle=initial.v.vehicle_id;selectedInspection=initial.check.session_id;}
    if(!linked && saved?.id){
      let record;
      try{record=await api('/api/cases/'+encodeURIComponent(saved.id));}
      catch(error){
        if(error.status!==404)throw error;
        startError('Сохранённый разбор недоступен в этой сессии.',btn('retry','Повторить','neutral')+' '+btn('start-new-case','Открыть стартовую проверку'));
        return;
      }
      const pending=fleetSelection(saved.pending?.vehicle,saved.pending?.check);
      const section=Object.hasOwn(nav,saved.section) ? saved.section : 'overview';
      acceptCase(record,saved.demo,pending && section!=='fleet'?'overview':section,pending);
      if(saved.pending && !pending)notice('Выбранной проверки больше нет в парке. Открыт последний сохранённый разбор.');
      return;
    }
    if(!initial)throw new Error('В парке нет доступных проверок.');
    const result=await api('/api/diagnose',{vehicle_id:initial.v.vehicle_id,session_id:initial.check.session_id});
    acceptCase(result,false,linked?'chat':'overview');
    if(linked){
      params.delete('vehicle');
      params.delete('check');
      const search=params.toString();
      history.replaceState(null,'',window.location.pathname+(search?'?'+search:'')+window.location.hash);
    }
  }catch(error){
    startError(error.message,btn('retry','Повторить'));
  }
}
function startError(message,action){
  view.innerHTML=viewTitle('Диагностика двигателя')+'<section class="card"><h2>Не удалось открыть отчёт</h2><p class="intro">'+esc(message)+'</p>'+action+'</section>';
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
