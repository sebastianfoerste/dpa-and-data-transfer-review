# dpa-and-data-transfer-review

[![CI](https://github.com/sebastianfoerste/dpa-and-data-transfer-review/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/sebastianfoerste/dpa-and-data-transfer-review/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](pyproject.toml)

**Repeatable, cited first-pass DPA review.** Deterministic rules check a structured JSON description of a DPA against GDPR Art. 28 and Chapter V (plus a secondary CCPA check), with a citation on every finding. No network or model calls.

![Terminal output of make demo: the BLOCKED review packet for the synthetic sample DPA](docs/demo.png)

## Quick start

Needs Python 3.10+ and `make`, nothing else.

```bash
git clone https://github.com/sebastianfoerste/dpa-and-data-transfer-review
cd dpa-and-data-transfer-review
make test
make demo   # reviews the synthetic sample, writes examples/
PYTHONPATH=src python3 -m dpa_review.cli --input your-dpa.json --out output
```

The sample is `BLOCKED` by design, so `make demo` ends with `Error 2`. Read its [review packet](examples/review-packet.md) without installing anything.

## What you get

- **A review state:** `BLOCKED` (exit `2`), `NEEDS_REVIEW` (`1`) or `CLEARED_FOR_REVIEW` (`0`). Exit `3` means no state was decided; pipelines should treat every non-zero exit as not cleared.
- **Register mode, SARIF and CI:** review a directory (`--input vendors/`), print SARIF 2.1.0 (`--format sarif`), or run the [GitHub Action](docs/github-action.md).
- **Packet diff:** [`dpa-review-diff`](docs/packet-diff.md) compares two packets after a redline; it is never a gate.

## Reference data

The adequacy table is as at 2026-11-14. The EEA list was compared on 2026-12-22 with its sources. Every rule is at `VERIFY` today. Check citations and decisions before relying on a result.

## Docs

- [Details](docs/readme-details.md): audience, [demo walkthrough](docs/readme-details.md#what-the-demo-produces), [what it checks](docs/readme-details.md#what-it-checks), design, [limitations](docs/readme-details.md#known-limitations)
- [Rule catalogue](docs/rules.md) and [Chapter V decisions](docs/chapter-v-decisions.md)
- [Input format](docs/input-format.md) and [JSON Schema](schema/dpa.schema.json)
- [Conformance suite](docs/conformance.md)
- [Contributing](CONTRIBUTING.md) and [security](SECURITY.md)

## Not legal advice

A first-pass triage tool, not legal advice. Even `CLEARED_FOR_REVIEW` requires a lawyer's sign-off. The review does not read free-text contracts; [facts proposed from a text](docs/free-text-extraction.md) need a person's acceptance first. All bundled examples are synthetic.

## License

MIT. See [`LICENSE`](LICENSE).
