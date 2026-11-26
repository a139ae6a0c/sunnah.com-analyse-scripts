"""Verify three-way source alignment, all scores, document preservation and native charts."""
import csv
import sys
from collections import Counter
import hashlib
import json
import math
import re
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path
from statistics import mean
from xml.etree import ElementTree as E
from zipfile import ZipFile
from bs4 import BeautifulSoup

ROOT=Path(__file__).resolve().parent
report=json.loads((ROOT/'knowledge_results.json').read_text())
manifest=json.loads((ROOT/'knowledge_manifest.json').read_text())
for name,digest in (manifest['files'] | manifest['source_files']).items():
    assert hashlib.sha256((ROOT/name).read_bytes()).hexdigest()==digest, name
for name,digest in report['execution']['sha256'].items():
    assert manifest['files'][name]==digest, name
assert report['alignment_review']==json.loads((ROOT/'knowledge_alignment.json').read_text())
rows=report['rows']; common=[r for r in rows if len(r['scores'])==3]
assert len(rows)==report['dar_count']==28
assert len(common)==report['three_way_count']==26
assert {r['canonical_number'] for r in rows}==set(range(3641,3669))
assert {r['canonical_number'] for r in rows if len(r['scores'])!=3}=={3648,3668}
assert {r['iium_record']['number'] for r in common}==set(range(3634,3660))
assert len({r['dar_id'] for r in rows})==28
assert not report['unmatched_iium_numbers']
raw_iium=json.loads((ROOT/'.hadith_cache/iium-abudawood-019.json').read_text())
soup=BeautifulSoup(raw_iium['html'],'html.parser')
dar_sources={}
for name in manifest['source_files']:
    if '/api-' in name:
        data=json.loads((ROOT/name).read_text())['data']
        for hadith in data.get('hadiths',{}).get('items',[]):
            assert hadith['id'] not in dar_sources
            dar_sources[hadith['id']]=hadith
assert len(dar_sources)==28
with (ROOT/'knowledge_results.csv').open(newline='') as f:
    csv_rows=list(csv.DictReader(f))
assert len(csv_rows)==28
def norm(t): return ' '.join(unicodedata.normalize('NFKC',t).casefold().split())
pairs={'dar_sunnah':('dar','sunnah'),'dar_iium':('dar','iium'),'sunnah_iium':('sunnah','iium')}
checked=0
for r,c in zip(rows,csv_rows):
    assert r['dar_id']==c['dar_id']==r['dar_record']['id']
    assert r['dar_record']==dar_sources[r['dar_id']]
    assert r['texts']['dar']==r['dar_record']['text_en']==c['dar_text']
    source=r['sunnah_record']
    assert r['texts']['sunnah']==source['text']==c['sunnah_text']
    assert re.search(r'Sunan Abi Dawud\s+'+str(r['canonical_number'])+r'\s+In-book',source['references'])
    cache=ROOT/('.hadith_cache/sunnah-'+hashlib.sha256(r['sunnah_url'].encode()).hexdigest()+'.json')
    assert source==json.loads(cache.read_text())
    if 'iium_record' in r:
        n=r['iium_record']['number']
        assert re.search(r'English translation\s*:\s*Book 25,\s*Hadith '+str(n)+r'\b',source['references'])
        block=soup.find('a',attrs={'name':f'019_{n}'}).find_next('blockquote')
        assert r['texts']['iium']==block.get_text(' ',strip=True)==c['iium_text']
    for k,(a,b) in pairs.items():
        if k not in r['scores']:
            assert c[k]==''
            continue
        score=100*SequenceMatcher(None,norm(r['texts'][a]),norm(r['texts'][b]),autojunk=False).ratio()
        assert math.isclose(score,r['scores'][k],abs_tol=1e-12)
        assert float(c[k])==r['scores'][k]
        checked+=1
assert next(r for r in rows if r['canonical_number']==3649)['iium_record']['number']==3641
def verify_summary(records,summary):
    for k,v in summary.items():
        values=[r['scores'][k] for r in records if k in r['scores']]
        assert v['count']==len(values)
        assert v['mean']==(mean(values) if values else None)
        assert v['min']==min(values,default=None) and v['max']==max(values,default=None)
        assert v['exact_normalized']==sum(x==100 for x in values)
verify_summary(rows,report['all_available']); verify_summary(common,report['common_cohort'])
for chapter in report['chapters']:
    verify_summary([r for r in rows if r['chapter_id']==chapter['id']],chapter['pairs'])
    verify_summary([r for r in common if r['chapter_id']==chapter['id']],chapter['common_cohort'])
