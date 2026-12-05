# Changelog

## 2027.1.0 — 2026-12-05

- Extend all three yearly contribution-limit tables through 2027 using [IRS Notice 2026-66](https://www.irs.gov/pub/irs-drop/n-26-66.pdf), announced in [IR-2026-136](https://www.irs.gov/newsroom/401k-limit-increases-to-25500-for-2027-ira-limit-remains-7500) on 12 November 2026. Record 2026-12-05 retrieval dates. TSP uses the notice's shared § 402(g)/§ 414(v) limits because the historical TSP table has not yet tabulated 2027.
- Correct the SIMPLE age-50 catch-up for **2020, 2021, and 2022 from $3,500 to $3,000**. The independent check found these discrepancies in [Notice 2019-59](https://www.irs.gov/pub/irs-drop/n-19-59.pdf), [Notice 2020-79](https://www.irs.gov/pub/irs-drop/n-20-79.pdf), and [Notice 2021-61](https://www.irs.gov/pub/irs-drop/n-21-61.pdf), each under § 414(v)(2)(B)(ii). The [IRS historical COLA table](https://www.irs.gov/pub/foia/ig/tege/cola-table-dci005ma4578824.pdf), page 1, agrees. Re-read and date the corrected rows 2026-12-05, retaining the COLA PDF as primary and adding the notices.
- Clarify SIMPLE notes: certain eligible employers' higher limits are separately published ($18,100 for 2026; $19,100 for 2027), so remove the blanket description as 110% of the regular limit. These amounts remain outside the numeric columns.
- Add downloaded official-source comparisons and a dated `VERIFICATION.md` report. Explicitly report single-source values and mismatches; structural validation alone does not establish historical accuracy. RMDs, metals, eligibility rules, and notes are outside this cross-check.
- Add a weekly/manual source-link and cross-check workflow, with IRS 403 retry/warning handling, mismatch failures, and an artifact for each verification report. Add 2027 loader/data assertions and offline checker regression tests.
- Update coverage, version, release date, and maintenance instructions. Preserve MIT code and CC BY 4.0 data licenses.
