"""Receptionist prompt and table booking tests.  Run:  python -m unittest -v"""

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

import restaurant

NOW = datetime(2026, 12, 13, 11, 0, tzinfo=restaurant.TIMEZONE)  # a Sunday


class Booking(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "reservations.jsonl"

    def book(self, date="2026-12-15", time="20:00", guests=4, name="Asha"):
        return restaurant.book(name, date, time, guests, now=NOW, path=self.path)

    def saved(self):
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text().splitlines()]

    def test_valid_booking_is_saved_with_a_reference(self):
        result = self.book()
        self.assertTrue(result.startswith("Booked"), result)
        (row,) = self.saved()
        self.assertEqual(
            (row["name"], row["date"], row["time"], row["guests"]),
            ("Asha", "2026-12-15", "20:00", 4),
        )
        self.assertIn(row["reference"], result)

    def test_refusals_save_nothing_and_say_why(self):
        cases = {
            "closed on Mondays": {"date": "2026-12-14"},
            "outside seating hours": {"time": "17:00"},
            "already passed": {"date": "2026-12-12"},
            "front desk": {"guests": 14},
            "at least one": {"guests": 0},
            "YYYY-MM-DD": {"date": "tomorrow"},
            "name": {"name": "  "},
        }
        for reason, change in cases.items():
            with self.subTest(reason):
                result = self.book(**change)
                self.assertTrue(result.startswith("Not booked"), result)
                self.assertIn(reason, result)
        self.assertEqual(self.saved(), [])


class Prompt(unittest.TestCase):
    def test_prompt_states_today_so_tomorrow_can_be_worked_out(self):
        self.assertIn("Sunday, 2026-12-13", restaurant.instructions(NOW))

    def test_prompt_lists_upcoming_dates_so_the_model_need_not_calculate_them(self):
        text = restaurant.instructions(NOW)
        self.assertIn("Monday 2026-12-14 (closed)", text)
        self.assertIn("Tuesday 2026-12-15", text)
        self.assertIn("Saturday 2026-12-26", text)


if __name__ == "__main__":
    unittest.main()
