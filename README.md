# Arabic Etymological Dictionary Builder

An automated pipeline that constructs a graded, evidence-based Arabic etymological dictionary from the English Wiktionary XML dump. This is the reference implementation accompanying a Data Descriptor manuscript currently under peer review. Full citation details, including the DOI, will be added here upon publication.

The resulting dataset (WIKETYM) is deposited separately — see the paper's Data Availability statement.

## What it does

For each Arabic lemma in the source dump, the pipeline resolves etymological evidence through three ordered layers of decreasing reliability:

1. **Documentary evidence** — structured `{{der}}`/`{{inh}}`/`{{bor}}`/`{{ety}}` etymology templates, corroborated against Wiktionary category labels
2. **Proximate derivation** — explicit morphological relations (verbal noun of, passive participle of, etc.) linking a lemma to a documented Arabic parent form
3. **Root-index inference** — linkage to the best-documented entry sharing the same Semitic root, where no direct evidence exists

Each entry receives a four-grade reliability score (A–D), an explicit epistemic-status flag distinguishing documented assignments from computational inference, and — where evidence permits — a full structured etymology chain capturing relay borrowing across intermediary languages. See the accompanying paper's Methods section for the complete formal specification.

## Requirements

- Python 3.9+
- No external dependencies (standard library only: `re`, `json`, `gzip`, `html`, `dataclasses`, `pathlib`, `logging`, `argparse`, `unicodedata`, `collections`)

## Input

The Arabic section of the English Wiktionary XML dump, pre-filtered to a single-language `arabic_pure.xml` (or `.xml.gz`) file using [WIKIPURE](https://github.com/almoatazb/wikipure) v1.0 ([Al-Said, 2026](https://doi.org/10.5281/zenodo.21429856)), a standalone extraction tool. The corpus and statistics reported in the accompanying paper were built from the dump dated **2026-03** (`WIKTIONARY_DUMP_DATE` in the script); results will differ for other dump dates as Wiktionary's Arabic etymology coverage changes over time. Both plain `.xml` and gzip-compressed `.xml.gz` input are supported.

## Usage

```bash
python wiketym_v1_0_0.py --input arabic_pure.xml.gz --output-dir ./output
```

Run `python wiketym_v1_0_0.py --help` for the full list of options.

## Output

The pipeline writes the full set of distributed files described in the paper's Data Records section, including:

- `arabic_etymdict_lemmas.jsonl` — canonical per-lemma record (recommended entry point for reuse)
- `arabic_etymological_dictionary_{en,ar}.json` — single-word entries in English- and Arabic-labelled editions
- `arabic_etymological_dictionary_{appendix,compounds}.json` — non-Arabic-script and multi-word entries
- `arabic_etymdict_by_{source,stratum}.jsonl` — pre-aggregated grouped views
- `arabic_etymdict_statistics.json` — corpus-level summary statistics
- `arabic_etymdict_sample.json` — curated illustrative sample
- `README.md` (generated) — field glossary for the output data

See the paper's Data Records section for the full field-by-field schema.

## Adapting to other languages

The evidence architecture, reliability grading, and chain-construction logic are language-agnostic by design (see the paper's Background & Summary and Usage Notes). Adapting the pipeline to a new target language requires supplying: (1) a script validator for the target language's writing system, (2) the relevant Wiktionary category filter, and (3) a calibrated temporal/source-stratum taxonomy — the seven-stratum scheme used here is specific to Arabic's documented contact history and is not itself portable.

## Version history

**v1.0.0** (first public release, 2026) — includes three corrections identified during preparation of the accompanying Data Descriptor, each verified against the full corpus and documented with quantified impact in the paper's Technical Validation section:

- **Temporal-depth ordering**: corrected chain step-ordering, which previously placed the entire ancient-world stratum before classical co-Semitic sources instead of elevating only Akkadian specifically (affected 291 entries)
- **Epistemic-status labelling**: corrected root-index-inferred entries being labelled `"documented"` instead of `"presumed"` (affected 2,519 entries)
- **Attestation-passage extraction**: corrected a regular-expression argument-ordering bug that left quoted passage/translation text empty for effectively all parsed citations despite well-formed source data

## License

Code: [MIT License](LICENSE).
Data produced by running this software inherits the CC BY-SA 4.0 license of the source Wiktionary content — see the Data Availability statement in the accompanying paper.

## Citation

If you use this software, please cite:

> Al-Said, A. B. (2026). *WIKETYM: Automated Arabic Etymological Dictionary Builder* (Version v1.0.0) [Computer software]. Zenodo.

A Data Descriptor manuscript accompanying this software and the WIKETYM dataset is currently under peer review. Full citation details for the paper will be added here upon publication.
