"""候选和监控的批量移除只更改本地名单，测试用独立的模拟教务和临时磁盘。"""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

from htu_cli.transport import ADD, PUBLIC, ClientError
from htu_cli.web_runtime import Runtime
from tests import OfflineCase


class RemoveTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch("htu_cli.details.Details.start"))
        self.rt = Runtime()
        self.addCleanup(self.rt.close)
        self.send("login", mode="demo")
        self.school = self.rt.desk.school
        self.school.trace.clear()
        self.cache = self.rt.desk.board.cache
        self.mon = self.rt.monitor
        self.before = self.rt.state()["view"]

    def send(self, op, **args):
        return self.rt.dispatch(dict(op=op, epoch=self.rt.epoch, seq=self.rt.serial_number, **args))

    def targets(self, ids):
        courses = {c["id"]: c for c in self.before["courses"]}
        return dict(ids=ids, confirm=[[courses[i][k] for k in ("id", "title", "sid", "sec")] for i in ids])

    def plan(self, mode="auto"):
        with patch.object(self.mon, "due", return_value=False):
            self.send("start", mode=mode, interval=5, **self.targets(self.before["watch"]))

    def test_unwatch_many_preserves_candidates_and_persists_empty_list(self):
        with patch.object(self.cache, "save_watched", wraps=self.cache.save_watched) as save:
            reply = self.send("remove", scope="watch", ids=self.before["watch"][::-1])
            self.assertEqual(reply, {"removed": 3, "unwatched": 3})
            save.assert_called_once_with([])
        after = self.rt.state()["view"]
        self.assertEqual(after["cand"], self.before["cand"])
        self.assertFalse(after["watch"])
        self.assertFalse(self.school.trace)
        self.send("logout")
        self.send("login", mode="demo")
        self.assertFalse(self.rt.state()["view"]["watch"])

    def test_candidate_removal_limits_edit_to_requested_ids_and_writes_once(self):
        ids = ["T-305", "T-312", "T-301"]
        with patch.object(self.cache, "save_watched", wraps=self.cache.save_watched) as save:
            reply = self.send("remove", scope="cand", ids=ids)
            self.assertEqual(reply, {"removed": 3, "unwatched": 2})
            self.assertEqual(self.send("remove", scope="cand", ids=["T-314"])["unwatched"], 0)
            save.assert_called_once()
        after = self.rt.state()["view"]
        self.assertEqual(after["cand"], [k for k in self.before["cand"] if k not in ids + ["T-314"]])
        self.assertEqual(after["watch"], ["T-302"])
        self.assertEqual([r["kcrwdm"] for r in self.cache.load_watched()], after["watch"])
        self.assertEqual(after["list"], self.before["list"])
        self.assertFalse(self.school.trace)

    def test_invalid_or_stale_selection_does_not_revoke_running_plan(self):
        with patch.object(self.mon, "due", return_value=False):
            self.plan()
            original = self.mon.snapshot()
            for scope, ids in (("mine", ["T-301"]), ("watch", ["T-301", "T-314"]),
                               ("cand", ["T-301", "T-303"]), ("cand", ["T-301", "T-301"]),
                               ("cand", ["T-301", {}]), ("watch", []), ("cand", "T-301"),
                               ("watch", None), ("watch", ["T-301", "T-302", "T-312", "T-314"])):
                with self.subTest(scope=scope, ids=ids), self.assertRaises(ClientError):
                    self.send("remove", scope=scope, ids=ids)
            for epoch, seq in ((self.rt.epoch - 1, self.rt.serial_number),
                               (self.rt.epoch, self.rt.serial_number - 1)):
                with self.assertRaises(ClientError):
                    self.rt.dispatch(dict(op="remove", scope="watch", ids=["T-301"], epoch=epoch, seq=seq))
            self.assertEqual(self.mon.snapshot(), original)
            self.assertEqual(self.rt.state()["view"], self.before)
            self.assertFalse(self.school.trace)
            self.send("end")

    def test_disk_failure_preserves_both_lists_and_never_renews_consent(self):
        with patch.object(self.mon, "due", return_value=False):
            self.plan()
            with (patch.object(self.cache, "save_watched", return_value=False) as save,
                  self.assertRaisesRegex(ClientError, "无法保存")):
                self.send("remove", scope="cand", ids=["T-301", "T-302", "T-305"])
            save.assert_called_once()
            self.assertEqual(self.rt.state()["view"], self.before)
            self.assertEqual([r["kcrwdm"] for r in self.cache.load_watched()], self.before["watch"])
            self.assertEqual([t["st"] for t in self.mon.snapshot()["tg"]], ["held", "held", "active"])
            self.assertFalse(self.school.trace)
            self.send("end")

    def test_remove_keeps_receipts_selected_records_and_unresolved_writes(self):
        self.send("demo", case="unknown")
        batch = self.send("batch", **self.targets(self.before["cand"]))
        self.send("mine")
        self.send("query", q="极光")
        before = self.rt.state()["view"]
        self.school.trace.clear()
        self.send("remove", scope="cand", ids=before["cand"])
        state = self.rt.state()
        after = state["view"]
        self.assertFalse(after["watch"] or after["cand"])
        self.assertEqual(state["batch"], batch)
        self.assertEqual(after["receipts"], before["receipts"])
        self.assertEqual(after["mine"], before["mine"])
        self.assertEqual(after["personal"]["T-301"], "enrolled")
        self.assertEqual(after["personal"]["T-314"], "needsReview")
        self.assertTrue(set(before["cand"]).issubset({c["id"] for c in after["courses"]}))
        self.send("candidate", id="T-303")
        self.send("candidate", id="T-303")
        self.assertEqual(self.rt.state()["view"]["personal"]["T-303"], "enrolled")
        self.assertFalse(self.school.trace)

    def test_running_plan_rebuilds_only_once_and_keeps_its_original_scope(self):
        with patch.object(self.mon, "due", return_value=False):
            self.plan()
            self.send("toggle", id="T-314")
            with patch.object(self.mon, "_restore", wraps=self.mon._restore) as rebuild:
                self.send("remove", scope="watch", ids=["T-301", "T-302"])
                rebuild.assert_called_once()
            self.assertEqual(self.rt.state()["view"]["watch"], ["T-312", "T-314"])
            self.assertEqual([t["id"] for t in self.mon.snapshot()["tg"] if t["st"] == "active"], ["T-312"])
            self.send("remove", scope="cand", ids=["T-312"])
            self.assertEqual(self.mon.snapshot()["st"], "ended")
            self.assertFalse(self.school.trace)

    def test_remove_during_lookup_or_inflight_write(self):
        for mode, path, expected in (("notify", PUBLIC + "kxkc", 0), ("auto", ADD, 1)):
            with self.subTest(path=path):
                self.send("demo", reset=True)
                self.mon = self.rt.monitor
                desk = self.rt.desk
                entered, revoked, release = Event(), Event(), Event()
                send, remove = desk.session._exchange, self.mon.remove_many

                def block(req):
                    if req.selector == path:
                        entered.set()
                        self.assertTrue(release.wait(4))
                    return send(req)

                def revoke(keys):
                    remove(keys)
                    revoked.set()

                with (patch.object(desk.session, "_exchange", side_effect=block),
                      patch.object(self.mon, "remove_many", side_effect=revoke),
                      ThreadPoolExecutor(max_workers=1) as pool):
                    self.plan(mode)
                    self.rt.wake.set()
                    try:
                        self.assertTrue(entered.wait(2))
                        job = pool.submit(self.send, "remove", scope="cand", ids=self.before["watch"])
                        self.assertTrue(revoked.wait(2))
                        self.assertEqual(self.mon.snapshot()["st"], "ending")
                    finally:
                        release.set()
                    self.assertEqual(job.result(3), {"removed": 3, "unwatched": 3})
                self.assertEqual(self.mon.snapshot()["st"], "ended")
                self.assertEqual((desk.school.writes, desk.school.drops), (expected, 0))
                after = self.rt.state()["view"]
                self.assertFalse(after["watch"])
                self.assertEqual(len(after["receipts"]), expected)
                if expected:
                    self.assertEqual(after["personal"]["T-301"], "enrolled")
