"""Reproduce Bukhari Tawhid English comparison; offline unless --collect is given."""
import argparse
import contextlib
import csv
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from statistics import mean
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup
import compare_hadith as core
from compare_muslim_iium import aggregate, PAIRS
ROOT=Path(__file__).resolve().parent
INDEX='https://www.iium.edu.my/deed/hadith/bukhari/index.html'
BOOK='https://www.iium.edu.my/deed/hadith/bukhari/093_sbt.html'

def sources(collect):
    result=[]
    for url in (INDEX,BOOK):
        p=ROOT/'.hadith_cache'/('iium-bukhari-'+url.rsplit('/',1)[1]+'.json')
        if not p.exists():
            if not collect:raise ValueError('Missing source: '+str(p))
            response=requests.get(url,timeout=60,headers={'User-Agent':'Mozilla/5.0 (compatible; HadithTextResearch/1.0)','Referer':INDEX});response.raise_for_status()
            p.write_text(json.dumps(dict(requested_url=url,url=response.url,retrieved_at=core.utc_now(),html=response.text),ensure_ascii=False,indent=2))
        result.append((p,json.loads(p.read_text())))
    return result

def parse(pages):
    index=BeautifulSoup(pages[0][1]['html'],'html.parser')
    links=[urljoin(INDEX,a['href']) for a in index.find_all('a',href=True) if 'TAWHEED' in a.get_text().upper()]
    assert links==[BOOK]
    soup=BeautifulSoup(pages[1][1]['html'],'html.parser')
    records={}
    for a in soup.find_all('a',attrs={'name':re.compile(r'^009\.093\.\d+[a-z]?$')}):
        ref=a['name'].rsplit('.',1)[1]
        block=a.find_next('blockquote');assert block is not None
        assert block.find_previous('a',attrs={'name':re.compile(r'^009\.093\.\d+[a-z]?$')}) is a
        assert ref not in records
        records[ref]={'reference':ref,'text':block.get_text(' ',strip=True),'url':BOOK+'#'+a['name']}
    return records

def inspect(pages):
    soup=BeautifulSoup(pages[1][1]['html'],'html.parser')
    print('IIUM anchors:',[a.get('name') for a in soup.find_all('a',attrs={'name':True})][:12])
    print('IIUM records:',len(parse(pages)))
    b=json.loads((ROOT/'book_comparison_results.json').read_text())['books'][0]
    by=defaultdict(list)
    for r in b['records']:
        m=re.search(r'USC-MSA web \(English\) reference\s*:\s*Vol\. (\d+), Book 93, Hadith (\d+[a-z]?)',r['sunnah']['references'])
        assert m,r['sunnah']['references']
        by[m[2]].append(r['requested_url'].split(':')[-1])
    print('Sunnah refs',len(by),'duplicates',{k:v for k,v in by.items() if len(v)>1})
    print('Only IIUM',set(parse(pages))-set(by),'Only Sunnah',set(by)-set(parse(pages)))

