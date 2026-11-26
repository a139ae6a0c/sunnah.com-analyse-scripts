"""Collect Muslim Faith's individual pages and align by exact normalized Arabic.

Run --collect once with network access; rerun without it to use only cached sources.
English text similarity is never used to select correspondences.
"""
import argparse
import hashlib
import json
import re
from pathlib import Path
from urllib.parse import quote

import requests
import compare_hadith as comparison

ROOT = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--collect', action='store_true')
args = parser.parse_args()
log = (ROOT / 'reference_mapping_run.log').open('w', encoding='utf-8')
def note(message):
    print(message, flush=True)
    print(message, file=log, flush=True)

note('Started: '+comparison.utc_now())
note('Mapping script SHA-256: '+comparison.file_hash(Path(__file__).resolve()))
pages = []
url = 'https://sunnah.com/muslim:8a'
visited = set()
comparison.OFFLINE = not args.collect
# Keep requests modest while the main comparison may be collecting other books.
comparison.REQUEST_DELAY = 2.5
with requests.Session() as session:
    session.headers['User-Agent'] = 'HadithComparison/1.0 (creed-related book comparison)'
    while url and url not in visited:
        candidate = re.fullmatch(r'https://sunnah.com/muslim:([0-9]+)[a-z]?', url)
        if not candidate or not 8 <= int(candidate.group(1)) <= 222:
            break
        visited.add(url)
        try:
            page = comparison.scrape_sunnah(session, url)
        except (requests.RequestException, ValueError, RuntimeError) as exc:
            note('Collection stopped: '+str(exc))
            break
        match = re.search(r'Book\s+(\d+),\s*Hadith\s+(\d+)', page['references'])
        if not match or match.group(1) != '1' or not page.get('arabic_text'):
            note('Collection stopped: missing Faith reference or Arabic text at '+url)
            break
        page['in_book_reference'] = [int(x) for x in match.groups()]
        pages.append(page)
        note(f"Collected {len(pages)}: {page['references'].split('In-book reference')[0].strip()}")
        following = page.get('next_hadith_path','')
        url = 'https://sunnah.com'+following if following.startswith('/muslim:') else ''

comparison.OFFLINE = True
book = comparison.api_get(None, '', 'books/'+quote('muslim_v01:book:002', safe=''))
entries=[]
for chapter in sorted(book['chapters'], key=lambda c:c['sequence']):
    try:
        entries.extend(comparison.chapter_hadiths(None,'',chapter['id']))
    except ValueError as exc:
        note('Inventory incomplete: '+str(exc))
        break

# Signatures retain all Arabic letters, including narrator chains, after removing
# digits, punctuation, vowel marks, spacing and the salutation formula; normalize
# alif forms and final alif maqsura. No fuzzy threshold selects a pairing.
candidates={}
for i,hadith in enumerate(entries):
    signature=comparison.arabic_signature(hadith.get('text_ar') or '')
    if signature:
        candidates.setdefault(signature, []).append([hadith])
    if i+1 < len(entries):
        following=entries[i+1]
        common=set(hadith.get('display_numbers') or [hadith.get('canonical_number')]) & set(following.get('display_numbers') or [following.get('canonical_number')])
        if common - {None}:
            joined=signature+comparison.arabic_signature(following.get('text_ar') or '')
            candidates.setdefault(joined, []).append([hadith, following])

mapping_path=ROOT/'reference_map.json'
mapping=json.loads(mapping_path.read_text())
# Rebuild Muslim entries from the cached source evidence; retain other collections.
mapping['mappings']={k:v for k,v in mapping['mappings'].items() if not k.startswith('muslim:')}
used=set(); unmatched=[]
for page in pages:
    signature=comparison.arabic_signature(page['arabic_text'])
    heading=page['references'].split('In-book reference')[0]
    ref=re.search(r'Sahih Muslim\s+(\d+)',heading)
    possible=candidates.get(signature,[])
    if len(possible)!=1 or any(h['id'] in used for h in possible[0]):
        unmatched.append({'url':page['requested_url'],'reference':heading.strip(),'candidate_groups':len(possible)})
        continue
    group=possible[0]; ids=[h['id'] for h in group];used.update(ids)
    mapping['mappings'][ids[0]]={'url':page['requested_url'],'group_ids':ids,
        'in_book_reference':page['in_book_reference'],'verification':'exact_normalized_arabic',
        'source_reference':heading.strip(),'dar_display_numbers':[h.get('display_numbers') for h in group], 'arabic_signature_sha256':hashlib.sha256(signature.encode()).hexdigest()}

mapping['note']='Creed-related selection only. Combined canonical references are grouped explicitly. Muslim pairs require a unique exact normalized Arabic signature including the narrator chain within the selected Faith book; canonical numbers can differ between editions; English similarity is never used for pairing. Unresolved variants remain unscored. Nasa’i candidates are validated against the returned English edition number.'
mapping['muslim_alignment']={'pages_collected':len(pages),'dar_inventory_count':len(entries),
    'source_narrations_mapped':len(used),'unmatched_pages':unmatched,
    'normalization':'NFKC; remove explicit trailing chapter-heading paragraphs and bracketed Quran verse citations; retain Arabic letters U+0621..U+064A except tatweel; alif forms to bare alif, alif maqsura to ya; remove the written salutation صلى الله عليه وسلم.',
    'mapping_script_sha256':comparison.file_hash(Path(__file__).resolve()),
    'source_files':{str(p.relative_to(ROOT)):comparison.file_hash(p) for p in sorted(comparison.SOURCE_FILES)}}
mapping_path.write_text(json.dumps(mapping,ensure_ascii=False,indent=2))
note(f'Mapped {len(used)} of {len(entries)} Dar narrations from {len(pages)} individual Sunnah pages; {len(unmatched)} pages need review.')
note('Finished: '+comparison.utc_now())
log.close()
