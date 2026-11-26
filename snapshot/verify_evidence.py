"""Verify saved evidence without network requests or an API key."""

import csv
import hashlib
import json
import re
from math import isclose
from pathlib import Path
from statistics import mean

from compare_hadith import arabic_signature, similarity_percentage


ROOT = Path(__file__).resolve().parent
manifest = json.loads((ROOT / 'evidence_manifest.json').read_text())
for name, digest in (manifest['files'] | manifest['source_files']).items():
    assert hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == digest, name
report = json.loads((ROOT / 'book_comparison_results.json').read_text())
mapping_document = json.loads((ROOT / 'reference_map.json').read_text())
mapping = mapping_document['mappings']
for name, digest in report['execution']['sha256'].items():
    assert digest == manifest['files'][name], f'Execution input changed: {name}'
assert report['quality_notes'] == json.loads((ROOT / 'source_quality_notes.json').read_text())
alignment = mapping_document['muslim_alignment']
assert hashlib.sha256((ROOT / 'prepare_reference_map.py').read_bytes()).hexdigest() == alignment['mapping_script_sha256']
for name, digest in alignment['source_files'].items():
    assert hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == digest, name
assert len(report['books']) == 6
catalogue = json.loads((ROOT / 'book_catalogue.json').read_text())
expected_books = {'bukhari': 'bukhari_v09:book:011', 'muslim': 'muslim_v01:book:002',
                  'abudawud': 'abu_dawud_v05:book:003', 'tirmidhi': 'tirmidhi_v05:book:001',
                  'nasai': 'nasai_v06:book:001', 'ibnmajah': 'ibn_majah_v01:book:001'}
for collection in report['selection']['collections']:
    assert [b['id'] for b in collection['books']] == [expected_books[collection['slug']]]
    original = next(b for b in catalogue[collection['slug']]['books'] if b['id'] == expected_books[collection['slug']])
    assert collection['books'][0] == original
with (ROOT / 'book_comparison_results.csv').open(newline='') as stream:
    csv_rows = list(csv.DictReader(stream))
checked = 0
represented = 0
all_ids = set()
for book in report['books']:
    scores = []
    book_ids = set()
    page_references = set()
    for record in book['records']:
        ids = [h['id'] for h in record['dar_hadiths']]
        assert not (set(ids) & all_ids), 'Narration included twice'
        all_ids.update(ids)
        book_ids.update(ids)
        unique_fields = []
        for hadith in record['dar_hadiths']:
            if hadith['text_en'] not in unique_fields:
                unique_fields.append(hadith['text_en'])
        assert record['dar_text'] == '\n\n'.join(unique_fields)
        row = next(r for r in csv_rows if r['dar_ids'] == ';'.join(ids))
        assert row['dar_text'] == record['dar_text']
        assert row['status'] == record['status']
        if record['status'] != 'compared':
            assert 'similarity' not in record
            assert row['similarity'] == ''
            continue
        reference = record['sunnah']['references'].split('In-book reference')[0]
        assert reference not in page_references, 'Same Sunnah reference scored twice'
        page_references.add(reference)
        recalculated = similarity_percentage(record['dar_text'], record['sunnah']['text'])
        assert isclose(recalculated, record['similarity'], abs_tol=1e-12)
        assert float(row['similarity']) == record['similarity']
        assert row['sunnah_text'] == record['sunnah']['text']
        if book['slug'] == 'muslim':
            entry = mapping[ids[0]]
            assert entry['group_ids'] == ids
            assert entry['verification'] == 'exact_normalized_arabic'
            signature = ''.join(arabic_signature(h.get('text_ar') or '') for h in record['dar_hadiths'])
            assert signature and signature == arabic_signature(record['sunnah']['arabic_text'])
            assert hashlib.sha256(signature.encode()).hexdigest() == entry['arabic_signature_sha256']
            reference = re.search(r'Book\s+(\d+),\s*Hadith\s+(\d+)', record['sunnah']['references'])
            assert [int(x) for x in reference.groups()] == entry['in_book_reference']
        scores.append(recalculated)
        checked += 1
        represented += len(ids)
    if book['enumeration_complete']:
        assert len(book_ids) == book['expected'] == book['enumerated']
    else:
        assert not book['complete']
    assert book['compared'] == len(scores)
    assert book['represented'] == sum(len(r['dar_hadiths']) for r in book['records'] if r['status'] == 'compared')
    assert book['complete'] == (book['enumeration_complete'] and book['represented'] == book['expected'] and not book['enumeration_errors'])
    assert book['mean_similarity'] == (mean(scores) if scores else None)
    for chapter in book['chapter_results']:
        values = [r['similarity'] for r in book['records']
                  if r['chapter_id'] == chapter['id'] and r['status'] == 'compared']
        assert chapter['mean_similarity'] == (mean(values) if values else None)
for collection in report['collections']:
    records = [r for b in report['books'] if b['slug'] == collection['slug']
               for r in b['records'] if r['status'] == 'compared']
    if records:
        low = min(records, key=lambda r: (r['similarity'], r['dar_hadith']['id']))
        high = min(records, key=lambda r: (-r['similarity'], r['dar_hadith']['id']))
        assert collection['lowest_id'] == low['dar_hadith']['id']
        assert collection['highest_id'] == high['dar_hadith']['id']
        assert collection['mean_similarity'] == mean(r['similarity'] for r in records)
    else:
        assert collection['lowest_id'] is collection['highest_id'] is None
assert checked == report['compared']
assert represented == report['represented']
assert report['expected'] == 1171
if all(b['enumeration_complete'] for b in report['books']):
    assert len(all_ids) == report['expected']
assert len(csv_rows) == sum(len(b['records']) for b in report['books'])
print(f'PASS: hashes, source coverage, CSV, {checked} recalculated scores, means and extrema.')
print(f'Coverage: {represented}/{report["expected"]} source narrations. Complete: {report["complete"]}.')
