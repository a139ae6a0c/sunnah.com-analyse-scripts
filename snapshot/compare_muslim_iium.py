"""Compare Muslim Faith's English fields across Dar, Sunnah and IIUM.

Default is offline. --collect fetches only IIUM's two linked Faith pages;
Dar and Sunnah are reused from the existing frozen study.
"""
import argparse
import contextlib
import csv
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from statistics import mean
import requests
from bs4 import BeautifulSoup
import compare_hadith as core

ROOT=Path(__file__).resolve().parent
URLS=['https://www.iium.edu.my/deed/hadith/muslim/001_smt.html',
      'https://www.iium.edu.my/deed/hadith/muslim/001a_smt.html']
PAIRS={'dar_sunnah':('dar','sunnah'),'dar_iium':('dar','iium'),'sunnah_iium':('sunnah','iium')}

def fetch_sources(collect=False):
    pages=[]
    for url in URLS:
        path=ROOT/'.hadith_cache'/('iium-muslim-'+url.rsplit('/',1)[1]+'.json')
        if not path.exists():
            if not collect:raise ValueError(f'Missing {path.name}; run --collect once.')
            response=requests.get(url,timeout=45)
            response.raise_for_status()
            path.write_text(json.dumps({'requested_url':url,'url':response.url,
                'retrieved_at':core.utc_now(),'html':response.text},ensure_ascii=False,indent=2))
        pages.append((path,json.loads(path.read_text())))
    return pages

def parse_iium(pages):
    records={}
    for path,page in pages:
        soup=BeautifulSoup(page['html'],'html.parser')
        for anchor in soup.find_all('a',attrs={'name':re.compile(r'^001[a]?_\d+$')}):
            number=int(anchor['name'].split('_')[1])
            block=anchor.find_next('blockquote')
            if block is None:raise ValueError(f'Missing IIUM text {number}')
            # Confirm the next narration anchor is not before this text block.
            prev=block.find_previous('a',attrs={'name':re.compile(r'^001[a]?_\d+$')})
            if prev is not anchor:raise ValueError(f'Uncertain IIUM boundary {number}')
            chapter=anchor.find_previous('a',attrs={'name':re.compile(r'^\d+_b1$')})
            assert chapter is not None,(path.name,number)
            text=block.get_text(' ',strip=True)
            assert number not in records and text
            records[number]={'number':number,'text':text,'chapter':' '.join(chapter.get_text(' ',strip=True).split()),
                'chapter_number':int(chapter['name'].split('_')[0]),
                'url':page['requested_url']+'#'+anchor['name'],'source_file':str(path.relative_to(ROOT))}
    assert set(records)==set(range(1,432)),'IIUM inventory differs from reviewed 1–431'
    return records

def aggregate(rows,pair):
    selected=[r for r in rows if pair in r['scores']]
    values=[r['scores'][pair] for r in selected]
    ordered=sorted(selected,key=lambda r:(r['scores'][pair],r['unit_id']))
    return {'count':len(values),'mean':mean(values) if values else None,
            'min':min(values,default=None),'max':max(values,default=None),
            'exact_normalized':sum(x==100 for x in values),
            'lowest_unit':ordered[0]['unit_id'] if ordered else None,
            'highest_unit':min((r['unit_id'] for r in selected if r['scores'][pair]==max(values)),default=None)}

