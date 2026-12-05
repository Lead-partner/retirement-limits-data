#!/usr/bin/env python3
"""Compare every populated yearly CSV value with separately retrieved official text.

No expected dollar amounts are embedded here. Evidence is keyed by table, year,
and field. The CSV primary source cannot confirm
itself. Missing/unparsed evidence is reported, never treated as confirmation.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import csv
from collections import Counter, defaultdict
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
import re
import shutil
import subprocess

from source_utils import ROOT, download

IRS = "https://www.irs.gov"
COLA_PDF = IRS + "/pub/foia/ig/tege/cola-table-dci005ma4578824.pdf"
COLA_PAGE = IRS + "/retirement-plans/cola-increases-for-dollar-limitations-on-benefits-and-contributions"
P590A = IRS + "/pub/irs-pdf/p590a.pdf"
P590A_2024 = IRS + "/pub/irs-prior/p590a--2024.pdf"
TSP = "https://www.tsp.gov/hr-payroll-resources/historical-info/"
TRAINING = IRS + "/pub/irs-tege/epchd703.pdf"
NEWS_2027 = IRS + "/newsroom/401k-limit-increases-to-25500-for-2027-ira-limit-remains-7500"

# Older standalone notice PDFs are no longer served; use their IRB HTML editions.
NOTICES = {
    2006: "/irb/2005-45_IRB", 2007: "/irb/2006-46_IRB",
    2008: "/irb/2007-45_IRB", 2009: "/pub/irs-drop/n-08-102.pdf",
    2010: "/pub/irs-drop/n-09-94.pdf", 2011: "/irb/2010-49_IRB",
    2012: "/irb/2011-47_IRB", 2013: "/irb/2012-50_IRB",
    2014: "/irb/2013-49_IRB", 2015: "/irb/2014-48_IRB",
    2016: "/pub/irs-drop/n-15-75.pdf", 2017: "/pub/irs-drop/n-16-62.pdf",
    2018: "/pub/irs-drop/n-17-64.pdf", 2019: "/pub/irs-drop/n-18-83.pdf",
    2020: "/pub/irs-drop/n-19-59.pdf", 2021: "/pub/irs-drop/n-20-79.pdf",
    2022: "/pub/irs-drop/n-21-61.pdf", 2023: "/pub/irs-drop/n-22-55.pdf",
    2024: "/pub/irs-drop/n-23-75.pdf", 2025: "/pub/irs-drop/n-24-80.pdf",
    2026: "/pub/irs-drop/n-25-67.pdf", 2027: "/pub/irs-drop/n-26-66.pdf",
}
TABLES = {
    "ira": "ira-contribution-limits.csv",
    "employer": "employer-plan-limits.csv",
    "simple": "simple-plan-limits.csv",
}
MONEY = r"\$\s*([\d,]+)"


def amount(s):
    return int(s.replace(",", "").replace("$", "").strip())


def normalize(s):
    return " ".join(s.replace("\u00ad", "").split())


class HTML(HTMLParser):
    """Preserve table cells and block boundaries without third-party packages."""

    def __init__(self, text):
        super().__init__(convert_charrefs=True)
        self.tables, self.parts = [], []
        self.table = self.row = self.cell = None
        self.hidden = 0
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.hidden += 1
        if tag == "table":
            self.table = []
        elif tag == "tr":
            self.row = []
        elif tag in ("td", "th"):
            self.cell = []
        if tag in ("p", "h1", "h2", "h3", "li", "tr", "br"):
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)
            if self.cell is not None:
                self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.hidden = max(0, self.hidden - 1)
        if tag in ("td", "th") and self.cell is not None:
            if self.row is not None:
                self.row.append(normalize(" ".join(self.cell)))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            if self.table is not None:
                self.table.append(self.row)
            self.row = None
        elif tag == "table" and self.table is not None:
            self.tables.append(self.table)
            self.table = None
        if tag in ("p", "h1", "h2", "h3", "li", "tr"):
            self.parts.append("\n")


class Evidence:
    def __init__(self):
        self.values = defaultdict(list)

    def add(self, table, year, field, value, url, locator):
        self.values[table, year, field].append((value, url, locator))

    def employer(self, year, field, value, url, locator):
        self.add("employer", year, field, value, url, locator)
        # TSP adopted age-50 catch-ups in 2003, not 2002.
        tsp_field = {"catch_up_age_50_414v": "tsp_catch_up_age_50",
                     "catch_up_age_60_63_414v": "tsp_catch_up_age_60_63"}.get(field)
        if tsp_field and year >= 2003:
            self.add("employer", year, tsp_field, value, url, locator + "; TSP follows § 414(v)")

    def totals(self):
        # Arithmetic from two independently extracted components, not a third quote.
        for (table, year, field), values in list(self.values.items()):
            if table != "ira" or field != "contribution_limit":
                continue
            for base, url, locator in values:
                for catch, other_url, _ in self.values[table, year, "catch_up_age_50"]:
                    if other_url == url:
                        self.add(table, year, "total_if_age_50_or_older", base + catch,
                                 url, locator + "; total computed from source components")


def parse_cola_pdf(text, url, evidence):
    """Use year column positions, including rows whose values wrap over lines."""
    sections = {
        "402(g)(1)": ("employer", "elective_deferral_402g"),
        "415(c)(1)(A)": ("employer", "annual_additions_415c"),
        "414(v)(2)(B)(i)": ("employer", "catch_up_age_50_414v"),
        "414(v)(2)(B)(ii)": ("simple", "catch_up_age_50_414v"),
        "408(p)(2)(E)": ("simple", "elective_deferral"),
        "219(b)(5)(A)": ("ira", "contribution_limit"),
        "219(b)(5)(B)": ("ira", "catch_up_age_50"),
    }
    for page_num, page in enumerate(text.split("\f"), 1):
        lines = page.splitlines()
        header = next((line for line in lines if "Code Section" in line), "")
        years = [(int(m[0]), m.end()) for m in re.finditer(r"\b(?:19|20)\d{2}\b", header)]
        if not years:
            continue
        # Year headers are centered, dollar cells right-aligned. Calibrate their
        # right edges from a complete statutory row, never from dataset values.
        reference = next((line for line in lines if line.lstrip().startswith("402(g)(1) ")), None)
        if reference is None:
            reference = next((line for line in lines if line.lstrip().startswith("219(b)(5)(A) ")), "")
        edges = [m.end() for m in re.finditer(r"\$?\d{1,3}(?:,\d{3})+", reference)]
        if len(edges) != len(years):
            raise ValueError(f"cannot align year columns on PDF page {page_num}")
        years = [(year, edge) for (year, _), edge in zip(years, edges)]
        for i, line in enumerate(lines):
            code = next((code for code in sections if line.lstrip().startswith(code + " ")), None)
            if code is None:
                continue
            block = [line]
            for following in lines[i + 1:]:
                if re.match(r"\s*(?:\d+[.(]|OASDI)", following):
                    break
                block.append(following)
            found = {}
            for part in block:
                for m in re.finditer(r"\$?\d{1,3}(?:,\d{3})+", part):
                    year, end = min(years, key=lambda pair: abs(pair[1] - m.end()))
                    if abs(end - m.end()) <= 4:
                        if year in found and found[year] != amount(m[0]):
                            raise ValueError(f"ambiguous {code}, {year}, PDF page {page_num}")
                        found[year] = amount(m[0])
            table, field = sections[code]
            # The 2002 SIMPLE catch-up is $500 (no comma).
            if code == "414(v)(2)(B)(ii)":
                for part in block:
                    for m in re.finditer(r"(?<!\S)\$?\d{3}(?!\S)", part):
                        year, end = min(years, key=lambda pair: abs(pair[1] - m.end()))
                        if abs(end - m.end()) <= 4:
                            found[year] = amount(m[0])
            # Also $500 IRA catch-ups in 2002–2005.
            if code == "219(b)(5)(B)":
                for part in block:
                    for m in re.finditer(r"(?<!\S)\$?\d{3}(?!\S)", part):
                        year, end = min(years, key=lambda pair: abs(pair[1] - m.end()))
                        if abs(end - m.end()) <= 4:
                            found[year] = amount(m[0])
            for year, value in found.items():
                add = evidence.employer if table == "employer" else lambda y, f, v, u, l: evidence.add(table, y, f, v, u, l)
                add(year, field, value, url, f"PDF p. {page_num}, {code}")


def parse_ira_worksheet(text, url, evidence):
    for line in text.splitlines():
        match = re.match(r"\s*((?:19|20)\d{2})(?:\s+(?:through|or)\s+((?:19|20)\d{2}))?\s+\$([\d,]+)\s+(?:\$([\d,]+)|—)", line)
        if not match:
            continue
        first, last, base, total = match.groups()
        for year in range(int(first), int(last or first) + 1):
            evidence.add("ira", year, "contribution_limit", amount(base), url, "historical contribution-limit worksheet")
            if total:
                evidence.add("ira", year, "catch_up_age_50", amount(total) - amount(base), url, "worksheet total minus base")


def parse_training(text, url, evidence):
    page = next(p for p in text.split("\f") if "SIMPLE 401k plan, contributions" in p and "1997-2000" in p)
    elective, catch = page.split("Catch-up", 1)
    for block, field in ((elective, "elective_deferral"), (catch, "catch_up_age_50_414v")):
        for first, last, value in re.findall(r"(?m)^\s*(\d{4})(?:-(\d{4}))?\s+\$([\d,]+)\s*$", block):
            for year in range(int(first), int(last or first) + 1):
                evidence.add("simple", year, field, amount(value), url, "training p. 7-41, SIMPLE 401(k)")


def parse_notice(text, url, evidence, year):
    text = normalize(text)
    anchor = re.search(rf"Effective January 1, {year}, the limitation on the annual benefit", text)
    if not anchor:
        raise ValueError(f"cannot locate {year} COLA notice body")
    text = text[anchor.start():]
    sections = {
        "402(g)(1)": ("employer", "elective_deferral_402g"),
        "415(c)(1)(A)": ("employer", "annual_additions_415c"),
        "414(v)(2)(B)(i)": ("employer", "catch_up_age_50_414v"),
        "414(v)(2)(E)(i)": ("employer", "catch_up_age_60_63_414v"),
        "414(v)(2)(B)(ii)": ("simple", "catch_up_age_50_414v"),
        "414(v)(2)(E)(ii)": ("simple", "catch_up_age_60_63_414v"),
        "408(p)(2)(E)": ("simple", "elective_deferral"),
    }
    for code, (table, field) in sections.items():
        # Start at the limit's statutory identifier; stop at the next sentence.
        match = re.search(re.escape(code) + r"(?:\(i\)\(III\))?\s+(.*?)(?=\.\s|$)", text)
        if not match:
            continue
        clause = match[1]
        change = re.search(r"(?:increased|increases)(?: in \d{4})? from \$[\d,]+ to " + MONEY, clause)
        unchanged = re.search(r"(?:remains(?: unchanged)?(?: at)?|is) " + MONEY, clause)
        result = change or unchanged
        if result:
            value = amount(result[1])
            if table == "employer":
                evidence.employer(year, field, value, url, f"{year} notice, § {code}")
            else:
                evidence.add(table, year, field, value, url, f"{year} notice, § {code}")


def parse_cola_page(doc, url, evidence):
    labels = {
        ("IRAs", "IRA contribution limit"): ("ira", "contribution_limit"),
        ("IRAs", "IRA catch-up contributions"): ("ira", "catch_up_age_50"),
        ("SIMPLE plans", "SIMPLE maximum contributions"): ("simple", "elective_deferral"),
        ("SIMPLE plans", "Catch-up contributions"): ("simple", "catch_up_age_50_414v"),
        ("401(k), 403(b), profit-sharing plans, etc.", "Elective deferrals"): ("employer", "elective_deferral_402g"),
        ("401(k), 403(b), profit-sharing plans, etc.", "Catch-up contributions"): ("employer", "catch_up_age_50_414v"),
        ("401(k), 403(b), profit-sharing plans, etc.", "Defined contribution plan limit"): ("employer", "annual_additions_415c"),
    }
    for table in doc.tables:
        if not table or len(table[0]) < 2:
            continue
        heading, *years = table[0]
        if not all(re.fullmatch(r"\d{4}", y) for y in years):
            continue
        for label, *values in table[1:]:
            target = labels.get((heading, label))
            if not target:
                continue
            if len(values) != len(years):
                raise ValueError(f"unexpected column count: {heading}/{label}")
            group, field = target
            for year, value in zip(years, values):
                n = re.fullmatch(r"\$?([\d,]+)\**", value)
                if n:
                    if group == "employer":
                        evidence.employer(int(year), field, amount(n[1]), url, f"{heading}/{label}")
                    else:
                        evidence.add(group, int(year), field, amount(n[1]), url, f"{heading}/{label}")
    text = normalize("".join(doc.parts))
    for kind, group in (("SIMPLE plans", "simple"), ("these plans", "employer")):
        pattern = (r"who participate in " + re.escape(kind) + r"\. For (\d{4}), "
                   r"this higher catch-up contribution limit is " + MONEY)
        match = re.search(pattern, text)
        if match:
            field = "catch_up_age_60_63_414v"
            if group == "employer":
                evidence.employer(int(match[1]), field, amount(match[2]), url, "age 60–63 footnote")
            else:
                evidence.add(group, int(match[1]), field, amount(match[2]), url, "age 60–63 footnote")


def parse_tsp(doc, url, evidence):
    table = next(t for t in doc.tables if t and t[0][0] == "Tax year")
    for row in table[1:]:
        if len(row) != 4 or not re.fullmatch(r"\d{4}", row[0]):
            continue
        year = int(row[0])
        for cell, field in zip(row[1:3], ("elective_deferral_402g", "annual_additions_415c")):
            if re.fullmatch(MONEY, cell):
                evidence.employer(year, field, amount(cell), url, "historical contribution-limit table")
        catches = re.findall(MONEY, row[3])
        for value, field in zip(catches, ("catch_up_age_50_414v", "catch_up_age_60_63_414v")):
            evidence.employer(year, field, amount(value), url, "historical catch-up table")


def parse_news(text, url, evidence):
    # Paragraph-specific patterns: no global search for a dataset value.
    paragraphs = [normalize(p).replace("‑", "-").replace("–", "-")
                  for p in text.splitlines() if p.strip()]
    patterns = [
        ("ira", "contribution_limit", r"limit on annual contributions to an Individual Retirement Account remains " + MONEY),
        ("ira", "catch_up_age_50", r"IRA catch-up contribution limit.*?remains " + MONEY),
        ("employer", "elective_deferral_402g", r"employees who participate in 401\(k\).*?Thrift Savings Plan is increased to " + MONEY),
        ("employer", "catch_up_age_50_414v", r"catch-up contribution limit that generally applies for employees aged 50 and over.*?increased to " + MONEY),
        ("employer", "catch_up_age_60_63_414v", r"higher catch-up contribution limit applies for employees aged 60, 61, 62 and 63 who participate in these plans\. For 2027, this higher catch-up contribution limit is " + MONEY),
        ("simple", "elective_deferral", r"amount individuals can generally contribute to their SIMPLE retirement accounts is increased to " + MONEY),
        ("simple", "catch_up_age_50_414v", r"catch-up contribution limit that generally applies for employees aged 50 and over who participate in most SIMPLE plans remains " + MONEY),
        ("simple", "catch_up_age_60_63_414v", r"higher catch-up contribution limit that applies for employees aged 60, 61, 62 and 63 who participate in SIMPLE plans remains " + MONEY),
    ]
    for table, field, pattern in patterns:
        match = next((m for paragraph in paragraphs if (m := re.search(pattern, paragraph))), None)
        if match:
            if table == "employer":
                evidence.employer(2027, field, amount(match[1]), url, "IR-2026-136, 2027 highlights")
            else:
                evidence.add(table, 2027, field, amount(match[1]), url, "IR-2026-136, 2027 highlights")


def extract(path):
    if path.suffix != ".pdf":
        doc = HTML(path.read_text(encoding="utf-8"))
        return "".join(doc.parts), doc
    if shutil.which("pdftotext"):
        result = subprocess.run(["pdftotext", "-layout", str(path), "-"],
                                capture_output=True, text=True, check=True)
        return result.stdout, None
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise RuntimeError("PDF skipped: install poppler-utils (pdftotext) or pypdf") from exc
    return "\f".join(p.extract_text(extraction_mode="layout") for p in PdfReader(path).pages), None


def load_evidence(refresh=False):
    evidence, diagnostics = Evidence(), []
    parsers = {
        COLA_PDF: parse_cola_pdf, P590A: parse_ira_worksheet,
        P590A_2024: parse_ira_worksheet, TRAINING: parse_training,
        COLA_PAGE: parse_cola_page, TSP: parse_tsp, NEWS_2027: parse_news,
    }
    for year, path in NOTICES.items():
        parsers[IRS + path] = lambda text, url, ev, y=year: parse_notice(text, url, ev, y)

    def fetch(url):
        try:
            path = download(url, refresh)
            text, doc = extract(path)
            return url, text, doc, None
        except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
            return url, None, None, str(exc)

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for url, text, doc, error in pool.map(fetch, parsers):
            if error:
                diagnostics.append(f"{url}: {error}")
                continue
            before = sum(map(len, evidence.values.values()))
            try:
                parsers[url](doc if url in (COLA_PAGE, TSP) else text, url, evidence)
                added = sum(map(len, evidence.values.values())) - before
                if not added:
                    diagnostics.append(f"{url}: no recognized evidence; parser/source layout needs review")
            except (ValueError, StopIteration) as exc:
                diagnostics.append(f"{url}: extraction incomplete: {exc}")
    evidence.totals()
    return evidence, diagnostics


def compare(table, row, evidence):
    checks = []
    year, primary = int(row["year"]), row["source_url"]
    for field, value in row.items():
        if field in ("year", "source_url", "retrieved_date") or value == "":
            continue
        candidates = [entry for entry in evidence.values[table, year, field] if entry[1] != primary]
        disagreements = [entry for entry in candidates if entry[0] != int(value)]
        status = "MISMATCH" if disagreements else "confirmed by second source" if candidates else "only one source available"
        checks.append((field, int(value), status, disagreements or candidates))
    return checks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true", help="redownload even fresh cached sources")
    parser.add_argument("--output", type=Path, default=ROOT / "VERIFICATION.md")
    args = parser.parse_args()
    evidence, diagnostics = load_evidence(args.refresh)
    results, counts, row_counts = [], Counter(), Counter()
    for table, filename in TABLES.items():
        with (ROOT / "data" / filename).open(newline="", encoding="utf-8") as stream:
            for row in csv.DictReader(stream):
                checks = compare(table, row, evidence)
                status = "MISMATCH" if any(c[2] == "MISMATCH" for c in checks) else (
                    "only one source available" if any(c[2] == "only one source available" for c in checks)
                    else "confirmed by second source")
                counts.update(c[2] for c in checks)
                row_counts[status] += 1
                results.append((table, row, status, checks))
                print(f"{table} {row['year']}: {status}")
    urls = sorted({row["source_url"] for _, row, _, _ in results} |
                  {u for _, _, _, checks in results for _, _, _, entries in checks for _, u, _ in entries})
    refs = {url: f"S{i}" for i, url in enumerate(urls, 1)}
    lines = ["# Independent contribution-limit cross-check", "",
             f"Generated (UTC): {datetime.now(timezone.utc).isoformat(timespec='seconds')}", "",
             "Scope: every populated numeric value in the IRA, employer-plan and SIMPLE CSVs. "
             "Blank cells, RMD tables, metals, eligibility rules, and row notes are not verified. "
             "Each comparison uses downloaded official text, matched by year and field; the CSV's "
             "primary source URL is excluded as corroboration. A second IRS publication is a second "
             "document, not an independent agency determination. TSP catch-ups from IRS evidence "
             "apply the shared § 414(v) limits from 2003 onward; they do not independently verify TSP administration. "
             "IRA totals are arithmetic from the second source's base and catch-up (worksheet catch-ups "
             "are total minus base), not separate quoted figures. No dollar expectations come from the builder.", "",
             "Sources are cached under `.cache/sources/` for up to 24 hours. Use `--refresh` to bypass the cache. "
             "A missing source, unsupported layout, or missing PDF extractor produces unverified values, "
             "never a confirmation. ‘Only one source available’ means no usable second-source evidence "
             "was extracted by this run; it does not establish that no other official source exists.", "",
             "| Status | Rows | Populated values |", "|---|---:|---:|"]
    for status in ("confirmed by second source", "only one source available", "MISMATCH"):
        lines.append(f"| {status} | {row_counts[status]} | {counts[status]} |")
    lines += ["", "## Source/extraction diagnostics", ""]
    lines += [f"- {d}" for d in diagnostics] or ["None."]
    lines += ["", "## Values needing another source or correction", ""]
    exceptions = []
    for table, row, _, checks in results:
        for field, value, status, entries in checks:
            if status == "confirmed by second source":
                continue
            detail = "; ".join(f"extracted {n} from {refs[u]} ({loc})" for n, u, loc in entries)
            exceptions.append(f"- {table} {row['year']}, `{field}`={value}: **{status}** "
                              f"(primary {refs[row['source_url']]}). {detail}")
    lines += exceptions or ["None."]
    lines += ["", "## Every row (including all single-source rows and mismatches)", "",
              "Each field lists the dataset value and all second-source references with extraction locators. "
              "For MISMATCH, the disagreeing extracted value is shown. A row is confirmed only if every populated field is confirmed.", "",
              "| Table / year | Primary | Status | Field comparisons |", "|---|---|---|---|"]
    for table, row, status, checks in results:
        details = []
        for field, value, field_status, entries in checks:
            if entries:
                citations = "; ".join(f"{refs[u]}: {n} ({loc})" for n, u, loc in entries)
            else:
                citations = "only one source available"
            details.append(f"`{field}`={value}: {field_status} — {citations}")
        lines.append(f"| {table} {row['year']} | {refs[row['source_url']]} | {status} | " + "<br>".join(details) + " |")
    lines += ["", "## Sources", ""]
    lines += [f"- {ref}: <{url}>" for url, ref in refs.items()]
    args.output.write_text("\n".join(line.rstrip() for line in lines) + "\n", encoding="utf-8")
    print(f"Rows: {dict(row_counts)}; values: {dict(counts)}")
    for diagnostic in diagnostics:
        print(f"WARNING: {diagnostic}")
    print(f"Report: {args.output}")
    return int(counts["MISMATCH"] > 0)


if __name__ == "__main__":
    raise SystemExit(main())
