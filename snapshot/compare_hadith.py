"""Compare one complete creed-related book per Kutub Sittah collection."""

import argparse
import contextlib
import csv
import getpass
import hashlib
import json
import os
import platform
import re
import sys
import time
import unicodedata
from difflib import SequenceMatcher
from statistics import mean
from urllib.parse import quote
from pathlib import Path
from datetime import datetime, timezone

import requests
import bs4
from bs4 import BeautifulSoup


API_BASE = "https://daralhadith.net/api/v1"
ROOT = Path(__file__).resolve().parent
CACHE = ROOT / '.hadith_cache'
RESULTS = ROOT / 'book_comparison_results.json'
REFRESH = False
OFFLINE = False
CACHED_SUNNAH = False
SOURCE_FILES = set()
SUNNAH_STOP_REASON = ''
COLLECTIONS = {
    "bukhari": ("Sahih al-Bukhari", ("bukhari",)),
    "muslim": ("Sahih Muslim", ("muslim",)),
    "abudawud": ("Sunan Abi Dawud", ("abudawud", "abidawud")),
    "tirmidhi": ("Jami at-Tirmidhi", ("tirmidhi",)),
    "nasai": ("Sunan an-Nasa'i", ("nasai",)),
    "ibnmajah": ("Sunan Ibn Majah", ("ibnmajah",)),
}
REQUEST_DELAY = 1.5  # Seconds between Sunnah.com requests.
TIMEOUT = 30


def normalize_text(text):
    """Ignore case, whitespace and Unicode presentation differences."""
    text = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(text.split())


def arabic_signature(text):
    """Conservative Arabic identity check for alignment, never an English score."""
    text = unicodedata.normalize('NFKC', text).replace('ٱ', 'ا')
    # Dar's Arabic field can append the following chapter heading or Quran citation.
    # These explicit metadata boundaries are not part of the narration or chain.
    unvowelled = ''.join(c for c in text if unicodedata.category(c) != 'Mn')
    text = re.split(r'\n\s*\n\s*(?:باب|كتاب)(?:\s|:)', unvowelled)[0]
    text = re.sub(r'\[[^\[\]\n]+:\s*[0-9٠-٩]+(?:\s*[-–،,]\s*[0-9٠-٩]+)*\]', '', text)
    text = ''.join(c for c in text if '\u0621' <= c <= '\u064a' and c != '\u0640')
    text = text.translate(str.maketrans('أإآى', 'اااي'))
    # The same blessing can be written out, represented as ﷺ, or omitted.
    return text.replace('صلياللهعليهوسلم', '')


def similarity_percentage(text1, text2):
    text1, text2 = normalize_text(text1), normalize_text(text2)
    if not text1 or not text2:
        raise ValueError("Cannot compare an empty narration.")
    return SequenceMatcher(None, text1, text2, autojunk=False).ratio() * 100


def comparison_text(members):
    """Keep each exact English field once within an explicitly verified group."""
    return '\n\n'.join(dict.fromkeys(h.get('text_en') or '' for h in members))


def api_get(session, api_key, path, **params):
    identity = json.dumps([path, params], sort_keys=True)
    cache_file = CACHE / ('api-' + hashlib.sha256(identity.encode()).hexdigest() + '.json')
    if cache_file.exists() and not REFRESH:
        SOURCE_FILES.add(cache_file)
        return json.loads(cache_file.read_text())['data']
    if OFFLINE:
        raise ValueError(f'API response is not cached: {path}')
    time.sleep(max(0, 1.1 - (time.monotonic() - getattr(session, '_last_api_request', 0))))
    session._last_api_request = time.monotonic()
    response = session.get(
        f"{API_BASE}/{path}",
        headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
        params=params,
        timeout=TIMEOUT,
        allow_redirects=False,
    )
    response.raise_for_status()
    if response.is_redirect:
        raise ValueError("Unexpected API redirect; check API_BASE.")
    data = response.json()["data"]
    CACHE.mkdir(exist_ok=True)
    cache_file.write_text(json.dumps({'retrieved_at': utc_now(), 'data': data}, ensure_ascii=False))
    SOURCE_FILES.add(cache_file)
    return data


