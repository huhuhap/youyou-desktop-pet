import io
import json
import os
import runpy
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import zstandard

from agent_sources import claude, codex, local_progress, workbuddy
from monitor import Catalog, Session
from progress_copy import local_options
from summary_api import endpoint, summarize


def event(kind, data=None):
    return {"type": kind, "time": int(time.time() * 1000), "data": data or {}}


def header(sid):
    return {"type": "session", "id": sid, "cwd": "C:/examples/" + sid, "createdAt": int(time.time() * 1000)}


def frame(*events):
    lines = "".join(json.dumps(e) + "\n" for e in events).encode()
    return zstandard.ZstdCompressor().compress(lines)


class MonitorTest(unittest.TestCase):
    def test_completed_summary_prioritizes_results(self):
        row = Session(phase="本轮完成", agent="Codex", reply="已修复 WorkBuddy 和 Codex 的气泡，新版正在运行。",
                      public_update="已修复 WorkBuddy 和 Codex 的气泡，新版正在运行。\n"
                                    "- **WorkBuddy** 会过滤内部提示。\n"
                                    "8 项测试通过。")
        candidates = tuple(local_options(row, row.reply, row.phase))
        self.assertIn("已修复 WorkBuddy 和 Codex 的气泡。", candidates)
        self.assertIn("WorkBuddy 会过滤内部提示", candidates[0])
        self.assertNotIn("新版正在运行", str(candidates))

    def test_workbuddy_and_codex_hide_internal_message_wrappers(self):
        now = time.time()
        row = Session()
        workbuddy(row, {"type": "message", "role": "user", "sessionId": "one", "timestamp": now,
                        "content": [{"type": "input_text", "text": '<system-reminder data-id="one">'
                                     "private metadata</system-reminder><system-reminder>more"
                                     "</system-reminder><user_query>在吗？</user_query>"}]})
        workbuddy(row, {"type": "message", "role": "assistant", "sessionId": "one", "timestamp": now,
                        "content": [{"type": "output_text", "text": "在呢，有事直接说。"}]})
        row.accept(event("turn/end", {"reason": "completed"}))
        self.assertEqual(row.request, "在吗？")
        self.assertEqual(local_progress(row, now), "已回应问候，等待你的任务。")
        self.assertNotIn("private metadata", str(row.summary_context(now)))
        workbuddy(row, {"type": "message", "role": "user", "sessionId": "one", "timestamp": now,
                        "content": [{"type": "input_text", "text": "<system-reminder>unclosed"}]})
        self.assertEqual(row.turn, 1)

        row = Session()
        for kind, payload in [("session_meta", {"id": "one", "cwd": "D:/sample"}),
                              ("event_msg", {"type": "task_started"}),
                              ("response_item", {"type": "message", "role": "user", "content": [
                                  {"type": "input_text", "text": "# Files mentioned by the user:\n"
                                   "image.png\n\nDistinguish instructions.\n\n## My request:\n检查气泡文字\n"
                                   '<image name="Image #1">attached image</image>'}]}),
                              ("response_item", {"type": "custom_tool_call", "name": "exec", "call_id": "123"}),
                              ("response_item", {"type": "custom_tool_call_output", "call_id": "123"})]:
            codex(row, {"type": kind, "payload": payload, "timestamp": now})
        self.assertEqual(row.request, "检查气泡文字")
        self.assertEqual(local_progress(row, now), "正在处理「检查气泡文字」。")
        self.assertNotIn("image.png", str(row.summary_context(now)))

    def test_other_agent_event_lifecycles(self):
        row = Session()
        claude(row, {"type": "user", "sessionId": "one", "timestamp": 1760000000,
                     "message": {"content": "核对付款流程"}})
        claude(row, {"type": "assistant", "timestamp": 1760000001, "message": {"stop_reason": "tool_use",
                     "content": [{"type": "tool_use", "name": "Read", "id": "x",
                                  "input": {"file_path": "payment.py"}}]}})
        self.assertEqual((row.agent, row.request, row.detail),
                         ("Claude Code", "核对付款流程", "正在读取 payment.py"))
        claude(row, {"type": "assistant", "timestamp": 1760000002, "message": {
            "content": [{"type": "text", "text": "已核对。"}], "stop_reason": "end_turn"}})
        self.assertEqual(row.phase, "本轮完成")

        row = Session()
        for kind, payload in [("session_meta", {"id": "one", "cwd": "D:/sample"}),
                              ("event_msg", {"type": "task_started"}),
                              ("response_item", {"type": "message", "role": "user",
                                                "content": [{"type": "input_text", "text": "整理任务列表"}]}),
                              ("event_msg", {"type": "turn_aborted"})]:
            codex(row, {"type": kind, "payload": payload, "timestamp": 1760000000})
        self.assertEqual((row.id, row.request, row.phase), ("Codex:one", "整理任务列表", "已停止"))

        row = Session()
        workbuddy(row, {"type": "message", "role": "user", "sessionId": "one",
                        "content": [{"type": "input_text", "text": "汇总会议记录"}], "timestamp": 1760000000})
        workbuddy(row, {"type": "function_call", "name": "read", "arguments": '{"file_path":"notes.md"}',
                        "callId": "read1", "timestamp": 1760000001})
        self.assertEqual((row.id, row.request, row.phase), ("WorkBuddy:one", "汇总会议记录", "进行中"))
        self.assertIn("notes.md", row.detail)

    def test_incremental_projects_partial_frame_and_replacement(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            paths = []
            for sid in ("alpha", "beta"):
                folder = home / "sessions" / sid / ("session-" + sid)
                folder.mkdir(parents=True)
                path = folder / "session.v4.jsonl.zstd"
                paths.append(path)
                path.write_bytes(frame(header(sid), event("turn/start")))
            catalog = Catalog()
            rows, error = catalog.scan(home)
            self.assertFalse(error)
            self.assertEqual({r.id for r in rows if r.active}, {"alpha", "beta"})
            new = frame(event("tool/call", {"name": "edit", "arguments": '{"file_path":"agent.py"}', "callId": "c"}))
            for block in (new[:9], new[9:]):
                with paths[0].open("ab") as fp:
                    fp.write(block)
                rows, error = catalog.scan(home)
                self.assertFalse(error)
            selected = next(r for r in rows if r.id == "alpha")
            self.assertIn("agent.py", selected.detail)
            self.assertEqual(selected.display_phase(time.time() + 600), "暂无新事件")
            paths[0].write_bytes(frame(header("replacement"), event("turn/start"),
                                       event("turn/end", {"reason": {"kind": "error"}})))
            paths[1].unlink()
            rows, _ = catalog.scan(home)
            self.assertEqual([(r.id, r.phase) for r in rows], [("replacement", "出错")])

    def test_plan_approval_and_finish(self):
        row = Session()
        for e in [header("alpha"), event("turn/start"), event("todo/write", {"todos": [
                {"content": "读取日志", "status": "completed"}, {"content": "核对摘要", "status": "in_progress"}]}),
                event("approval/asked", {"id": "a", "toolName": "read"}), event("step/start")]:
            row.accept(e)
        self.assertEqual((row.phase, row.plan, row.progress), ("等待确认", "核对摘要", "1/2 步"))
        row.accept(event("approval/decided", {"id": "a"}))
        row.accept(event("tool/call", {"callId": "q", "name": "ask_user_question"}))
        self.assertEqual(row.phase, "等待答复")
        row.accept(event("tool/result", {"message": {"toolCallId": "q"}}))
        self.assertEqual(row.phase, "进行中")
        row.accept(event("assistant/message", {"message": {"content": [
            {"type": "reasoning", "text": "private"}, {"type": "text", "text": "摘要已核对。"}]}}))
        row.accept(event("turn/end", {"reason": {"kind": "completed"}}))
        self.assertEqual((row.phase, row.detail), ("本轮完成", "摘要已核对。"))

    def test_summary_context_tracks_user_goal_and_current_turn(self):
        row = Session()
        for e in [
            header("alpha"), event("turn/start"),
            event("user/message", {"source": {"kind": "user"}, "content": [
                {"type": "text", "text": "修复上传后一直转圈"}]}),
            event("assistant/message", {"message": {"content": [
                {"type": "reasoning", "text": "private"},
                {"type": "text", "text": "已复现上传卡住。"}]}}),
            event("tool/call", {"callId": "e", "name": "edit", "arguments": '{"file_path":"upload.js"}'}),
            event("tool/result", {"message": {"toolCallId": "e", "isError": True}}),
            event("user/message", {"source": {"kind": "runtime-context"}, "content": [
                {"type": "text", "text": "internal metadata"}]}),
        ]:
            row.accept(e)
        ctx = row.summary_context(time.time())
        self.assertEqual(ctx["本轮用户要求"], "修复上传后一直转圈")
        self.assertEqual(ctx["最近公开进展或回复"], "已复现上传卡住。")
        self.assertIn("工具报告失败", ctx["最近操作与结果（从早到晚）"][-1])
        self.assertNotIn("private", str(ctx))
        row.accept(event("turn/start"))
        row.accept(event("user/message", {"content": [{"type": "text", "text": "继续"}]}))
        ctx = row.summary_context(time.time())
        self.assertEqual(ctx["本轮用户要求"], "继续")
        self.assertEqual(ctx["上一条用户要求"], "修复上传后一直转圈")
        self.assertNotIn("upload.js", str(ctx))

    def test_api_request(self):
        captured = []
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                captured.append((self.path, json.load(io.BytesIO(self.rfile.read(int(self.headers["Content-Length"]))))))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"choices":[{"message":{"content":"summary"}}]}')

            def log_message(self, *args):
                pass
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                base = f"http://127.0.0.1:{server.server_port}/v1"
                with patch("summary_api.get_key", return_value=""):
                    self.assertEqual(summarize(base, "local-model", {"状态": "进行中",
                                               "最近操作": ("检查 Bearer fake-test-token-for-redaction",)}), "summary")
                self.assertEqual(captured[0][0], "/v1/chat/completions")
                self.assertEqual(captured[0][1]["model"], "local-model")
                self.assertNotIn("fake-test-token-for-redaction", captured[0][1]["messages"][1]["content"])
                self.assertEqual(endpoint(endpoint(base)), endpoint(base))
            finally:
                server.shutdown()

    def test_data_directories_are_independent_and_saved(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication, QPushButton
        app = QApplication.instance() or QApplication([])
        module = runpy.run_path(str(Path(__file__).with_name("companion.pyw")))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prefs = QSettings(str(root / "test.ini"), QSettings.IniFormat)
            home = root / "deepseek"
            prefs.setValue("home", str(home))
            for source in ("claude", "codex", "workbuddy"):
                prefs.setValue(f"directories/{source}", str(root / source))
            with patch.dict(module["Pet"].__init__.__globals__, {"QSettings": lambda *_: prefs}):
                pet = module["Pet"]()
            pet.timer.stop()
            pet.preferences()
            manage = next(button for button in pet.options.findChildren(QPushButton)
                          if button.text() == "管理数据目录…")
            manage.click()
            dirs = pet.options.findChild(module["DataDirectories"])
            self.assertTrue(dirs.isVisible())
            self.assertEqual(dirs.fields["deepseek"].text(), str(home))
            self.assertEqual(set(dirs.fields), {"deepseek", "claude", "codex", "workbuddy"})

            custom = root / "new claude directory"
            log = custom / "projects" / "sample" / "demo.jsonl"
            log.parent.mkdir(parents=True)
            log.write_text(json.dumps({"type": "user", "sessionId": "demo", "cwd": str(custom),
                                       "timestamp": time.time(), "message": {"content": "检查报告"}}) + "\n",
                           encoding="utf-8")
            dirs.fields["claude"].setText(str(custom))
            dirs.save()
            self.assertEqual(prefs.value("directories/claude"), str(custom))
            self.assertEqual(pet.data_directories["deepseek"], home)
            self.assertEqual(pet.data_directories["workbuddy"], root / "workbuddy")
            rows, errors = pet.agent_catalog.scan()
            self.assertEqual(errors, 0)
            self.assertEqual([(row.id, row.request) for row in rows], [("Claude Code:demo", "检查报告")])
            app.processEvents()

            manage.click()
            dirs = pet.options.findChild(module["DataDirectories"])
            dirs.restore_defaults()
            self.assertFalse(dirs.fields["claude"].text())
            dirs.reject()
            self.assertEqual(prefs.value("directories/claude"), str(custom))
            pet.options.reject()
            pet.hide()
            pet.tray.hide()

    def test_ui_pin_switch_and_api_fallback(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication, QCheckBox
        app = QApplication.instance() or QApplication([])
        module = runpy.run_path(str(Path(__file__).with_name("companion.pyw")))
        with tempfile.TemporaryDirectory() as tmp:
            prefs = QSettings(str(Path(tmp) / "test.ini"), QSettings.IniFormat)
            prefs.setValue("home", tmp)
            with patch.dict(module["Pet"].__init__.__globals__, {"QSettings": lambda *_: prefs}):
                pet = module["Pet"]()
            pet.timer.stop()
            pet.rows = [Session(id=k, cwd="D:/"+k, phase="进行中", detail=k, stamp=time.time()) for k in ("a", "b")]
            pet.show()
            pet.pick()
            pet.picker.items.setCurrentRow(2)
            pet.picker.choose()
            self.assertEqual(prefs.value("session"), "b")
            pet.rows.reverse()
            pet.render()
            self.assertEqual(pet.cards["b"].activity.text(), "b")
            pet.preferences()
            self.assertTrue(pet.options.isVisible())
            app.processEvents()
            footer_gap = pet.options.height() - pet.options.buttons.geometry().bottom() - 1
            self.assertLessEqual(footer_gap, 12)
            self.assertEqual([c.text() for c in pet.options.findChildren(QCheckBox)], ["使用 API 生成简短进展"])
            pet.options.reject()
            pet.next_scan = float("inf")
            while pet.scanning:
                pet.tick()
                time.sleep(.01)
            pet.rows = [Session(id="b", agent="WorkBuddy", phase="进行中", detail="b", stamp=time.time())]
            pet.api_enabled = True
            with patch.object(pet, "ask_api") as ask:
                pet.render()
                token, _ = ask.call_args.args
                pet.mail.put(("api", (token, "", "连接失败")))
                pet.tick()
                card = pet.cards["b"]
                self.assertEqual(card.activity.text(), "b")
                self.assertIn("本地摘要", card.age_label.text())
                card.next_request = 0
                pet.render()
                token, _ = ask.call_args.args
                pet.rows[0].detail = "下一条工具事件"
                pet.render()
                pet.mail.put(("api", (token, "关于任务的摘要", "")))
                pet.tick()
                self.assertEqual(card.activity.text(), "关于任务的摘要")
                self.assertEqual(card.summary_source.text(), "AI")
                self.assertEqual(card.summary_source.toolTip(), "近期 AI 摘要")
                app.processEvents()
                self.assertLess(card.status.geometry().right(), card.summary_source.geometry().left())
                self.assertLess(card.summary_source.geometry().right(), card.header_buttons[0].geometry().left())
                pet.rows[0].turn += 1
                pet.render()
                self.assertEqual(card.activity.text(), "下一条工具事件")
            pet.hide()
            pet.reveal()
            self.assertTrue(pet.isVisible())
            pet.quit()
            pet.hide()
            app.processEvents()

    def test_mascot_bubble_hover_drag_and_menu(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import QEvent, QPoint, QSettings, Qt
        from PySide6.QtGui import QContextMenuEvent
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QPushButton
        app = QApplication.instance() or QApplication([])
        module = runpy.run_path(str(Path(__file__).with_name("companion.pyw")))
        with tempfile.TemporaryDirectory() as tmp:
            prefs = QSettings(str(Path(tmp) / "pet.ini"), QSettings.IniFormat)
            prefs.setValue("home", tmp)
            with patch.dict(module["Pet"].__init__.__globals__, {"QSettings": lambda *_: prefs}):
                pet = module["Pet"]()
            pet.move(50, 50)
            pet.show()
            pet.render()
            app.processEvents()
            sprite = pet.mascot
            self.assertFalse(sprite.sprite.isNull())
            self.assertFalse(pet.icon.isNull())
            anchor = sprite.mapToGlobal(QPoint())
            def close_card():
                card = pet.cards[pet.visible_order[0]]
                cross = next(b for b in card.findChildren(QPushButton) if b.text() == "×")
                QTest.mouseClick(cross, Qt.LeftButton)
            close_card()
            self.assertTrue(pet.stack.isHidden())
            self.assertTrue(sprite.isVisible() and pet.timer.isActive())
            self.assertEqual(sprite.mapToGlobal(QPoint()), anchor)
            self.assertEqual(pet.size(), sprite.size())
            center = sprite.rect().center()
            QTest.mousePress(sprite, Qt.LeftButton, pos=center)
            QTest.mouseMove(sprite, center + QPoint(24, 0))
            QTest.mouseRelease(sprite, Qt.LeftButton, pos=center)
            self.assertTrue(pet.stack.isHidden())
            self.assertNotEqual(sprite.mapToGlobal(QPoint()), anchor)
            QTest.mouseClick(sprite, Qt.LeftButton, pos=center)
            self.assertTrue(pet.stack.isVisible())
            QTest.mouseClick(sprite, Qt.LeftButton, pos=center)
            self.assertTrue(pet.stack.isHidden())
            QTest.mouseClick(sprite, Qt.LeftButton, pos=center)
            self.assertTrue(pet.stack.isVisible())
            sprite.leaveEvent(QEvent(QEvent.Leave))
            QTest.qWait(420)
            idle = sprite.grab().toImage()
            sprite.enterEvent(QEvent(QEvent.Enter))
            QTest.qWait(420)
            alert = sprite.grab().toImage()
            self.assertNotEqual(alert, idle)
            QTest.qWait(220)
            self.assertNotEqual(sprite.grab().toImage(), alert)
            sprite.leaveEvent(QEvent(QEvent.Leave))
            QTest.qWait(420)
            self.assertEqual(sprite.grab().toImage(), idle)
            self.assertFalse(sprite.motion_timer.isActive())
            close_card()
            app.sendEvent(sprite, QContextMenuEvent(QContextMenuEvent.Mouse, center, sprite.mapToGlobal(center)))
            self.assertTrue(pet.menu.isVisible())
            action = next(a for a in pet.menu.actions() if a.text() == "退出桌宠")
            with patch.object(QApplication, "quit") as quit_app:
                action.trigger()
                quit_app.assert_called_once()
            pet.menu.hide()
            pet.rows = [Session(id=agent, agent=agent, phase="进行中", detail="测试进展",
                                stamp=time.time()) for agent in ("DeepSeek", "Claude Code", "Codex", "WorkBuddy")]
            pet.restore_cards()
            self.assertEqual(len(pet.visible_order), 4)
            app.processEvents()
            self.assertEqual(sorted(card.y() for card in pet.cards.values()),
                             [pet.cards[key].y() for key in pet.visible_order])
            fit_card = pet.cards["Codex"]
            self.assertTrue(fit_card.fit_activity(("很长的摘要正文" * 20, "已查明原因，正在修复。"), ("本地正文",)))
            self.assertEqual(fit_card.activity.text(), "已查明原因，正在修复。")
            self.assertFalse(fit_card.fit_activity(("很长的摘要正文" * 20,), ("本地正文",)))
            self.assertEqual(fit_card.activity.text(), "本地正文")
            self.assertFalse(fit_card.toolTip())
            close_card()
            self.assertEqual(pet.visible_order, ["Claude Code", "Codex", "WorkBuddy"])
            pet.rows[0].turn += 1
            pet.render()
            self.assertEqual(len(pet.visible_order), 4)
            pet.hide()


if __name__ == "__main__":
    unittest.main()
