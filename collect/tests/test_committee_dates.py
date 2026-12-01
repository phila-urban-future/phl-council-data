"""Tests for committee_votes.hearing_date (run: python3 -m unittest discover tests)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import committee_votes as cv  # noqa: E402


def row(listed="12/12/2000", file_name="ps121200.pdf"):
    return {"hearing_date": listed, "file_name": file_name}


class HearingDate(unittest.TestCase):

    def test_a_numeric_caption_date_beats_a_date_quoted_below_it(self):
        # Transcript 3340540-30: the caption gives the date in figures, and the
        # resolution text below it quotes an earlier Council action in words.
        front = ("PUBLIC HEARING BEFORE the COUNCIL COMMITTEE ON PUBLIC SAFETY\n"
                 "Room 400, City Hall\nTuesday, 12/12/2000\n10:05 a.m.\n"
                 "RESOLUTION NO. 000044 - ... adopted by the entire City Council on December 16,\n1999.\n")
        self.assertEqual(cv.hearing_date(row(), front), ("2000-12-12", "caption"))

    def test_a_caption_date_in_words_still_works(self):
        front = "COMMITTEE ON FINANCE\nWednesday, December 6, 2000\n10:00 a.m.\n"
        self.assertEqual(cv.hearing_date(row("12/06/2000", "fi120600.pdf"), front), ("2000-12-06", "caption"))

    def test_the_first_date_on_the_page_wins_whatever_its_form(self):
        front = "Monday, March 3, 2003\nBILL NO. 1 ... as amended 2/1/2002\n"
        self.assertEqual(cv.hearing_date(row("03/03/2003", "fi030303.pdf"), front), ("2003-03-03", "caption"))

    def test_a_caption_date_far_from_the_listing_falls_back_to_the_filename(self):
        front = "Thursday, November 19, 2044\n"
        self.assertEqual(cv.hearing_date(row("11/19/2004", "lc111904.pdf"), front), ("2004-11-19", "filename"))

    def test_no_date_falls_back_to_the_filename_then_the_listing(self):
        self.assertEqual(cv.hearing_date(row(), "no date here"), ("2000-12-12", "filename"))
        self.assertEqual(cv.hearing_date(row(file_name="transcript.pdf"), "no date here"), ("2000-12-12", "listing"))


if __name__ == "__main__":
    unittest.main()