def chapter_hadiths(session, api_key, chapter_id):
    """Fetch every page within the selected chapter only."""
    items = []
    page = 1
    while True:
        data = api_get(
            session, api_key, f"chapters/{quote(chapter_id, safe='')}",
            page=page, pageSize=100,
        )["hadiths"]
        items.extend(data["items"])
        if page >= data["pageCount"]:
            return items
        page += 1


def find_collection(collections, aliases):
    matches = []
    for collection in collections:
        name = f"{collection['id']} {collection['title_en']}"
        name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
        name = re.sub(r"[^a-z0-9]", "", name.casefold())
        if any(alias in name for alias in aliases):
            matches.append(collection)
    if len(matches) != 1:
        raise ValueError(f"Expected one API collection matching {aliases}.")
    return matches[0]


def sunnah_url(api, api_key, slug, book, hadith):
    mappings = json.loads((ROOT / 'reference_map.json').read_text())['mappings']
    if hadith['id'] in mappings:
        return mappings[hadith['id']]['url']
    if slug == 'muslim':
        raise ValueError('No verified Muslim variant mapping; leave this narration unscored until its correspondence is checked.')
    if slug == 'nasai':
        match = re.search(r':n([0-9]+)$', hadith.get('arabic_source_record_id', ''))
        if match is None:
            raise ValueError('No Arabic source number for a Nasai candidate; a verified mapping is required.')
        return f'https://sunnah.com/nasai:{match.group(1)}'

    number = hadith.get("canonical_number")
    if number is None:
        number = f"{hadith['edition_number']}{hadith.get('edition_suffix') or ''}"
    number = str(number)
    if not re.fullmatch(r"[1-9][0-9]*[a-z]?", number):
        raise ValueError(f"No unambiguous Sunnah.com number: {number!r}")
    return f"https://sunnah.com/{slug}:{number}"


def scrape_sunnah(session, url):
    global SUNNAH_STOP_REASON
    cache_file = CACHE / ('sunnah-' + hashlib.sha256(url.encode()).hexdigest() + '.json')
    if cache_file.exists() and not REFRESH:
        SOURCE_FILES.add(cache_file)
        return json.loads(cache_file.read_text())
    if OFFLINE or CACHED_SUNNAH:
        raise ValueError(f'Sunnah.com page is not cached: {url}')
    if SUNNAH_STOP_REASON:
        raise ValueError(f'No request sent: {SUNNAH_STOP_REASON}')
    time.sleep(max(0, REQUEST_DELAY - (time.monotonic() - getattr(session, '_last_sunnah_request', 0))))
    session._last_sunnah_request = time.monotonic()
    try:
        response = session.get(url, timeout=TIMEOUT)
    except requests.RequestException:
        session._consecutive_errors = getattr(session, '_consecutive_errors', 0) + 1
        if session._consecutive_errors >= 3:
            SUNNAH_STOP_REASON = 'Sunnah.com requests paused after three consecutive network failures.'
        raise
    if response.status_code in (403, 429) or "<title>Just a moment..." in response.text:
        SUNNAH_STOP_REASON = f'Sunnah.com returned an access/rate-limit response (HTTP {response.status_code}) at {url}.'
        raise ValueError(SUNNAH_STOP_REASON)
    response.raise_for_status()
    session._consecutive_errors = 0
    soup = BeautifulSoup(response.content, "html.parser")
    containers = soup.select(".englishcontainer")
    if len(containers) != 1:
        raise ValueError(f"Expected one English narration at {url}.")
    container = containers[0]
    body = container.select_one(".text_details")
    narrator = container.select_one(".hadith_narrated")
    if body is None or not body.get_text(strip=True):
        raise ValueError(f"English narration missing at {url}.")
    text = "\n\n".join(
        element.get_text(" ", strip=True)
        for element in (narrator, body) if element is not None
    )
    reference = soup.select_one('.hadith_reference')
    arabic = soup.select_one('.arabic_hadith_full')
    following = soup.select_one('a.hadith_nav.next[href]')
    result = {
        'text': text, 'url': response.url, 'requested_url': url,
        'page_title': soup.title.get_text(' ', strip=True) if soup.title else '',
        'references': reference.get_text(' ', strip=True) if reference else '',
        'arabic_text': arabic.get_text(' ', strip=True) if arabic else '',
        'next_hadith_path': following.get('href', '') if following else '',
        'retrieved_at': utc_now(),
    }
    CACHE.mkdir(exist_ok=True)
    cache_file.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    SOURCE_FILES.add(cache_file)
    return result


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def save_results(report):
    temporary = RESULTS.with_suffix('.tmp')
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    temporary.replace(RESULTS)


