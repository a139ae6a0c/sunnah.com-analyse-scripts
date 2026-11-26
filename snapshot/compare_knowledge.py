"""Three-way Book of Knowledge comparison; reuses compare_hadith.py's scorer."""
import argparse
import contextlib
import csv
import getpass
import json
import os
import re
import sys
from pathlib import Path
from statistics import mean
from urllib.parse import quote
import requests
from bs4 import BeautifulSoup
import compare_hadith as core

ROOT = Path(__file__).resolve().parent
IIUM_URL = 'https://www.iium.edu.my/deed/hadith/abudawood/019_sat.html'
IIUM_CACHE = ROOT / '.hadith_cache/iium-abudawood-019.json'
BOOK_ID = 'abu_dawud_v04:book:005'
PAIRS = {'dar_sunnah': ('dar', 'sunnah'), 'dar_iium': ('dar', 'iium'),
         'sunnah_iium': ('sunnah', 'iium')}

def fetch_page(url, cache, offline=True):
    if cache.exists():
        return json.loads(cache.read_text())
    if offline:
        raise ValueError('IIUM page is not cached; run with --collect.')
    response = requests.get(url, timeout=30)
    response.raise_for_status()
    result = {'requested_url': url, 'url': response.url,
              'retrieved_at': core.utc_now(), 'html': response.text}
    cache.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    return result


def parse_iium(page):
    soup = BeautifulSoup(page['html'], 'html.parser')
    records = {}
    for anchor in soup.find_all('a', attrs={'name': re.compile(r'^019_\d+$')}):
        number = int(anchor['name'].split('_')[1])
        block = anchor.find_next('blockquote')
        if block is None or block.find_previous('a') is not anchor:
            raise ValueError(f'Uncertain IIUM text boundary at {number}')
        text = block.get_text(' ', strip=True)
        if number in records or not text:
            raise ValueError(f'Duplicate or empty IIUM record {number}')
        chapter = anchor.find_previous('h3')
        records[number] = {'number': number, 'text': text,
                           'chapter': chapter.get_text(' ', strip=True) if chapter else '',
                           'url': IIUM_URL + '#' + anchor['name']}
    if set(records) != set(range(3634, 3660)):
        raise ValueError('IIUM Knowledge inventory differs from the inspected 3634–3659 range.')
    return records


def aggregate(rows, pair):
    scored = [r for r in rows if pair in r['scores']]
    return {'count': len(scored),
            'mean': mean(r['scores'][pair] for r in scored) if scored else None,
            'min': min((r['scores'][pair] for r in scored), default=None),
            'max': max((r['scores'][pair] for r in scored), default=None),
            'exact_normalized': sum(r['scores'][pair] == 100 for r in scored)}


