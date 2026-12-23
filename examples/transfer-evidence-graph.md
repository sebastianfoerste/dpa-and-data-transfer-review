# DPA Transfer Chain Evidence Graph

**Graph status: BLOCKED**

- Review packet state: `BLOCKED`
- Blocked edges: 5
- Review edges: 0
- Graph SHA-256: `c66a2d7d73a9d1338a3d93c321234824c15996bcdf647133c6ded6da93a98c48`
- Reference data: adequacy table as at 2026-11-14 (17 decisions), EEA list as at 2026-12-22 (30 states). The dates record the last comparison with the sources and imply no legal sign-off.
- External actions: disabled

## Transfer chain

```mermaid
flowchart LR
  N1["FR"]
  N2["JP"]
  N3["US"]
  N4["Analytics KK"]
  N5["Acme SaaS GmbH (synthetic)"]
  N6["Vendor Cloud Inc. (synthetic)"]
  N7["EU Hosting SARL"]
  N8["Support Tools LLC"]
  N5 -->|"appoints_processor: pass"| N6
  N6 -->|"direct_transfer_to: pass"| N1
  N6 -->|"direct_transfer_to: pass"| N2
  N6 -->|"direct_transfer_to: block"| N3
  N6 -->|"appoints_subprocessor: block"| N7
  N6 -->|"appoints_subprocessor: block"| N8
  N6 -->|"appoints_subprocessor: block"| N4
  N7 -->|"processes_in: pass"| N1
  N8 -->|"processes_in: block"| N3
  N4 -->|"processes_in: pass"| N2
```

## Weakest links

| Edge | Status | Relationship | Controls |
| --- | --- | --- | --- |
| processor-direct-to-us | block | direct_transfer_to | transfer.us |
| processor-to-subprocessor-1 | block | appoints_subprocessor | subprocessor.authorization, subprocessor.flowdown |
| processor-to-subprocessor-2 | block | appoints_subprocessor | subprocessor.authorization, subprocessor.flowdown, transfer.subprocessor.support_tools_llc |
| processor-to-subprocessor-3 | block | appoints_subprocessor | subprocessor.authorization, subprocessor.flowdown, transfer.subprocessor.analytics_kk |
| subprocessor-2-to-us | block | processes_in | transfer.subprocessor.support_tools_llc |

## Control remediation queue

| Control | Severity | Affected edges | Reviewer | Required evidence |
| --- | --- | ---: | --- | --- |
| subprocessor.flowdown | HIGH | 3 | Privacy Counsel | Add a clause imposing the same data protection obligations as set out in the DPA on every sub-processor (Art. 28(4)). |
| transfer.subprocessor.support_tools_llc | HIGH | 2 | Privacy Counsel | Record an Art. 45 adequacy basis or an Art. 46 safeguard for Support Tools LLC in US. |
| transfer.us | HIGH | 1 | Privacy Counsel | Record an Art. 45 adequacy basis or an Art. 46 safeguard for US. |

## Review gate

The graph is a deterministic reviewer aid. It does not validate a transfer mechanism, approve a sub-processor, or execute a transfer.
