# AI vendor DPAs: what the existing rules cover

An outline for reviewing the DPA of an AI vendor with the rules this repository already has. It adds no rule and states no new legal requirement. Each rule, with its citation and severity, is in the [rule catalogue](rules.md); each input key is in [input-format.md](input-format.md).

No rule is specific to AI vendors. For the four topics below, the table shows which rules read a related fact, and what stays open after they ran. An open point is a question for the reviewer, not a finding of the tool.

| Topic | Rules that read a related fact | What the rules do not read |
| --- | --- | --- |
| Training on customer data | `art28.process_on_documented_instructions`, `processing.nature_and_purpose`, `ccpa.service_provider_terms` | Whether the DPA allows, limits or excludes the use of customer data to train or improve models |
| Sub-processor lists | `subprocessor.authorization`, `subprocessor.flowdown`, `transfer.subprocessor.<name>` | Whether the list is complete and current, and whether it names the providers of models and hosting |
| Retention | `art28.delete_or_return_on_termination`, `processing.duration`, `ccpa.service_provider_terms` | Retention periods during the term, for example for prompts, outputs, backups and derived data |
| Logging | `processing.data_types`, `art28.security_measures_art32`, `art28.audit_and_inspection_rights` | Whether prompts and outputs are logged, for how long, and who can read the logs |

## Training on customer data

- `art28.process_on_documented_instructions` reads whether the DPA contains the clause on documented instructions. A DPA can record that clause and still hold a separate term on training; the rule is then `PRESENT` and does not mention the term.
- `processing.nature_and_purpose` reads whether the nature and purpose are stated, not what they are. A description can be recorded as text, but the rule does not interpret it.
- `ccpa.service_provider_terms` reads one flag for the service-provider terms that restrict the sale and retention of personal information.

## Sub-processor lists

- `subprocessor.authorization` reads whether the authorisation is specific, general or absent. For a general authorisation, the finding asks the reviewer to confirm that the processor informs the controller of intended changes and gives it the opportunity to object, because the input does not record it.
- `subprocessor.flowdown` reads whether the same data protection obligations are imposed on every sub-processor.
- `transfer.subprocessor.<name>` checks each sub-processor the input lists outside the EEA. A sub-processor that is not in the input is not checked. [`dpa-review-convert`](free-text-extraction.md) therefore asks the reviewer to confirm that the list is complete.

## Retention

- `art28.delete_or_return_on_termination` reads whether data is deleted or returned at the end of the services. It does not read a period.
- `processing.duration` reads whether the duration of the processing is stated.

## Logging

- `processing.data_types` reads whether the types of personal data are listed. Logs can be recorded as a type, as "usage logs" is in [`data/sample_dpa.json`](../data/sample_dpa.json), but the rule only checks that the list is not empty.
- `art28.security_measures_art32` and `art28.audit_and_inspection_rights` read whether those clauses are present. Neither reads a term on logging.

## Before any of this becomes a rule

A rule on one of the open points needs a decision by the repository owner on the legal requirement, its citation, its severity, and the input key it reads ([CONTRIBUTING.md](../CONTRIBUTING.md#adding-a-rule)). None is proposed here.
