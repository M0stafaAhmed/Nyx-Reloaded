"""Release note publishing contract and the bounded public document reader."""
import unittest
from unittest.mock import patch

from standalone import nyx_changelog as notes
from standalone.update_channel import UpdateError


class ChangelogTests(unittest.TestCase):
    def setUp(self):
        notes.published_notes.cache_clear()
        self.addCleanup(notes.published_notes.cache_clear)

    def test_invalid_documents_fail_without_partial_notes(self):
        good = "## 2027-01-01 — Ready\n### Added\n- New feature\n"
        for invalid in ("", good + good, good + "### Fixed", good + "<script>",
                        good.replace("01-01", "02-31"), good.replace("Added", "Unknown"),
                        good + "### Added\n- Duplicate", good + "- " + "x" * 1001):
            with self.subTest(case=invalid[:60]), self.assertRaises(UpdateError):
                notes.parse_notes(invalid)

    @patch.object(notes, "HTTPSConnection")
    def test_pinned_document_only_and_transient_failure_retry(self, connect):
        sha = "a" * 40
        conn = connect.return_value
        response = conn.getresponse.return_value.__enter__.return_value
        response.status = 503
        with self.assertRaises(UpdateError):
            notes.published_notes(sha)
        response.status = 200
        response.read.return_value = "## 2027-01-01 — Test\n### Fixed\n- نجح".encode("utf8")
        result = notes.published_notes(sha)
        self.assertEqual(result[0]["groups"][0]["items"], ["نجح"])
        self.assertEqual(result, notes.published_notes(sha))
        self.assertEqual(connect.call_count, 2)
        connect.assert_called_with("raw.githubusercontent.com", timeout=10)
        conn.request.assert_called_with("GET", f"/M0stafaAhmed/Nyx-Reloaded/{sha}/CHANGELOG.md")
        response.read.assert_called_once_with(notes.MAX_BYTES + 1)
        self.assertEqual(conn.close.call_count, 2)

    @patch.object(notes, "HTTPSConnection")
    def test_no_redirects_and_no_oversized_or_malformed_response(self, connect):
        response = connect.return_value.getresponse.return_value.__enter__.return_value
        for status, body in ((301, b""), (200, b"x" * (notes.MAX_BYTES + 1)), (200, b"\xff")):
            response.status = status
            response.read.return_value = body
            with self.assertRaises(UpdateError):
                notes.published_notes("b" * 40)
        response.status = 404
        self.assertEqual(notes.published_notes("b" * 40), [])
