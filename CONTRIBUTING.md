# Contributing

This is a personal, public-safe prototype. Contributions, corrections, and issues are welcome — especially on citation accuracy and the reference data (EEA members, adequacy decisions, valid transfer mechanisms).

## Ground rules

1. **Synthetic data only.** Never add real client data, privileged material, negotiation history, or personal data. Pull requests that introduce non-synthetic data will be closed.
2. **Deterministic by default.** Rules must produce the same output for the same input. No network calls and no model calls in the checks or the engine.
3. **Cited findings.** Every rule must carry a specific, verifiable citation (GDPR Article, CCPA/CPRA section, or a named decision). A finding without a citation is a bug.
4. **Not legal advice.** Keep the framing as a review/triage packet. Do not add language that asserts a legal conclusion.

## Working on it

```bash
make install   # standard library only
make test      # must pass before any PR
make demo      # regenerate examples/ if rule output changed
```

If a change alters rule output, run `make demo` and commit the regenerated `examples/` files (review packet and transfer evidence graph, md and json) in the same PR, and update the packet excerpt in [`docs/readme-details.md`](docs/readme-details.md#what-the-demo-produces), so the committed sample stays truthful. `make test` fails until they match. If the printed packet changes, also capture the real output with `make demo > docs/demo.txt 2>&1`, re-render `docs/demo.png` from that file with `python3 scripts/render_demo.py` (it needs Pillow, which the review itself never imports; never edit or mock up the image), and record both files with `sha256sum demo.txt demo.png > demo.sha256` in `docs/`. `make test` fails until the text matches the demo and the recorded hashes match both files.

## Changing the adequacy reference data

The adequacy table in `src/dpa_review/checks.py` rests only on Official Journal texts snapshotted under `sources/oj`. When a decision is adopted, amended, renewed or repealed:

1. Snapshot the act from its CELEX resource URL and add its manifest entry ([`sources/README.md`](sources/README.md)). Never edit a snapshot by hand.
2. Write the cases in `tests/adequacy_cases.json` from the text first, each quoting the provision it rests on.
3. Update the entry, `TABLE_AS_OF` and the manifest's `recheck` block, mark every reading that is not the text itself as an interpretation, then run `make docs`, `make demo` and `make test`.

`make table-age` reports how many days have passed since the table was last checked as a whole. `make cellar-check` compares the table with Cellar and reports differences for the owner to review; it needs the network and changes no file.

The EEA list rests on the texts that `sources/manifest.json` lists with `eea_states`. When it changes, or is compared with its sources again, update those entries, `EEA_AS_OF` and the date in the README and `docs/readme-details.md` together, then run `make docs`, `make demo` and `make test`.

Organisation names in structured synthetic data (`data/`, `examples/`, `tests/fixtures/`, `tests/adequacy_cases.json`) must be invented and listed in `tests/fictional_organisations.json`; `make test` fails on any other name.

## Adding a rule

1. Add a check function in `src/dpa_review/checks.py` returning one or more `Finding`s, each with a citation and severity.
2. Register it in `ALL_CHECKS`.
3. Add an entry to `RULE_CITATIONS` in `src/dpa_review/citations.py` that names the texts to check the citation against, by their id in `sources/manifest.json`. A new rule starts at `VERIFY`.
4. Add a test in `tests/test_review.py` covering both the present and the missing case.
5. Run `make docs`, `make demo` and `make test`.

## Changing the fact extractor

`src/dpa_review/extract.py` proposes facts from the text of a DPA ([`docs/free-text-extraction.md`](docs/free-text-extraction.md)). A pattern may only propose: no change may let a fact reach a check without a person's decision. Where wording is negative, optional or unclear, list it under `to_check` instead of proposing a fact. Add a test for the wording that matches and one for the closest wording that must not, then run `make docs`. A new key of the input contract needs a pattern or an entry in `NEVER_PROPOSED`.

## Citation status

`src/dpa_review/citations.py` records how far each rule's citation has been checked against the primary source. Only the repository owner sets `VERIFIED` or `VERIFY_PINPOINT`. For a wrong citation, open a [citation correction](https://github.com/sebastianfoerste/dpa-and-data-transfer-review/issues/new?template=citation-correction.yml). For a citation you checked and found right, open a blank issue with the rule, the exact citation and the passage you read. The owner records the check by adding a `VerifiedCitation` to the rule's entry, with the exact citation text, the date (`YYYY-MM-DD`) and the URL that `sources/manifest.json` lists for the text, updates the status sentence in the README and `docs/readme-details.md`, and then runs `make docs`, `make demo` and `make test`. A recorded check also appears in the printed packet, so the captured demo in `docs/` changes with it, and so does the excerpt in `docs/readme-details.md` if the finding is open in the sample (see [Working on it](#working-on-it)). If the citation text changes later, the finding falls back to the status of its rule. Then remove the record, or check the new citation and replace it.

## Reporting an issue

Good issues are specific: the rule, the citation you think is wrong, and the corrected reference. Citation fixes are the most valuable contribution here.

The issue forms ask for exactly that: a [citation correction](https://github.com/sebastianfoerste/dpa-and-data-transfer-review/issues/new?template=citation-correction.yml), a [rule request](https://github.com/sebastianfoerste/dpa-and-data-transfer-review/issues/new?template=rule-request.yml) or a [bug report](https://github.com/sebastianfoerste/dpa-and-data-transfer-review/issues/new?template=bug.yml). An input that comes out with a better review state than its facts warrant is a security issue: report it privately, as [SECURITY.md](SECURITY.md) describes.

Everyone taking part is expected to follow the [Code of Conduct](CODE_OF_CONDUCT.md).
