import json
from datetime import date, timedelta
from unittest.mock import patch

from htu_cli.calendar import State, Verdict, compare, extract_rows, parse_calendar
from htu_cli.desktop_model import Desk
from htu_cli.transport import Timeouts
from tests import OfflineCase


def html(*rows):
    return "<section></section><script>$('#dg').datagrid({data:" + json.dumps(rows) + ",});</script>"


def lesson(**changes):
    row = dict(zc="2", xq="2", jcdm2="09,10", xs=2, zdjxcdmc="模拟教室",
               qssj="2027-03-02 19:30:00", jssj="2027-03-02 21:10:00")
    row.update(changes)
    return row


class CalendarTests(OfflineCase):
    def test_compact_datetimes_and_nineteen_weeks(self):
        rows = []
        for i in range(19):
            day = date(2027, 2, 22) + timedelta(weeks=i)
            rows.append(lesson(zc=str(i+1), xq="1", qssj=f"{day}19:30:00", jssj=f"{day}21:10:00",
                               kxh=i+1, jxhjmc="模拟讲授", pkrs=100, teaxms="模拟老师",
                               jxbmc="模拟班", sknrjj="模拟课堂内容"))
        calendar = parse_calendar(html(*rows))
        self.assertEqual(calendar.state, State.COMPLETE)
        self.assertEqual(len(calendar.meetings), 19)
        first = calendar.meetings[0]
        self.assertEqual(first.start.isoformat(), "2027-02-22T19:30:00")
        self.assertEqual(first.end.isoformat(), "2027-02-22T21:10:00")
        self.assertEqual((first.kxh, first.jxhjmc, first.xs, first.pkrs), (1, "模拟讲授", 2, 100))
        self.assertEqual((first.teaxms, first.jxbmc, first.sknrjj), ("模拟老师", "模拟班", "模拟课堂内容"))
        self.assertEqual(first.periods, {9, 10})
        self.assertEqual(calendar.meetings[-1].week, 19)

    def test_compact_invalid_or_mismatched_times_remain_uncertain(self):
        for end in ("2027-02-2228:10:00", "2027-02-2221:1:00", "2027-02-2321:10:00",
                    "2027-02-22T21:10:00", "2027-02-22  21:10:00"):
            calendar = parse_calendar(html(lesson(zc=1, xq=1, qssj="2027-02-2219:30:00", jssj=end)))
            self.assertEqual(calendar.state, State.PARTIAL)
            self.assertIsNone(calendar.meetings[0].start)

    def test_desktop_shows_full_lesson_details_only_for_one_course(self):
        desk = Desk("demo", Timeouts())
        self.addCleanup(desk.close)
        desk.session.import_cookie(desk.school.cookie_header())
        lesson_row = lesson(kxh="01", jxhjmc="讲授", teaxms="模拟老师", pkrs="50", jxbmc="模拟班",
                            sknrjj="模拟课堂内容")
        candidate = {"kcrwdm": "M001", "kcmc": "课程一"}
        other = {"kcrwdm": "M002", "kcmc": "课程二"}
        with patch.object(desk.catalog, "calendar", return_value=parse_calendar(html(lesson_row))):
            result = desk.calendar(candidate)
            short = desk._calendars([candidate, other])
        for text in ("课序", "01", "教学环节", "讲授", "学时", "排课人数", "50", "授课老师",
                     "模拟老师", "教学班", "模拟班", "授课内容", "模拟课堂内容", "教学场地", "模拟教室"):
            self.assertIn(text, result)
        self.assertNotIn("模拟课堂内容", short)
        self.assertIn("候选排课重叠", short)
        bad = lesson(kxh=True, teaxms=desk.school.sid, sknrjj="\x1b[31m")
        with patch.object(desk.catalog, "calendar", return_value=parse_calendar(html(bad))):
            result = desk.calendar(candidate)
        self.assertFalse(desk.school.sid in result)
        self.assertNotIn("\x1b", result)
        self.assertIn("未知", result)

    def test_observed_axes_and_datetime_are_separate(self):
        calendar = parse_calendar(html(lesson()))
        self.assertEqual(calendar.state, State.COMPLETE)
        item, = calendar.meetings
        self.assertEqual((item.week, item.weekday, item.periods), (2, 2, {9, 10}))
        self.assertEqual(item.start.hour, 19)
        self.assertEqual(item.end.minute, 10)
        self.assertEqual(item.place, "模拟教室")

    def test_comments_strings_and_brackets_do_not_spoof_grid(self):
        fragment = """<script>
        // foo.datagrid({data:[]})
        const s = '.datagrid({data:[]})';
        $('#dg').datagrid({title: '])}', /* data:[] */ data: [
            {zc:2, xq:'2', jcdm2:'09,10', sknrjj:'foo ]})',},
        ],});
        </script>"""
        rows = extract_rows(fragment)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["sknrjj"], "foo ]})")

    def test_never_evaluates_or_uses_dynamic_expressions(self):
        with patch("os.system", side_effect=AssertionError) as command:
            for fragment in (
                "<script>a.datagrid({data:load()})</script>",
                "<script>a.datagrid({data:[] || injected()})</script>",
                "<script>a.datagrid({data:[{zc:__import__('os').system('x')}]})</script>",
                "<script>a.datagrid({data:[], data:[]})</script>",
                "<script>a.datagrid({data:[]} || injected())</script>",
                "<script>a.datagrid({data:[{</script>",
                html(lesson()) + html(lesson()),
                "x" * 256001,
            ):
                self.assertEqual(parse_calendar(fragment).state, State.FAILED)
            self.assertFalse(command.called)

    def test_direct_json_external_script_and_empty_are_not_complete(self):
        for fragment in (json.dumps([lesson()]), "", html(),
                         "<script src='absent'>a.datagrid({data:[]});</script>"):
            self.assertEqual(parse_calendar(fragment).state, State.UNKNOWN)

    def test_nonstandard_axes_and_missing_times_are_conservative(self):
        good = parse_calendar(html(lesson()))
        for value in ({"xq": 0}, {"xq": 8}, {"zc": True}, {"zc": "单周"}, {"zc": None},
                      {"jcdm2": "09-10"}, {"jcdm2": "09,"}, {"jcdm2": "09:00"},
                      {"jcdm2": []}, {"jcdm2": None, "qssj": "09", "jssj": "10"}):
            result = parse_calendar(html(lesson(**value)))
            self.assertEqual(compare(good, result).verdict, Verdict.REVIEW)
        for value in ({"qssj": "09", "jssj": "10"}, {"qssj": None}, {"xq": "1"},
                      {"jssj": "2027-03-02 18:00:00"}):
            result = parse_calendar(html(lesson(jcdm2="01", **value)))
            self.assertEqual(result.state, State.PARTIAL)
            self.assertEqual(compare(good, result).verdict, Verdict.REVIEW)

    def test_exact_intersection_no_range_inference(self):
        left = parse_calendar(html(lesson(jcdm2="08,10")))
        right = parse_calendar(html(lesson(zc=2, xq=2)))
        self.assertEqual(compare(left, right).overlaps, ((2, 2, 10),))
        alternatives = [
            lesson(jcdm2=9),
            lesson(zc=3, qssj="2027-03-09 19:30:00", jssj="2027-03-09 21:10:00"),
            lesson(xq=3, qssj="2027-03-03 19:30:00", jssj="2027-03-03 21:10:00"),
        ]
        for row in alternatives:
            self.assertEqual(compare(left, parse_calendar(html(row))).verdict, Verdict.SEPARATE)

    def test_partial_overlap_preserves_evidence_and_uncertainty(self):
        left = parse_calendar(html(lesson(), {"zc": 2}, None))
        self.assertEqual(left.state, State.PARTIAL)
        result = compare(left, parse_calendar(html(lesson())))
        self.assertTrue(result.incomplete)
        self.assertEqual(result.verdict, Verdict.OVERLAP)
        self.assertEqual(compare(left, parse_calendar(html(lesson(jcdm2="05")))).verdict,
                         Verdict.REVIEW)
