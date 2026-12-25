# README details

The detailed sections of the project [README](../README.md), moved here to keep the README short. The generated rule catalogue is in [rules.md](rules.md).

**Repeatable, cited first-pass DPA review:** the recurring GDPR Art. 28 and Chapter V transfer checks run the same way every time, so a lawyer's time goes to the judgement calls.

**Public-safety posture:** synthetic DPA facts only, cited source provenance, visible review state, a lawyer review gate, and no legal advice.

![Terminal rendering of the full make demo output: the BLOCKED review packet for the synthetic sample DPA](demo.png)

*The complete, unedited terminal output of `make demo` on the bundled synthetic DPA, rendered as an image. The last line is make reporting the CLI's gating exit code `2` (`BLOCKED`). The image renders [`docs/demo.txt`](demo.txt), the captured text, which `make test` checks against the live output.*

## Who it's for

- **In-house privacy and legal teams** with a steady flow of vendor, customer, and sub-processor DPAs (for example at a scaling AI SaaS company) who want the routine checks applied consistently, with a citation on every finding.
- **Privacy operations and legal engineering teams** that need a gate, not just a report: a `BLOCKED` packet exits with code `2`, so it can stop a workflow rather than merely warn.
- **Teams evaluating legal automation** who want to inspect the rules, citations, and tests themselves instead of taking quality claims on trust.

**Not for:** legal advice, autonomous approval, or reading free-text contracts without a person. The review works on a structured JSON description of a DPA ([`dpa-review-extract`](free-text-extraction.md) can propose one from the text for a person to review), and even the best outcome, `CLEARED_FOR_REVIEW`, still requires a lawyer's sign-off.

## Try it now

There is no hosted playground. The fastest way in needs no code and no install: the repository ships a complete sample run, generated from a synthetic DPA with three planted defects, that you can read in the browser.

- [`examples/review-packet.md`](../examples/review-packet.md): the cited checklist, the review state (`BLOCKED`), and a remediation for each open finding ([JSON](../examples/review-packet.json)).
- [`examples/transfer-evidence-graph.md`](../examples/transfer-evidence-graph.md): the transfer chain from controller to processor, sub-processors, and destination countries as a diagram, with its weakest links and a remediation queue routed to reviewer roles ([JSON](../examples/transfer-evidence-graph.json)).
- [`data/sample_dpa.json`](../data/sample_dpa.json): the synthetic input both were generated from.

