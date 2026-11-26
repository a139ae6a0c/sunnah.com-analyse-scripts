"""Verify Muslim comparison evidence, native charts and preservation of user edits."""
import csv
import hashlib
import json
import math
import re
import unicodedata
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path
from statistics import mean
from zipfile import ZipFile
from xml.etree import ElementTree as E
from bs4 import BeautifulSoup

ROOT=Path(__file__).resolve().parent
r=json.loads((ROOT/'muslim_iium_results.json').read_text())
m=json.loads((ROOT/'muslim_iium_manifest.json').read_text())
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
for n,h in (m['files']|m['source_files']|r['execution']['input_hashes']).items():assert digest(ROOT/n)==h,n
def norm(t):return ' '.join(unicodedata.normalize('NFKC',t).casefold().split())
def score(a,b):return 100*SequenceMatcher(None,norm(a),norm(b),autojunk=False).ratio()
pairs={'dar_sunnah':('dar','sunnah'),'dar_iium':('dar','iium'),'sunnah_iium':('sunnah','iium')}
raw_iium={}
for name in m['source_files']:
    if '/iium-muslim-' not in name:continue
    page=json.loads((ROOT/name).read_text());soup=BeautifulSoup(page['html'],'html.parser')
    for a in soup.find_all('a',attrs={'name':re.compile(r'^001[a]?_\d+$')}):
        n=int(a['name'].split('_')[1]);assert n not in raw_iium
        raw_iium[n]=a.find_next('blockquote').get_text(' ',strip=True)
assert set(raw_iium)==set(range(1,432))
book=next(b for b in json.loads((ROOT/'book_comparison_results.json').read_text())['books'] if b['slug']=='muslim')
verified={x['requested_url']:x for x in book['records'] if x['status']=='compared'}
used_iium=[];used_sunnah=[];used_dar=[];count=0
with (ROOT/'muslim_iium_results.csv').open(newline='') as f:csvrows=list(csv.DictReader(f))
assert len(csvrows)==len(r['rows'])==429
for x,csvrow in zip(r['rows'],csvrows):
    assert csvrow['unit_id']==x['unit_id']
    used_iium+=x['iium_numbers'];used_sunnah+=x['sunnah_urls'];used_dar+=x['dar_ids']
    assert x['texts']['iium']=='\n\n'.join(raw_iium[n] for n in x['iium_numbers'])
    cached=[]
    for url,s in zip(x['sunnah_urls'],x['sunnah_records']):
        path=ROOT/'.hadith_cache'/('sunnah-'+hashlib.sha256(url.encode()).hexdigest()+'.json')
        assert s==json.loads(path.read_text())
        cached.append(s['text'])
    assert x['texts']['sunnah']=='\n\n'.join(cached)
    if 'dar' in x['texts']:
        original=[verified[url] for url in x['sunnah_urls']]
        records=[h for rr in original for h in rr['dar_hadiths']]
        assert records==x['dar_records']
        assert x['texts']['dar']=='\n\n'.join(dict.fromkeys(h['text_en'] for h in records))
    else:assert any(url not in verified for url in x['sunnah_urls'])
    for p,(a,b) in pairs.items():
        if p in x['scores']:
            assert math.isclose(score(x['texts'][a],x['texts'][b]),x['scores'][p],abs_tol=1e-12)
            assert float(csvrow[p])==x['scores'][p];count+=1
        else:assert csvrow[p]==''
assert len(used_iium)==len(set(used_iium))==431
assert len(used_sunnah)==len(set(used_sunnah))==433
assert len(used_dar)==len(set(used_dar))==332
common=[x for x in r['rows'] if len(x['scores'])==3]
assert len(common)==330 and count==1089
def summary(rows,p,actual):
    selected=[x for x in rows if p in x['scores']];values=[x['scores'][p] for x in selected]
    assert actual['count']==len(values)
    assert actual['mean']==(mean(values) if values else None)
    assert actual['min']==min(values,default=None) and actual['max']==max(values,default=None)
    assert actual['exact_normalized']==sum(x==100 for x in values)
    for label,extreme in [('lowest_unit',min),('highest_unit',max)]:
        expected=min((x['unit_id'] for x in selected if x['scores'][p]==extreme(values)),default=None)
        assert actual[label]==expected
