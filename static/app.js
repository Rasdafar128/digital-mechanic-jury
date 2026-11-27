'use strict';

const $ = selector => document.querySelector(selector);
const view = $('#view');
const nav = {overview:'Диагностика',fleet:'Автопарк',sources:'Руководства',chat:'Диалог',ticket:'Заявка ТОиР'};
const session = {record:null, section:'overview', demo:false, pending:false, language:'ru'};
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
const statuses={normal:'Норма',anomaly:'Отклонение',check_failed:'Сбой проверки',model_mismatch:'Расхождение данных'};
const recordML=()=>current()?.report?.ml_result||current()?.report||{};
const assetId=()=>recordML().vehicle_id||current()?.report?.vehicle_id||'';
const vehicleById=id=>vehicles.find(v=>v.vehicle_id===id);
function statusOf(){return analysis().status || recordML().status || '';}
function hasSignalWarning(){return recordML().signal_quality==='warning';}
function qualityWarning(){
  return hasSignalWarning()?'<p class="quality-warning">'+icon('alert')+'<span><strong>Запись с помехами.</strong> Учитывайте качество сигнала при оценке результата.</span></p>':'';
}
function allowsTicket(){return !['normal','check_failed','model_mismatch'].includes(statusOf());}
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
  const needsResult=selectionDirty || assetId()!==selectedVehicle || recordML().session_id!==selectedInspection;
  return '<section class="selectors '+(needsResult?'pending':'loaded')+'" aria-label="Выбор проверки"><label><span>'+icon('truck')+'Транспортное средство</span><select id="vehicle-select">'+options+'</select></label><label><span>'+icon('date')+'Проверка</span><select id="inspection-select">'+checks+'</select></label>'+(needsResult?btn('run-diagnosis','Получить результат диагностики'+icon('arrow'),'primary'):'')+'</section>';
}
async function diagnoseVehicle(button){
  if(!selectedVehicle || !selectedInspection) return;
  if(button)button.disabled=true;
  const vehicleId=selectedVehicle, inspection=selectedInspection;
  try{
    const row=await api('/api/diagnose',{vehicle_id:vehicleId,session_id:inspection});
    if(vehicleId!==selectedVehicle || inspection!==selectedInspection || session.section!=='overview' || (button && !button.isConnected))return;
    acceptCase(row,false);
  }catch(e){notice(e.message);}finally{if(button)button.disabled=false;}
}
function chooseVehicle(vehicle,inspection){
  if(!vehicle)return;
  selectedVehicle=vehicle.vehicle_id;selectedInspection=inspection?.session_id||sessionList(vehicle)[0]?.session_id||'';
  selectionDirty=true;go('overview');
}
function trend(vehicle){
  const checks=sessionList(vehicle).slice(0,5).reverse();
  if(!checks.length)return '<p class="small">В истории ещё нет проверок.</p>';
  const columns=checks.length;
  const points=checks.map((row,i)=>{
    const score=row.anomaly_score;
    return {row,score,x:320*(i+.5)/columns,y:typeof score==='number'?78-Math.max(0,Math.min(1,score))*62:null};
  });
  let previous=null;
  const marks=points.map(({row,score,x,y})=>{
    if(y===null){previous=null;return '<path class="missing-tick" d="M'+(x-4)+' 77h8"/>';}
    const line=previous?'<path class="trend-line" d="M'+previous.x+' '+previous.y+' L'+x+' '+y+'"/>':'';
    previous={x,y};
    return line+'<path class="trend-stem" d="M'+x+' '+y+' V78"/><circle class="plot-dot '+(row.status==='anomaly'?'anomaly':'')+'" cx="'+x+'" cy="'+y+'" r="4"/>';
  }).join('');
  const labels=points.map(({row,score,y})=>'<div class="bar-col"><b>'+esc(y===null?'—':fmt(score))+'</b><span>'+esc(shortDate(row.checked_at))+'</span></div>').join('');
  return '<figure class="trend"><figcaption>Индекс аномалии · шкала 0–1</figcaption><svg class="plot" viewBox="0 0 320 84" preserveAspectRatio="none" aria-hidden="true"><path class="grid-line" d="M0 16h320 M0 47h320 M0 78h320"/>'+marks+'</svg>'+
    '<div class="bars" style="--columns:'+columns+'">'+labels+'</div>'+(points.some(point=>point.y===null)?'<p class="chart-note"><i></i>Пропуск · нет пригодного результата</p>':'')+'</figure>';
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
const icon = name => '<svg class="ico" aria-hidden="true" focusable="false"><use href="#i-'+name+'"></use></svg>';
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
  return '<button class="source-row" data-source="'+i+'"><span class="fileicon" aria-hidden="true">'+icon('file')+'</span><span class="sourceinfo"><strong>'+esc(s.title || s.source || 'Руководство')+'</strong><small>'+'['+(i+1)+'] '+esc(s.source)+' · '+esc(pageName(s))+'</small></span><span class="arr" aria-hidden="true">'+icon('angle')+'</span></button>';
}
function canRegister(){
  if(analysis().ticket_block_reason)return false;
  return !(statusOf()==='anomaly' && vehicleById(assetId()) && !list(analysis().sources).some(s=>Number(s.pdf_page)>0));
}
function ticketTeaser() {
  if(analysis().ticket_block_reason)return '<section class="card"><h2>Заявка недоступна</h2><p class="spaced">'+esc(analysis().ticket_block_reason)+'</p>'+bullets('Следующий шаг',analysis().actions)+'</section>';
  if(!canRegister())return '<section class="card"><h2>Заявка ТОиР</h2><p class="small spaced">Для этого отклонения нет подтверждённой страницы руководства. Требуется очная дефектовка. Передача в ТОиР возможна после проверки источника.</p></section>';
  if(!allowsTicket())return '<section class="card"><h2>Заявка ТОиР</h2><p class="small spaced">'+(statusOf()==='normal'?'Проверка в норме. Продолжайте эксплуатацию.':'Повторите запись. Данных для дефектовки нет.')+'</p></section>';
  const ticket=current().ticket;
  const existing=ticket?.status==='confirmed'||ticket?.status==='draft';
  return '<section class="card ticket-card"><h2>Заявка ТОиР</h2><p>'+(existing?(ticket.status==='confirmed'?'Заявка на дефектовку подтверждена. Доступен экспорт JSON.':'Черновик готов. Проверьте данные перед подтверждением.'):'Передайте результат разбора на дефектовку. Механик проверяет и подтверждает черновик.')+'</p>'+btn(existing?'open-ticket':'prepare-ticket',existing?'Открыть заявку':'Подготовить заявку')+'</section>';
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
function diagnosticDecision(){
  const ml=recordML(), a=analysis(), status=statusOf(), failed=status==='check_failed', normal=status==='normal', mismatch=status==='model_mismatch';
  if(a.repeat_required)return {title:'Повторите запись двигателя',label:'Нужна новая запись',tone:'invalid',
    description:a.summary,action:list(a.actions)[0],status};
  const title=mismatch?'Сверьте результат с карточкой машины':failed?'Запишите двигатель повторно':normal?'Отклонений не обнаружено':ml.anomaly_title||a.diagnosis||'Результат проверки';
  const label=mismatch?'Расхождение данных':failed?'Сбой проверки':normal?'Норма':status==='anomaly'?'Отклонение':tagText[a.severity]||'Отчёт';
  const tone=(mismatch||failed)?'invalid':normal?'ok':status==='anomaly'?'caution':'neutral';
  const description=(mismatch||failed)?a.summary:
    normal?(ml.description||a.summary):ml.description||a.summary;
  const action=list(a.actions)[0]||'Проверьте исходные данные отчёта.';
  return {title,label,tone,description,action,status};
}

function overview(){
  const page= viewTitle('Диагностика двигателя');
  if(selectionDirty)return page+selectors()+'<section class="empty-state">'+icon('pulse')+'<h2>Выбрана проверка '+esc(selectedInspection)+'</h2><p>Получите результат диагностики для '+esc(selectedVehicle)+'.</p></section>';
  const decision=diagnosticDecision(), a=analysis(), ml=recordML(), refs=list(a.sources);
  const report=current().report||{}, vehicle=assetId()||(typeof report.vehicle==='string'?report.vehicle:'');
  const fleet=vehicleById(vehicle), checkId=ml.session_id||report.report_id;
  const inspection=sessionList(fleet).find(row=>row.session_id===checkId);
  const metadata=[vehicle,a.model,checkId,inspection&&shortDate(inspection.checked_at)].filter(Boolean).map(esc);
  const hasSteps=refs.length>0&&!['normal','check_failed','model_mismatch'].includes(decision.status);
  const next=hasSteps?btn('open-instruction',icon('list')+'Открыть инструкцию','primary'):
    fleet?btn('show-history',icon('history')+'Выбрать другую проверку','neutral'):'';
  const actionHeading=decision.status==='normal'?'Рекомендация':(decision.status==='check_failed'||a.repeat_required)?'Как повторить проверку':'Следующий шаг';
  const explanation=[['Возможные причины',a.causes],['Риски',a.risks],['Ограничения',a.limitations]]
    .filter(([,items])=>list(items).length).map(([name,items])=>bullets(name,items)).join('');
  const evidence=refs.length?'<section class="card evidence"><div class="cardhead"><h2>'+icon('book')+'Основания в руководстве</h2><span class="count">'+refs.length+'</span></div>'+
    refs.slice(0,3).map(sourceRow).join('')+(refs.length>3?btn('all-sources','Все страницы','text'):'')+'</section>':'';
  const confidence=decision.status==='anomaly'&&Number.isFinite(ml.confidence)&&ml.confidence>=0&&ml.confidence<=1?
    '<span class="case-confidence">Уверенность ML <strong>'+Math.round(ml.confidence*100)+'%</strong></span>':'';
  const signals=mlReadings(['check_failed','model_mismatch'].includes(decision.status)?{signal_quality:ml.signal_quality}:
    confidence?{...ml,confidence:null}:ml);
  const rows=list(a.findings);
  const readings=signals || (rows.length?'<div class="measurements"><table><thead><tr><th>Параметр</th><th>Значение</th><th>Ориентир</th><th>Оценка</th></tr></thead><tbody>'+rows.map(row=>'<tr><td>'+esc(row.label)+'</td><td>'+esc([fmt(row.value),row.unit].filter(Boolean).join(' '))+'</td><td>'+esc(fmt(row.reference)||'—')+'</td><td>'+badge(row.status)+'</td></tr>').join('')+'</tbody></table></div>':'');
  const monitor='<aside class="monitor"><div class="monitor-head">'+icon('chart')+'<h2>Динамика проверок</h2></div>'+
    (fleet?trend(fleet):'<p class="monitor-empty">История проверок для этого отчёта отсутствует.</p>')+
    (readings?'<section class="monitor-readings" aria-label="Показания проверки">'+readings+'</section>':'')+
    (hasSteps&&fleet?'<button id="show-history" class="monitor-link">'+icon('history')+'История машины'+icon('angle')+'</button>':'')+'</aside>';
  return page+selectors()+'<div class="case-sheet"><section class="hero '+decision.tone+'">'+
    '<div class="case-top"><span class="decision-chip">'+icon(decision.tone==='ok'?'check':decision.tone==='caution'?'alert':'pulse')+esc(decision.label)+'</span>'+
    (decision.status==='anomaly'&&!a.repeat_required&&ml.anomaly_type?'<span class="fault-code">'+esc(ml.anomaly_type)+'</span>':'')+confidence+'</div>'+
    '<h2>'+esc(decision.title)+'</h2><p class="hero-verdict">'+esc(decision.description||'Описание отсутствует.')+'</p>'+
    qualityWarning()+'<div class="case-meta">'+icon('truck')+metadata.map(item=>'<span>'+item+'</span>').join('')+'</div>'+
    '<div class="next-step"><div class="next-caption">'+icon('list')+'<h3>'+actionHeading+'</h3></div><p>'+annotated(decision.action)+'</p>'+
    (a.ticket_block_reason&&['anomaly','model_mismatch'].includes(decision.status)?'<p class="small">Заявка недоступна. '+esc(a.ticket_block_reason)+'</p>':'')+
    '<div class="hero-actions">'+next+btn('open-chat',icon('chat')+'Задать вопрос','text')+'</div></div></section>'+monitor+'</div>'+
    '<div class="details-grid">'+evidence+'<section class="card audit-panel"><div class="cardhead"><h2>'+icon('file')+'Детали отчёта</h2></div>'+
    (explanation?'<details class="analysis-notes"><summary>Причины, риски и ограничения</summary>'+explanation+'</details>':'')+
    '<button id="show-json" class="source-row json-row">'+icon('code')+'<span>Исходные данные ML</span>'+icon('angle')+'</button></section></div>';
}

function sourceView(){
  const sources=list(analysis().sources);
  return viewTitle('Руководства',analysis().model)+'<div class="docgrid">'+(sources.length?sources.map((s,i)=>'<article class="card"><span class="pagechip">'+esc(pageName(s))+'</span><h2>'+esc(s.title || s.source)+'</h2><p class="small">'+esc(s.source)+' · '+esc(s.model || analysis().model)+'</p><p>'+esc((s.text||'').slice(0,175))+((s.text||'').length>175?'…':'')+'</p><button data-source="'+i+'" class="btn neutral">Открыть страницу</button></article>').join(''):'<article class="card"><h2>Страницы не найдены</h2><p>Для поиска по своей документации загрузите отчёт вместе со страницами руководства.</p>'+btn('add-report','Загрузить отчёт','neutral')+'</article>')+'</div>';
}
function showDetail(title,html,layout=''){
  $('#detail-title').textContent=title;
  $('#detail-content').className=layout;
  $('#detail-content').innerHTML=html;
  $('#detail-dialog').showModal();
  $('#detail-content').scrollTop=0;
}
function allowedDocumentURL(url){
  return typeof url==='string' && (/^https?:\/\//i.test(url)||/^\/manuals\/[a-z0-9_-]+\.pdf(?:#page=\d+)?$/i.test(url));
}
function scopedDocumentURL(url,caseId){
  if(!allowedDocumentURL(url))return '';
  const [path,fragment]=url.split('#');
  return path.startsWith('/manuals/')?path+'?case='+encodeURIComponent(caseId)+(fragment?'#'+fragment:''):url;
}
async function showSource(s){
  if(!s) return;
  const url=s.url || s.source_url;
  const local=typeof url==='string'&&url.match(/^\/manuals\/([a-z0-9_-]+)\.pdf#page=(\d+)$/i);
  const caseId=current().id;
  let link='',excerpt='';
  const href=scopedDocumentURL(url,caseId);
  if(href){
    link='<a target="_blank" rel="noopener noreferrer" class="btn neutral" href="'+esc(href)+'">Сверить с руководством</a>';
    if(local)excerpt='<section class="source-excerpt"><h3>Цитата из руководства</h3><blockquote id="source-excerpt" aria-live="polite">Загружаем выдержку…</blockquote></section>';
  }
  showDetail(s.title||'Страница руководства','<p class="intro">'+esc(s.source)+' · '+esc(pageName(s))+'</p><div class="docquote">'+esc(s.text||'Текст страницы недоступен.')+'</div>'+excerpt+'<p class="small">'+esc(s.model||analysis().model)+'</p>'+link);
  if(local){
    const target=$('#source-excerpt');
    try{
      const citation=await api('/api/cases/'+encodeURIComponent(caseId)+'/citation/'+local[1]+'/'+local[2]);
      target.textContent=citation.quote;
    }catch(error){target.textContent=error.message;}
  }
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
  const sources=list(m.sources).map((s,j)=>'<button class="btn text" data-chat-source="'+i+','+j+'">['+(j+1)+'] '+esc(s.source)+' · '+esc(pageName(s))+' '+icon('open')+'</button>').join('');
  let nextAction='';
  if(m.ticket?.id && m.ticket.id===current().ticket?.id){
    nextAction='<button class="btn neutral" data-chat-ticket>Открыть заявку</button>';
  }else if(m.tool==='diagnose' && m.case_id && m.case_id!==current().id){
    nextAction='<button class="btn neutral" data-chat-case="'+esc(m.case_id)+'">Открыть результат диагностики</button>';
  }
  const read=canSpeak()?'<button class="voice-btn" data-speak="'+i+'">'+icon('volume')+' '+(status==='partial'?'Озвучить оригинал':'Озвучить ответ')+'</button>':'';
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
  const voice=recognitionClass()?btn('dictate',icon('mic')+'Диктовать','neutral'):'<span class="small voice-hint">Голосовой ввод недоступен в этом браузере или соединении.</span>';
  const d=diagnosticDecision(), a=analysis();
  const caseLabel=[assetId(),recordML().session_id].filter(Boolean).map(esc).join(' · ');
  const next=d.status==='anomaly'&&list(a.sources).length?btn('open-instruction',icon('list')+'Открыть инструкцию','neutral'):
    (d.status==='normal'||d.status==='check_failed')&&vehicleById(assetId())?btn('show-history',icon('history')+'Выбрать другую проверку','neutral'):'';
  const context='<section class="card verdict '+d.tone+'"><span class="decision-chip">'+icon(d.tone==='caution'?'alert':d.tone==='ok'?'check':'pulse')+esc(d.label)+'</span>'+
    '<h2>'+esc(d.title)+'</h2><p>'+esc(d.description||a.summary)+'</p><p class="small case-label">'+caseLabel+'</p>'+
    '<div class="chat-guidance"><h3>'+(d.status==='check_failed'?'Повторная запись':'Рекомендация')+'</h3><p>'+annotated(d.action)+'</p>'+
    qualityWarning()+(a.risks?.length?'<details><summary>Риски</summary><p>'+annotated(a.risks[0])+'</p></details>':'')+'</div>'+
    (next?'<div class="spaced">'+next+'</div>':'')+'</section>';
  return viewTitle('Диалог с механиком',a.model)+'<div class="chat-grid">'+context+'<section class="card chat-panel"><div class="cardhead chathead"><h2>Обсуждение отчёта</h2>'+languageSelect('chat-language','Язык ответа')+'</div><div class="chatlog" aria-live="polite">'+chatlog+'</div><div class="quick">'+quick+'</div><form id="chat-form"><label><span class="vh">Вопрос по отчёту</span><textarea id="question" required maxlength="2000" rows="2" '+(pending?'disabled':'')+' placeholder="Что проверить механику?"></textarea></label><div class="chat-actions">'+voice+'<button class="btn primary" type="submit" '+(pending?'disabled':'')+'>'+(pending?'Ищем ответ…':'Отправить')+'</button></div><p id="voice-state" class="small" role="status"></p></form></section></div>';
}
function stopVoice(){
  if(activeRecognition){const rec=activeRecognition;activeRecognition=null;try{rec.abort();}catch{}}
  if(speakingButton){window.speechSynthesis?.cancel();resetSpeaker();}
}
function resetSpeaker(){
  if(speakingButton){speakingButton.innerHTML=icon('volume')+' '+esc(speakingButton.dataset.originalLabel);speakingButton=null;}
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
    if(button.isConnected){button.innerHTML=icon('mic')+'Диктовать';button.setAttribute('aria-pressed','false');if(info.textContent==='Идёт запись вопроса…')info.textContent='Запись завершена.';}
  };
  try{
    activeRecognition=rec;rec.start();button.textContent='Остановить запись';button.setAttribute('aria-pressed','true');info.textContent='Идёт запись вопроса…';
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
  button.dataset.originalLabel=button.textContent;button.textContent='Остановить чтение';speakingButton=button;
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
  if(!pending&&analysis().ticket_block_reason)return '<div class="delivery"><h3>Передача недоступна</h3><p>'+esc(analysis().ticket_block_reason)+'</p></div>';
  if(delivery?.status==='not_sent')return '<div class="delivery"><h3>Заявка сохранена</h3><p>'+esc(delivery.message||'Сервис ТОиР не принял соединение. Повторите передачу.')+'</p>'+btn('deliver-ticket','Повторить передачу','primary')+'</div>';
  if(delivery?.status==='rejected')return '<div class="delivery"><h3>Система отклонила заявку</h3><p>'+esc(delivery.message||'Уточните поля заявки.')+'</p>'+btn('deliver-ticket','Повторить передачу','neutral')+'</div>';
  return '<div class="delivery"><h3>Передача в ТОиР</h3><p class="small">'+(pending?esc(delivery.message||'Ожидаем квитанцию от ТОиР.'):'После передачи здесь появятся система-получатель и квитанция.')+'</p>'+btn('deliver-ticket',pending?'Обновить статус':'Передать в ТОиР','primary')+'</div>';
}
const priorities={
  high:{label:'Высокий',meaning:'Дефектовка до выпуска в рейс.'},
  medium:{label:'Средний',meaning:'Дефектовка на ближайшем ТО, машина работает под наблюдением.'},
  low:{label:'Низкий',meaning:'Машина работает, узел проверяют на следующей проверке.'}
};
function ticketView(){
  const t=current().ticket;
  if(t?.status!=='confirmed' && (!allowsTicket()||!canRegister()))return viewTitle('Заявка ТОиР',analysis().model)+ticketTeaser();
  if(!t) return viewTitle('Заявка ТОиР',analysis().model)+'<section class="card ticketbody"><h2>Заявка на дефектовку</h2><p>Проверьте основание, работы и приоритет перед передачей.</p>'+qualityWarning()+btn('prepare-ticket','Подготовить заявку')+'</section>';
  const b=t.body||{};
  const fields=[['Двигатель',b.model||analysis().model],['Машина',b.asset_id],['Отчёт ML',b.source_report_id||t.toir_payload?.session_id]].filter(([,value])=>value && ['string','number'].includes(typeof value));
  const metadata='<dl class="ticket-fields">'+fields.map(([name,value])=>'<div><dt>'+esc(name)+'</dt><dd>'+esc(value)+'</dd></div>').join('')+'</dl>';
  const packet=t.toir_payload;
  const suggested=t.recommended_urgency || packet?.urgency;
  const choice=packet&&t.status!=='confirmed'?'<label class="urgency-select" for="ticket-urgency">Приоритет дефектовки<select id="ticket-urgency">'+
    Object.entries(priorities).map(([level,title])=>'<option value="'+level+'" '+(level===packet.urgency?'selected':'')+'>'+esc(title.label)+' · '+level+'</option>').join('')+
    '</select></label><p id="urgency-meaning" class="small">'+esc(priorities[packet.urgency]?.meaning)+'</p>'+
    '<p class="small">Предложен '+esc(suggested)+'. Окончательный приоритет выбирает механик.</p>':
    packet?'<p class="spaced"><strong>Выбранный приоритет · '+esc(packet.urgency)+'</strong><br>'+esc(priorities[packet.urgency]?.meaning)+'</p>':'';
  const payloadPreview=packet?'<details><summary>Данные для ТОиР · '+esc(packet.anomaly_type)+'</summary><pre id="ticket-wire">'+esc(JSON.stringify(packet,null,2))+'</pre></details>':'';
  const sources=list(b.sources);
  const references=sources.length?'<div class="block"><h3>Основания в документации</h3>'+sources.map((source,i)=>
    source && typeof source==='object'?sourceRow(source,i):'<p class="small">'+esc(source)+'</p>').join('')+'</div>':'';
  const delivery=current().delivery||t.delivery;
  const exportLabel=delivery?.status==='delivered'?'Скачать заявку с квитанцией (JSON)':'Скачать заявку (JSON)';
  const reviewWarning=!analysis().ticket_block_reason&&hasSignalWarning()&&!t.warning_acknowledged&&!['delivered','pending'].includes(delivery?.status);
  const warning=qualityWarning()+(reviewWarning?'<label class="signal-ack"><input id="acknowledge-warning" type="checkbox">Я учёл помехи в записи и подтверждаю оформление заявки.</label>':'');
  const action=t.status==='confirmed'&&!reviewWarning?'<a class="btn primary" download href="/api/cases/'+encodeURIComponent(current().id)+'/ticket.json">'+exportLabel+'</a>':
    '<button type="button" class="btn primary" id="confirm-ticket" '+(reviewWarning?'disabled':'')+'>'+(packet?'Подтвердить и передать':'Подтвердить заявку')+'</button>';
  return viewTitle('Заявка ТОиР',analysis().model)+'<section class="card"><div class="cardhead"><h2>Дефектовка двигателя</h2>'+badge(t.status)+'</div><p class="small">'+esc(t.id)+'</p>'+metadata+'<div class="block"><h3>Основание</h3><p>'+esc(b.reason)+'</p></div>'+bullets('Риски',b.risks)+bullets('Назначенные проверки',b.actions)+references+payloadPreview+'<div class="ticket-decision">'+choice+warning+action+'</div>'+(!reviewWarning?renderDelivery(t,delivery):'')+'</section>';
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
}
async function prepareTicket(button) {
  const record=current(), dialog=button.closest('dialog');
  const feedback=dialog?.querySelector('#instruction-ticket-error');
  if(feedback)feedback.textContent='';
  button.disabled=true;
  try{
    const result=await api('/api/cases/'+encodeURIComponent(record.id)+'/draft',{});
    if(current()!==record)return;
    record.ticket=result.ticket;
    if(dialog && (!dialog.open || !button.isConnected))return;
    if(dialog)dialog.close();
    go('ticket');
  }catch(error){
    if(feedback && dialog.open && button.isConnected)feedback.textContent=error.message;
    else if(current()===record && !dialog)notice(error.message);
  }finally{button.disabled=false;}
}
async function confirmTicket(button) {
  const record=current();
  button.disabled=true;
  const urgency=$('#ticket-urgency'), warning=$('#acknowledge-warning');
  if(urgency)urgency.disabled=true;
  if(warning)warning.disabled=true;
  try{
    const payload={ticket_id:record.ticket.id};
    if(urgency)payload.urgency=urgency.value;
    if(warning)payload.acknowledge_warning=warning.checked;
    const result=await api('/api/cases/'+encodeURIComponent(record.id)+'/confirm',payload);
    if(current()!==record)return;
    record.ticket=result.ticket;
    render();
    if(record.ticket.toir_payload)await deliverTicket($('#deliver-ticket')||button);
    else notice('Заявка подтверждена. Файл доступен для выгрузки.');
  }catch(error){notice(error.message);}
  finally{
    if(urgency)urgency.disabled=false;
    if(warning)warning.disabled=false;
    button.disabled=Boolean(warning&&!warning.checked);
  }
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

  $('#import-dialog').showModal();
}
async function readJSONFile(file){
  if(!file) return undefined;
  if(file.size>1024*1024)throw new Error('Размер JSON-файла превышает 1 МБ.');
  return file.text();
}
$('#report-file').onchange=async event=>{
  try{$('#report-json').value=await readJSONFile(event.target.files[0])||'';$('#import-error').textContent='';}
  catch(error){$('#import-error').textContent=error.message;}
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
    acceptCase(result,false);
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
    case 'instruction-prepare-ticket':prepareTicket(el);break;
    case 'instruction-open-ticket':el.closest('dialog').close();go('ticket');break;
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
  if(event.target.id==='ticket-urgency'){
    const urgency=event.target.value;
    $('#urgency-meaning').textContent=priorities[urgency].meaning;
    $('#ticket-wire').textContent=JSON.stringify({...current().ticket.toir_payload,urgency},null,2);
  }
  if(event.target.id==='acknowledge-warning')$('#confirm-ticket').disabled=!event.target.checked;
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
  const eligible=statusOf()==='anomaly' && allowsTicket() && canRegister();
  const ticket=current().ticket;
  const footer=eligible?'<div class="instruction-footer"><p id="instruction-ticket-error" role="alert"></p>'+
    (ticket?btn('instruction-open-ticket',icon('ticket')+'Открыть заявку','primary'):
      btn('instruction-prepare-ticket',icon('ticket')+'Подготовить черновик заявки','primary'))+'</div>':'';
  showDetail('Инструкция механику','<div class="instruction-scroll">'+languageSelect('instruction-language','Язык инструкции')+
    '<div id="instruction-body" aria-live="polite"></div></div>'+footer,'instruction-layout');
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
      const refs=list(step.sources);
      const numbers=refs.map((source,i)=>step.source_indices?.[i]||list(analysis().sources).findIndex(item=>
        item?.source===source?.source && item?.pdf_page===source?.pdf_page)+1);
      const prose=text=>esc(String(text||'').replace(/\s*\[(\d+)\]/g,(token,n)=>numbers.includes(Number(n))?'':token));
      const sourceLine=refs.map((source,i)=>{
        if(typeof source!=='object')return '<small>'+esc(source)+'</small>';
        const url=scopedDocumentURL(source.url || source.source_url,record.id);
        const number=numbers[i]?'<b>['+esc(numbers[i])+']</b> ':'';
        const title=number+esc(source.source)+' · '+esc(pageName(source));
        return url?'<a href="'+esc(url)+'" target="_blank" rel="noopener noreferrer">'+title+' '+icon('open')+'</a>':
          '<details><summary>'+title+'</summary><p>'+esc(source.text)+'</p></details>';
      }).join('');
      const lang=step.translated?language:'ru';
      const original=step.translated && step.original && step.original!==step.text?'<div class="original"><small>Русский оригинал</small><p lang="ru">'+prose(step.original)+'</p></div>':'';
      return '<li><p lang="'+lang+'">'+prose(step.text)+'</p>'+original+'<div class="instruction-refs">'+sourceLine+'</div></li>';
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
    acceptCase(result,false);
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

start();
