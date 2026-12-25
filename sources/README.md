# Source snapshots

The adequacy reference data in `src/dpa_review/checks.py` (`ADEQUACY` and
`DPF_ADEQUACY`) rests on the texts in this folder: each entry's decision number,
date of adoption, Official Journal reference, operative provision, scope
conditions, start date and end date. The folder also holds Regulation (EU)
2016/679 and Implementing Decision (EU) 2021/914 on standard contractual
clauses, which the transfer findings cite. Each file is the English expression
of an act as served by the Publications Office of the European Union, retrieved
through its CELEX resource URL:

```
curl -sSL -H "Accept: application/xhtml+xml" -H "Accept-Language: eng" \
  https://publications.europa.eu/resource/celex/<CELEX>
```

Four acts from 2000 to 2003 have no XHTML expression; they were retrieved with
`Accept: text/html`.

`manifest.json` records, for every file, the CELEX number, the Official Journal
reference, the requested and resolved URL, the request headers, the retrieval
time, the time it was last re-fetched and found byte-identical (`rechecked_at`)
and the SHA-256 of the bytes as received. Its `recheck` block records the last
full re-check: every file re-fetched, and the Publications Office's Cellar
searched for later adequacy acts. `TABLE_AS_OF` in `checks.py` is that date, and
`dpa-review-table-age` (or `make table-age`) reports how old it is.

`tests/test_sources.py` checks that every file still matches its recorded hash.
`tests/test_adequacy.py` checks that every adequacy entry cites a file listed
here, that its number, date and Official Journal reference appear in that file,
and that every case in `tests/adequacy_cases.json` quotes its snapshot verbatim.

Rules:

- Never edit a snapshot by hand. A new text is a new retrieval with a new
  manifest entry.
- The Commission's adequacy page served as an index only. No rule rests on it.
- When a decision is adopted, amended, renewed or repealed: snapshot the act,
  add its manifest entry, write the fixture cases in `tests/adequacy_cases.json`
  from its text, then update the entry in `checks.py`, `TABLE_AS_OF` and the
  `recheck` block, and regenerate the docs and the sample packet (`make docs`,
  `make demo`).
- The United Kingdom decisions under Directive (EU) 2016/680 (law enforcement)
  are outside the tool's GDPR scope and are not snapshotted.

## Comparing the table with Cellar

`scripts/check_cellar.py` (or `make cellar-check`) compares the table and these
files with what Cellar serves today: the date, in-force flag and end of validity
of each decision, the acts linked to it, later decisions on adequate protection,
and the SHA-256 of every text. It needs the network, prints a report and changes
no file. The GitHub workflow `adequacy-check` runs the same script when someone
starts it by hand; it has no schedule and publishes nothing.

A reported difference is a question for the owner's legal review, not a
correction. The script reports an act until `manifest.json` names it. It does
not replace the full re-check that `TABLE_AS_OF` records, and a run without
differences does not move that date.

Exit codes: 0 no difference, 1 differences to review, 3 the comparison is
incomplete.

## Texts consulted but not snapshotted

Some citations rest on texts outside the Official Journal: the judgment in
Case C-311/18, EDPB Guidelines 2/2018 and Recommendations 01/2020, and the
California Civil Code sections of the CCPA check. `manifest.json` lists them
under `texts_consulted` with an id, the URL, retrieval time, SHA-256 of the
file as received and the passages checked. They are not stored here. EDPB
guidance is guidance, not law.

The EEA list in `checks.py` rests on three texts listed there as well: European
Council Decision (EU) 2023/2061, whose Article 3 names the 27 Member States, the
EEA Agreement, whose Article 2(b) names the EFTA States, and Decision of the EEA
Joint Committee No 154/2018, which incorporated the GDPR into that Agreement.
`eea_states` records which country codes rest on a text, and `EEA_AS_OF` is the
date they were read. A file under `oj/` is part of the full re-check whose date
is `TABLE_AS_OF`; these texts were read on another date, so they are not stored.