for p in pairs:summary(common,p,r['common_cohort'][p])
summary(r['rows'],'sunnah_iium',r['all_sunnah_iium'])
assert len(r['chapters'])==92
for ch in r['chapters']:
    selected=[x for x in r['rows'] if x['iium_chapter_number']==ch['number']]
    assert [n for x in selected for n in x['iium_numbers']]==ch['iium_numbers']
    for p in pairs:summary([x for x in selected if len(x['scores'])==3],p,ch['common_cohort'][p])
    summary(selected,'sunnah_iium',ch['all_sunnah_iium'])
assert r['closer_to_iium_count']==sum(x['scores']['sunnah_iium']>x['scores']['dar_sunnah'] for x in common)==327
assert len(r['omitted_sunnah'])==6
for x in r['omitted_sunnah']:
    if x['dar_sunnah'] is not None:assert x['dar_sunnah']==score(x['dar_text'],x['sunnah_record']['text'])
print('PASS: 431 IIUM entries; 429 aligned units; 330 three-way units; 1,089 recalculated scores; 92 chapter summaries; source hashes.')

# Historical layout below predates the user's requested chart simplification.
import sys
if '--data-only' in sys.argv:sys.exit(0)

NS={p:f'urn:oasis:names:tc:opendocument:xmlns:{p}:1.0' for p in ('office','text','table','chart')}
NS.update(draw='urn:oasis:names:tc:opendocument:xmlns:drawing:1.0',xlink='http://www.w3.org/1999/xlink')
def at(e,p,n):return e.get('{'+NS[p]+'}'+n)
def paragraphs(e):
    return [' '.join(''.join(p.itertext()).split()) for p in e.iter()
            if p.tag in ('{'+NS['text']+'}p','{'+NS['text']+'}h')]
def charts(z,doc):
    result={}
    for f in doc.findall('.//draw:frame',NS):
        obj=f.find('draw:object',NS)
        if obj is None:continue
        path=at(obj,'xlink','href').removeprefix('./')+'/content.xml'
        d=E.fromstring(z.read(path))
        values=[float(at(c,'office','value')) for c in d.findall('.//table:table-cell',NS) if at(c,'office','value-type')=='float']
        result[at(f,'draw','name')]={'values':values,'type':at(d.find('.//chart:chart',NS),'chart','class')}
    return result
state=json.loads((ROOT/'muslim_iium_document_state.json').read_text())
assert digest(ROOT/state['base_path'])==state['base_sha256']
with ZipFile(ROOT/state['base_path']) as z:
    before=E.fromstring(z.read('content.xml'));beforebody=before.find('office:body/office:text',NS)
    old_charts=charts(z,before)
    old_images=Counter(hashlib.sha256(z.read(n)).hexdigest() for n in z.namelist() if n.startswith('Pictures/') and not n.endswith('/'))