assert checked==80
assert report['closer_to_iium_count']==sum(r['scores']['sunnah_iium']>r['scores']['dar_sunnah'] for r in common)
if '--data-only' in sys.argv:
    print('PASS: Knowledge source hashes, 80 scores, chapter/book means and alignment (data only).')
    sys.exit(0)

NS={k:f'urn:oasis:names:tc:opendocument:xmlns:{k}:1.0' for k in ('office','text','table','chart')}
NS['draw']='urn:oasis:names:tc:opendocument:xmlns:drawing:1.0'
NS['xlink']='http://www.w3.org/1999/xlink'
def attr(e,p,n): return e.get('{'+NS[p]+'}'+n)
def texts(e):
    return [' '.join(''.join(p.itertext()).split()) for p in e.iter()
            if p.tag in ('{'+NS['text']+'}p','{'+NS['text']+'}h')]
state=json.loads((ROOT/'knowledge_document_state.json').read_text())
base=ROOT/state['base_path']
assert hashlib.sha256(base.read_bytes()).hexdigest()==state['base_sha256']
with ZipFile(base) as z:
    original=E.fromstring(z.read('content.xml')).find('office:body/office:text',NS)
    original_text=texts(original)
with ZipFile(ROOT/'analyse of Sunnah.com.odt') as z:
    document=E.fromstring(z.read('content.xml'))
    body=document.find('office:body/office:text',NS)
    if (ROOT/'regroup_document_state.json').exists():
        regroup=json.loads((ROOT/'regroup_document_state.json').read_text())
        missing=Counter(original_text)-Counter(texts(body))
        assert not (missing-Counter(regroup['omitted_text'])), 'Existing manuscript text changed'
    else:
        assert texts(body)[:len(original_text)]==original_text, 'Existing manuscript text changed'
    section=body.find("text:section[@text:name='KnowledgeSupplement']",NS)
    assert section is not None
    for child in section:
        assert child.tag in ('{'+NS['text']+'}p','{'+NS['table']+'}table')
        if child.tag=='{'+NS['text']+'}p':
            assert ''.join(child.itertext()) in ('','Abu Dawud · Book of Knowledge',
                'Knowledge · average text similarity','Knowledge · similarity by narration',
                'Knowledge · per-hadith results','Knowledge · chapter averages',
                'Knowledge · alignment and evidence','Knowledge · translation-source evidence',
                'Knowledge · narrations absent from IIUM'), 'New prose paragraph added'
    tables={attr(t,'table','name'):t for t in section.findall('table:table',NS)}
    cells=tables['KnowledgePerHadith'].findall('table:table-row',NS)
    def pct(v): return '—' if v is None else f'{v:.2f}%'
    assert len(cells)==28
    for r,tr in zip(rows,cells):
        values=[' '.join(texts(c)) for c in tr.findall('table:table-cell',NS)]
        expected=[str(r['canonical_number']),str(r['iium_record']['number']) if 'iium_record' in r else '—']
        expected += [pct(r['scores'].get(k)) for k in pairs]
        assert values==expected
    frames={attr(f,'draw','name'):f for f in document.findall('.//draw:frame',NS)
            if f.find('draw:object',NS) is not None}
    assert len(frames)==10
    for name,expected in {
        'means':[report['common_cohort'][k]['mean'] for k in pairs],
        'lines':[r['scores'][k] for r in common for k in ('sunnah_iium','dar_sunnah','dar_iium')]
    }.items():
        frame=frames['KnowledgeChart_'+name]
        href=attr(frame.find('draw:object',NS),'xlink','href').removeprefix('./')
        chartdoc=E.fromstring(z.read(href+'/content.xml'))
        assert attr(chartdoc.find('.//chart:chart',NS),'chart','class')==('chart:bar' if name=='means' else 'chart:line')
        actual=[float(attr(c,'office','value')) for c in chartdoc.findall('.//table:table-cell',NS)
                if attr(c,'office','value-type')=='float']
        assert len(actual)==len(expected)
        assert all(math.isclose(a,b,abs_tol=1e-10) for a,b in zip(actual,expected))
    assert '[[KNOWLEDGE_' not in ' '.join(texts(section))
print(f'PASS: 28 Dar–Sunnah pairs, 26 verified three-way pairs, {checked} recalculated scores, chapter/book means and source hashes.')
print('PASS: existing manuscript text preserved; only tables, chart objects and labels appended; 2 native chart datasets and 28 result rows verified.')
