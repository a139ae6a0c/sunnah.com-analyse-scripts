"""Independent numerical/source checks for Bukhari Tawhid (no network)."""
import csv
import hashlib
import json
import math
import re
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path
from statistics import mean
from bs4 import BeautifulSoup
ROOT=Path(__file__).resolve().parent
r=json.loads((ROOT/'bukhari_iium_results.json').read_text())
m=json.loads((ROOT/'bukhari_iium_manifest.json').read_text())
for n,h in (m['files']|m['source_files']|r['execution']['input_hashes']).items():assert hashlib.sha256((ROOT/n).read_bytes()).hexdigest()==h,n
norm=lambda s:' '.join(unicodedata.normalize('NFKC',s).casefold().split())
def score(a,b):return 100*SequenceMatcher(None,norm(a),norm(b),autojunk=False).ratio()
pairs={'dar_sunnah':('dar','sunnah'),'dar_iium':('dar','iium'),'sunnah_iium':('sunnah','iium')}
page=json.loads((ROOT/'.hadith_cache/iium-bukhari-093_sbt.html.json').read_text())
soup=BeautifulSoup(page['html'],'html.parser');raw={}
for anchor in soup.find_all('a',attrs={'name':True}):
    assert re.fullmatch(r'009\.093\.\d+[a-z]?',anchor['name'])
    ref=anchor['name'].rsplit('.',1)[1];assert ref not in raw
    block=anchor.find_next('blockquote');assert block.find_previous('a',attrs={'name':True}) is anchor
    raw[ref]=block.get_text(' ',strip=True)
assert len(raw)==187
book=next(x for x in json.loads((ROOT/'book_comparison_results.json').read_text())['books'] if x['slug']=='bukhari')
original={x['requested_url']:x for x in book['records']}
with (ROOT/'bukhari_iium_results.csv').open(newline='') as f:csvrows=list(csv.DictReader(f))
assert len(r['rows'])==len(csvrows)==185
used=[];dar=[];sunnah=[]
for x,cr in zip(r['rows'],csvrows):
    assert cr['unit_id']==x['unit_id']
    used+=x['iium_numbers'];dar+=x['dar_ids'];sunnah+=x['sunnah_urls']
    assert x['texts']['iium']=='\n\n'.join(raw[n] for n in x['iium_numbers'])
    url=x['sunnah_urls'][0];old=original[url]
    cached=json.loads((ROOT/'.hadith_cache'/('sunnah-'+hashlib.sha256(url.encode()).hexdigest()+'.json')).read_text())
    assert x['sunnah_records']==[cached] and x['texts']['sunnah']==cached['text']
    assert x['dar_records']==old['dar_hadiths'] and x['texts']['dar']==old['dar_text']
    assert x['texts']['dar']=='\n\n'.join(dict.fromkeys(h['text_en'] for h in x['dar_records']))
    assert x['dar_chapter_id']==old['chapter_id']
    for p,(a,b) in pairs.items():
        assert math.isclose(score(x['texts'][a],x['texts'][b]),x['scores'][p],abs_tol=1e-12)
        assert float(cr[p])==x['scores'][p]
    for source in ('dar','sunnah','iium'):assert cr[source+'_text']==x['texts'][source]
assert len(used)==len(set(used))==187 and set(used)==set(raw)
assert len(dar)==len(set(dar))==190
assert len(sunnah)==len(set(sunnah))==185
assert set(original)-set(sunnah)=={'https://sunnah.com/bukhari:'+n for n in ('7371','7541','7554')}
assert len(r['omitted_sunnah'])==3
# Validate declared exceptions and the default reference alignment independently.
for x in r['rows']:
    number=x['iium_numbers'][0];ref=x['sunnah_refs'][0]
    if number in r['alignment']['overrides']:assert ref==r['alignment']['overrides'][number]
    else:
        old=re.search(r'Vol\. 9, Book 93, Hadith (\d+)',x['sunnah_records'][0]['references']);assert old and old[1]==number
    assert x['iium_numbers']==r['alignment']['iium_groups'].get(number,[number])
def summary(rows,p,s):
    values=[x['scores'][p] for x in rows]
    assert s['count']==len(values)
    assert s['mean']==(mean(values) if values else None)
    assert s['min']==min(values,default=None) and s['max']==max(values,default=None)
    assert s['exact_normalized']==sum(v==100 for v in values)
    for field,fn in [('lowest_unit',min),('highest_unit',max)]:
        assert s[field]==min((x['unit_id'] for x in rows if x['scores'][p]==fn(values)),default=None)
for p in pairs:summary(r['rows'],p,r['common_cohort'][p])
assert len(r['chapters'])==58
for ch in r['chapters']:
    rows=[x for x in r['rows'] if x['dar_chapter_id']==ch['id']]
    for p in pairs:summary(rows,p,ch['common_cohort'][p])
assert r['closer_to_iium_count']==sum(x['scores']['sunnah_iium']>x['scores']['dar_sunnah'] for x in r['rows'])==164
print('PASS: Bukhari 187 IIUM entries, 185 aligned units, 190 Dar records; 555 independently recalculated scores; 58 chapter summaries; raw sources, alignment, CSV and hashes.')
