import csv
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from hub import (AUTO, OFFICIAL, MIRROR, Hub, RequestLimits, Stopped, listed_sources,
                 parse_targets, retry_after, scan)
from manifest import load_manifest
from transfer import export_files, load_queue, save_queue


class ImportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.path = self.dir / "list.csv"
        self.rows = [["选择", "仓库类型", "仓库", "文件", "字节", "匹配词"],
                     ["是", "数据集", "test/voice", "labels/vi/train.parquet", 100, "vi"],
                     ["否", "模型", "test/model", "model.bin", 234, "bin"]]

    def write(self):
        with self.path.open("w", encoding="utf-8-sig", newline="") as fp:
            csv.writer(fp).writerows(self.rows)

    def test_csv_roundtrip(self):
        self.write()
        files, chosen, hits = load_manifest(self.path)
        self.assertEqual(chosen, {0})
        self.assertEqual(files[1].kind, "model")
        self.assertEqual(hits[0], "vi")
        export_files(self.path, [(f, i in chosen, hits[i], "", "") for i, f in enumerate(files)])
        self.assertEqual(load_manifest(self.path), (files, chosen, hits))

    def test_xlsx(self):
        try:
            from openpyxl import Workbook
        except ImportError:
            self.skipTest("openpyxl not installed")
        book = Workbook()
        for row in self.rows:
            book.active.append(row)
        path = self.dir / "清单.xlsx"
        book.save(path)
        files, chosen, _ = load_manifest(path)
        self.assertEqual(chosen, {0})
        self.assertEqual(files[1].size, 234)

    def test_reject_unsafe_and_ambiguous(self):
        for key, value in [(3, "../x"), (0, "n/a"), (4, -1)]:
            old = self.rows[1][key]
            self.rows[1][key] = value
            self.write()
            with self.assertRaises(ValueError):
                load_manifest(self.path)
            self.rows[1][key] = old
        self.rows.append(["否"] + self.rows[1][1:])
        self.write()
        with self.assertRaises(ValueError):
            load_manifest(self.path)

    def test_script_list(self):
        self.path.write_text("仓库,文件,字节,匹配标签,类型\na/b,yue/file.parquet,100,yue,标注候选\n"
                             "a/b,yue/file.tar,100,yue,音频或混合文件\n", encoding="gb18030")
        _, checked, hits = load_manifest(self.path)
        self.assertEqual(checked, {0})
        self.assertEqual(hits[1], "yue")

    def test_published_six_language_list(self):
        files, chosen, hits = load_manifest(Path("presets/ZONOS3-six.csv"))
        self.assertEqual(len(chosen), 375)
        self.assertEqual({*hits.values()}, {"th", "yue", "id", "ms", "vi"})
        self.assertEqual(sum(f.size for f in files), 53750449263)
        self.assertTrue(all(f.source == MIRROR and len(f.sha256) == 64 for f in files))
        self.assertEqual(sum(f.path.endswith(".tar") for f in files), 33)
        path = self.dir / "test.json"
        save_queue(path, AUTO, self.dir, files[:1])
        self.assertEqual(load_queue(path)[0], AUTO)
        self.assertEqual(load_queue(path)[2][0].source, MIRROR)


class SiteTests(unittest.TestCase):
    def test_follow_pasted_links_and_override(self):
        text = MIRROR + "/datasets/Zyphra/abc\nhttps://huggingface.co/org/model"
        targets = parse_targets(text)
        sites = listed_sources(text)
        auto = Hub(AUTO, sources=sites)
        self.assertEqual([auto.for_source(t.source).site for t in targets], [MIRROR, OFFICIAL])
        self.assertEqual(Hub(AUTO, sources={MIRROR}).site, MIRROR)
        self.assertEqual(Hub(OFFICIAL).for_source(MIRROR).site, OFFICIAL)
        self.assertEqual(Hub(MIRROR).for_source(OFFICIAL).site, MIRROR)
        self.assertEqual(Hub("https://example.org/hf").for_source(OFFICIAL).site, "https://example.org/hf")
        with self.assertRaises(ValueError):
            Hub(AUTO, token="example", sources=sites)

    def test_429_shared_by_host(self):
        stop = threading.Event()
        now = [0.]
        counts = []
        gate = RequestLimits(counts.append, clock=lambda: now[0])
        def advance(seconds):
            now[0] += seconds
            return False
        stop.wait = advance
        gate.defer(MIRROR, retry_after("63"))
        gate.wait(OFFICIAL, True, stop)
        self.assertEqual(now[0], 0)
        gate.wait(MIRROR, True, stop)
        self.assertEqual(now[0], 63)
        self.assertIn("63 秒", counts[0])
        gate.wait(MIRROR, False, stop)
        self.assertGreater(now[0], 63)
        stop.set()
        with self.assertRaises(Stopped):
            gate.wait(MIRROR, False, stop)

    def test_midscan_publication(self):
        hub = Hub()
        rows = [dict(type="file", size=1, path=f"train/{i}.tar") for i in range(501)]
        snapshots = []
        with patch.object(hub, "json_page", return_value=(rows, "")):
            result, errors = scan(hub, parse_targets("demo/test"), lambda msg: None, snapshots.append)
        self.assertEqual([len(s) for s in snapshots], [500, 1])
        self.assertEqual(result, snapshots[0] + snapshots[1])
        self.assertFalse(errors)