with ZipFile(ROOT/'analyse of Sunnah.com.odt') as z:
    doc=E.fromstring(z.read('content.xml'));body=doc.find('office:body/office:text',NS)
    section=body.find("text:section[@text:name='MuslimIIUMSupplement']",NS);assert section is not None
    index=list(body).index(section)
    assert 'Sahih Muslim' in [' '.join(''.join(e.itertext()).split()) for e in list(body)[:index]]
    assert ' '.join(''.join(body[index+1].itertext()).split())=='Sunan Abi Dawud'
    body.remove(section)
    # Exact paragraph order/content, outside only the new Muslim section.
    assert paragraphs(body)==paragraphs(beforebody),'User-edited manuscript text was altered'
    assert [e.tag for e in body]==[e.tag for e in beforebody],'Existing document structure altered'
    new_images=Counter(hashlib.sha256(z.read(n)).hexdigest() for n in z.namelist() if n.startswith('Pictures/') and not n.endswith('/'))
    assert not old_images-new_images,'An author-supplied image was altered or lost'
    new_charts=charts(z,doc)
    # Section temporarily removed above; parse whole document again for new charts.
    whole=E.fromstring(z.read('content.xml'));all_charts=charts(z,whole)
    assert old_charts==new_charts and len(old_charts)==9
    assert len(all_charts)==11
    expected_means=[r['common_cohort'][p]['mean'] for p in pairs]
    plotted=[c for c in r['chapters'] if c['common_cohort']['dar_sunnah']['count']]
    expected_lines=[c['common_cohort'][p]['mean'] for c in plotted for p in ('sunnah_iium','dar_sunnah','dar_iium')]
    for name,expected,kind in [('means',expected_means,'chart:bar'),('lines',expected_lines,'chart:line')]:
        actual=all_charts['MuslimIIUMChart_'+name]
        assert actual['type']==kind and len(actual['values'])==len(expected)
        assert all(math.isclose(a,b,abs_tol=1e-10) for a,b in zip(actual['values'],expected))
    texts=' '.join(paragraphs(section));assert '[[MUSLIM_IIUM_' not in texts
    for p,v in r['common_cohort'].items():assert f"{v['mean']:.2f}%" in texts
    ids=[r['all_sunnah_iium']['lowest_unit'],r['common_cohort']['sunnah_iium']['lowest_unit'],r['all_sunnah_iium']['highest_unit']]
    for i,unit in enumerate(ids):
        row=next(x for x in r['rows'] if x['unit_id']==unit)
        for source,value in row['texts'].items():
            quote=section.find(f"text:section[@text:name='MuslimIIUMFull_{i}_{source}']",NS)
            assert quote is not None and ' '.join(paragraphs(quote))==' '.join(value.split())
    tables={at(t,'table','name'):t for t in section.findall('table:table',NS)}
    for offset in range(0,92,23):
        trs=tables['MuslimIIUMChapters'+str(offset)].findall('table:table-row',NS)
        assert len(trs)==23
        for tr,ch in zip(trs,r['chapters'][offset:offset+23]):
            cells=[' '.join(paragraphs(c)) for c in tr.findall('table:table-cell',NS)]
            pct=lambda v:'—' if v is None else f'{v:.2f}%'
            expected=[str(ch['number']),str(ch['common_cohort']['dar_sunnah']['count'])]
            expected += [pct(ch['common_cohort'][p]['mean']) for p in pairs]+[pct(ch['all_sunnah_iium']['mean'])]
            assert cells==expected
W={'c':'http://schemas.openxmlformats.org/drawingml/2006/chart','w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
with ZipFile(ROOT/'analyse of Sunnah.com.docx') as z:
    names=[n for n in z.namelist() if n.startswith('word/charts/chart') and n.endswith('.xml')]
    assert len(names)==11
    actuals=[]
    for n in names:
        d=E.fromstring(z.read(n))
        actuals.append(sorted(float(v.text) for v in d.findall('.//c:ser/c:val/c:numRef/c:numCache/c:pt/c:v',W)))
    for chart in all_charts.values():
        values=sorted(chart['values'])
        found=next((i for i,a in enumerate(actuals) if len(a)==len(values) and all(math.isclose(x,y,abs_tol=1e-9) for x,y in zip(a,values))),None)
        assert found is not None,'Native DOCX chart data changed'
        actuals.pop(found)
print('PASS: user manuscript text and images preserved; existing 9 chart datasets unchanged; 2 new native charts; chapter tables and full examples; 11 editable DOCX charts.')