def file_hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def summarize(report):
    """Derive every reported aggregate and extreme from successful comparisons."""
    report['collections'] = []
    for collection in report['selection']['collections']:
        books = [b for b in report['books'] if b['slug'] == collection['slug']]
        records = [r for b in books for r in b['records'] if r['status'] == 'compared']
        low = sorted(records, key=lambda r: (r['similarity'], r['dar_hadith']['id']))
        high = sorted(records, key=lambda r: (-r['similarity'], r['dar_hadith']['id']))
        report['collections'].append({
            'slug': collection['slug'], 'name': collection['name'],
            'expected': sum(b['hadith_count'] for b in collection['books']),
            'compared': len(records),
            'represented': sum(len(r['dar_hadiths']) for r in records),
            'complete': len(books) == len(collection['books']) and all(b.get('complete', False) for b in books),
            'mean_similarity': mean(r['similarity'] for r in records) if records else None,
            'lowest_id': low[0]['dar_hadith']['id'] if low else None,
            'highest_id': high[0]['dar_hadith']['id'] if high else None,
        })
    report['expected'] = sum(c['expected'] for c in report['collections'])
    report['represented'] = sum(c['represented'] for c in report['collections'])
    report['compared'] = sum(c['compared'] for c in report['collections'])
    report['complete'] = all(c['complete'] for c in report['collections'])


