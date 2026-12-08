"""Dated first-board cohorts use actual observations, including broken runs."""
import unittest

import database as db


DAY = "2026-12-07"
CALENDAR = ["2026-11-20", "2026-11-23", "2026-11-24", "2026-11-25", "2026-11-26",
            "2026-11-27", "2026-11-30", "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", DAY]


def event(code, name, boards=1):
    return {"code": code, "name": name, "boards": boards}


class FirstBoardCohortTests(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(":memory:")
        db.set_settings(self.conn, range_start=CALENDAR[0], range_end="2026-12-08", calendar_dates=CALENDAR)
        self.pair = [event("001255", "博菲电气"), event("301311", "昆船智能")]
        self.current = [event("001255", "博菲电气", 3), self.pair[1], event("600001", "无同批", 2)]
        self.save(DAY, self.current)

    def tearDown(self):
        self.conn.close()

    def save(self, day, records):
        db.save_day(self.conn, day, records, "synthetic")

    def rows(self, **kwargs):
        return {row["code"]: row for row in db.date_view(self.conn, DAY, **kwargs)["rows"]}

    def test_december_example_marks_both_despite_broken_run(self):
        self.save("2026-12-03", self.pair)
        self.save("2026-12-04", [event("001255", "博菲电气", 2)])
        rows = self.rows()
        for code in ("001255", "301311"):
            cohort = rows[code]["first_board_cohorts"]
            self.assertEqual([c["date"] for c in cohort], ["2026-12-03"])
            self.assertEqual([s["code"] for s in cohort[0]["stocks"]], ["001255", "301311"])
        self.assertEqual(rows["600001"]["first_board_cohorts"], [])

    def test_same_height_cohort_is_hidden_even_with_other_ladder_heights(self):
        self.save("2026-12-03", self.pair)
        for boards in (1, 2, 3):
            with self.subTest(boards=boards):
                self.save(DAY, [event("001255", "博菲电气", boards),
                                event("301311", "昆船智能", boards),
                                event("600001", "无同批", 5)])
                self.assertTrue(all(not row["first_board_cohorts"] for row in self.rows().values()))

    def test_only_cross_height_batches_remain_and_include_all_their_members(self):
        self.save(DAY, [event("001255", "博菲电气", 3),
                        event("301311", "昆船智能", 3), event("600001", "跨梯队", 1)])
        self.save("2026-12-03", self.pair)
        self.save("2026-12-02", [*self.pair, event("600001", "跨梯队")])
        for row in self.rows().values():
            self.assertEqual([c["date"] for c in row["first_board_cohorts"]], ["2026-12-02"])
            self.assertEqual([s["code"] for s in row["first_board_cohorts"][0]["stocks"]],
                             ["001255", "301311", "600001"])

    def test_tenth_trading_day_inclusive_and_gaps_do_not_extend_window(self):
        self.save("2026-11-20", self.pair)  # Eleventh trading day, even with missing archives.
        self.save("2026-11-23", self.pair)  # Tenth; more than ten calendar days ago.
        self.save("2026-12-08", self.pair)  # Future data never leaks into the query.
        self.assertEqual([c["date"] for c in self.rows()["001255"]["first_board_cohorts"]], ["2026-11-23"])

    def test_same_day_second_boards_singletons_and_unconfirmed_days_do_not_match(self):
        self.save(DAY, self.pair)
        self.save("2026-12-03", [self.pair[0], event("301311", "昆船智能", 2)])
        self.save("2026-12-02", self.pair)
        self.conn.execute("UPDATE days SET status='failed' WHERE date='2026-12-02'")
        self.assertTrue(all(not row["first_board_cohorts"] for row in self.rows().values()))

    def test_multiple_batches_are_ordered_and_do_not_transitively_join_stocks(self):
        self.save("2026-12-03", self.pair)
        self.save("2026-11-30", [self.pair[0], event("600001", "无同批")])
        rows = self.rows()
        self.assertEqual([c["date"] for c in rows["001255"]["first_board_cohorts"]], ["2026-12-03", "2026-11-30"])
        self.assertEqual([s["code"] for s in rows["301311"]["first_board_cohorts"][0]["stocks"]], ["001255", "301311"])
        self.assertEqual([s["code"] for s in rows["600001"]["first_board_cohorts"][0]["stocks"]], ["001255", "600001"])

    def test_filters_keep_the_fact_and_current_names_without_writing_history(self):
        self.save("2026-12-03", [event("001255", "历史旧名"), self.pair[1]])
        before = [tuple(r) for r in self.conn.execute("SELECT * FROM events ORDER BY date,code")]
        rows = self.rows(boards=3, exclude_gem=True, query="博菲")
        self.assertEqual(list(rows), ["001255"])
        self.assertEqual(rows["001255"]["first_board_cohorts"][0]["stocks"][0]["name"], "博菲电气")
        self.assertEqual(before, [tuple(r) for r in self.conn.execute("SELECT * FROM events ORDER BY date,code")])

    def test_live_snapshot_and_short_archive_calendar(self):
        self.save("2026-12-03", self.pair)
        db.set_settings(self.conn, calendar_dates=[])
        snapshot = {"records": [{**r, "market": db.market_for(r["code"]), "date": "2026-12-08"} for r in self.current],
                    "source": "test-live", "note": "provisional", "fetched_at": "2026-12-08T10:00:00+08:00"}
        result = db.date_view(self.conn, "2026-12-08", snapshot=snapshot)
        self.assertTrue(result["provisional"])
        self.assertEqual(result["rows"][0]["first_board_cohorts"][0]["date"], "2026-12-03")


if __name__ == "__main__":
    unittest.main()
