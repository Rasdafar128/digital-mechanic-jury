"""Build private full-text and reviewed reference indexes from six PDFs."""
import argparse
import gzip
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from corpus import DOCS, ROOT, TOPICS, words

def build(input_dir, out, curation=None):
    chunks={}
    for doc,(filename,_,_) in DOCS.items():
        proc = subprocess.run(['pdftotext','-layout','-enc','UTF-8',str(input_dir/filename),'-'],check=True,capture_output=True)
        chunks[doc]=proc.stdout.decode().split('\f')
    cards={}
    seed = curation or input_dir / 'curation.txt'
    rows = seed.read_text(encoding='utf-8').splitlines() if seed.is_file() else []
    for row in rows:
        doc,pdf,code,anchor,kind,summary=row.split('|')
        pdf=int(pdf)
        page=chunks[doc][pdf-1].lower()
        if anchor not in re.sub(r'\s+',' ',page.replace('-\n','')):
            raise ValueError(f'Unverified anchor {doc}/{pdf}: {anchor}')
        footer = re.search(r'(?:^|\n)\s*(\d{1,3})\s*$', page)
        printed = int(footer[1]) if footer else pdf
        key=(doc,pdf,code)
        record=cards.setdefault(key,{'doc_id':doc,'source':DOCS[doc][1],'pdf_page':pdf,
            'page':printed,'fault_code':code,'title':{
                'N01':'Крепление крышек коренных подшипников','N02':'Крепление крышек шатунов',
                'N03':'Порог срабатывания сигнализатора аварийного давления масла',
                'N04':'Условия проверки и регулировки зазоров клапанов',
                'N05':'Сопоставление рабочего давления масла','N06':'Крышки коренных подшипников при сборке',
                'N07':'Контргайка регулировочного винта коромысла',
                'F01':'Клапанный механизм',
                'F02':'Система смазки','F03':'Система охлаждения','F04':'Ремённый привод',
                'F05':'Генератор','F06':'Сцепление','F07':'Коробка передач','F08':'Топливная аппаратура',
                'F09':'Турбокомпрессор','F10':'Компрессор пневмотормозов','F11':'Рециркуляция газов',
                'F12':'Система зажигания','F13':'Подача бензина','F14':'Цепной привод ГРМ'}[code],
            'tags':TOPICS[code].split(),'text':'','facts':[]})
        if kind == 'norm_variant':
            record.setdefault('norm_variants', []).append(summary)
        else:
            record['facts'].append({'kind':kind,'text':summary})
        if key == ('zmz409-rk', 99, 'F04'):
            record['models'] = ['ЗМЗ-40904.10']
    for record in cards.values():
        variants = record.pop('norm_variants', [])
        if variants:
            record['facts'].append({'kind': 'norm', 'text': ' '.join(variants), 'variants': variants})
        record['text']=' '.join(x['text'] for x in record['facts'])
    payload=json.dumps(list(cards.values()),ensure_ascii=False,separators=(',',':')).encode()
    out.write_bytes(gzip.compress(payload,mtime=0))
    fd,temp=tempfile.mkstemp(dir=input_dir,suffix='.sqlite3');os.close(fd)
    try:
        db=sqlite3.connect(temp)
        db.execute('CREATE VIRTUAL TABLE passages USING fts5(terms,doc UNINDEXED,pdf UNINDEXED,body UNINDEXED)')
        total=0
        for doc,pages in chunks.items():
            for n,raw in enumerate(pages,1):
                lines=[s.strip() for s in raw.splitlines() if s.strip() and not re.fullmatch(r'\d+',s.strip())]
                if len(lines)<3 or sum('....' in x for x in lines)>4: continue
                for start in range(0,len(lines),9):
                    body='\n'.join(lines[start:start+13])
                    if len(body)<70: continue
                    tokens=' '.join(sorted(words(body)))
                    if not tokens: continue
                    db.execute('INSERT INTO passages VALUES(?,?,?,?)',(tokens,doc,n,body));total+=1
        db.commit();db.close()
        os.replace(temp,input_dir/'manuals_fts.sqlite3')
    finally:
        Path(temp).unlink(missing_ok=True)
    print(f'{len(cards)} curated cards, {total} private full-text passages, 6 PDFs')


if __name__=='__main__':
    arg=argparse.ArgumentParser(description=__doc__)
    arg.add_argument('--input-dir',type=Path,default=ROOT/'inputs')
    arg.add_argument('--out',type=Path,default=None)
    opts=arg.parse_args()
    build(opts.input_dir, opts.out or opts.input_dir / 'corpus_index.json.gz')
