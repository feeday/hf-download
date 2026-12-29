"""Run in Windows CI or in a graphical local session."""
import os
import tempfile
import time
import threading
from http.server import ThreadingHTTPServer
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from app import App, PAGE
from hub import RemoteFile
from test_transfer import DATA, Handler


class GuiTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError:
            if os.name == "nt":
                raise
            self.skipTest("no display")
        def cleanup():
            for task in self.root.tk.call("after", "info"):
                self.root.after_cancel(task)
            self.root.destroy()
        self.addCleanup(cleanup)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.app = App(self.root, self.tmp / "settings")
        self.root.update()

    def wait_for_idle(self):
        deadline = time.monotonic() + 12
        while self.app.busy and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.02)
        self.assertFalse(self.app.busy)

    def test_preset_and_multi_page(self):
        app = self.app
        app.preset()
        self.assertEqual(len(app.signature()[0].splitlines()), 4)
        app.files = [RemoteFile("dataset", "test/corpus", "main", f"labels/th/{i}.parquet", 1)
                     for i in range(PAGE + 1)]
        app.apply_filter()
        self.assertEqual(len(app.chosen), PAGE + 1)
        app.goto(1)
        app.toggle([PAGE])
        self.assertEqual(len(app.chosen), PAGE)
        app.choose("invert")
        self.assertEqual(app.chosen, {PAGE})
        app.toggle_editor()
        self.root.update()
        self.assertFalse(app.editor.winfo_ismapped())
        app.toggle_editor()
        self.root.update()
        self.assertTrue(app.editor.winfo_ismapped())

    @patch.dict(os.environ, {"no_proxy": "127.0.0.1", "NO_PROXY": "127.0.0.1"})
    @patch("app.messagebox.showerror", side_effect=AssertionError)
    @patch("app.messagebox.showwarning", side_effect=AssertionError)
    @patch("app.messagebox.askyesno", return_value=True)
    def test_scan_select_download_recover(self, confirm, warn, err):
        app = self.app
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.mode, server.requests = "normal", []
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        app.site.set(f"http://127.0.0.1:{server.server_port}/mirror")
        app.folder.set(str(self.tmp / "目录"))
        app.urls.insert("1.0", "org/demo")
        app.start_scan()
        self.wait_for_idle()
        self.assertEqual(app.chosen, {0})
        self.assertEqual(len(server.requests), 1)
        app.begin()
        self.wait_for_idle()
        self.assertEqual(app.stats[0][0], "完成")
        self.assertEqual((self.tmp / "目录/datasets/org/demo/data/a.bin").read_bytes(), DATA)
        app.clear()
        app.restore()
        self.assertEqual(app.chosen, {0})
        app.begin()
        self.wait_for_idle()
        self.assertEqual(app.stats[0][0], "已跳过")
        self.assertEqual(len(server.requests), 2)
        err.assert_not_called()
        warn.assert_not_called()

    @patch("app.messagebox.askyesno", return_value=True)
    def test_preset_txt_and_imported_selection(self, confirm):
        app = self.app
        app.six_preset()
        self.assertEqual(len(app.chosen), 375)
        self.assertEqual(len(app.signature()[0].splitlines()), 19)
        self.assertEqual(app.selected_size(), 53750449263)
        app.six_preset("paired")
        self.assertEqual(app.selected_size(), 49491044206)
        app.six_preset("supplement")
        self.assertEqual(len(app.chosen), 36)
        self.assertEqual(app.selected_size(), 49366306472)
        addresses = self.tmp / "补下载.txt"
        addresses.write_text(app.signature()[0], encoding="utf-8-sig")
        self.assertEqual(len(app.signature()[0].splitlines()), 6)
        app.clear()
        with patch("app.filedialog.askopenfilename", return_value=str(addresses)):
            app.import_list()
        self.assertEqual(app.selected_size(), 49366306472)
        self.assertEqual(app.actual_host.get(), "hf-mirror.com")
        app.toggle([0])
        app.suffix.set("parquet")
        app.apply_filter()
        self.assertEqual(len(app.chosen), 3)
        app.reset_filter()
        app.apply_filter()
        self.assertEqual(len(app.chosen), 35)
        app.choose("all")
        self.assertEqual(len(app.chosen), 36)
        app.six_preset("audio")
        self.assertEqual(len(app.chosen), 33)

    def test_migrate_old_setting(self):
        app = self.app
        app.storage.mkdir(parents=True, exist_ok=True)
        (app.storage / "preferences.json").write_text('{"site":"https://huggingface.co"}')
        app.settings()
        self.assertEqual(app.site.get(), "自动跟随链接")
        app.urls.insert("1.0", "https://hf-mirror.com/datasets/a/b")
        self.root.update()
        self.assertEqual(app.hub(app.stop).site, "https://hf-mirror.com")
        app.site.set("https://huggingface.co")
        app.settings(True)
        app.settings()
        self.assertEqual(app.hub(app.stop).site, "https://huggingface.co")
