# Reproduce the Sunnah.com paper

This package contains the Python scripts, source snapshots, alignments, reference results, and verification checks for the paper's English-text comparisons. It runs offline after dependencies are installed. No API key is included or needed for reproduction.

## Install and run

Use Python 3.10 or newer. This package was tested with CPython **3.14.10** on Linux. `requirements-lock.txt` records the tested dependency versions; `requirements.txt` retains the original version ranges. Other environments are checked against the same reference results when they run.

On Linux/macOS, from this folder:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-lock.txt
.venv/bin/python reproduce.py
```

On Windows:

```powershell
py -3 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
.venv\Scripts\python.exe reproduce.py
```

Installing dependencies may require internet access. The calculations run with network access blocked. To run only Ibn Mājah:

```sh
.venv/bin/python reproduce.py --ibnmajah
```

Results are written outside this publication folder, in a sibling `reproduction-runs/` directory. To choose another directory, add `--output /path/to/new-directory`. Existing directories and destinations inside this publication folder are refused. Do not use Python's `-O` option: the original verifiers use assertions.

`python reproduce.py --verify-only` checks the release's file hashes without needing third-party packages or running calculations.

## Scripts and studies

The original research scripts are in `snapshot/`, alongside their inputs and reference outputs. Run them through `reproduce.py` to preserve the reference files and enforce offline execution.

| Calculation script | Study / output prefix |
|---|---|
| `compare_hadith.py` | Six-book Dar–Sunnah baseline; `book_comparison_results` |
| `rerun_ibnmajah.py` | Fresh enumeration and independent rescore of the Introduction; `ibnmajah` |
| `compare_knowledge.py` | Abī Dāwūd Knowledge, three sources; `knowledge_results` |
| `compare_muslim_iium.py` | Muslim Faith, three sources; `muslim_iium_results` |
| `compare_bukhari_iium.py` | Bukhārī Tawḥīd, three sources; `bukhari_iium_results` |
| `research_abudawud_sources.py` | Supplemental source investigation; `source_research_results` |

The historical six-book baseline includes Abī Dāwūd's **Book of the Sunnah**, 177 narrations. It remains an input to the source investigation. Use **`knowledge_results.json`**, not the baseline's Abī Dāwūd row, for the paper's Knowledge section.

Baseline coverage is 1,066 of 1,171 Dar records in 1,060 scored units. Muslim has 335 verified Dar–Sunnah units representing 336 of 441 Dar records; unresolved alignments remain unscored. Therefore `compare_hadith.py --offline` intentionally exits with code 1 and reports `complete: false`. The runner accepts this only after its scientific output matches the reference exactly and passes the evidence verifier.

Bukhārī's three-source comparison has 185 units. Muslim has 330 common three-source units and 429 Sunnah–IIUM units. Alignment files record grouping and exclusions; chapter boundaries follow the editions named in each result file. Three-source comparisons use the same cohort for each pair.

## Method and verification

Each full English field is normalized with Unicode NFKC, `casefold()`, and collapsed whitespace. The score is:

```python
100 * difflib.SequenceMatcher(None, first, second, autojunk=False).ratio()
```

The ratio is twice the matched-character count divided by the combined normalized lengths. Argument order is fixed: Dar before Sunnah, Dar before IIUM, and Sunnah before IIUM. SequenceMatcher can depend on order. Means give equal weight to scored units; unrounded scores are saved.

Narrator introductions, blessings, grading, commentary, and transcription defects remain in the inputs. Exact duplicate English fields are included once inside explicitly verified combined-reference groups. Reviewed references establish correspondence; the highest English score is not used to select a match. Arabic supports inherited alignment checks, not the English similarity score. Missing or unresolved comparisons are excluded, not assigned zero. Similarity alone does not establish direct copying, translation quality, or hadith authenticity.

The runner executes the existing method tests and data verifiers, checks source hashes, and compares every scientific result field against the reference, including full texts, alignments, exclusions, scores, chapter means, and extrema. Run dates, runtime metadata, and hashes of regenerated files naturally differ and are verified separately. The Ibn Mājah rerun rebuilds records from cached API/page responses rather than using stored scores.

Outputs include JSON, CSV, calculation logs, and `reproduction_validation.json`. `ibnmajah_summary.json` contains the mean and full texts of the extreme pairs; `ibnmajah_results.csv` contains all 266 pairs. These files are generated only when someone runs the scripts, outside the publication folder. No previous run logs or validation reports are distributed.

## Collect another Dar snapshot

To fetch Ibn Mājah again with your own API key, from this folder:

```sh
.venv/bin/python refresh_daralhadith.py --output ../new-live-fetch
```

The script prompts for the key without displaying it. You can instead provide `--key-file /path/to/private-key-file` or set `HADITH_API_KEY`. The key is not saved in outputs. Use a new output directory each time. Only Dar's Ibn Mājah Introduction is fetched; the Sunnah.com fields stay fixed.

To replay the included source responses without credentials or network access:

```sh
.venv/bin/python refresh_daralhadith.py --offline-cache snapshot/.hadith_cache --output ../fetch-replay
```

This compares against the latest reference and should report zero changes. Another live collection can differ if the source changes again; it produces a new dataset rather than reproducing this paper's frozen results.
