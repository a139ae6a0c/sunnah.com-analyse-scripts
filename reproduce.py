"""Recompute the study in a new directory, verify it, and compare frozen results."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
SNAPSHOT = ROOT / 'snapshot'


def verify_release():
    manifest = json.loads((ROOT / 'release_manifest.json').read_text(encoding='utf-8'))
    for name, expected in manifest['files'].items():
        path = (ROOT / name).resolve()
        if not path.is_relative_to(ROOT) or not path.is_file():
            raise RuntimeError(f'Missing or invalid release file: {name}')
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise RuntimeError(f'Release file has changed: {name}')
    return len(manifest['files'])


def compare_result(output, name):
    reference = json.loads((SNAPSHOT / name).read_text(encoding='utf-8'))
    actual = json.loads((output / name).read_text(encoding='utf-8'))
    # Only run metadata changes; compare all source text, alignments, statuses,
    # exclusions, individual scores and aggregates without rounding or tolerance.
    metadata = {'execution', 'started_at', 'finished_at', 'created_at', 'input_hashes'}
    reference = {key: value for key, value in reference.items() if key not in metadata}
    actual = {key: value for key, value in actual.items() if key not in metadata}
    if actual != reference:
        raise RuntimeError(f'Recomputed scientific data differ from the reference: {name}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ibnmajah', action='store_true', help='Rerun only the 266 Ibn Majah Introduction narrations.')
    parser.add_argument('--output', type=Path, help='New output directory; must not already exist.')
    parser.add_argument('--verify-only', action='store_true', help='Verify release file hashes without recomputing.')
    args = parser.parse_args()
    if sys.version_info < (3, 10):
        parser.error('Python 3.10 or newer is required; see README for the tested version.')
    if sys.flags.optimize:
        parser.error('Run without -O: assertions are required by the evidence verifiers.')
    count = verify_release()
    print(f'PASS: {count} release file hashes.', flush=True)
    if args.verify_only:
        return
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    output = (args.output or ROOT.parent / 'reproduction-runs' / stamp).resolve()
    if output.exists() or output.is_relative_to(ROOT):
        parser.error('Choose a new output directory outside the publication folder. Existing files are never overwritten.')
    # Copy only manifested snapshot files. Never inherit arbitrary local files.
    manifest = json.loads((ROOT / 'release_manifest.json').read_text(encoding='utf-8'))
    output.mkdir(parents=True)
    for name in manifest['files']:
        relative = Path(name)
        if relative.parts[0] == 'snapshot':
            target = output / Path(*relative.parts[1:])
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / relative, target)
    env = dict(os.environ)
    env.pop('HADITH_API_KEY', None)
    env.pop('PYTHONOPTIMIZE', None)
    env['PYTHONUTF8'] = '1'
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    events = []

    def run(script, *options, allowed=(0,)):
        print('Running ' + ' '.join((script, *options)), flush=True)
        log = output / (Path(script).stem + '.console.log')
        command = [sys.executable, '-X', 'utf8', '-B', str(ROOT / 'offline_execute.py'), str(output / script), *options]
        with log.open('w', encoding='utf-8') as stream:
            process = subprocess.run(command, cwd=output, env=env, stdout=stream, stderr=subprocess.STDOUT)
        events.append({'script': script, 'arguments': list(options), 'exit_code': process.returncode, 'log': log.name})
        if process.returncode not in allowed:
            raise RuntimeError(f'{script} failed ({process.returncode}). See {log}\n' + log.read_text(encoding='utf-8')[-2000:])

    run('test_method.py')
    # Run the requested book first, before any full-study outputs are regenerated.
    run('rerun_ibnmajah.py')
    print((output / 'rerun_ibnmajah.console.log').read_text(encoding='utf-8').strip(), flush=True)
    matched = ['Ibn Majah: all 266 records, scores, 24 chapter summaries and book summary']
    if not args.ibnmajah:
        # The historical baseline intentionally reports incomplete Muslim mapping
        # with exit 1. Accept it only after the complete scientific result matches.
        run('compare_hadith.py', '--offline', allowed=(0, 1))
        compare_result(output, 'book_comparison_results.json')
        run('verify_evidence.py')
        matched.append('book_comparison_results.json')
        for script, verifier, result, options in (
            ('compare_knowledge.py', 'verify_knowledge.py', 'knowledge_results.json', ('--data-only',)),
            ('compare_muslim_iium.py', 'verify_muslim_iium.py', 'muslim_iium_results.json', ('--data-only',)),
            ('compare_bukhari_iium.py', 'verify_bukhari_iium.py', 'bukhari_iium_results.json', ()),
            ('research_abudawud_sources.py', 'verify_source_research.py', 'source_research_results.json', ('--data-only',)),
        ):
            run(script)
            compare_result(output, result)
            run(verifier, *options)
            matched.append(result)
    summary = json.loads((output / 'ibnmajah_summary.json').read_text(encoding='utf-8'))
    validation = {'passed': True, 'finished_at': datetime.now(timezone.utc).isoformat(),
                  'mode': 'ibnmajah' if args.ibnmajah else 'all', 'python': sys.version,
                  'network_disabled': True, 'verified_release_files': count,
                  'matched_results': matched, 'steps': events,
                  'ibnmajah': {key: summary[key] for key in ('count', 'chapter_count', 'mean_similarity', 'matches_reference')},
                  'output_files': {str(path.relative_to(output)): hashlib.sha256(path.read_bytes()).hexdigest()
                                   for path in sorted(output.iterdir()) if path.is_file()}}
    (output / 'reproduction_validation.json').write_text(json.dumps(validation, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'PASS: all requested results reproduced. Outputs: {output}', flush=True)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError) as error:
        print(f'ERROR: {error}', file=sys.stderr)
        sys.exit(1)