[What the demo produces](#what-the-demo-produces) walks through the result, and the [Quick start](#quick-start) regenerates it on your machine.

## Quick start

Needs Python 3.10+ and `make`. Nothing else to install: standard library only, no network or model calls.

```bash
git clone https://github.com/sebastianfoerste/dpa-and-data-transfer-review
cd dpa-and-data-transfer-review
make install   # no third-party dependencies, standard library only
make test      # deterministic unit tests
make demo      # prints the packet and writes it, plus the transfer evidence graph, to examples/ (md + json)
make table-age # how old the adequacy table is; --max-age-days N exits 1 when it is older
```

`make demo` runs end to end, offline and deterministically, against the synthetic DPA in `data/sample_dpa.json`. Because the sample is blocked, the CLI exits `2` and `make` then reports the recipe as failed with `Error 2`: that is make passing on the gating exit code, not a crash. `make test` fails if the committed files in `examples/` or the excerpt below drift from what `make demo` produces.

To review your own DPA, describe it in a JSON file that follows the [input contract](input-format.md) (`data/sample_dpa.json` is an example; there is no PDF import, and [facts proposed from plain text or Markdown](#start-from-the-text-of-a-dpa) need a review first), then run the command the `demo` target wraps:

```bash
PYTHONPATH=src python3 -m dpa_review.cli --input path/to/your-dpa.json --out path/to/output
```

## Why this exists

Vendor and DPA review is high-volume, repetitive, and easy to do inconsistently. Every miss, a sub-processor in a third country with no transfer mechanism, no flow-down of obligations, or a missing breach-notification clause, is a real exposure. This encodes the recurring GDPR Article 28 and Chapter V checks as deterministic rules with citations, so the routine checks are applied the same way every time and a lawyer's time goes to the judgement calls.

The thesis is the same one that runs through my other repositories: **legal AI and legal automation quality should be measured and reviewable, not asserted.**

## What the demo produces

The sample DPA contains three deliberately planted defects. The tool catches all three, marks them `HIGH`, and **blocks** the packet (exit code `2`):

```
# Synthetic SaaS Data Processing Agreement review packet

**Review state: BLOCKED**

> BLOCKED: open high-severity findings must be resolved before this DPA can be relied on.

Checks: 21, present 18, missing 3, needs-review 0, open high 3, open medium 0

## Open findings

| Severity | Status | Finding | Citation | Remediation |
| --- | --- | --- | --- | --- |
| HIGH | [missing] | Sub-processor flow-down of data-protection obligations | GDPR Art. 28(4) | Add a clause imposing the same data protection obligations as set out in the DPA on every sub-processor (Art. 28(4)). |
| HIGH | [missing] | Sub-processor transfer: Support Tools LLC (US) | GDPR Art. 28(4) / Art. 44-46 | Record an Art. 45 adequacy basis or an Art. 46 safeguard for Support Tools LLC in US. |
| HIGH | [missing] | International transfer to US | GDPR Art. 44-46 | Record an Art. 45 adequacy basis or an Art. 46 safeguard for US. |
```

The full packet (cleared items included) is committed at [`examples/review-packet.md`](../examples/review-packet.md) and [`examples/review-packet.json`](../examples/review-packet.json) so you can read a real output without running anything.

The [transfer-chain evidence graph](../examples/transfer-evidence-graph.md) maps
controller, processor, sub-processors, and destinations into a reviewable
control graph. Each edge carries the relevant deterministic rule IDs and
citations. The weakest-link view exposes missing flow-down language and
uncovered Chapter V paths while keeping every approval and transfer action
disabled. Its control remediation queue deduplicates each open rule, shows every
affected transfer edge, and routes the required evidence to a named lawyer role.

Fix the three defects in the input (add the flow-down clause, and record SCCs for the direct US transfer and for the US sub-processor), record the transfer impact assessment that SCCs then require, and the packet drops to `NEEDS_REVIEW`: the SCC transfers still go to a lawyer for review. A test asserts exactly this transition.

The CLI also reviews a directory of DPAs as a register (`--input vendors/`), prints SARIF 2.1.0 for code scanning (`--format sarif`), and runs as a [GitHub Action](github-action.md) that fails a check when a DPA is `BLOCKED`.

### Compare the packets after a redline

`dpa-review-diff` compares two `review-packet.json` files and lists the rules that were opened, closed or changed in status or severity, with both review states and the SHA-256 of both sources:

```bash
dpa-review-diff --before first/review-packet.json --after second/review-packet.json --out diff
```

The diff decides no review state and is never a gate: it exits `0` when it was written and `3` when it was not, for example because a packet's review state does not follow from its findings. A closed rule does not show that the DPA was remedied. [`docs/packet-diff.md`](packet-diff.md) explains the output and shows the sample DPA compared with [`data/sample_dpa_redline.json`](../data/sample_dpa_redline.json).

### Start from the text of a DPA

`dpa-review-extract` reads a DPA as plain text or Markdown and proposes facts for the input, each with its clause, line numbers and quote. A person accepts or rejects every fact, and `dpa-review-convert` writes the accepted ones as the input file:

```bash
dpa-review-extract --input data/sample_dpa_text.md --out review
dpa-review-convert --input review/fact-proposal.json --out dpa.json
```

The patterns are fixed wording rules, without a model or the network. No check reads a fact that nobody accepted: `dpa-review` refuses the proposal file, and the conversion fails while a fact is undecided. [`docs/free-text-extraction.md`](free-text-extraction.md) explains the review and the limits.

## AI SaaS legal-team use case

A legal team or reviewer at an AI SaaS company can use this as a privacy review surface before signature:

1. **DPA defects:** the sample packet catches missing sub-processor flow-down and a missing transfer mechanism, both for the direct US transfer and for the US sub-processor. The sample relies on no Art. 46 safeguard, so the transfer impact assessment check does not fire on it.
2. **Transfer mechanism:** the review distinguishes adequacy (including the EU-US Data Privacy Framework), every Art. 46 safeguard, and Art. 49 derogations per destination and sub-processor. Each adequacy finding names the decision and its operative provision, and checks the decision's scope conditions against the facts recorded about the importer.
3. **Transfer impact evidence:** where an Art. 46 safeguard is relied on for a third country with no adequacy decision, a missing transfer impact assessment is an open `MEDIUM` finding that keeps the packet in review. Where the destination's adequacy decision covers only some importers, the finding asks whether the importer is covered instead.
4. **Blocked state:** high-severity findings produce `BLOCKED` and exit code `2`, so the review can stop a workflow rather than merely warn.
5. **Lawyer review:** even a remediated packet moves to review, not autonomous approval.

[`docs/ai-vendor-dpa.md`](ai-vendor-dpa.md) lists which existing rules touch training on customer data, sub-processor lists, retention and logging, and what they leave open.

## What it checks

| Area | Citation | What the rule looks for |
| --- | --- | --- |
| Mandatory processor clauses | GDPR Art. 28(3)(a)-(h) | Documented instructions, confidentiality, security, assistance, deletion/return, audit rights |
| Processing description | GDPR Art. 28(3) | Subject matter, duration, nature and purpose, type of personal data, categories of data subjects. Art. 28(3), first sentence, also requires the contract to set out the obligations and rights of the controller; the input has no key for them and the tool does not check them |
| Sub-processor authorisation | GDPR Art. 28(2) | Specific or general written authorisation. For a general one the input does not record whether the processor must inform the controller of intended changes and give it the opportunity to object, so the finding asks to confirm it |
| Sub-processor flow-down | GDPR Art. 28(4) | The same data protection obligations imposed on sub-processors |
| Breach notification | GDPR Art. 33(2) | Processor-to-controller notice, "without undue delay"; where the wording also states a time limit, the finding asks to confirm that the limit does not allow a later notice |
| International transfers | GDPR Art. 44-49 | EEA vs adequacy (Art. 45) vs Art. 46 safeguards vs Art. 49 derogations, per destination **and** per sub-processor |
| Adequacy decisions | GDPR Art. 45(1), and Art. 45(9) for decisions adopted under Directive 95/46/EC; the decision for the destination, with its operative provision | 15 countries and the European Patent Organisation, each with its decision transcribed from the Official Journal text snapshotted in [`sources/oj`](../sources/oj) ([reference table](rules.md#reference-data), as at 2026-11-14). Where a decision covers only some importers, the facts the input records about the importer decide: Canada (`recipient_type`: private-sector scope, a public body is not covered, a non-profit goes to review), Japan (`recipient_type` and `scope_carve_out`), Korea (`scope_carve_out`) and Israel (`automated_processing`). An unknown condition is `NEEDS_REVIEW` (`HIGH`); a failed one leaves no basis (`HIGH`). Brazil and the Faroe Islands are read as covering every importer, and every Israeli importer as within the State of Israel as defined in accordance with international law (Art. 2): interpretations the finding states with the scope limit. A transfer to the European Patent Organisation (`EPO`) is a Chapter V transfer although its seat is in Munich (Art. 44). With a `review_date`, each decision is read as it applied on that date: the Faroe Islands decision from 15 June 2010 (its Article 7), the others from their date of adoption (interpretation: they set no date of application), the United Kingdom decision through 27 December 2031 (interpretation: "shall expire on 27 December 2031" is read as its last valid day), and a date before an amendment goes to review. For the United Kingdom before its decision, a date up to 31 December 2020 needs no Chapter V mechanism, because Union law still applied there (recital 12 of the decision), and a later one goes to review, because the tool does not model the interim provision under Article 782 of the EU-UK Trade and Cooperation Agreement that the decision refers to (recital 288 and footnote 79). Adequacy recorded for a destination off the list is a missing basis (`HIGH`); for the US before 16 July 2020 it goes to review, because the Privacy Shield decision is not modelled |
| Safeguards for a destination with an adequacy decision | GDPR Art. 45(1), 46(1); the decision for the destination | Art. 46(1) makes a safeguard the basis only in the absence of an adequacy decision. A safeguard recorded for a destination whose decision has no scope limit is covered by the decision: no Art. 46 safeguard and no transfer impact assessment are needed for Chapter V. Where the decision has a scope limit, the United States included (the DPF decision covers only organisations on the Data Privacy Framework List), the finding goes to review and asks whether the importer is within it, unless the recorded facts settle it; if not, the safeguard carries the transfer with a transfer impact assessment (`MEDIUM` until one is recorded, then `LOW`) |
| EU-US Data Privacy Framework | GDPR Art. 45(1); Commission Implementing Decision (EU) 2023/1795, Art. 1 | Treated as an adequacy basis, not an Art. 46 safeguard, so no transfer impact assessment is triggered. Requires the US importer to be recorded as actively certified on the Data Privacy Framework List, with a certification that covers the data transferred: non-HR data, and HR data where HR data is transferred; a coverage the input leaves open is `NEEDS_REVIEW` (`HIGH`). A finding the DPF may carry tells the reviewer to re-check the decision's status: the General Court dismissed the action for its annulment (Latombe v Commission, T-553/23, judgment of 3 September 2025), and EUR-Lex records an appeal (Case C-703/25 P). A destination on the tool's adequacy list (for example GB or CH) that is recorded as relying on the DPF or an Art. 49 derogation goes to review, pointing back to its adequacy decision, unless the recorded facts take the importer outside that decision. A certification recorded for a US importer beside another mechanism is read too: a safeguard finding asks to confirm it, a derogation goes to review, and a transfer with no mechanism or with `adequacy` stays open and points to it |
| Art. 49 derogations | GDPR Art. 49; EDPB Guidelines 2/2018 on derogations of Article 49 under Regulation 2016/679 (adopted 25 May 2018), section 1 | Derogations apply only where there is no adequacy decision or Art. 46 safeguard, and are interpreted restrictively; a transfer that occurs regularly within a stable relationship can basically be deemed systematic and repeated. Recital 111 expressly limits only the contract and legal-claims derogations (Art. 49(1)(b), (c), (e)) to occasional transfers, and the second subparagraph of Art. 49(1) requires a transfer that is not repetitive; the guidelines read the other derogations as exceptions too. As a conservative default for the ongoing transfers a DPA governs, the tool rates a derogation `HIGH`/missing, like a transfer with no mechanism, unless the transfer is recorded as occasional and not repetitive; then it goes to review |
| Standard Contractual Clauses | GDPR Art. 46(2)(c); Commission Implementing Decision (EU) 2021/914 of 4 June 2021 on standard contractual clauses for the transfer of personal data to third countries | An SCC transfer goes to review: confirm the SCCs, a transfer impact assessment and any supplementary measures. For the US, the finding adds that a DPF-certified importer can be recorded as `dpf` instead. With a `review_date` before 27 June 2021 the finding does not name Decision 2021/914 as the source of the clauses, because it was not yet in force, and asks whether they are those of Decision 2001/497/EC or 2010/87/EU; up to 27 December 2022 it notes the conditions on which those earlier clauses still counted (Art. 4(4) of Decision 2021/914) |
| Other Art. 46 safeguards | GDPR Art. 46(2)(a), (b) with Art. 47, (d), (e) with Art. 40(3), (f) with Art. 42(2); Art. 46(3)(a), (b) | Binding corporate rules, an instrument between public authorities or bodies, standard clauses adopted by a supervisory authority, a code of conduct or a certification with the importer's binding and enforceable commitments, and clauses or administrative arrangements authorised by the competent supervisory authority. The tool cannot verify an approval, an authorisation or a commitment, so each goes to review with what to confirm, and needs a transfer impact assessment like the SCCs |
| Transfer impact assessment | GDPR Art. 46 (CJEU C-311/18); EDPB Recommendations 01/2020 on measures that supplement transfer tools to ensure compliance with the EU level of protection of personal data, version 2.0 (adopted 18 June 2021) | Recorded TIA, with any supplementary measures, where an Art. 46 safeguard is relied on for a destination or sub-processor in a third country with no adequacy decision. For a destination whose decision has a scope limit, the United States included, the transfer finding asks for it instead, if the importer is outside the decision's scope |
| US service-provider terms | Cal. Civ. Code §§ 1798.140(ag), 1798.100(d) (CCPA, as amended by the CPRA) | Service-provider restrictions where US personal information is in scope |

Every yes/no fact the checks read is a JSON boolean (`true`/`false`); an omitted or `null` fact counts as not recorded, and any other value is refused with exit `3`. Every input is checked against the input contract in [`docs/input-format.md`](input-format.md) before any rule runs, so an unknown key is refused, and so is a wrong type in the keys no check reads: `roles_defined` and `breach_notification.controller_notifies_authority_art33`, which are only recorded, and `controller`, `processor` and a sub-processor's `purpose`, which only label the evidence graph. `processing.subject_matter`, `processing.duration` and `processing.nature_and_purpose` take a short description or `true`; `false`, an empty string or `null` counts as not stated, and a string that reads as yes or no, such as `"false"`, is refused with exit `3`. `processing.data_types`, `processing.data_subjects` and `transfers.destinations` are lists of non-empty strings. Country codes, in destinations and as keys under `transfers`, are upper-case ISO 3166-1 alpha-2 codes, and a country recorded twice is refused. The one exception is `EPO`, the European Patent Organisation, which is accepted as a direct destination and as a sub-processor's country. The tool has a code only for the European Patent Organisation. A transfer to another international organisation (GDPR Art. 44) is not checked, for a direct destination or a sub-processor; do not record it under its seat country.

The facts a decision's scope turns on are recorded per destination under `transfers` (`recipient_type`, `scope_carve_out`, `automated_processing`, keyed by country code) or on the sub-processor entry; [`docs/rules.md`](rules.md#scope-conditions) lists which decision reads which fact and the interpretation behind it. `review_date` (`YYYY-MM-DD`) reads each adequacy decision as it applied on that date, and dates the clauses of an `sccs` transfer outside the EEA; without it the decisions are read as the table states them.

For a `dpf` transfer, and for a US importer on any other mechanism while the DPF decision applies, the input records the importer's DPF List entry as `dpf_certified` (an active certification), `dpf_covers_non_hr_data` and `dpf_covers_hr_data`: on the sub-processor entry, or keyed by country under `transfers` for direct transfers. `processing.includes_non_hr_data` and `processing.includes_hr_data` record whether each type of data is transferred; if one is omitted and the certification is not recorded as covering that type, the transfer is flagged for review. If both are recorded as `false`, which leaves no data to transfer, a DPF transfer with a recorded certification also goes to review. For a `derogation_art49` transfer, `occasional_and_not_repetitive` (on the sub-processor entry, or keyed by country under `transfers`) records an occasional, non-repetitive transfer.

A transfer mechanism is one of `none`, `adequacy`, `sccs`, `bcr`, `public_bodies_instrument` (Art. 46(2)(a)), `sa_standard_clauses` (Art. 46(2)(d)), `code_of_conduct` (Art. 46(2)(e)), `certification` (Art. 46(2)(f)), `authorised_clauses` (Art. 46(3)(a)), `administrative_arrangement` (Art. 46(3)(b)), `dpf` or `derogation_art49`.

Each rule records whether its citation has been checked against the primary source: `VERIFIED` (with the date and the source URL), `VERIFY` or `VERIFY_PINPOINT`. Every rule is at `VERIFY` today. Only the repository owner sets `VERIFIED` or `VERIFY_PINPOINT`. The status is in the [rule catalogue](rules.md#citation-status), the JSON packet (`citation_status`) and the SARIF log, and it changes no review state or exit code.

Reference data (EEA members, adequacy decisions, valid mechanisms) is explicit and citeable in [`src/dpa_review/checks.py`](../src/dpa_review/checks.py). Every adequacy decision on the list rests on its Official Journal text, snapshotted with its URL, retrieval date and SHA-256 under [`sources/`](../sources/); tests check each decision's number, date, Official Journal reference and operative provision against the snapshot. On 2026-11-14 every snapshot was re-fetched unchanged and no later adequacy act was found; `make table-age` reports how old that check is, and `make cellar-check` compares the table with Cellar for a person to review ([`sources/README.md`](../sources/README.md#comparing-the-table-with-cellar)). The EEA list was compared on 2026-12-22 with European Council Decision (EU) 2023/2061, which names the 27 EU Member States, and with the EEA Agreement. Every packet, register summary, SARIF log and transfer evidence graph names the dates of both lists. [`docs/rules.md`](rules.md#reference-data) prints them with their sources, and [`docs/chapter-v-decisions.md`](chapter-v-decisions.md) records the transfer decisions and their sources. Decisions are adopted, amended and challenged after these dates, so re-check the decision before relying on a result.

DPF litigation: the General Court dismissed the action against the DPF decision in Latombe v Commission (T-553/23) on 3 September 2025. An appeal was brought on 31 October 2025 (Case C-703/25 P); no decision on it was found on 14 November 2026, when the Publications Office's Cellar held only the notice of appeal (CELEX 62025CN0703) and no judgment, order or Opinion. The Court's own register was not read.

## How it is built

- **Deterministic.** Same input, same packet, every time. There is a test for it. No model calls, no network.
- **Cited.** Every finding carries a GDPR/CCPA citation; nothing is asserted without a reference.
- **Reviewable.** Output is a packet with an explicit state and a remediation column, designed to hand to a lawyer, never to replace one.
- **Gating.** `BLOCKED` -> exit `2`, `NEEDS_REVIEW` -> exit `1`, `CLEARED_FOR_REVIEW` -> exit `0`, so it can sit in a pipeline. Exit `3` means the CLI decided no review state: the input could not be read, it breaks the input contract (for example a misspelt key, a recorded flag that is not `true`/`false`, or categories of data subjects given as one string instead of a list), the command line was wrong, or the review raised an error. A failure before the CLI starts, such as a broken installation, exits `1` as any Python program does, so a pipeline should treat every non-zero exit as not cleared. `make demo` prints the CLI's exit code as `Error N` (`Error 2` for the blocked sample), but make itself exits `2` for any failing recipe, so run the CLI directly to read the gating code.

```
src/dpa_review/
  checks.py   # the rules and the adequacy table: each rule maps a feature of the DPA to a citation + severity
  citations.py # the citation status of each rule and the texts to check it against
  review.py   # engine: runs the rules, decides the review state, renders the packet
  transfer_graph.py # transfer-chain evidence graph and weakest-link analysis
  contract.py # the input contract, checked before any rule runs
  facts.py    # the input facts each rule reads, for evidence quotes and line numbers
  register.py # reviews a directory of DPAs and summarises the register
  sarif.py    # SARIF 2.1.0 output
  cli.py      # python -m dpa_review.cli --input data/sample_dpa.json --out examples
  diff.py     # dpa-review-diff: what changed between two review packets
  extract.py  # dpa-review-extract: proposes facts from the text of a DPA for a person to review
  countries.py # the country names the extractor reads
  convert.py  # dpa-review-convert: the accepted facts as structured input
  table_age.py # dpa-review-table-age: how old the adequacy table is
action.yml               # the GitHub Action, run by scripts/github_action.py
schema/dpa.schema.json   # the input contract as JSON Schema
sources/                 # Official Journal snapshots of the adequacy decisions, with their manifest
data/sample_dpa.json     # synthetic DPA with three planted defects
data/sample_dpa_redline.json # the same DPA after a redline, for the packet diff
data/sample_dpa_text.md  # synthetic DPA text for the fact extractor
scripts/check_cellar.py  # compares the adequacy table with Cellar, by hand only; changes no data
examples/                # committed sample output (md + json), checked by tests/test_examples.py
docs/demo.txt            # captured `make demo` output that docs/demo.png renders, also checked there
tests/                   # deterministic tests, standard-library unittest
```

## Scope and disclaimers

This is a **first-pass triage** tool over a structured representation of a DPA. The review does not read free-text contracts, and facts proposed from a text need a person's decision first. The tool does not give legal advice and does not establish a lawyer-client relationship. It is designed to make a lawyer faster, not to remove the lawyer. Every bundled example is synthetic; there is no client data, privileged material, or personal data in this repository.

## License

MIT. See [`LICENSE`](../LICENSE).

## Legal judgment and its review
AI tools assisted the implementation, including the transcription of the adequacy reference
data, which tests check against the Official Journal snapshots in `sources/oj`. The judgment
calls (which GDPR Article 28 and Chapter V checks to run, the review-state thresholds, and every
reading marked as an interpretation) are recorded as choices for a lawyer to confirm. The point
of this repository is not code volume; it is showing how legal judgment can be made structured,
testable, and reviewable.

## Business use case
A scaling AI SaaS company receives recurring vendor, customer, and sub-processor
reviews. The questions repeat, but the risk is not zero. This shows how first-pass
privacy review becomes structured, cited, and reviewable while preserving escalation,
source visibility, and human judgment.

## Known limitations
A public-safe prototype, not legal advice.
1. Operates over a structured representation of a DPA, not free-text contracts. The extractor only proposes
   facts from English text, misses clauses in unusual words, and needs a review by a person.
2. The adequacy reference data was last checked against the Official Journal on
   2026-11-14. It does not update itself: re-check a decision before any real use.
   Scope conditions are checked only as far as the input records the importer's
   facts; Brazil's and the Faroe Islands' limits, Article 2 of the Israeli decision
   and the Canadian recital 5 on employment data are stated, not checked, and the
   decisions' earlier versions are not modelled. Adequacy decisions under the Law
   Enforcement Directive (EU) 2016/680, such as the United Kingdom's, are out of scope.
3. One jurisdiction lens (GDPR + a CCPA secondary check).
4. No integration with a real CLM or ticketing system.
Next production step: current adequacy data as a maintained source, and CLM integration.
