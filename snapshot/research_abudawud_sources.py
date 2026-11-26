"""Reproduce the source hypothesis check from frozen sources; --collect fills public caches.

No new Sunnah hadith requests: reuses the two books already collected.
IIUM alignment uses returned edition references, never the highest English score.
"""
import argparse
import contextlib
import csv
import json
import re
from collections import Counter
from pathlib import Path
from statistics import mean
import requests
from bs4 import BeautifulSoup
import compare_hadith as core

ROOT = Path(__file__).resolve().parent
SOURCES = {
    'iium-sunnah': 'https://www.iium.edu.my/deed/hadith/abudawood/035_sat.html',
    'sunnah-about': 'https://sunnah.com/about',
    'github-issue-5': 'https://api.github.com/repos/sunnah-com/website/issues/5',
    'github-issue-5-comments': 'https://api.github.com/repos/sunnah-com/website/issues/5/comments?per_page=100',
}

def public_sources(collect):
    pages = {}
    for name, url in SOURCES.items():
        path = ROOT / '.hadith_cache' / ('research-' + name + '.json')
        if not path.exists():
            if not collect:
                raise RuntimeError(f'Missing {path}; run --collect once.')
            response = requests.get(url, timeout=45, headers={'User-Agent':'HadithComparison/1.0 (academic source comparison)'})
            if response.status_code != 200 and name == 'iium-sunnah':
                path.write_text(json.dumps({'requested_url':url,'url':response.url,
                    'retrieved_at':core.utc_now(),'body':'','error':f'HTTP {response.status_code}'}))
                pages[name]=json.loads(path.read_text())
                continue
            response.raise_for_status()
            path.write_text(json.dumps({'requested_url': url, 'url': response.url,
                'retrieved_at': core.utc_now(), 'body': response.text}, ensure_ascii=False, indent=2))
        pages[name] = json.loads(path.read_text())
    return pages

def summarize(rows):
    scores = [r['dar_sunnah'] for r in rows]
    return {'count': len(rows), 'mean': mean(scores) if scores else None,
            'min': min(scores, default=None), 'max': max(scores, default=None),
            'at_least_90': sum(s >= 90 for s in scores)}