def run(pages):
    started=core.utc_now();iium=parse(pages)
    assert len(iium)==187
    config=json.loads((ROOT/'bukhari_iium_alignment.json').read_text())
    main=json.loads((ROOT/'book_comparison_results.json').read_text())
    book=next(b for b in main['books'] if b['slug']=='bukhari')
    by=defaultdict(list);sunnah={}
    for r in book['records']:
        assert r['status']=='compared'
        ref=r['requested_url'].split(':')[-1];sunnah[ref]=r
        m=re.search(r'USC-MSA web \(English\) reference\s*:\s*Vol\. (\d+), Book 93, Hadith (\d+[a-z]?)',r['sunnah']['references']);assert m
        by[m[2]].append(ref)
    tails={v for group in config['iium_groups'].values() for v in group[1:]}
    rows=[];used=set();used_iium=set()
    for n in iium:
        if n in tails:continue
        if n in config['overrides']:ref=config['overrides'][n]
        else:
            assert len(by[n])==1,(n,by[n]);ref=by[n][0]
        assert ref not in used;used.add(ref)
        r=sunnah[ref];nums=config['iium_groups'].get(n,[n]);used_iium.update(nums)
        row={'unit_id':'iium:'+n,'iium_numbers':nums,'sunnah_refs':[ref],
             'sunnah_urls':[r['requested_url']],'sunnah_records':[r['sunnah']],
             'iium_records':[iium[x] for x in nums],
             'dar_ids':[h['id'] for h in r['dar_hadiths']],'dar_records':r['dar_hadiths'],
             'dar_chapter_id':r['chapter_id'],'dar_chapter_title':r['chapter_title'],
             'texts':{'dar':r['dar_text'],'sunnah':r['sunnah']['text'],'iium':'\n\n'.join(iium[x]['text'] for x in nums)},
             'scores':{},'group_note':config['group_notes'].get(n,'')}
        for pair,(a,b) in PAIRS.items():row['scores'][pair]=core.similarity_percentage(row['texts'][a],row['texts'][b])
        assert row['scores']['dar_sunnah']==r['similarity']
        rows.append(row)
    assert set(sunnah)-used==set(config['excluded_sunnah'])
    assert used_iium==set(iium) and len(rows)==185
    omitted=[{'sunnah_ref':ref,'reason':reason,'record':sunnah[ref]} for ref,reason in config['excluded_sunnah'].items()]
    chapters=[]
    for ch in book['chapters']:
        chosen=[r for r in rows if r['dar_chapter_id']==ch['id']]
        chapters.append({'id':ch['id'],'title':ch['title_en'],'common_cohort':{p:aggregate(chosen,p) for p in PAIRS}})
    input_names=['compare_bukhari_iium.py','compare_muslim_iium.py','compare_hadith.py','bukhari_iium_alignment.json','book_comparison_results.json','reference_map.json']
    source_files=dict(main['source_files'])
    source_files.update({str(p.relative_to(ROOT)):core.file_hash(p) for p,_ in pages})
    result={'study_id':config['study_id'],'execution':{'started_at':started,'finished_at':core.utc_now(),'python':sys.version,
            'input_hashes':{n:core.file_hash(ROOT/n) for n in input_names}},
        'book':book['book'],'iium_urls':[INDEX,BOOK],'alignment':config,
        'coverage':{'dar_inventory':book['expected'],'original_dar_units':book['compared'],'sunnah_inventory':len(sunnah),
            'iium_inventory':len(iium),'three_way_units':len(rows),'dar_records_in_three_way':len({h for r in rows for h in r['dar_ids']}),
            'sunnah_without_separate_iium_entry':len(omitted)},
        'original_dar_sunnah_mean':book['mean_similarity'],
        'common_cohort':{p:aggregate(rows,p) for p in PAIRS},
        'closer_to_iium_count':sum(r['scores']['sunnah_iium']>r['scores']['dar_sunnah'] for r in rows),
        'rows':rows,'chapters':chapters,'omitted_sunnah':omitted,'source_files':source_files,
        'metric':'Complete English fields; NFKC + casefold + collapsed whitespace; SequenceMatcher(autojunk=False). '
        'Argument order follows pair names. Equal weight per aligned unit. Grouped IIUM fields joined in printed order. '
        'No Arabic similarity score. Chapter means use inherited Dar boundaries; IIUM supplies no chapter divisions.'}
    print('Script SHA-256:',core.file_hash(Path(__file__)));print('Python:',sys.version)
    print('Run started:',started)
    for r in rows:
        print(f"IIUM {','.join(r['iium_numbers'])} | Sunnah {','.join(r['sunnah_refs'])} | Dar {','.join(r['dar_ids'])}")
        for pair,value in r['scores'].items():print(f'{pair} Similarity: {value:.2f}%')
    for ch in chapters:
        print(ch['id'],ch['title'])
        for pair,value in ch['common_cohort'].items():print(pair,'Unscored' if value['mean'] is None else f"Similarity: {value['mean']:.2f}%",f"({value['count']} units)")
    print('Book averages:',json.dumps(result['common_cohort']));print('Coverage:',json.dumps(result['coverage']))
    print('Run finished:',result['execution']['finished_at'])
    (ROOT/'bukhari_iium_results.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
    with (ROOT/'bukhari_iium_results.csv').open('w',newline='') as f:
        fields=['unit_id','iium_numbers','sunnah_refs','dar_ids','dar_chapter_id',*PAIRS,'dar_text','sunnah_text','iium_text','group_note']
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
        for r in rows:
            w.writerow({**{k:';'.join(r[k]) for k in ('iium_numbers','sunnah_refs','dar_ids')},
                **{k:r[k] for k in ('unit_id','dar_chapter_id','group_note')},**r['scores'],
                **{k+'_text':v for k,v in r['texts'].items()}})
    return result

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--collect',action='store_true');parser.add_argument('--inspect',action='store_true')
    args=parser.parse_args();pages=sources(args.collect)
    if args.inspect:inspect(pages);return
    with (ROOT/'bukhari_iium_run.log').open('w') as log,contextlib.redirect_stdout(log):result=run(pages)
    names=['compare_bukhari_iium.py','bukhari_iium_alignment.json','bukhari_iium_results.json','bukhari_iium_results.csv','bukhari_iium_run.log']
    (ROOT/'bukhari_iium_manifest.json').write_text(json.dumps({'created_at':core.utc_now(),'files':{n:core.file_hash(ROOT/n) for n in names},'source_files':result['source_files']},indent=2))
    print(json.dumps({k:result[k] for k in ('coverage','common_cohort','closer_to_iium_count')},indent=2))
if __name__=='__main__':main()
