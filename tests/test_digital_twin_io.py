"""Bounded publication retries for transient Windows file locks."""

from pathlib import Path
import unittest
from unittest.mock import patch

from io_utils import REPLACE_ATTEMPTS, replace_with_retry


class FilePublicationTests(unittest.TestCase):
    def test_transient_permission_failure_is_retried_with_bounded_delays(self):
        with patch.object(Path, "replace", side_effect=[PermissionError, PermissionError, None]) as replace, \
                patch("io_utils.sleep") as pause:
            replace_with_retry("run_summary.tmp", "run_summary.json")
        self.assertEqual(replace.call_count, 3)
        self.assertEqual([call.args[0] for call in pause.call_args_list], [0.05, 0.1])

    def test_persistent_permission_failure_still_propagates(self):
        with patch.object(Path, "replace", side_effect=PermissionError) as replace, \
                patch("io_utils.sleep"):
            with self.assertRaises(PermissionError):
                replace_with_retry("run_summary.tmp", "run_summary.json")
        self.assertEqual(replace.call_count, REPLACE_ATTEMPTS)


if __name__ == "__main__":
    unittest.main()
