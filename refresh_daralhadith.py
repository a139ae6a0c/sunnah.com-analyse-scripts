"""Fetch fresh Ibn Majah Introduction data; compare against frozen Sunnah pages.

No API response is reused in live mode. Credentials are read from HADITH_API_KEY,
a local --key-file, or a hidden terminal prompt; they are never saved in outputs.
Use --offline-cache only to reproduce a previous fetch or test the workflow.
"""
import argparse
import contextlib
import csv
from datetime import datetime, timezone
import getpass
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys

import requests

ROOT = Path(__file__).resolve().parent


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--key-file', type=Path, help='Private local file containing only the API key.')
    parser.add_argument('--baseline', type=Path, default=ROOT / 'snapshot')
    parser.add_argument('--output', type=Path, help='New output folder; existing folders are refused.')
    parser.add_argument('--offline-cache', type=Path, help='Reproduce cached API responses instead of fetching live data.')
    args = parser.parse_args()
    baseline = args.baseline.resolve()
    reference = json.loads((baseline / 'book_comparison_results.json').read_text(encoding='utf-8'))
    old_book = next(b for b in reference['books'] if b['slug'] == 'ibnmajah')
    selection = json.loads((baseline / 'book_selection.json').read_text(encoding='utf-8'))
    collection = next(c for c in selection['collections'] if c['slug'] == 'ibnmajah')
    key = ''
    if not args.offline_cache:
        key = (args.key_file.read_text(encoding='utf-8').strip() if args.key_file
               else os.environ.get('HADITH_API_KEY', '').strip())
        if not key and sys.stdin.isatty():
            key = getpass.getpass('Dar al-Hadith API key: ').strip()
        if not key:
            parser.error('Provide --key-file or HADITH_API_KEY to fetch live data.')
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    mode = 'offline' if args.offline_cache else 'live'
    output = (args.output or ROOT.parent / 'daralhadith-refreshes' / (mode + '-' + stamp)).resolve()
    if output.exists() or output.is_relative_to(ROOT):
        parser.error('Choose a new output directory outside the publication folder.')
    if args.key_file and args.key_file.resolve().is_relative_to(output):
        parser.error('The private key must be outside the output folder.')
    cache = output / '.hadith_cache'
    cache.mkdir(parents=True)
    # Preserve the scorer and matching rules. Live output starts with no API cache.
    for name in ('compare_hadith.py', 'book_selection.json', 'reference_map.json'):
        shutil.copy2(baseline / name, output / name)
    for row in old_book['records']:
        if 'requested_url' in row:
            name = 'sunnah-' + hashlib.sha256(row['requested_url'].encode()).hexdigest() + '.json'
            shutil.copy2(baseline / '.hadith_cache' / name, cache / name)
    if args.offline_cache:
        for path in args.offline_cache.resolve().glob('api-*.json'):
            shutil.copy2(path, cache / path.name)
    else:
        if list(cache.glob('api-*.json')):
            raise RuntimeError('Live fetch must start without API caches.')
    spec = importlib.util.spec_from_file_location('fresh_comparison', output / 'compare_hadith.py')
    core = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(core)
    core.ROOT = output
    core.CACHE = cache
    core.RESULTS = output / 'book_comparison_results.json'
    core.OFFLINE = bool(args.offline_cache)
    core.CACHED_SUNNAH = True
    selected = collection['books'][0]
    book = {'collection': collection['name'], 'slug': 'ibnmajah', 'book': selected,
            'chapters': [], 'records': [], 'enumeration_errors': [],
            'expected': selected['hadith_count'], 'enumerated': 0,
            'enumeration_complete': False, 'compared': 0, 'represented': 0,
            'mean_similarity': None, 'complete': False, 'chapter_results': []}
    report = {'started_at': core.utc_now(), 'selection': {'collections': [collection]},
              'books': [book], 'method': reference['method'],
              'source_mode': 'offline replay' if args.offline_cache else 'fresh Dar API; frozen Sunnah.com',
              'baseline_sha256': core.file_hash(baseline / 'book_comparison_results.json'),
              'execution': {'python': sys.version, 'offline': bool(args.offline_cache),
                            'refresh_script_sha256': core.file_hash(Path(__file__)),
                            'scorer_sha256': core.file_hash(output / 'compare_hadith.py')}}
    print(f'{mode.upper()}: Ibn Majah Introduction; outputs: {output}', flush=True)
    try:
        with (output / 'comparison_run.log').open('w', encoding='utf-8') as log:
            with contextlib.redirect_stdout(log), requests.Session() as api, requests.Session() as sunnah:
                core.compare_book(api, sunnah, key, collection, selected, report)
    except (requests.RequestException, ValueError, KeyError, RuntimeError) as error:
        # Exceptions from these requests contain no Authorization header.
        report['run_error'] = str(error)
        book['complete'] = False
        report['finished_at'] = core.utc_now()
        core.export_evidence(report)
        raise RuntimeError(f'Collection failed. Partial evidence retained in {output}: {error}') from None
    report['finished_at'] = core.utc_now()
    # The current API count, rather than the historical selection count, governs coverage.
    report['selection']['collections'][0]['books'][0] = book['book']
    core.export_evidence(report)
    previous = {h['id']: h for r in old_book['records'] for h in r['dar_hadiths']}
    current = {h['id']: h for r in book['records'] for h in r['dar_hadiths']}
    shared = sorted(previous.keys() & current.keys())
    old_units = {tuple(h['id'] for h in r['dar_hadiths']): r for r in old_book['records']}
    changed_units = []
    for row in book['records']:
        ids = tuple(h['id'] for h in row['dar_hadiths'])
        before = old_units.get(ids)
        if before is None or any(row.get(field) != before.get(field) for field in
                                 ('dar_text', 'requested_url', 'status', 'similarity', 'chapter_id', 'chapter_title')):
            changed_units.append({'dar_ids': list(ids), 'old_similarity': before.get('similarity') if before else None,
                                  'new_similarity': row.get('similarity'),
                                  'english_text_changed': before is None or before['dar_text'] != row['dar_text'],
                                  'new_status': row['status'], 'error': row.get('error')})
    scores = [r for r in book['records'] if r['status'] == 'compared']
    def extreme(row):
        return {'dar_id': row['dar_hadith']['id'], 'similarity': row['similarity'],
                'sunnah_url': row['requested_url'], 'chapter': row['chapter_title'],
                'dar_text': row['dar_text'], 'sunnah_text': row['sunnah']['text']}
    summary = {'source_mode': report['source_mode'], 'started_at': report['started_at'],
               'finished_at': report['finished_at'], 'complete': book['complete'],
               'source_record_count': book['enumerated'], 'compared': book['compared'],
               'chapter_count': len(book['chapters']), 'old_mean_similarity': old_book['mean_similarity'],
               'new_mean_similarity': book['mean_similarity'],
               'lowest': extreme(min(scores, key=lambda r: r['similarity'])) if scores else None,
               'highest': extreme(max(scores, key=lambda r: r['similarity'])) if scores else None,
               'added_dar_ids': sorted(current.keys() - previous.keys()),
               'removed_dar_ids': sorted(previous.keys() - current.keys()),
               'changed_english_ids': [hid for hid in shared if previous[hid].get('text_en') != current[hid].get('text_en')],
               'changed_record_ids': [hid for hid in shared if previous[hid] != current[hid]],
               'changed_comparison_units': changed_units,
               'baseline_result_sha256': report['baseline_sha256'],
               'note': 'Sunnah.com texts are the fixed historical snapshots; only Dar is refreshed in live mode.'}
    write_json(output / 'refresh_summary.json', summary)
    write_json(output / 'refresh_manifest.json', {'source_files': report['source_files'],
               'files': {p.name: core.file_hash(p) for p in sorted(output.iterdir()) if p.is_file()}})
    print(f"Compared {book['compared']}/{book['expected']}; mean {book['mean_similarity']}; "
          f"changed English records: {len(summary['changed_english_ids'])}; changed units: {len(changed_units)}.")
    if not book['complete']:
        raise RuntimeError('Refresh has incomplete coverage; inspect the report before using its figures.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError) as error:
        print(f'ERROR: {error}', file=sys.stderr)
        sys.exit(1)
