"""Tests for build_db.current_rollcalls (run: python3 -m unittest discover tests)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import build_db  # noqa: E402


class CurrentRollcalls(unittest.TestCase):
    def test_cached_roll_call_off_the_current_history_is_dropped(self):
        # rollcalls.jsonl still holds a roll call fetched through a link the
        # bill's history no longer carries (the pre-2026-11-09 shifted links).
        detail = {"history": [{"history_url": "H?ID=3"}, {"history_url": ""},
                              {"history_url": "H?ID=1"}]}
        cached = [{"url": "H?ID=3", "votes": [1]}, {"url": "H?ID=2", "votes": [1]},
                  {"url": "H?ID=1", "votes": [1]}]
        self.assertEqual([rc["url"] for rc in build_db.current_rollcalls(detail, cached)],
                         ["H?ID=3", "H?ID=1"])

    def test_blank_url_never_matches(self):
        detail = {"history": [{"history_url": ""}, {}]}
        self.assertEqual(build_db.current_rollcalls(detail, [{"url": "", "votes": [1]}]), [])


if __name__ == "__main__":
    unittest.main()