def run(collect=False):
    pages = public_sources(collect)
    main = json.loads((ROOT/'book_comparison_results.json').read_text())
    knowledge = json.loads((ROOT/'knowledge_results.json').read_text())
    book = next(b for b in main['books'] if b['slug'] == 'abudawud')
    soup = BeautifulSoup(pages['iium-sunnah']['body'], 'html.parser')
    iium = {}
    for anchor in soup.find_all('a', attrs={'name': re.compile(r'^035_\d+$')}):
        number = int(anchor['name'].split('_')[1])
        block = anchor.find_next('blockquote')
        assert block is not None and block.find_previous('a') is anchor
        assert number not in iium
        iium[number] = block.get_text(' ', strip=True)
    rows = []
    references = []
    for r in book['records'] if iium else []:
        m = re.search(r'English translation\s*:\s*Book\s+41,\s*Hadith\s+(\d+)([a-z]?)',r['sunnah']['references'])
        assert m and not m[2], r['requested_url']
        references.append(int(m[1]))
    duplicates = {n for n,c in Counter(references).items() if c > 1}
    for r, old in zip(book['records'], references):
        n = r['dar_hadith']['canonical_number']
        assert re.search(r'Sunan Abi Dawud\s+'+str(n)+r'\s+In-book',r['sunnah']['references'])
        row = {'book': 'Sunnah', 'canonical_number': n, 'english_number': old,
               'dar_text': r['dar_text'], 'sunnah_text': r['sunnah']['text'],
               'sunnah_url': r['requested_url'], 'iium_status':
               'ambiguous duplicate reference' if old in duplicates else 'present' if old in iium else 'absent from supplied page'}
        row['dar_sunnah'] = core.similarity_percentage(row['dar_text'],row['sunnah_text'])
        assert row['dar_sunnah'] == r['similarity']
        if row['iium_status'] == 'present':
            row['iium_text'] = iium[old]
            row['iium_url'] = SOURCES['iium-sunnah']+'#035_'+str(old)
            row['sunnah_iium'] = core.similarity_percentage(row['sunnah_text'],row['iium_text'])
            row['dar_iium'] = core.similarity_percentage(row['dar_text'],row['iium_text'])
        rows.append(row)
    used = {r['english_number'] for r in rows if r['iium_status']=='present'}
    for r in knowledge['rows']:
        row = {'book': 'Knowledge', 'canonical_number': r['canonical_number'],
               'english_number': r['english_edition_number'], 'dar_text': r['texts']['dar'],
               'sunnah_text': r['texts']['sunnah'], 'sunnah_url': r['sunnah_url'],
               'iium_status': 'present' if 'iium_record' in r else 'absent from supplied page',
               'alignment_note': '; '.join(r['errors'])}
        for pair, (first, second) in {'dar_sunnah':('dar','sunnah'),
                'sunnah_iium':('sunnah','iium'),'dar_iium':('dar','iium')}.items():
            if first in r['texts'] and second in r['texts']:
                row[pair]=core.similarity_percentage(r['texts'][first],r['texts'][second])
                assert row[pair]==r['scores'][pair]
        if 'iium_record' in r:
            row.update(iium_text=r['texts']['iium'],iium_url=r['iium_record']['url'])
        rows.append(row)
    summaries = {}
    for title in sorted({r['book'] for r in rows}):
        selected = [r for r in rows if r['book']==title]
        present = [r for r in selected if r['iium_status']=='present']
        absent = [r for r in selected if r['iium_status']=='absent from supplied page']
        summaries[title] = {'all': summarize(selected),'present':summarize(present),
            'absent':summarize(absent), 'ambiguous':len(selected)-len(present)-len(absent),
            'present_sunnah_iium_mean':mean(r['sunnah_iium'] for r in present),
            'present_closer_to_iium':sum(r['sunnah_iium']>r['dar_sunnah'] for r in present),
            'absent_ranked': [r['canonical_number'] for r in sorted(absent,key=lambda r:r['dar_sunnah'],reverse=True)]}
    issue = json.loads(pages['github-issue-5']['body'])
    comments = json.loads(pages['github-issue-5-comments']['body'])
    assert issue['user']['login']=='lightyears737' and 'Ahmad Hasan' in issue['body']
    replies = [{'author':c['user']['login'],'association':c['author_association'],
                'date':c['created_at'],'url':c['html_url'],'body':c['body']} for c in comments]
    about = BeautifulSoup(pages['sunnah-about']['body'],'html.parser').get_text(' ',strip=True)
    assert 'two iterations of cleaning' in about
    inputs = ['compare_hadith.py','research_abudawud_sources.py','book_comparison_results.json','knowledge_results.json']
    paths = ['.hadith_cache/research-'+name+'.json' for name in SOURCES]
    result = {'created_at':core.utc_now(), 'method':'Unchanged full-field scorer from compare_hadith.py. '
        'IIUM edition-reference alignment; duplicate references excluded. Missing from one web page does not mean absent from the printed Ahmad Hasan translation. '
        '90% is a descriptive threshold, not a provenance test. No new Sunnah hadith scraping.',
        'summaries':summaries,'rows':rows,'unmatched_iium_sunnah':sorted(set(iium)-used),
        'iium_sunnah_count':len(iium), 'sunnah_extension_error':pages['iium-sunnah'].get('error'),
        'duplicate_sunnah_edition_references':sorted(duplicates),
        'documentary_evidence':{'issue_url':issue['html_url'],'issue_author':issue['user']['login'],
            'issue_date':issue['created_at'],'issue_author_association':issue['author_association'],
            'replies':replies,'about_url':SOURCES['sunnah-about']},
        'input_hashes':{n:core.file_hash(ROOT/n) for n in inputs},
        'source_files':{n:core.file_hash(ROOT/n) for n in paths}}
    (ROOT/'source_research_results.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
    fields=['book','canonical_number','english_number','iium_status','dar_sunnah','sunnah_iium','dar_iium','sunnah_url','iium_url']
    with (ROOT/'source_research_results.csv').open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore');w.writeheader();w.writerows(rows)
    for r in rows:
        print(f"{r['book']} | Hadith {r['canonical_number']} | IIUM {r['iium_status']}")
        for pair in ('dar_sunnah','sunnah_iium','dar_iium'):
            if pair in r: print(f"{pair} Similarity: {r[pair]:.2f}%")
    print(json.dumps(summaries,indent=2))
    print('Unmatched IIUM Sunnah entries:',result['unmatched_iium_sunnah'])
    return result

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--collect',action='store_true')
    args=parser.parse_args()
    with (ROOT/'source_research_run.log').open('w') as log,contextlib.redirect_stdout(log):
        result=run(args.collect)
    print(json.dumps(result['summaries'],indent=2))