def export_evidence(report):
    """Save inspectable scores, full texts and hashes; never credentials."""
    summarize(report)
    report['source_files'] = {
        str(p.relative_to(ROOT)): file_hash(p) for p in sorted(SOURCE_FILES)
    }
    save_results(report)
    fields = ['collection', 'book_id', 'book_title', 'chapter_id', 'dar_ids',
              'sunnah_url', 'status', 'similarity', 'dar_text', 'sunnah_text', 'error']
    with (ROOT / 'book_comparison_results.csv').open('w', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for book in report['books']:
            for record in book['records']:
                writer.writerow({
                    'collection': book['collection'], 'book_id': book['book']['id'],
                    'book_title': book['book']['title_en'], 'chapter_id': record['chapter_id'],
                    'dar_ids': ';'.join(h['id'] for h in record['dar_hadiths']),
                    'sunnah_url': record.get('requested_url', ''), 'status': record['status'],
                    'similarity': record.get('similarity', ''), 'dar_text': record['dar_text'],
                    'sunnah_text': record.get('sunnah', {}).get('text', ''),
                    'error': record.get('error', ''),
                })


def compare_book(api, sunnah, api_key, collection, selected_book, report):
    result = next(b for b in report['books'] if b['book']['id'] == selected_book['id'])
    data = api_get(api, api_key, f"books/{quote(selected_book['id'], safe='')}")
    book = data['book']
    chapters = sorted(data['chapters'], key=lambda c: c['sequence'])
    result.update(book=book, chapters=chapters, expected=book['hadith_count'])
    print(f"\n{collection['name']} | {book['title_en']}", flush=True)
    seen = set()
    entries = []
    for chapter in chapters:
        for hadith in chapter_hadiths(api, api_key, chapter['id']):
            if hadith['id'] in seen:
                result['enumeration_errors'].append(f"Duplicate narration: {hadith['id']}")
                continue
            seen.add(hadith['id'])
            entries.append((hadith, chapter))
    by_id = {hadith['id']: hadith for hadith, _ in entries}
    mappings = json.loads((ROOT / 'reference_map.json').read_text())['mappings']
    consumed = set()
    for hadith, chapter in entries:
        if hadith['id'] in consumed:
            continue
        group_ids = mappings.get(hadith['id'], {}).get('group_ids', [hadith['id']])
        if any(hid not in by_id or hid in consumed for hid in group_ids):
            raise ValueError(f'Invalid or overlapping narration group: {group_ids}')
        members = [by_id[hid] for hid in group_ids]
        consumed.update(group_ids)
        dar_text = comparison_text(members)
        record = {'dar_hadith': hadith, 'dar_hadiths': members, 'dar_text': dar_text,
                  'chapter_id': chapter['id'], 'chapter_title': chapter['title_en'], 'status': 'pending'}
        result['records'].append(record)
        print(f"Hadith {', '.join(group_ids)}", flush=True)
        try:
            if any(not (h.get('text_en') or '').strip() for h in members):
                raise ValueError('Dar al-Hadith has no English translation.')
            url = sunnah_url(api, api_key, collection['slug'], book, hadith)
            record['requested_url'] = url
            record['sunnah'] = scrape_sunnah(sunnah, url)
            if collection['slug'] == 'muslim':
                match = re.search(r'Book\s+(\d+),\s*Hadith\s+(\d+)', record['sunnah']['references'])
                mapping = mappings[hadith['id']]
                requested = [str(n) for n in mapping['in_book_reference']]
                if match is None or list(match.groups()) != requested:
                    raise ValueError('Sunnah.com in-book reference did not match the verified mapping.')
                if mapping.get('verification') == 'exact_normalized_arabic':
                    dar_arabic = ''.join(arabic_signature(h.get('text_ar') or '') for h in members)
                    if not dar_arabic or dar_arabic != arabic_signature(record['sunnah'].get('arabic_text', '')):
                        raise ValueError('Arabic text no longer matches the verified variant mapping.')
            if collection['slug'] == 'nasai':
                match = re.search(r'English translation\s*:.*?Hadith\s+(\d+)', record['sunnah']['references'])
                if match is None or int(match.group(1)) != hadith['edition_number']:
                    raise ValueError('Sunnah.com English edition reference does not match the Dar narration.')
            if collection['slug'] not in ('muslim', 'nasai'):
                heading = record['sunnah']['references'].split('In-book reference')[0]
                match = re.search(r'([0-9]+[a-z]?(?:,\s*[0-9]+[a-z]?)*)\s*$', heading)
                expected = [str(h.get('canonical_number') or h['edition_number']) +
                            (h.get('edition_suffix') or '' if not h.get('canonical_number') else '')
                            for h in members]
                if match is None or re.split(r',\s*', match.group(1)) != expected:
                    raise ValueError('Returned Sunnah.com canonical reference does not match the requested narration.')
            diff_ratio = similarity_percentage(dar_text, record['sunnah']['text'])
            record.update(similarity=diff_ratio, status='compared')
            print(f"Similarity: {diff_ratio:.2f}%", flush=True)
        except (requests.RequestException, ValueError) as exc:
            record.update(status='skipped', error=str(exc))
            print(f'Skipped: {exc}', flush=True)
        finally:
            # Network runs checkpoint each retrieval; cached recomputation saves per book.
            if not OFFLINE:
                save_results(report)
    result['expected'] = book['hadith_count']
    result['enumerated'] = len(seen)
    result['enumeration_complete'] = len(seen) == book['hadith_count'] and not result['enumeration_errors']
    scores = [r['similarity'] for r in result['records'] if r['status'] == 'compared']
    result['compared'] = len(scores)
    result['represented'] = sum(len(r['dar_hadiths']) for r in result['records'] if r['status'] == 'compared')
    result['mean_similarity'] = mean(scores) if scores else None
    result['chapter_results'] = []
    for chapter in chapters:
        chapter_records = [r for r in result['records'] if r['chapter_id'] == chapter['id']]
        chapter_scores = [r['similarity'] for r in chapter_records if r['status'] == 'compared']
        chapter_mean = mean(chapter_scores) if chapter_scores else None
        result['chapter_results'].append({
            'id': chapter['id'], 'title': chapter['title_en'],
            'compared': len(chapter_scores), 'units': len(chapter_records),
            'mean_similarity': chapter_mean,
        })
        value = f'{chapter_mean:.2f}%' if chapter_mean is not None else 'N/A'
        print(f"Chapter {chapter['id']} similarity: {value} ({len(chapter_scores)}/{len(chapter_records)} units)", flush=True)
    result['complete'] = result['represented'] == len(seen) == book['hadith_count'] and not result['enumeration_errors']
    if len(seen) != book['hadith_count']:
        result['enumeration_errors'].append(f"API lists {book['hadith_count']} narrations, but chapters yielded {len(seen)}.")
    percentage = f'{mean(scores):.2f}%' if scores else 'N/A'
    print(f"Book similarity: {percentage} ({len(scores)} comparison units; {result['represented']}/{book['hadith_count']} source narrations covered)", flush=True)
    save_results(report)


def main():
    global REFRESH, OFFLINE, CACHED_SUNNAH
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--refresh', action='store_true', help='Fetch fresh data instead of using local cached responses.')
    parser.add_argument('--offline', action='store_true', help='Recompute from cached source texts without a key or network requests.')
    parser.add_argument('--cached-sunnah', action='store_true', help='Fetch missing API data but use only already cached Sunnah.com pages.')
    parser.add_argument('--check-detail', metavar='HADITH_ID', help='Check the API detail text against the current chapter record without changing comparison results.')
    parser.add_argument('--fetch-page', metavar='URL', help='Cache one individual Sunnah.com page for a reference check; no API key is needed.')
    args = parser.parse_args()
    REFRESH = args.refresh
    OFFLINE = args.offline
    CACHED_SUNNAH = args.cached_sunnah
    if REFRESH and (OFFLINE or CACHED_SUNNAH):
        parser.error('--refresh cannot be combined with a cache-only option')
    if args.fetch_page:
        if not re.fullmatch(r'https://sunnah.com/(?:bukhari|muslim|abudawud|tirmidhi|nasai|ibnmajah)(?::[0-9]+[a-z]?|/[0-9]+/[0-9]+)', args.fetch_page):
            parser.error('--fetch-page requires an individual Kutub Sittah page on sunnah.com')
        with requests.Session() as session:
            session.headers['User-Agent'] = 'HadithComparison/1.0 (creed-related book comparison)'
            page = scrape_sunnah(session, args.fetch_page)
            print(page['references'])
        return 0
    api_key = os.environ.get("HADITH_API_KEY", "").strip()
    if not api_key and not OFFLINE and sys.stdin.isatty():
        api_key = getpass.getpass('Dar al-Hadith API key: ').strip()
    if not api_key and not OFFLINE:
        raise ValueError("Set the HADITH_API_KEY environment variable before running.")
    if args.check_detail:
        with requests.Session() as api:
            detail = api_get(api, api_key, 'hadiths/'+quote(args.check_detail, safe=''))
        texts = [t for t in detail.get('texts', []) if t.get('language_code') == 'en']
        current = json.loads(RESULTS.read_text())
        original = next(h for b in current['books'] for r in b['records']
                        for h in r['dar_hadiths'] if h['id'] == args.check_detail)
        check = {'id': args.check_detail, 'checked_at': utc_now(),
                 'chapter_text_length': len(original.get('text_en') or ''),
                 'detail_text_lengths': [len(t['text']) for t in texts],
                 'matches_chapter_text': len(texts) == 1 and texts[0]['text'] == original.get('text_en'),
                 'source_files': {str(p.relative_to(ROOT)): file_hash(p) for p in SOURCE_FILES}}
        path = ROOT / 'source_detail_checks.json'
        checks = json.loads(path.read_text()) if path.exists() else {}
        checks[args.check_detail] = check
        path.write_text(json.dumps(checks, ensure_ascii=False, indent=2))
        print(json.dumps(check, indent=2))
        return 0
    selection = json.loads((ROOT / 'book_selection.json').read_text())
    if {c['slug'] for c in selection['collections']} != set(COLLECTIONS) or any(len(c['books']) != 1 for c in selection['collections']):
        raise ValueError('Select exactly one creed-related book for each of the six collections.')
    report = {'started_at': utc_now(), 'selection': selection, 'books': [],
              'method': 'SequenceMatcher(Dar al-Hadith first, Sunnah.com second, autojunk=False); NFKC, casefold, whitespace normalization; complete returned English text fields including narrator introductions and any embedded commentary, grading and reference markers; exact duplicate English fields included once within an explicitly verified combined-reference group, with all raw records retained.',
              'complete': False}
    quality_path = ROOT / 'source_quality_notes.json'
    report['quality_notes'] = json.loads(quality_path.read_text()) if quality_path.exists() else {}
    for collection in selection['collections']:
        for book in collection['books']:
            report['books'].append({
                'collection': collection['name'], 'slug': collection['slug'], 'book': book,
                'chapters': [], 'records': [], 'enumeration_errors': [], 'expected': book['hadith_count'],
                'enumerated': 0, 'enumeration_complete': False, 'compared': 0, 'represented': 0,
                'mean_similarity': None, 'complete': False, 'chapter_results': [],
            })
    report['execution'] = {
        'python': platform.python_version(), 'requests': requests.__version__,
        'beautifulsoup4': bs4.__version__, 'offline': OFFLINE,
        'cached_sunnah': CACHED_SUNNAH, 'refresh': REFRESH,
        'sha256': {name: file_hash(ROOT / name) for name in
                   ('compare_hadith.py', 'book_selection.json', 'reference_map.json')},
    }
    if quality_path.exists():
        report['execution']['sha256'][quality_path.name] = file_hash(quality_path)
    detail_checks = ROOT / 'source_detail_checks.json'
    if detail_checks.exists():
        for check in json.loads(detail_checks.read_text()).values():
            SOURCE_FILES.update(ROOT / name for name in check['source_files'])
    log_path = ROOT / 'comparison_run.log'
    # Logging begins after getpass; the credential is never written to evidence.
    with log_path.open('w', encoding='utf-8') as log:
        console = sys.stdout

        class Tee:
            def write(self, text):
                console.write(text)
                return log.write(text)

            def flush(self):
                console.flush()
                log.flush()

        with contextlib.redirect_stdout(Tee()):
            print(f"Run started: {report['started_at']}")
            print(f"Script SHA-256: {report['execution']['sha256']['compare_hadith.py']}")
            try:
                # Separate sessions ensure the API key is never sent to Sunnah.com.
                with requests.Session() as api, requests.Session() as sunnah:
                    sunnah.headers['User-Agent'] = 'HadithComparison/1.0 (creed-related book comparison)'
                    for collection in selection['collections']:
                        for book in collection['books']:
                            try:
                                compare_book(api, sunnah, api_key, collection, book, report)
                            except (requests.RequestException, ValueError, KeyError) as exc:
                                result = next(b for b in report['books'] if b['book']['id'] == book['id'])
                                result['enumeration_errors'].append(str(exc))
                                print(f"Book incomplete: {book['id']}: {exc}")
                                save_results(report)
            except (requests.RequestException, ValueError, KeyError, RuntimeError, KeyboardInterrupt) as exc:
                report['run_error'] = str(exc) or 'Interrupted'
                print(f"Run stopped: {report['run_error']}")
            finally:
                report['finished_at'] = utc_now()
                report['sunnah_stop_reason'] = SUNNAH_STOP_REASON
                export_evidence(report)
                print(f"\nCoverage: {report['represented']}/{report['expected']} source narrations; {report['compared']} comparison units")
                print(f"Complete: {report['complete']}")
                print(f"Run finished: {report['finished_at']}")
                print(f'Detailed results saved to {RESULTS.name}')
    names = ['compare_hadith.py', 'book_selection.json', 'reference_map.json',
             'book_comparison_results.json', 'book_comparison_results.csv', 'comparison_run.log']
    names.extend(name for name in ('source_quality_notes.json','source_detail_checks.json') if (ROOT / name).exists())
    manifest = {'algorithm': 'SHA-256', 'created_at': utc_now(),
                'complete': report['complete'],
                'files': {name: file_hash(ROOT / name) for name in names},
                'source_files': report['source_files']}
    (ROOT / 'evidence_manifest.json').write_text(json.dumps(manifest, indent=2))
    return 0 if report['complete'] else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (requests.RequestException, ValueError, KeyError, RuntimeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)
