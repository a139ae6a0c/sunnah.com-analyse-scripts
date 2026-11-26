"""Verify the new source investigation, book grouping, and native DOCX chart export."""
from collections import Counter
import hashlib
import json
import math
import sys
from pathlib import Path
from statistics import mean
from zipfile import ZipFile
from xml.etree import ElementTree as E
import compare_hadith as core

ROOT=Path(__file__).resolve().parent
result=json.loads((ROOT/'source_research_results.json').read_text())
for name,digest in (result['source_files']|result['input_hashes']).items():
    assert core.file_hash(ROOT/name)==digest,name
k=json.loads((ROOT/'knowledge_results.json').read_text())
rows=[r for r in result['rows'] if r['book']=='Knowledge']
assert len(rows)==28
for r,source in zip(rows,k['rows']):
    assert r['canonical_number']==source['canonical_number']
    for p,(a,b) in {'dar_sunnah':('dar','sunnah'),'sunnah_iium':('sunnah','iium'),'dar_iium':('dar','iium')}.items():
        if p in r:
            assert r[a+'_text']==source['texts'][a] and r[b+'_text']==source['texts'][b]
            assert r[p]==core.similarity_percentage(r[a+'_text'],r[b+'_text'])
s=result['summaries']['Knowledge']
for cohort,status in [('all',None),('present','present'),('absent','absent from supplied page')]:
    selected=[r for r in rows if status is None or r['iium_status']==status]
    assert s[cohort]['count']==len(selected)
    assert s[cohort]['mean']==mean(r['dar_sunnah'] for r in selected)
assert {r['canonical_number'] for r in rows if r['iium_status']!='present'}=={3648,3668}
assert s['absent_ranked']==[3648,3668]
if '--data-only' in sys.argv:
    print('PASS: Abu Dawud source-research hashes, omission scores and coverage (data only).')
    sys.exit(0)

NS={p:f'urn:oasis:names:tc:opendocument:xmlns:{p}:1.0' for p in ('office','text','table','chart')}
NS.update(draw='urn:oasis:names:tc:opendocument:xmlns:drawing:1.0',xlink='http://www.w3.org/1999/xlink')
def attr(e,p,n):return e.get('{'+NS[p]+'}'+n)
def paragraphs(e):
    return [' '.join(''.join(p.itertext()).split()) for p in e.iter()
        if p.tag in ('{'+NS['text']+'}p','{'+NS['text']+'}h')]
state=json.loads((ROOT/'regroup_document_state.json').read_text())
assert core.file_hash(ROOT/state['base_path'])==state['base_sha256']
with ZipFile(ROOT/state['base_path']) as z:
    before=E.fromstring(z.read('content.xml')).find('office:body/office:text',NS)
with ZipFile(ROOT/'analyse of Sunnah.com.odt') as z:
    doc=E.fromstring(z.read('content.xml'));body=doc.find('office:body/office:text',NS)
    assert not (Counter(paragraphs(before))-Counter(paragraphs(body))-Counter(state['omitted_text']))
    assert [paragraphs(e) for e in list(before)[:21]]==[paragraphs(e) for e in list(body)[:21]], 'Author introduction altered'
    ps=paragraphs(body)
    collection_names=['Sahih al-Bukhari','Sahih Muslim','Sunan Abi Dawud','Jami at-Tirmidhi','Sunan an-Nasa’i','Sunan Ibn Majah']
    books=json.loads((ROOT/'book_comparison_results.json').read_text())['books']
    # The main headings are direct children; table overview labels cannot interfere.
    direct=[(' '.join(''.join(e.itertext()).split()),e) for e in body]
    starts=[]
    for b in books:
        found=[i for i,(t,e) in enumerate(direct) if t==b['collection']]
        assert len(found)==1,(b['collection'],found)
        starts.append(found[0])
    assert starts==sorted(starts)
    for i,b in enumerate(books):
        end=starts[i+1] if i+1<len(starts) else len(direct)
        section=' '.join(t for t,e in direct[starts[i]:end])
        assert b['book']['id'] in section
        assert ' '.join(b['book']['title_en'].split()) in section
        assert f'FullText_{i}_Lowest_Dar' in ' '.join(attr(e,'text','name') or '' for _,e in direct[starts[i]:end])
    knowledge_index=next(i for i,(_,e) in enumerate(direct) if attr(e,'text','name')=='KnowledgeSupplement')
    assert starts[2]<knowledge_index<starts[3]
    odt_values=[]
    for frame in doc.findall('.//draw:frame',NS):
        obj=frame.find('draw:object',NS)
        if obj is None:continue
        path=attr(obj,'xlink','href').removeprefix('./')+'/content.xml'
        c=E.fromstring(z.read(path))
        odt_values.append(sorted(float(attr(x,'office','value')) for x in c.findall('.//table:table-cell',NS)
            if attr(x,'office','value-type')=='float'))

W={'w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main',
   'c':'http://schemas.openxmlformats.org/drawingml/2006/chart',
   'a':'http://schemas.openxmlformats.org/drawingml/2006/main'}
with ZipFile(ROOT/'analyse of Sunnah.com.docx') as z:
    charts=[n for n in z.namelist() if n.startswith('word/charts/chart') and n.endswith('.xml')]
    assert len(charts)==10,charts
    docx_values=[]
    for n in charts:
        chart=E.fromstring(z.read(n))
        series=chart.findall('.//c:lineChart/c:ser',W)
        if len(series)==3:
            assert series[2].find('c:spPr/a:ln/a:prstDash',W).get('val')=='sysDot'
        values=sorted(float(v.text) for v in chart.findall('.//c:ser/c:val/c:numRef/c:numCache/c:pt/c:v',W))
        assert values,n
        docx_values.append(values)
    for expected in odt_values:
        match=next((i for i,v in enumerate(docx_values) if len(v)==len(expected) and
            all(math.isclose(a,b,abs_tol=1e-9) for a,b in zip(v,expected))),None)
        assert match is not None,'DOCX chart values changed'
        docx_values.pop(match)
    content=E.fromstring(z.read('word/document.xml'))
    docx_text=' '.join(t.text or '' for t in content.findall('.//w:t',W))
    assert 'Knowledge · translation-source evidence' in docx_text
    assert '91.67%' in docx_text and '62.12%' in docx_text
print('PASS: source hashes and omission scores; original author text; all book metadata grouped; 10 native DOCX charts with unchanged numeric data.')
