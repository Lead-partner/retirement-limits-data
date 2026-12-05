#!/usr/bin/env python3
"""Validate dataset.json against schema rules and the derived CSVs."""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
sys.path.insert(0, str(ROOT / "src" / "python"))
from retirement_limits import (  # noqa: E402
    employer_plan_limit,
    ira_limit,
    load_dataset,
    metal_fineness,
    rmd_amount,
    rmd_denominator,
    single_life_expectancy,
)

errors: list[str] = []


def check(cond: bool, msg: str) -> None:
    if not cond:
        errors.append(msg)


def main() -> int:
    dataset = load_dataset()
    meta = dataset["meta"]
    check(meta["retrieved_date"] == "2026-12-05", "unexpected retrieved_date")
    check(meta["version"] == "2027.1.0", "dataset version")
    check(meta["last_updated"] == "2026-12-05", "last_updated")
    for name, start in (("ira_contribution_limits", 1997), ("employer_plan_limits", 1987), ("simple_plan_limits", 1997)):
        check(meta["coverage_years"][name] == [start, 2027], f"coverage {name}")
        for row in dataset[name]:
            if row["year"] == 2027:
                check(row["sources"][0]["url"].endswith("/n-26-66.pdf"), f"2027 notice {name}")
                check(all(s["retrieved_date"] == "2026-12-05" for s in row["sources"]), f"2027 retrieval {name}")
    check(meta["license_data"] == "CC-BY-4.0", "data license")
    check(meta["license_code"] == "MIT", "code license")
    check("disclaimer" in meta and len(meta["disclaimer"]) > 80, "missing disclaimer")

    ira = dataset["ira_contribution_limits"]
    years = [r["year"] for r in ira]
    check(years == list(range(1997, 2028)), f"IRA years {years[0]}-{years[-1]}")
    for row in ira:
        check(isinstance(row["contribution_limit"], int) and row["contribution_limit"] > 0, f"IRA limit {row['year']}")
        check(row["sources"] and all(s.get("url") and s.get("retrieved_date") for s in row["sources"]), f"IRA sources {row['year']}")
        if row["catch_up_age_50"] is None:
            check(row["year"] <= 2001, f"unexpected missing IRA catch-up {row['year']}")
            check(row["total_if_age_50_or_older"] is None, f"total set without catch-up {row['year']}")
        else:
            check(row["total_if_age_50_or_older"] == row["contribution_limit"] + row["catch_up_age_50"], f"IRA total {row['year']}")

    # Anchors from the 13 Nov 2026 source read
    anchors = {
        1997: (2000, None),
        2002: (3000, 500),
        2005: (4000, 500),
        2006: (4000, 1000),
        2008: (5000, 1000),
        2013: (5500, 1000),
        2019: (6000, 1000),
        2023: (6500, 1000),
        2024: (7000, 1000),
        2025: (7000, 1000),
        2026: (7500, 1100),
        2027: (7500, 1100),
    }
    by_year = {r["year"]: r for r in ira}
    for year, (limit, catch) in anchors.items():
        check(by_year[year]["contribution_limit"] == limit, f"IRA {year} limit")
        check(by_year[year]["catch_up_age_50"] == catch, f"IRA {year} catch-up")

    emp = {r["year"]: r for r in dataset["employer_plan_limits"]}
    check(list(emp) == list(range(1987, 2028)), "employer year range")
    emp_anchors = {
        1987: (7000, None, None, None),
        1990: (7979, None, None, None),
        2002: (11000, 1000, None, 40000),
        2022: (20500, 6500, None, 61000),
        2025: (23500, 7500, 11250, 70000),
        2026: (24500, 8000, 11250, 72000),
        2027: (25500, 8500, 11750, 75000),
    }
    for year, (elective, c50, c60, add) in emp_anchors.items():
        r = emp[year]
        check(r["elective_deferral_402g"] == elective, f"402g {year}")
        check(r["catch_up_age_50_414v"] == c50, f"414v 50 {year}")
        check(r["catch_up_age_60_63_414v"] == c60, f"414v 60-63 {year}")
        check(r["annual_additions_415c"] == add, f"415c {year}")
        check(r["sources"] and r["sources"][0]["url"], f"employer sources {year}")
    check(emp[2002]["tsp_catch_up_age_50"] is None, "TSP 2002 catch-up should be null")
    check(emp[2003]["tsp_catch_up_age_50"] == 2000, "TSP 2003 catch-up")

    # 402(g) should never fall year-over-year in this official series
    prev = None
    for year in range(1987, 2028):
        val = emp[year]["elective_deferral_402g"]
        if prev is not None:
            check(val >= prev, f"402(g) dropped {year-1}->{year}: {prev}->{val}")
        prev = val

    simple = {r["year"]: r for r in dataset["simple_plan_limits"]}
    check(simple[1997]["elective_deferral"] == 6000, "SIMPLE 1997")
    check(simple[2026]["elective_deferral"] == 17000, "SIMPLE 2026")
    check(simple[2026]["catch_up_age_50_414v"] == 4000, "SIMPLE catch-up 2026")
    check(simple[2026]["catch_up_age_60_63_414v"] == 5250, "SIMPLE 60-63 2026")

    check(list(simple) == list(range(1997, 2028)), "SIMPLE year range")
    check(simple[2027]["elective_deferral"] == 17500, "SIMPLE 2027")
    check(simple[2027]["catch_up_age_50_414v"] == 4000, "SIMPLE catch-up 2027")
    check(simple[2027]["catch_up_age_60_63_414v"] == 5250, "SIMPLE 60-63 2027")
    for year in (2020, 2021, 2022):
        check(simple[year]["catch_up_age_50_414v"] == 3000, f"corrected SIMPLE catch-up {year}")
    check(emp[2027]["tsp_catch_up_age_50"] == 8500, "TSP catch-up 2027")
    check(emp[2027]["tsp_catch_up_age_60_63"] == 11750, "TSP 60-63 2027")
    check(ira_limit(2027, age=49)["applicable_limit"] == 7500, "loader IRA 2027 under 50")
    check(ira_limit(2027, age=50)["applicable_limit"] == 8600, "loader IRA 2027 age 50")
    check(employer_plan_limit(2027)["elective_deferral_402g"] == 25500, "loader 402g 2027")

    rmd_rows = dataset["rmd_uniform_lifetime"]["rows"]
    check(len(rmd_rows) == 49, f"RMD row count {len(rmd_rows)}")
    expected = {
        72: 27.4, 73: 26.5, 74: 25.5, 75: 24.6, 80: 20.2, 85: 16.0,
        90: 12.2, 95: 8.9, 100: 6.4, 110: 3.5, 119: 2.3,
    }
    by_age = {r["age"]: r for r in rmd_rows if not r["age_is_120_or_older"]}
    for age, denom in expected.items():
        check(by_age[age]["applicable_denominator"] == denom, f"RMD age {age}")
    last = rmd_rows[-1]
    check(last["age_is_120_or_older"] and last["applicable_denominator"] == 2.0, "RMD 120+")
    # Denominators must strictly decline through age 119
    denoms = [r["applicable_denominator"] for r in rmd_rows if not r["age_is_120_or_older"]]
    check(all(a > b for a, b in zip(denoms, denoms[1:])), "RMD denominators not strictly declining")

    single_life = dataset["rmd_single_life"]
    single_rows = single_life["rows"]
    check([r["age"] for r in single_rows] == list(range(121)), "Single Life ages 0-120")
    single_anchors = {0: 84.6, 55: 31.6, 57: 29.8, 120: 1.0}
    single_by_age = {r["age"]: r for r in single_rows}
    for age, expectancy in single_anchors.items():
        check(single_by_age[age]["life_expectancy"] == expectancy, f"Single Life age {age}")
    expectancies = [r["life_expectancy"] for r in single_rows]
    check(all(a >= b for a, b in zip(expectancies, expectancies[1:])), "Single Life expectancies not non-increasing")
    single_source_urls = [
        "https://www.irs.gov/publications/p590b",
        "https://www.ecfr.gov/current/title-26/chapter-I/subchapter-A/part-1/subject-group-ECFR6f8c3724b50e44d/section-1.401(a)(9)-9",
        "https://www.govinfo.gov/content/pkg/FR-2020-11-12/html/2020-24723.htm",
    ]
    check([s["url"] for s in single_life["sources"]] == single_source_urls, "Single Life table sources")
    for row in single_rows:
        check(row["age_is_120_or_older"] is (row["age"] == 120), f"Single Life 120+ flag {row['age']}")
        check(isinstance(row["life_expectancy"], (int, float)) and row["life_expectancy"] > 0, f"Single Life expectancy {row['age']}")
        check(row["sources"] == single_life["sources"], f"Single Life sources {row['age']}")
    check(all(s["retrieved_date"] == "2026-11-13" for s in single_life["sources"]), "Single Life source dates")

    metals = {m["metal"]: m for m in dataset["ira_eligible_metals"]["contract_market_minimum_fineness_retrieved"]}
    check(metals["gold"]["minimum_fineness"] == 0.995, "gold fineness")
    check(metals["silver"]["minimum_fineness"] == 0.999, "silver fineness")
    check(metals["platinum"]["minimum_fineness"] == 0.9995, "platinum fineness")
    check(metals["palladium"]["minimum_fineness"] == 0.9995, "palladium fineness")
    for m in metals.values():
        check(m["sources"] and m["sources"][0]["url"].endswith(".pdf"), f"metal source {m['metal']}")
    statute = dataset["ira_eligible_metals"]["statute"]
    check("408(m)" in statute["citation"], "missing 408(m) citation")
    check(len(statute["named_coin_exceptions"]) == 4, "named coin exceptions")

    # CSVs must stay in sync with JSON (primary source URL + retrieved date on every row)
    def csv_rows(name: str) -> list[dict]:
        with (DATA / name).open(encoding="utf-8", newline="") as f:
            return list(csv.DictReader(f))

    ira_csv = csv_rows("ira-contribution-limits.csv")
    check(len(ira_csv) == len(ira), "IRA csv length")
    for json_row, csv_row in zip(ira, ira_csv):
        check(int(csv_row["year"]) == json_row["year"], "IRA csv year")
        check(int(csv_row["contribution_limit"]) == json_row["contribution_limit"], "IRA csv limit")
        check(csv_row["source_url"].startswith("https://"), f"IRA csv source {csv_row['year']}")
        check(csv_row["retrieved_date"] == ("2026-12-05" if int(csv_row["year"]) == 2027 else "2026-11-13"), "IRA csv date")

    emp_csv = csv_rows("employer-plan-limits.csv")
    check(len(emp_csv) == len(emp), "employer csv length")
    for csv_row in emp_csv:
        check(csv_row["source_url"].startswith("https://"), "employer csv source")
        check(csv_row["retrieved_date"] == ("2026-12-05" if int(csv_row["year"]) == 2027 else "2026-11-13"), "employer csv date")

    for name, filename in (("ira_contribution_limits", "ira-contribution-limits.csv"),
                           ("employer_plan_limits", "employer-plan-limits.csv"),
                           ("simple_plan_limits", "simple-plan-limits.csv")):
        rows = csv_rows(filename)
        check(len(rows) == len(dataset[name]), f"{filename} row count")
        for csv_row, json_row in zip(rows, dataset[name]):
            for field, value in csv_row.items():
                if field == "source_url":
                    expected = json_row["sources"][0]["url"]
                elif field == "retrieved_date":
                    expected = json_row["sources"][0]["retrieved_date"]
                else:
                    expected = "" if json_row[field] is None else str(json_row[field])
                check(value == expected, f"{filename} {csv_row['year']} {field} differs from JSON")

    rmd_csv = csv_rows("rmd-uniform-lifetime.csv")
    check(len(rmd_csv) == 49, "RMD csv length")
    for csv_row in rmd_csv:
        check(csv_row["source_url"].startswith("https://"), "RMD csv source")

    single_csv = csv_rows("rmd-single-life.csv")
    check(len(single_csv) == len(single_rows), "Single Life csv length")
    check(list(single_csv[0]) == ["age", "age_is_120_or_older", "life_expectancy", "source_url", "retrieved_date"], "Single Life csv columns")
    for json_row, csv_row in zip(single_rows, single_csv):
        check(int(csv_row["age"]) == json_row["age"], "Single Life csv age")
        check(csv_row["age_is_120_or_older"] == str(json_row["age_is_120_or_older"]).lower(), "Single Life csv 120+ flag")
        check(float(csv_row["life_expectancy"]) == json_row["life_expectancy"], "Single Life csv expectancy")
        check(csv_row["source_url"] == json_row["sources"][0]["url"], "Single Life csv source")
        check(csv_row["retrieved_date"] == json_row["sources"][0]["retrieved_date"], "Single Life csv date")

    # Loader smoke tests
    check(ira_limit(2026, age=49)["applicable_limit"] == 7500, "loader IRA under 50")
    check(ira_limit(2026, age=50)["applicable_limit"] == 8600, "loader IRA age 50")
    check(employer_plan_limit(2026)["elective_deferral_402g"] == 24500, "loader 402g")
    check(rmd_denominator(75) == 24.6, "loader RMD 75")
    check(abs(rmd_amount(246000, 75) - 10000) < 1e-9, "loader RMD math")
    for age, expectancy in single_anchors.items():
        check(single_life_expectancy(age) == expectancy, f"loader Single Life age {age}")
    check(single_life_expectancy(121) == 1.0, "loader Single Life 121 clamps")
    check(single_life_expectancy(150) == 1.0, "loader Single Life 150 clamps")
    check(single_life_expectancy(55, dataset) == 31.6, "loader Single Life explicit dataset")
    loaded_expectancies = [single_life_expectancy(age) for age in range(121)]
    check(all(a >= b for a, b in zip(loaded_expectancies, loaded_expectancies[1:])), "loader Single Life not non-increasing")
    for invalid_age in (-1, 55.5, 120.5, 55.0, "55", None, True, float("nan"), float("inf")):
        try:
            single_life_expectancy(invalid_age)
        except ValueError:
            pass
        else:
            check(False, f"loader Single Life accepted invalid age {invalid_age!r}")
    check(metal_fineness("Gold")["minimum_fineness"] == 0.995, "loader metal")

    if errors:
        print(f"{len(errors)} validation error(s):")
        for e in errors:
            print(f"  - {e}")
        return 1
    print("validation ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
