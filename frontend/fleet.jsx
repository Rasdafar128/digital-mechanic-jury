import React, {useState} from 'react';
import {createRoot} from 'react-dom/client';

const categories = {
  normal:{label:'Норма',chip:'normal'},attention:{label:'Требует внимания',chip:'warning'},
  quarantine:{label:'Карантин',chip:'quarantine'}
};
const priority={quarantine:0,attention:1,normal:2};
const plateLetters = {А:'A', В:'B', Е:'E', К:'K', М:'M', Н:'H', О:'O', Р:'P', С:'C', Т:'T', У:'Y', Х:'X'};
function identifierKey(value){
  return String(value ?? '').toUpperCase().replace(/[\s‐‑‒–—−-]/gu,'')
    .replace(/[АВЕКМНОРСТУХ]/gu, letter=>plateLetters[letter]);
}
function stateOf(session){
  if(session?.status==='normal')return 'normal';
  if(session?.status==='anomaly' && typeof session.anomaly_score==='number' && session.anomaly_score>=.85)return 'quarantine';
  return 'attention';
}
function Fleet({vehicles,openVehicle,showHistory}){
  const [filter,setFilter]=useState('all'),[query,setQuery]=useState('');
  const rows=vehicles.map(vehicle=>{
    const latest=[...(vehicle.sessions||[])].sort((a,b)=>String(b.checked_at).localeCompare(String(a.checked_at)))[0];
    return {vehicle,latest,category:stateOf(latest)};
  }).sort((a,b)=>priority[a.category]-priority[b.category]||(b.latest?.anomaly_score??-1)-(a.latest?.anomaly_score??-1)||a.vehicle.vehicle_id.localeCompare(b.vehicle.vehicle_id));
  const counts=Object.fromEntries(Object.keys(categories).map(key=>[key,rows.filter(r=>r.category===key).length]));
  const textQuery=query.trim().toLowerCase();
  const idQuery=identifierKey(query);
  const visible=rows.filter(({vehicle,category})=>{
    if(filter!=='all' && category!==filter)return false;
    const {vehicle_id,garage_no,engine_model,model,make}=vehicle;
    return [vehicle_id,garage_no,engine_model,model,make].join(' ').toLowerCase().includes(textQuery)
      || Boolean(idQuery && [vehicle_id,garage_no].some(value=>identifierKey(value).includes(idQuery)));
  });
  return <>
    <div className="fleet-counters">{Object.entries(categories).map(([key,category])=>
      <button key={key} data-fleet-filter={key} className={'counter '+key} aria-pressed={filter===key} onClick={()=>setFilter(filter===key?'all':key)}>
        <span>{category.label}</span><strong>{counts[key]}</strong>
      </button>)}</div>
    <section className="card fleetlist">
      <div className="cardhead"><h2>Приоритет проверок</h2><span className="count">{visible.length} из {rows.length}</span></div>
      <p className="small">Вверху машины в карантине. У них индекс отклонения от 0,85 по последней проверке. Выпуск на линию подтверждает механик.</p>
      <div className="fleet-tools"><button className="btn neutral" data-fleet-filter="all" aria-pressed={filter==='all'} onClick={()=>setFilter('all')}>Все машины</button>
        <label><span className="vh">Поиск по парку</span><input id="fleet-search" type="search" value={query} onChange={e=>setQuery(e.target.value)} placeholder="Госномер, модель или гаражный №"/></label></div>
      {visible.map(({vehicle,latest,category})=><article className="fleetrow" key={vehicle.vehicle_id}>
        <div><strong>{vehicle.vehicle_id}</strong><p className="small">{[vehicle.model||vehicle.make,vehicle.engine_model,vehicle.garage_no].filter(Boolean).join(' · ')}</p></div>
        <div><span className={'tag '+categories[category].chip}>{categories[category].label}</span><p className="small">{latest?.anomaly_title||(latest?.status==='check_failed'?'Сбой записи':'Последняя проверка')}{typeof latest?.anomaly_score==='number'?' · '+latest.anomaly_score.toLocaleString('ru-RU'):''}</p></div>
        <div className="fleet-buttons"><button data-fleet-history={vehicle.vehicle_id} className="btn text" onClick={()=>showHistory(vehicle)}>История</button><button data-fleet-open={vehicle.vehicle_id} className="btn neutral" onClick={()=>openVehicle(vehicle,latest)}>Открыть →</button></div>
      </article>)}
      {!visible.length&&<div><p className="intro">Машины по этим условиям не найдены.</p>
        <button type="button" className="btn neutral" onClick={()=>{setFilter('all');setQuery('');}}>Сбросить поиск и фильтры</button></div>}
    </section>
  </>;
}
let root;
window.FleetConsole={
  mount(node,props){root=createRoot(node);root.render(<Fleet {...props}/>);},
  unmount(){if(root){root.unmount();root=null;}}
};
