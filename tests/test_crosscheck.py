"""Offline regression tests for the independent checker, not dataset anchors."""

import ssl
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from crosscheck import Evidence, compare, parse_cola_pdf, parse_notice, parse_news
from check_sources import check
from source_utils import BROWSER_UA, is_bot_protected_host, request


class CrosscheckTests(unittest.TestCase):
    def test_primary_cannot_confirm_itself_or_a_different_year(self):
        evidence = Evidence()
        row = {"year": "2027", "source_url": "https://www.irs.gov/primary",
               "elective_deferral": "17500", "catch_up_age_50_414v": ""}
        evidence.add("simple", 2027, "elective_deferral", 17500, row["source_url"], "primary")
        evidence.add("simple", 2026, "elective_deferral", 17500, "https://www.irs.gov/second", "wrong year")
        checks = compare("simple", row, evidence)
        self.assertEqual(len(checks), 1)  # blanks are not verified
        self.assertEqual(checks[0][2], "only one source available")
        evidence.add("simple", 2027, "elective_deferral", 17500, "https://www.irs.gov/second", "right year")
        self.assertEqual(compare("simple", row, evidence)[0][2], "confirmed by second source")
        row["elective_deferral"] = "18000"
        self.assertEqual(compare("simple", row, evidence)[0][2], "MISMATCH")

    def test_catchup_notice_detects_historical_error(self):
        evidence = Evidence()
        text = """Effective January 1, 2020, the limitation on the annual benefit
        under § 415(b)(1)(A) is increased from $225,000 to $230,000.
        The dollar limitation under § 414(v)(2)(B)(i) for other plans is
        increased from $6,000 to $6,500. The dollar limitation under
        § 414(v)(2)(B)(ii) for SIMPLE plans remains unchanged at $ 3,000."""
        parse_notice(text, "https://www.irs.gov/notice", evidence, 2020)
        row = {"year": "2020", "source_url": "https://www.irs.gov/cola",
               "catch_up_age_50_414v": "3500"}
        result = compare("simple", row, evidence)[0]
        self.assertEqual(result[2], "MISMATCH")
        self.assertEqual(result[3][0][0], 3000)
        with self.assertRaises(ValueError):
            parse_notice(text, "https://www.irs.gov/notice", Evidence(), 2021)

    def test_pdf_columns_and_wrapped_values_preserve_year(self):
        text = ("Code Section                       2025        2024\n"
                "402(g)(1) Elective Deferrals          23,500      23,000\n"
                "414(v)(2)(B)(ii) Catch-up\n"
                "                                      3,500       3,000\n"
                "415(b)(1)(A) DB Limits              280,000     275,000\n")
        evidence = Evidence()
        parse_cola_pdf(text, "https://www.irs.gov/table.pdf", evidence)
        self.assertEqual(evidence.values["simple", 2025, "catch_up_age_50_414v"][0][0], 3500)
        self.assertEqual(evidence.values["simple", 2024, "catch_up_age_50_414v"][0][0], 3000)

    def test_any_conflicting_second_source_is_a_mismatch(self):
        evidence = Evidence()
        evidence.add("simple", 2027, "elective_deferral", 17500, "https://www.irs.gov/a", "A")
        evidence.add("simple", 2027, "elective_deferral", 17000, "https://www.irs.gov/b", "B")
        row = {"year": "2027", "source_url": "https://www.irs.gov/primary", "elective_deferral": "17500"}
        self.assertEqual(compare("simple", row, evidence)[0][2], "MISMATCH")

    def test_news_does_not_confuse_simple_and_employer_catchups(self):
        evidence = Evidence()
        text = """The higher catch-up contribution limit applies for employees
        aged 60, 61, 62 and 63 who participate in these plans. For 2027,
        this higher catch-up contribution limit is $11,750.
        The higher catch-up contribution limit that applies for employees aged
        60, 61, 62 and 63 who participate in SIMPLE plans remains $5,250."""
        parse_news(" ".join(text.split()), "https://www.irs.gov/newsroom/test", evidence)
        self.assertEqual(evidence.values["simple", 2027, "catch_up_age_60_63_414v"][0][0], 5250)
        self.assertEqual(evidence.values["employer", 2027, "catch_up_age_60_63_414v"][0][0], 11750)

    def test_bot_protected_host_matching(self):
        for host in ("irs.gov", "www.irs.gov", "cmegroup.com", "www.cmegroup.com",
                     "WWW.CMEGROUP.COM", "sub.cmegroup.com"):
            with self.subTest(host=host):
                self.assertTrue(is_bot_protected_host(f"https://{host}/example"))
        for url in ("https://example.com/irs.gov", "https://notirs.gov/",
                    "https://notcmegroup.com/", "https://irs.gov.example.com/",
                    "https://cmegroup.com.example.com/", "https://cmegroup.com@example.com/",
                    "/relative/path"):
            with self.subTest(url=url):
                self.assertFalse(is_bot_protected_host(url))

    def test_bot_protected_failures_warn_only_for_allowed_hosts_and_errors(self):
        for host in ("www.irs.gov", "www.cmegroup.com", "example.com",
                     "cmegroup.com.example.com"):
            url = f"https://{host}/example"
            protected = host in ("www.irs.gov", "www.cmegroup.com")
            failures = (
                (HTTPError(url, 403, "Forbidden", {}, None), protected),
                (HTTPError(url, 404, "Missing", {}, None), False),
                (HTTPError(url, 500, "Server error", {}, None), False),
                (URLError(ssl.SSLError("TLS failure")), protected),
                (ssl.SSLError("TLS failure"), protected),
                (ConnectionError("Connection failed"), protected),
                (TimeoutError("Timed out"), protected),
            )
            for failure, warning in failures:
                with self.subTest(host=host, failure=failure):
                    with patch("check_sources.request", side_effect=failure):
                        status, detail = check(url)
                    self.assertEqual(status, "warning" if warning else "error")
                    if warning:
                        self.assertEqual(detail, f"{url}: bot-protected host; resolution unverified from CI")

    def test_403_retries_with_browser_user_agent(self):
        url = "https://www.irs.gov/example"
        with patch("source_utils.urllib.request.urlopen", side_effect=HTTPError(url, 403, "Forbidden", {}, None)) as mocked:
            with patch("source_utils.time.sleep"):
                with self.assertRaises(HTTPError):
                    request(url)
            self.assertEqual(mocked.call_count, 3)
            self.assertEqual(mocked.call_args_list[1].args[0].get_header("User-agent"), BROWSER_UA)


if __name__ == "__main__":
    unittest.main()
