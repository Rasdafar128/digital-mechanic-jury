"""Model-scoped retrieval over excerpt cards and an optional local FTS5 index."""

import gzip
import json
import os
import re
import sqlite3
from contextlib import closing
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DOCS = {
    "ymz236-re": ("ЯМЗ_236_руководство по эксплуатации.pdf", "236-3902150-Б РЭ, 2010", ("ЯМЗ-236М2",)),
    "ymz236-rk": ("ЯМЗ_236_руководство по РЕМОНТУ.pdf", "236.01.01 РК, 2014", ("ЯМЗ-236М2",)),
    "ymz536-re": ("yamz-536_re_2016.pdf", "536.3902150 РЭ, 2016", ("ЯМЗ-536",)),
    "ymz536-rk": ("yamz-536_rk_2013.pdf", "536.01.02 РК, 2013", ("ЯМЗ-536",)),
    "zmz5234-rk": ("zmz-5234_rk_2025.pdf", "ЗМЗ-5234.10 со сцеплением, РК, изд. 5, 2025", ("ЗМЗ-5234.10",)),
    "zmz409-rk": ("zmz-40904-40905_rk_2025.pdf", "ЗМЗ-40904.10 и ЗМЗ-40905.10, РК, изд. 10, 2025", ("ЗМЗ-40904.10","ЗМЗ-40905.10")),
}
STOP = set("что для при или чем этой этого какой какие какая какое какова каковы почему нужно следует можно двигатель двигателя двигателе проверить привести провести машины машину проверять проверку первым сколько подскажи указано руководстве механик моей технический норматив нормативы подскажите норма нормы значит каком когда считается нормой каких этапы работе рекомендация делать причину причина причины приведите расскажи опасно изза последствия это".split())
TOPICS = {
  "F01": "клапанный механизм клапан коромысло цокот тепловой зазор гидротолкатель",
  "F02": "низкое давление масла смазка масляный насос манометр",
  "F03": "перегрев охлаждающая жидкость антифриз термостат температура радиатор",
  "F04": "ременной привод ремень натяжение ремня ролик проскальзывание свист",
  "F05": "генератор зарядка щетки контактные кольца напряжение аккумулятор",
  "F06": "сцепление пробуксовка фрикционные накладки педаль",
  "F07": "коробка передач кпп трансмиссия передачи",
  "F08": "дизельная топливоподача впрыск форсунка распылитель впрыскивание тнвд",
  "F09": "турбокомпрессор наддув турбина компрессор турбонаддув",
  "F10": "компрессор пневмотормозов пневмотормоза насос гур гидроусилитель",
  "F11": "рециркуляция отработавших газов egr рог заслонка",
  "F12": "зажигание искра свеча свечи катушка зажигания",
  "F13": "подача бензина бензонасос карбюратор бензин электробензонасос",
  "F14": "цепь грм гидронатяжитель натяжитель цепи цепного шум шумит шумят шуме шума",
  "N01": "момент затяжки крышек коренных подшипников вертикальные горизонтальные болты крепления",
  "N02": "момент затяжки шатунных болтов гаек крышек шатунов крепления доворот",
  "N03": "аварийное давление масла лампа лампы лампочка контрольная индикатор сигнализатор загорается срабатывает порог срабатывания датчика",
  "N04": "клапанный зазор регулировка проверка холодный горячий двигатель температура после остановки",
}


def normalized(value):
    return re.sub(r'[^a-zа-я0-9]', '', str(value).lower().replace('ё','е'))


def model_name(value):
    key = normalized(value)
    return next((m for _, _, models in DOCS.values() for m in models if normalized(m) == key), None)


def words(text):
    stems = {w[:5] for w in re.findall(r'[а-яa-z0-9]{3,}', str(text).lower().replace('ё','е'))
            if w not in STOP and not w.isdigit()}
    if stems & {'крыше','крышк'}:
        stems.difference_update({'крыше','крышк'})
        stems.add('крышк')
    return stems


def data_dir():
    return Path(os.getenv('MANUALS_DIR', ROOT/'inputs'))


def manual_file(docid):
    record = DOCS.get(docid)
    if record:
        f = data_dir()/record[0]
        if os.access(f, os.R_OK) and f.is_file():
            return f
    return None