def run(collect, api_key):
    core.OFFLINE = not collect
    core.SOURCE_FILES.clear()
    started = core.utc_now()
    execution = {'started_at': started, 'offline': not collect,
                 'sha256': {name: core.file_hash(ROOT/name) for name in
                            ('compare_knowledge.py', 'compare_hadith.py', 'knowledge_alignment.json')}}
    print('Run started:', started)
    print('Python script SHA-256:', execution['sha256']['compare_knowledge.py'])
    page = fetch_page(IIUM_URL, IIUM_CACHE, not collect)
    alignment = json.loads((ROOT/'knowledge_alignment.json').read_text())
    iium = parse_iium(page)
    rows = []
    used_iium = set()
    with requests.Session() as api, requests.Session() as sunnah:
        sunnah.headers['User-Agent'] = 'HadithComparison/1.0 (Book of Knowledge comparison)'
        book = core.api_get(api, api_key, 'books/'+quote(BOOK_ID, safe=''))
        entries = []
        for chapter in sorted(book['chapters'], key=lambda c:c['sequence']):
            entries.extend((h,chapter) for h in core.chapter_hadiths(api, api_key, chapter['id']))
        ids = [h['id'] for h,_ in entries]
        if len(ids) != len(set(ids)) or len(ids) != book['book']['hadith_count']:
            raise ValueError('Dar Knowledge inventory is incomplete or duplicated.')
        for hadith, chapter in entries:
            number = int(hadith.get('canonical_number') or hadith['edition_number'])
            row = {'dar_id': hadith['id'], 'canonical_number': number,
                   'chapter_id': chapter['id'], 'chapter_title': chapter['title_en'],
                   'dar_record': hadith, 'texts': {'dar': hadith.get('text_en') or ''},
                   'scores': {}, 'errors': []}
            rows.append(row)
            url = f'https://sunnah.com/abudawud:{number}'
            row['sunnah_url'] = url
            try:
                source = core.scrape_sunnah(sunnah, url)
                canonical = re.search(r'Sunan Abi Dawud\s+(\d+)\s+In-book', source['references'])
                location = re.search(r'Book\s+(\d+),\s*Hadith\s+(\d+)', source['references'])
                if canonical is None or int(canonical[1]) != number or location is None or int(location[1]) != 26:
                    raise ValueError('Returned Sunnah reference is not the requested Knowledge narration.')
                row['sunnah_record'] = source
                row['texts']['sunnah'] = source['text']
                reference = re.search(r'English translation\s*:\s*Book\s+(\d+),\s*Hadith\s+(\d+)([a-z]?)', source['references'])
                if reference is None or reference[3] or int(reference[1]) != 25:
                    raise ValueError('No unambiguous old English-edition reference for IIUM alignment.')
                old_number = int(reference[2])
                row['english_edition_number'] = old_number
                if str(number) in alignment['excluded_iium']:
                    raise ValueError(alignment['excluded_iium'][str(number)])
                if old_number not in iium:
                    raise ValueError(f'IIUM supplied page has no entry {old_number}.')
                if old_number in used_iium:
                    raise ValueError(f'IIUM {old_number} is already paired; grouping requires review.')
                used_iium.add(old_number)
                row['iium_record'] = iium[old_number]
                row['texts']['iium'] = iium[old_number]['text']
                row['alignment'] = 'Dar canonical reference equals Sunnah canonical reference; Sunnah returned English-edition hadith number equals IIUM entry number. Book numbers differ across indexes.'
            except (requests.RequestException, ValueError) as exc:
                row['errors'].append(str(exc))
            print(f"Hadith {hadith['id']} | Sunnah {number} | IIUM {row.get('english_edition_number', 'unresolved')}")
            for pair, (first, second) in PAIRS.items():
                if row['texts'].get(first) and row['texts'].get(second):
                    diff_ratio = core.similarity_percentage(row['texts'][first], row['texts'][second])
                    row['scores'][pair] = diff_ratio
                    print(pair, end=': ')
                    print(f'Similarity: {diff_ratio:.2f}%')
            for error in row['errors']:
                print('Unscored IIUM alignment:', error)
    common = [r for r in rows if len(r['scores']) == 3]
    chapters = []
    for chapter in book['chapters']:
        members = [r for r in rows if r['chapter_id'] == chapter['id']]
        summary = {pair: aggregate(members, pair) for pair in PAIRS}
        chapters.append({'id': chapter['id'], 'title': chapter['title_en'], 'pairs': summary,
                         'common_cohort': {pair:aggregate([r for r in members if len(r['scores']) == 3],pair)
                                           for pair in PAIRS}})
        for pair, values in summary.items():
            score = f"{values['mean']:.2f}%" if values['mean'] is not None else 'N/A'
            print(f"Chapter {chapter['id']} | {pair}: {score} ({values['count']} units)")
    result = {'study_id': 'abudawud-knowledge-three-way-v1', 'execution': execution,
              'book': book['book'], 'sunnah_book_url': 'https://sunnah.com/abudawud/26',
              'iium_url': IIUM_URL,
              'iium_translator': alignment['translator_attribution'],
              'alignment_review': alignment,
              'dar_count': len(rows), 'iium_count': len(iium), 'three_way_count': len(common),
              'unmatched_iium_numbers': sorted(set(iium)-used_iium),
              'method': 'Complete English fields; NFKC, casefold, whitespace normalization; SequenceMatcher(autojunk=False). Argument order follows each pair name. No blessing, vocabulary, narration, grading or commentary is removed. Primary comparative means use the same three-way cohort. Textual overlap cannot establish direct copying or historical source attribution.',
              'rows': rows, 'chapters': chapters,
              'all_available': {p:aggregate(rows,p) for p in PAIRS},
              'common_cohort': {p:aggregate(common,p) for p in PAIRS}}
    result['finished_at'] = core.utc_now()
    result['closer_to_iium_count'] = sum(r['scores']['sunnah_iium'] > r['scores']['dar_sunnah'] for r in common)
    result['source_files'] = {str(p.relative_to(ROOT)):core.file_hash(p) for p in sorted(core.SOURCE_FILES | {IIUM_CACHE})}
    (ROOT/'knowledge_results.json').write_text(json.dumps(result, ensure_ascii=False, indent=2))
    with (ROOT/'knowledge_results.csv').open('w', newline='') as f:
        fields = ['dar_id','sunnah_number','iium_number',*PAIRS,'dar_text','sunnah_text','iium_text','errors']
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({'dar_id':row['dar_id'],'sunnah_number':row['canonical_number'],
                             'iium_number':row.get('english_edition_number',''), **row['scores'],
                             **{s+'_text':row['texts'].get(s,'') for s in ('dar','sunnah','iium')},
                             'errors':'; '.join(row['errors'])})
    print('All-available book averages:', json.dumps(result['all_available']))
    print('Same-cohort book averages:', json.dumps(result['common_cohort']))
    print(f'Three-way coverage: {len(common)}/{len(rows)} Dar records; {len(used_iium)}/{len(iium)} IIUM entries.')
    print('Run finished:', result['finished_at'])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--collect', action='store_true', help='Fetch missing sources; otherwise use only local caches.')
    args = parser.parse_args()
    key = os.environ.get('HADITH_API_KEY','') if args.collect else ''
    if args.collect and not key:
        key = getpass.getpass('Dar al-Hadith API key: ')
    # Start the log only after the hidden credential prompt.
    with (ROOT/'knowledge_run.log').open('w') as log:
        console = sys.stdout
        class Tee:
            def write(self, text):
                console.write(text)
                return log.write(text)
            def flush(self):
                console.flush()
                log.flush()
        with contextlib.redirect_stdout(Tee()):
            result = run(args.collect, key)
    files = ['compare_knowledge.py','compare_hadith.py','knowledge_alignment.json','knowledge_results.json','knowledge_results.csv','knowledge_run.log']
    manifest = {'created_at':core.utc_now(),'files':{n:core.file_hash(ROOT/n) for n in files},
                'source_files': result['source_files']}
    (ROOT/'knowledge_manifest.json').write_text(json.dumps(manifest, indent=2))


if __name__ == '__main__':
    main()
