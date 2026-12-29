import unittest
from urllib.request import Request

from hub import (Filter, Hub, LANGS, MIRROR, OFFICIAL, Redirect, RemoteFile, Target, ZONOS,
                 endpoint, parse_target, parse_targets, scan, search_many)


def example(path, repo="test/voices", kind="dataset"):
    return RemoteFile(kind, repo, "main", path, 12)


class AddressTests(unittest.TestCase):
    def test_mixed_targets(self):
        text = """https://huggingface.co/datasets/user/speech
https://hf-mirror.com/author/model/tree/main
model:author/model
datasets/abc/def
hf://datasets/test/set
# Ignore this
abc/def"""
        self.assertEqual(parse_targets(text), [Target("dataset", "user/speech"), Target("model", "author/model"),
                                               Target("dataset", "abc/def"), Target("dataset", "test/set")])

    def test_urls_and_paths(self):
        source = "https://my.example/mirror"
        f = parse_target(source + "/datasets/org/data/blob/dev/a/b%20c.txt?download=true", site=source)
        self.assertEqual(f, Target("dataset", "org/data", "dev", "a/b c.txt", True))
        self.assertEqual(parse_target("https://huggingface.co/acme/model/resolve/main/x.gguf").kind, "model")
        self.assertEqual(parse_target("https://huggingface.co/gpt2/tree/main/onnx"),
                         Target("model", "gpt2", "main", "onnx"))
        self.assertEqual(parse_target("https://hf-mirror.com/u/r/tree/refs%2Fpr%2F5").rev, "refs/pr/5")
        self.assertEqual(example("a/文 本.txt").url(MIRROR),
                         MIRROR + "/datasets/test/voices/resolve/main/a/%E6%96%87%20%E6%9C%AC.txt")

    def test_bad_paths(self):
        for bad in ("../x", "a/../x", "/absolute", "x:y", "C:/dir", "a\\x", "nul.txt", "AUX", "COM2.txt", "foo./x", "x ", "x//x"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                example(bad)
        for bad in ("https://huggingface.co/spaces/test/app", "a/b/c", "file:///c:/test",
                    "https://huggingface.co/a/b/blob/main/../file", "https://user:pwd@host/org/repo"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_target(bad)

    def test_source_and_creds(self):
        self.assertEqual(endpoint(MIRROR + "///"), MIRROR)
        for bad in ("https://foo:bar@site", "ftp://foo.com", "https://site/path?token=1", "https://site/a/../b"):
            with self.assertRaises(ValueError):
                endpoint(bad)
        with self.assertRaises(ValueError):
            Hub(MIRROR, token="dummy")
        request = Request(OFFICIAL + "/test", headers={"Authorization": "Bearer dummy", "Range": "bytes=3-"})
        redirected = Redirect().redirect_request(request, None, 302, "", {}, "https://cdn.example/test")
        self.assertNotIn("Authorization", redirected.headers)
        self.assertIn("Range", redirected.headers)

    def test_filter(self):
        self.assertEqual(Filter("th,vi", boundary=True).match(example("data__VI-02.wav")), "VI")
        self.assertIsNone(Filter("id", boundary=True).match(example("inside/data.wav")))
        self.assertIsNone(Filter("id,vi", every=True).match(example("vi.wav")))
        self.assertIsNotNone(Filter("id vi", every=True).match(example("id/vi.wav")))
        self.assertIsNone(Filter("train", "test", "wav").match(example("train/test.wav")))
        self.assertIsNotNone(Filter(extensions="*.tar.gz，.mp3").match(example("zh/sample.TAR.GZ")))
        self.assertIsNone(Filter(category="标注候选").match(example("config.json", kind="model")))
        self.assertEqual(Filter(category="模型权重").match(example("m.gguf", kind="model")), "")

    def test_zonos_filter(self):
        f = Filter(LANGS, category="标注候选", boundary=True)
        self.assertEqual(f.match(example("labels/espnet__yodas3__lo/data.parquet")), "lo")
        self.assertIsNone(f.match(example("data/CMKL__Porjai-Thai-voice-dataset-central/0001.tar")))
        self.assertEqual(f.match(example("text/vi-001.parquet", ZONOS[-1])), "vi")
        self.assertIsNone(f.match(example("labels/inside/0001.parquet")))

    def test_pages_and_overlap(self):
        hub = Hub(MIRROR + "/hub")
        seen = []
        first = {"type": "file", "path": "data/1.wav", "size": 5}
        second = dict(first, path="data/2.wav")
        def page(url, label):
            seen.append(url)
            if "cursor=" in url:
                return [second, dict(first, path="../x")], ""
            return [first], '<https://huggingface.co/api/datasets/a/b/tree/main?cursor=NEXT>; rel="next"'
        hub.json_page = page
        result, errors = scan(hub, [Target("dataset", "a/b"), Target("dataset", "a/b", "main", "data/1.wav", True)], lambda s: None)
        self.assertEqual([f.path for f in result], ["data/1.wav", "data/2.wav"])
        self.assertEqual(len(errors), 1)
        self.assertEqual(seen[1], MIRROR + "/hub/api/datasets/a/b/tree/main?cursor=NEXT")
        self.assertIn("/main/data?", seen[-1])

    def test_repeated_cursor(self):
        hub = Hub()
        hub.json_page = lambda *args: ([], '<?cursor=same>; rel="next"')
        with self.assertRaises(ValueError):
            list(hub.files(Target("model", "a/b")))

    def test_search_dedup_and_access(self):
        hub = Hub()
        hub.search = lambda *a: [{"id": "org/public", "tags": ["license:mit"]}, {"id": "org/locked", "gated": "manual"}]
        rows, errors = search_many(hub, "dataset", ["one", "two"], True, lambda msg: None)
        self.assertEqual(errors, [])
        self.assertEqual(rows, [("org/public", "mit", "公开", 0)])
