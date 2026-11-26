"""Re-enumerate Ibn Majah's Introduction from frozen API/page caches and rescore."""
import contextlib
import csv
import json
import math
import platform
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path
from statistics import mean

import requests
import compare_hadith as core

ROOT = Path(__file__).resolve().parent


def main():
    core.OFFLINE = True
    core.REFRESH = False
    core.SOURCE_FILES.clear()
    core.RESULTS = ROOT / 'ibnmajah_recheck.json'
    selection = json.loads((ROOT / 'book_selection.json').read_text(encoding='utf-8'))
    collection = next(c for c in selection['collections'] if c['slug'] == 'ibnmajah')
    selected = collection['books'][0]
    # Build a fresh result: do not reuse stored narration texts or scores.
    book = {'collection': collection['name'], 'slug': 'ibnmajah', 'book': selected,
            'chapters': [], 'records': [], 'enumeration_errors': [],
            'expected': selected['hadith_count'], 'enumerated': 0,
            'enumeration_complete': False, 'compared': 0, 'represented': 0,
            'mean_similarity': None, 'complete': False, 'chapter_results': []}
    report = {'started_at': core.utc_now(), 'selection': {'collections': [collection]},
              'books': [book], 'execution': {'python': platform.python_version(),
              'offline': True, 'sha256': {name: core.file_hash(ROOT / name) for name in
              ('compare_hadith.py', 'rerun_ibnmajah.py', 'book_selection.json', 'reference_map.json')}}}
    with (ROOT / 'ibnmajah_run.log').open('w', encoding='utf-8') as log:
        with contextlib.redirect_stdout(log), requests.Session() as api, requests.Session() as sunnah:
            core.compare_book(api, sunnah, '', collection, selected, report)
    report['finished_at'] = core.utc_now()
    core.summarize(report)
    report['source_files'] = {str(p.relative_to(ROOT)): core.file_hash(p)
                              for p in sorted(core.SOURCE_FILES)}
    core.save_results(report)
    if not book['complete'] or book['compared'] != 266 or len(book['chapters']) != 24:
        raise RuntimeError('Ibn Majah coverage differs from 266 narrations in 24 chapters.')
    expected_report = json.loads((ROOT / 'book_comparison_results.json').read_text(encoding='utf-8'))
    expected_book = next(b for b in expected_report['books'] if b['slug'] == 'ibnmajah')
    if book != expected_book:
        raise RuntimeError('Fresh Ibn Majah result differs from the reference result; inspect ibnmajah_recheck.json.')
    norm = lambda value: ' '.join(unicodedata.normalize('NFKC', value).casefold().split())
    rows = book['records']
    for row in rows:
        independent = 100 * SequenceMatcher(None, norm(row['dar_text']),
                                            norm(row['sunnah']['text']), autojunk=False).ratio()
        if not math.isclose(independent, row['similarity'], rel_tol=0, abs_tol=1e-12):
            raise RuntimeError('Independent score verification failed: ' + row['dar_hadith']['id'])
    low = min(rows, key=lambda r: (r['similarity'], r['dar_hadith']['id']))
    high = min(rows, key=lambda r: (-r['similarity'], r['dar_hadith']['id']))
    def extreme(row):
        return {'dar_id': row['dar_hadith']['id'], 'sunnah_url': row['requested_url'],
                'chapter_id': row['chapter_id'], 'chapter_title': row['chapter_title'],
                'similarity': row['similarity'], 'dar_text': row['dar_text'],
                'sunnah_text': row['sunnah']['text']}
    summary = {'collection': 'Sunan Ibn Majah', 'book': 'Introduction (Dar al-Hadith: The Book of the Sunnah)',
               'book_id': selected['id'], 'pair': 'Dar al-Hadith → Sunnah.com',
               'count': len(rows), 'chapter_count': len(book['chapters']),
               'mean_similarity': mean(r['similarity'] for r in rows),
               'lowest': extreme(low), 'highest': extreme(high),
               'matches_reference': True, 'source_mode': 'frozen caches; no live retrieval',
               'method': expected_report['method']}
    (ROOT / 'ibnmajah_summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    with (ROOT / 'ibnmajah_results.csv').open('w', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(extreme(low)))
        writer.writeheader()
        writer.writerows(extreme(row) for row in rows)
    print(f"PASS: Ibn Majah {len(rows)} narrations, {len(book['chapters'])} chapters; all records and scores match.")
    print(f"Mean {summary['mean_similarity']:.8f}%; lowest {low['dar_hadith']['id']} {low['similarity']:.8f}%; "
          f"highest {high['dar_hadith']['id']} {high['similarity']:.8f}%.")


if __name__ == '__main__':
    main()