def link(page, model):
    p = dict(page, model=model)
    doc = p['doc_id']
    if manual_file(doc):
        p['url'] = '/manuals/'+doc+'.pdf#page='+str(p['pdf_page'])
    return p


@lru_cache(maxsize=1)
def cards():
    with gzip.open(ROOT/'corpus_index.json.gz','rt',encoding='utf8') as file:
        return json.load(file)


def _applicable_excerpt(doc, number, body, terms):
    if (doc, number) != ('zmz409-rk', 99):
        return body
    # Section 4 on this mixed page applies only to two 40904 builds. A raw
    # window can start below that heading. Serve it through the qualified card
    # and keep independently matching text from the adjacent sections.
    before, start, _ = body.partition('4. Проверку натяжения ремня')
    _, end, after = body.partition('Система подачи топлива')
    for excerpt in (before if start else '', after if end else ''):
        if terms <= words(excerpt):
            return excerpt.strip()
    return ''


def _extra(model, question, needed):
    db = data_dir()/'manuals_fts.sqlite3'
    terms = words(question)
    if not terms or needed <= 0 or not os.access(db, os.R_OK) or not db.is_file():
        return []
    # Every content-bearing concept must be present for an uncurated excerpt.
    query = ' AND '.join('"'+term+'"' for term in sorted(terms))
    allowed = [k for k,v in DOCS.items() if model in v[2]]
    placeholders = ','.join('?' for _ in allowed)
    result = []
    with closing(sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True)) as con:
        hits = con.execute(f'SELECT doc,pdf,body FROM passages WHERE passages MATCH ? AND doc IN ({placeholders}) ORDER BY bm25(passages) LIMIT ?',
                           (query,*allowed,needed*5))
        for doc,n,body in hits:
            if any(p['doc_id']==doc and p['pdf_page']==n for p in result):
                continue
            body = _applicable_excerpt(doc, n, body, terms)
            if not body:
                continue
            src = DOCS[doc][1]
            result.append(link({'doc_id':doc,'source':src,'page':n,'pdf_page':n,'title':'Фрагмент руководства',
                                'text':body,'facts':[],'tags':[],'fault_code':''},model))
            if len(result)>=needed: break
    return result


def search(model, fault_code=None, question='', limit=4):
    model = model_name(model)
    limit = max(0,min(12,int(limit)))
    if not model or not limit:
        return []
    if re.search(r'перегнать|своим ходом|ехать до|доехать',question,re.I):
        return []
    query = words(question)
    fault_code = str(fault_code or '').upper()
    codes = {code: len(query & words(hints)) for code,hints in TOPICS.items()}
    # Tightening specifications are meaningful only with the fastener identified.
    if 'корен' in query and ('крышк' in query or 'затяж' in query or 'момен' in query):
        fault_code = 'N01'
    if not fault_code:
        exact = re.search(r'\b(F\d\d|N01)\b',question,re.I)
        if exact: fault_code = exact.group(1).upper()
    candidates = []
    for p in cards():
        if model not in p.get('models', DOCS[p['doc_id']][2]):
            continue
        code = p['fault_code']
        if fault_code and code != fault_code: continue
        if code == 'N04' and not fault_code:
            # The conditions for measuring clearance cannot answer a request for its size.
            continue
        if code == 'N03' and not fault_code:
            if not {'давле', 'масла'} <= query or not query.intersection({'лампа', 'лампы', 'лампо', 'сигна', 'индик', 'авари'}):
                continue
        content = words(p['title']+' '+p['text'])
        score = codes[code] + len(query & content)
        if not fault_code and (not query or not query <= (content | words(TOPICS[code]))):
            continue
        candidates.append((score,p))
    candidates.sort(key=lambda item:-item[0])
    result=[link(p,model) for _,p in candidates[:limit]]
    if fault_code:
        return result
    # Specific full-text queries can reach pages beyond the compact release index.
    exact = _extra(model,question,limit)
    if not candidates and not exact:
        return []
    strong = [link(p,model) for score,p in candidates if score >= max(2,len(query)//2)]
    combined = []
    seen = set()
    for p in [*strong,*exact,*result]:
        topic = p.get('fault_code', '')
        key = (p['doc_id'], p['pdf_page'], topic if topic.startswith('N') else '')
        if key not in seen:
            combined.append(p)
            seen.add(key)
        if len(combined)>=limit: break
    return combined


def pages_for(model, query, limit=8):
    return search(model,question=query,limit=limit)