def run(pages):
    started=core.utc_now()
    print('Run started:',started)
    print('Script SHA-256:',core.file_hash(Path(__file__)))
    print('Python:',sys.version.split()[0])
    iium=parse_iium(pages)
    config=json.loads((ROOT/'muslim_iium_alignment.json').read_text())
    mapping=json.loads((ROOT/'reference_map.json').read_text())
    main=json.loads((ROOT/'book_comparison_results.json').read_text())
    book=next(b for b in main['books'] if b['slug']=='muslim')
    verified={r['requested_url']:r for r in book['records'] if r['status']=='compared'}
    sunnah={};by_old=defaultdict(list);sources={}
    for name,digest in mapping['muslim_alignment']['source_files'].items():
        assert core.file_hash(ROOT/name)==digest,name
        if '/sunnah-' not in name:continue
        page=json.loads((ROOT/name).read_text())
        m=re.search(r'USC-MSA web \(English\) reference\s*:\s*Book 1, Hadith (\d+)',page.get('references',''))
        assert m and re.search(r'In-book reference\s*:\s*Book 1,',page['references'])
        ref=page['requested_url'].split(':')[-1]
        assert ref not in sunnah
        sunnah[ref]=page;by_old[int(m[1])].append(ref);sources[name]=digest
    assert len(sunnah)==439
    rows=[];used=set();used_iium=set()
    grouped_tails={n for g in config['iium_groups'].values() for n in g[1:]}
    for n in sorted(iium):
        if n in grouped_tails:continue
        refs=config['sunnah_groups'].get(str(n),by_old.get(n,[]))
        if str(n) not in config['sunnah_groups']:assert len(refs)==1,(n,refs)
        assert not set(refs)&used
        used.update(refs)
        nums=config['iium_groups'].get(str(n),[n]);used_iium.update(nums)
        row={'unit_id':f'iium:{n:04d}','iium_numbers':nums,'sunnah_refs':refs,
             'sunnah_urls':[sunnah[x]['requested_url'] for x in refs],
             'sunnah_records':[sunnah[x] for x in refs],
             'iium_records':[iium[x] for x in nums],
             'texts':{'sunnah':'\n\n'.join(sunnah[x]['text'] for x in refs),
                      'iium':'\n\n'.join(iium[x]['text'] for x in nums)},
             'iium_chapter':iium[n]['chapter'],'iium_chapter_number':iium[n]['chapter_number'],
             'dar_ids':[],'dar_records':[],
             'scores':{},'notes':[],'group_note':config['group_notes'].get(str(n),'')}
        components=[verified.get(url) for url in row['sunnah_urls']]
        if all(components):
            dar_texts=[]
            for r in components:
                for h in r['dar_hadiths']:
                    assert h['id'] not in row['dar_ids']
                    row['dar_ids'].append(h['id']);row['dar_records'].append(h)
                    if h['text_en'] not in dar_texts:dar_texts.append(h['text_en'])
            row['texts']['dar']='\n\n'.join(dar_texts)
            row['dar_chapter_ids']=list(dict.fromkeys(r['chapter_id'] for r in components))
        else:
            row['notes'].append('No complete verified Dar mapping for every Sunnah component; Dar comparisons unscored.')
            row['missing_dar_mapping_urls']=[url for url,r in zip(row['sunnah_urls'],components) if r is None]
        for pair,(a,b) in PAIRS.items():
            if a in row['texts'] and b in row['texts']:
                row['scores'][pair]=core.similarity_percentage(row['texts'][a],row['texts'][b])
        rows.append(row)
    assert used_iium==set(iium)
    assert set(sunnah)-used==set(config['excluded_sunnah'])
    omitted=[]
    for ref,reason in config['excluded_sunnah'].items():
        source=sunnah[ref]
        item={'sunnah_ref':ref,'sunnah_record':source,'reason':reason,'dar_ids':[],'dar_sunnah':None}
        if source['requested_url'] in verified:
            r=verified[source['requested_url']]
            item.update(dar_ids=[h['id'] for h in r['dar_hadiths']],dar_text=r['dar_text'],
                dar_sunnah=core.similarity_percentage(r['dar_text'],source['text']))
            assert item['dar_sunnah']==r['similarity']
        omitted.append(item)
    common=[r for r in rows if len(r['scores'])==3]
    chapter_titles=list(dict.fromkeys(r['iium_chapter'] for r in rows))
    chapters=[]
    for title in chapter_titles:
        selected=[r for r in rows if r['iium_chapter']==title]
        matched=[r for r in selected if len(r['scores'])==3]
        chapters.append({'title':title,'number':selected[0]['iium_chapter_number'],
            'iium_numbers':[n for r in selected for n in r['iium_numbers']],
            'common_cohort':{p:aggregate(matched,p) for p in PAIRS},
            'all_sunnah_iium':aggregate(selected,'sunnah_iium')})
    assert [c['number'] for c in chapters]==list(range(1,93))
    input_names=['compare_muslim_iium.py','compare_hadith.py','muslim_iium_alignment.json',
                 'book_comparison_results.json','reference_map.json']
    sources.update(main['source_files'])
    sources.update({str(path.relative_to(ROOT)):core.file_hash(path) for path,page in pages})
    result={'study_id':config['study_id'],'execution':{'started_at':started,'finished_at':core.utc_now(),
        'python':sys.version,'input_hashes':{n:core.file_hash(ROOT/n) for n in input_names}},
        'book':book['book'],'iium_urls':URLS,'alignment':config,
        'coverage':{'dar_inventory':book['expected'],'original_dar_represented':book['represented'],
          'original_dar_units':book['compared'],'sunnah_inventory':len(sunnah),'iium_inventory':len(iium),
          'sunnah_iium_units':len(rows),'sunnah_pages_in_pairs':len(used),
          'three_way_units':len(common),'dar_records_in_three_way':len({n for r in common for n in r['dar_ids']}),
          'iium_entries_in_three_way':len({n for r in common for n in r['iium_numbers']}),
          'sunnah_pages_in_three_way':sum(len(r['sunnah_refs']) for r in common),
          'sunnah_without_separate_iium_entry':len(omitted)},
        'original_dar_sunnah_mean':book['mean_similarity'],
        'common_cohort':{p:aggregate(common,p) for p in PAIRS},
        'all_sunnah_iium':aggregate(rows,'sunnah_iium'),
        'closer_to_iium_count':sum(r['scores']['sunnah_iium']>r['scores']['dar_sunnah'] for r in common),
        'rows':rows,'chapters':chapters,'omitted_sunnah':omitted,'source_files':sources,
        'metric':'English full fields; NFKC, casefold, collapsed whitespace; SequenceMatcher(autojunk=False). '
           'Pair argument order follows source names. Equal weight per aligned unit; grouped fields joined in source order. '
           'Chapter means below use IIUM chapter boundaries. IIUM epilogue is outside numbered narrations and excluded. '
           'Arabic is used only for inherited Dar–Sunnah alignment, not similarity scoring.'}
    for r in rows:
        print(f"IIUM {r['iium_numbers']} | Sunnah {','.join(r['sunnah_refs'])} | Dar {','.join(r['dar_ids']) or 'unresolved'}")
        for pair,value in r['scores'].items():print(f'{pair} Similarity: {value:.2f}%')
    for chapter in chapters:
        print(chapter['title'])
        for pair,values in chapter['common_cohort'].items():
            print(pair, f"Similarity: {values['mean']:.2f}%" if values['mean'] is not None else 'Unscored',f"({values['count']} units)")
    print('Coverage:',json.dumps(result['coverage']))
    print('Common-cohort book means:',json.dumps(result['common_cohort']))
    print('All aligned Sunnah–IIUM:',json.dumps(result['all_sunnah_iium']))
    print('Run finished:',result['execution']['finished_at'])
    (ROOT/'muslim_iium_results.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
    with (ROOT/'muslim_iium_results.csv').open('w',newline='') as f:
        fields=['unit_id','iium_numbers','sunnah_refs','dar_ids','iium_chapter',*PAIRS,'dar_text','sunnah_text','iium_text','notes']
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
        for r in rows:
            w.writerow({'unit_id':r['unit_id'],'iium_numbers':';'.join(map(str,r['iium_numbers'])),
                'sunnah_refs':';'.join(r['sunnah_refs']),'dar_ids':';'.join(r['dar_ids']),
                'iium_chapter':r['iium_chapter'],**r['scores'],
                **{name+'_text':r['texts'].get(name,'') for name in ('dar','sunnah','iium')},
                'notes':'; '.join(r['notes'])})
    return result

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--collect',action='store_true')
    parser.add_argument('--inspect',action='store_true',help='Collect/inspect source structure before alignment review.')
    args=parser.parse_args()
    pages=fetch_sources(args.collect)
    records=parse_iium(pages)
    print('IIUM inventory:',len(records),min(records),max(records))
    if args.inspect:
        for p,page in pages:
            soup=BeautifulSoup(page['html'],'html.parser')
            print(p.name,[(a.get('name')) for a in soup.find_all('a',attrs={'name':True})][:4])
        return
    with (ROOT/'muslim_iium_run.log').open('w') as log,contextlib.redirect_stdout(log):result=run(pages)
    files=['compare_muslim_iium.py','compare_hadith.py','muslim_iium_alignment.json',
           'muslim_iium_results.json','muslim_iium_results.csv','muslim_iium_run.log']
    manifest={'created_at':core.utc_now(),'files':{n:core.file_hash(ROOT/n) for n in files},
              'source_files':result['source_files']}
    (ROOT/'muslim_iium_manifest.json').write_text(json.dumps(manifest,indent=2))
    print(json.dumps({k:result[k] for k in ('coverage','common_cohort','all_sunnah_iium')},indent=2))

if __name__=='__main__':main()
