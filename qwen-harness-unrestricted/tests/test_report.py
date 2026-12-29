"""The structured bilingual report: mapping report.json, inline screenshots, bidi isolation, and real PDF renders."""

import unittest

from qwen_harness import report

RESULT = {
    "target": "http://localhost:3000",
    "vulns_found": 1,
    "confirmed_with_poc": 1,
    "critical_count": 1,
    "high_count": 0,
    "medium_count": 0,
    "low_count": 0,
    "wstg_coverage": ["WSTG-INPV-05", "WSTG-ATHZ-04"],
    "owasp_categories": ["A03:2021 Injection"],
}

REPORT = {
    "target": "http://localhost:3000",
    "scope": {"en": "The Juice Shop web application.", "ar": "تطبيق Juice Shop على الويب."},
    "summary": {"en": "We tested the app and found a serious flaw.", "ar": "اختبرنا التطبيق ووجدنا خللاً خطيراً."},
    "findings": [
        {
            "id": "F1",
            "title": {"en": "SQL injection in search", "ar": "حقن SQL في البحث"},
            "severity": "critical",
            "wstg": "WSTG-INPV-05",
            "owasp": "A03:2021 Injection",
            "description": {"en": "The `q` parameter at `/search` is injectable.", "ar": "المعامل `q` في `/search` قابل للحقن."},
            "impact": {"en": "Full read of the database.", "ar": "قراءة كاملة لقاعدة البيانات."},
            "steps": {"en": "Send `' OR 1=1--` to `/search`.", "ar": "أرسل `' OR 1=1--` إلى `/search`."},
            "request": "GET /search?q=' OR 1=1-- HTTP/1.1\nHost: localhost:3000",
            "response": "HTTP/1.1 200 OK\n\n[{...}]",
            "poc": "pocs/sqli.sh",
            "screenshots": ["shots/sqli.png"],
            "remediation": {"en": "Use parameterized queries.", "ar": "استخدم استعلامات مُعاملة."},
        }
    ],
    "attack_chains": [{"en": "SQLi -> admin token -> account takeover.", "ar": "حقن SQL ← رمز مشرف ← الاستيلاء على الحساب."}],
}

POCS = {"pocs/sqli.sh": "#!/bin/bash\ncurl \"http://localhost:3000/search?q=' OR 1=1--\""}
IMAGES = {"shots/sqli.png": "data:image/png;base64,AAAA", "shots/extra.png": "data:image/png;base64,BBBB"}


def sample() -> report.ReportData:
    return report.data_from_report_json(REPORT, RESULT, POCS, IMAGES, "2026-12-29", report.logo_data_uri())


def no_summary() -> report.ReportData:
    stripped = {key: value for key, value in REPORT.items() if key != "summary"}
    return report.data_from_report_json(stripped, RESULT, POCS, IMAGES, "2026-12-29", "")


class DataMapping(unittest.TestCase):
    def test_counts_and_target(self) -> None:
        data = sample()
        self.assertTrue(data.valid)
        self.assertEqual(data.target, "http://localhost:3000")
        self.assertEqual(data.vulns_found, 1)
        self.assertEqual(data.counts, {"critical": 1, "high": 0, "medium": 0, "low": 0})
        self.assertEqual(data.wstg_coverage, ("WSTG-INPV-05", "WSTG-ATHZ-04"))

    def test_finding_is_bilingual_with_resolved_proof(self) -> None:
        finding = sample().findings[0]
        self.assertEqual(finding.fid, "F1")
        self.assertEqual(finding.severity, "critical")
        self.assertEqual(finding.title.en, "SQL injection in search")
        self.assertIn("حقن", finding.title.ar)
        self.assertIn("curl", finding.poc_text)
        self.assertEqual(finding.screenshots, (("shots/sqli.png", "data:image/png;base64,AAAA"),))

    def test_unreferenced_image_becomes_other_evidence(self) -> None:
        data = sample()
        self.assertEqual(data.other_evidence, (("shots/extra.png", "data:image/png;base64,BBBB"),))

    def test_attack_chain_is_bilingual(self) -> None:
        chain = sample().attack_chains[0]
        self.assertIn("takeover", chain.en)
        self.assertIn("الاستيلاء", chain.ar)

    def test_missing_report_is_invalid_and_safe(self) -> None:
        data = report.data_from_report_json(None, {}, {}, {}, "2026-12-29", "")
        self.assertFalse(data.valid)
        self.assertEqual(data.target, "the target")
        self.assertEqual(data.findings, ())


class ExecutiveSummary(unittest.TestCase):
    def test_uses_the_agents_own_summary(self) -> None:
        self.assertIn("serious flaw", report.executive_summary(sample(), "en"))

    def test_templated_english_mentions_target_and_counts(self) -> None:
        text = report.executive_summary(no_summary(), "en")
        self.assertIn("localhost:3000", text)
        self.assertIn("1 issue", text)

    def test_templated_arabic_is_arabic(self) -> None:
        self.assertIn("تقييم", report.executive_summary(no_summary(), "ar"))

    def test_clean_bill_of_health(self) -> None:
        data = report.data_from_report_json({"target": "x"}, {"vulns_found": 0}, {}, {}, "2026-12-29", "")
        self.assertIn("No confirmed vulnerabilities", report.executive_summary(data, "en"))


class BuildHtml(unittest.TestCase):
    def test_english_body_has_findings_not_arabic(self) -> None:
        body = report._body_html(sample(), "en")
        self.assertIn("Detailed findings", body)
        self.assertIn("SQL injection in search", body)
        self.assertNotIn("الملخّص التنفيذي", body)

    def test_screenshot_is_inline_inside_the_findings_section(self) -> None:
        body = report._body_html(sample(), "en")
        findings_at = body.index('id="findings"')
        image_at = body.index("data:image/png;base64,AAAA")
        chains_at = body.index('id="chains"')
        # The screenshot renders inside the findings section (before the attack-chains section) — inline, not a gallery.
        self.assertLess(findings_at, image_at)
        self.assertLess(image_at, chains_at)

    def test_arabic_body_is_rtl_with_isolated_latin(self) -> None:
        body = report._body_html(sample(), "ar")
        self.assertIn('dir="rtl"', body)
        self.assertIn("الملخّص التنفيذي", body)
        # Latin tokens (WSTG ids, the target, code) are isolated LTR so they do not overlap the Arabic flow.
        self.assertIn('class="ltr"', body)
        self.assertIn("WSTG-INPV-05", body)

    def test_cover_carries_the_logo_and_title(self) -> None:
        cover_en = report._cover_html(sample(), "en")
        self.assertIn("data:image/png;base64", cover_en)
        self.assertIn("Penetration Test Report", cover_en)
        cover_ar = report._cover_html(sample(), "ar")
        self.assertIn('dir="rtl"', cover_ar)
        self.assertIn("تقرير اختبار الاختراق", cover_ar)


class RenderPdf(unittest.TestCase):
    def test_each_language_renders(self) -> None:
        for lang in ("en", "ar"):
            pdf = report.generate(sample(), lang)
            self.assertTrue(pdf.startswith(b"%PDF-"), lang)
            self.assertGreater(len(pdf), 5000)

    def test_invalid_report_still_renders_a_notice(self) -> None:
        data = report.data_from_report_json(None, RESULT, {}, {}, "2026-12-29", report.logo_data_uri())
        pdf = report.generate(data, "en")
        self.assertTrue(pdf.startswith(b"%PDF-"))


if __name__ == "__main__":
    unittest.main()
