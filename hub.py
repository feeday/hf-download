"""Repository URLs, file filters and the paginated Hugging Face HTTP API."""
from __future__ import annotations

import http.client
import json
import math
import queue
import re
import ssl
import threading
import time
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from pathlib import PurePosixPath
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

AUTO = "自动跟随链接"
OFFICIAL = "https://huggingface.co"
MIRROR = "https://hf-mirror.com"
ZONOS = tuple("Zyphra/ZONOS3-dataset-" + part for part in ("cc0", "cc-by", "cc-by-sa", "labels"))
LANGS = ("yue nan hokkien minnan cantonese southern-min vi vie vietnamese th tha thai id ind "
         "indonesian ms msa malay fil tl tgl tagalog filipino my mya burmese km khm khmer lo "
         "lao jv jav javanese su sun sundanese ceb cebuano tet tetum ilo min mad")
CATEGORIES = ("全部文件", "标注候选", "非标注文件", "音频", "压缩包 / 分片", "模型权重", "图片", "视频")
KINDS = {"dataset": "数据集", "model": "模型"}
RESERVED = re.compile(r"^(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:LPT|COM)[0-9¹²³])(?: *\.|$)", re.I)


class Stopped(Exception):
    """User-requested pause."""


class Retryable(Exception):
    """A transient failure for which a fresh HTTP request is useful."""


def checkpoint(stop):
    if stop.is_set():
        raise Stopped


def endpoint(value):
    value = value.strip().rstrip("/")
    parts = urlsplit(value)
    if (parts.scheme not in ("https", "http") or not parts.hostname or parts.username is not None
            or parts.query or parts.fragment or re.search(r"[\s\\?#]", value)
            or ".." in unquote(parts.path).split("/")):
        raise ValueError("下载站点应为 http(s)://域名，可带端口和路径，不含账号、参数或片段。")
    _ = parts.port  # Check the port before starting a task.
    return value


def site_choice(value):
    return AUTO if value.strip() == AUTO else endpoint(value)


def source_of(line):
    """Only the two recognised public services can be selected by pasted input."""
    line = re.sub(r"^(?:dataset|model|数据集|模型):\s*", "", line.strip().strip('"'), flags=re.I)
    host = line.split("://", 1)[-1].split("/", 1)[0].lower().split(":")[0]
    if host in ("huggingface.co", "www.huggingface.co", "hf.co"):
        return OFFICIAL
    if host == "hf-mirror.com":
        return MIRROR
    return ""


def listed_sources(text):
    return {site for line in text.splitlines() if (site := source_of(line))}


def safe_parts(value):
    parts = value.split("/")
    for name in parts:
        if (not name or name.endswith((" ", ".")) or re.search(r'[\x00-\x1f<>:"\\|?*]', name)
                or RESERVED.match(name) or len(name.encode("utf-16-le")) > 510):
            raise ValueError(f"Windows 不支持此路径：{value}")
    return parts


def validate_repo(repo):
    parts = safe_parts(repo)
    if len(parts) > 2 or any(not re.fullmatch(r"[\w.\-]+", s) or s.startswith(".") for s in parts):
        raise ValueError(f"仓库 ID 格式错误：{repo}，请使用 作者/仓库名")


def parse_target(line, default="dataset", site=OFFICIAL):
    raw = line.strip().strip('"').rstrip("/")
    for prefix, kind in (("dataset:", "dataset"), ("model:", "model"), ("数据集:", "dataset"), ("模型:", "model")):
        if raw.startswith(prefix):
            default = kind
            raw = raw[len(prefix):].strip()
            break
    if raw.startswith("hf://"):
        raw = raw[5:]
        default = "model"
    if "://" not in raw and raw.startswith(("huggingface.co/", "hf-mirror.com/", "www.huggingface.co/")):
        raw = "https://" + raw
    u = urlsplit(raw)
    if u.scheme:
        if u.scheme not in ("https", "http") or not u.hostname or u.username is not None:
            raise ValueError("仅支持 Hugging Face 仓库链接或 ID，请勿在链接中包含登录信息。")
        base = urlsplit(site)
        if u.hostname not in {"huggingface.co", "www.huggingface.co", "hf-mirror.com", "hf.co", base.hostname}:
            raise ValueError(f"无法识别 {u.hostname}，自定义镜像请先填入下载站点。")
        raw = u.path
        if u.netloc == base.netloc and raw.startswith(base.path.rstrip("/") + "/"):
            raw = raw[len(base.path.rstrip("/")):]
        default = "model"
    else:
        raw = u.path
    parts = raw.strip("/").split("/")
    if parts and parts[0] in ("datasets", "models", "spaces"):
        if parts[0] == "spaces":
            raise ValueError("请选择模型或数据集，暂不支持 Space。")
        default = parts.pop(0)[:-1]
    if default not in KINDS:
        raise ValueError("请选择模型或数据集。")
    rev, subpath, single = "main", "", False
    for i in (2, 1):
        if len(parts) > i + 1 and parts[i] in ("tree", "resolve", "blob", "raw"):
            rev = unquote(parts[i + 1])
            single = parts[i] != "tree"
            subpath = unquote("/".join(parts[i + 2:]))
            parts = parts[:i]
            if single and not subpath:
                raise ValueError("文件链接缺少文件名。")
            break
    repo = unquote("/".join(parts)).removesuffix(".git")
    validate_repo(repo)
    if subpath:
        safe_parts(subpath)
    if not rev or any(x in ("", ".", "..") for x in rev.split("/")) or "\\" in rev:
        raise ValueError("版本号或分支名不正确。")
    return Target(default, repo, rev, subpath, single, source_of(line))


@dataclass(frozen=True, slots=True)
class Target:
    kind: str
    repo: str
    rev: str = "main"
    subpath: str = ""
    single: bool = False
    source: str = field(default="", compare=False)

    @property
    def label(self):
        return f"{KINDS[self.kind]} {self.repo}" + (f"@{self.rev}" if self.rev != "main" else "")


def parse_targets(text, default="dataset", site=OFFICIAL):
    targets = {}
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        try:
            targets[parse_target(line, default, site)] = None
        except ValueError as exc:
            raise ValueError(f"第 {n} 行：{exc}") from exc
    if not targets:
        raise ValueError("请先输入仓库地址，也可以在线搜索或载入 ZONOS3 示例。")
    return list(targets)


@dataclass(frozen=True, slots=True)
class RemoteFile:
    kind: str
    repo: str
    rev: str
    path: str
    size: int
    sha256: str = ""
    oid: str = ""
    source: str = field(default="", compare=False)

    def __post_init__(self):
        validate_repo(self.repo)
        if self.source not in ("", OFFICIAL, MIRROR):
            raise ValueError("清单的来源站点不受支持，请手动指定自定义站点。")
        if self.kind not in KINDS or not isinstance(self.size, int) or self.size < 0:
            raise ValueError("文件类型或字节数不正确。")
        if not self.rev or any(p in ("", ".", "..") for p in self.rev.split("/")):
            raise ValueError("版本号不正确。")
        safe_parts(self.path)
        for value, length in ((self.sha256, 64), (self.oid, 40)):
            if value and (len(value) != length or not re.fullmatch("[0-9a-f]+", value)):
                raise ValueError("文件校验值无效。")

    @property
    def relative(self):
        parts = [self.kind + "s"]
        if self.rev != "main":
            parts = ["versions", quote(self.rev, safe=""), *parts]
        if "/" not in self.repo:
            parts.append("_single_")
        return "/".join([*parts, self.repo, self.path])

    def url(self, site):
        prefix = "/datasets/" if self.kind == "dataset" else "/"
        return f"{site}{prefix}{quote(self.repo)}/resolve/{quote(self.rev, safe='')}/{quote(self.path)}"

    @property
    def category(self):
        name = self.path.lower()
        f = PurePosixPath(name)
        ext = f.suffix
        if self.kind == "dataset" and (
            self.repo.lower().endswith("-labels") or ext in (".json", ".jsonl", ".csv", ".tsv", ".txt")
            or (ext in (".parquet", ".gz") and set(f.parts) & {"labels", "annotations", "metadata"})
        ):
            return "标注候选"
        if ext in (".wav", ".mp3", ".ogg", ".flac", ".opus", ".m4a", ".aac", ".wma", ".webm-audio"):
            return "音频"
        if ext in (".safetensors", ".bin", ".pth", ".pt", ".gguf", ".ckpt", ".onnx", ".h5", ".ggml", ".pkl"):
            return "模型权重"
        if ext in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tiff", ".avif"):
            return "图片"
        if ext in (".mp4", ".avi", ".mkv", ".mov", ".flv", ".webm", ".ts", ".m4v"):
            return "视频"
        if ext in (".zip", ".tar", ".tgz", ".gz", ".bz2", ".xz", ".7z", ".zst", ".rar", ".parquet", ".arrow") or ext[1:].isdigit():
            return "压缩包 / 分片"
        return "其他"


def tokens(text):
    return list(dict.fromkeys(t for t in re.split(r"[,，;；|、\s]+", text.strip()) if t))


class Filter:
    def __init__(self, include="", exclude="", extensions="", category="全部文件", every=False, boundary=False):
        self.every, self.category = every, category
        self.extensions = tuple("." + t.lower().lstrip("*.") for t in tokens(extensions) if t not in ("*", "*.*"))

        def matcher(term):
            search = re.escape(term)
            if boundary:
                search = rf"(?<![a-z0-9]){search}(?![a-z0-9])"
            return re.compile(search, re.I)
        self.include = [matcher(t) for t in tokens(include)]
        self.exclude = [matcher(t) for t in tokens(exclude)]

    def match(self, item):
        if self.extensions and not item.path.lower().endswith(self.extensions):
            return None
        if self.category == "非标注文件":
            if item.category == "标注候选":
                return None
        elif self.category != "全部文件" and self.category != item.category:
            return None
        if any(rx.search(item.path) for rx in self.exclude):
            return None
        if not self.include:
            return ""
        hits = []
        for rx in self.include:
            result = rx.search(item.path)
            if result:
                hits.append(result.group())
                if not self.every:
                    break
            elif self.every:
                return None
        return ", ".join(hits) if hits else None


class Redirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme not in ("https", "http") or (req.type == "https" and not newurl.startswith("https://")):
            raise ValueError("站点重定向到不安全的地址，已停止。")
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new and (req.type, req.host) != (new.type, new.host):
            new.remove_header("Authorization")
        return new


def friendly(exc):
    if isinstance(exc, HTTPError):
        message = {401: "需要登录或 Token 无效", 403: "无权访问或链接已过期，请核对授权或站点",
                   404: "仓库、版本或文件不存在，或站点尚未同步", 429: "站点限流，请稍后重试"}
        return f"HTTP {exc.code}  " + message.get(exc.code, str(exc.reason))
    reason = getattr(exc, "reason", exc)
    if isinstance(reason, TimeoutError) or getattr(reason, "winerror", None) == 10060:
        return "连接超时，请检查网络或切换下载站点"
    if isinstance(exc, URLError):
        return f"连接失败：{exc.reason}"
    return str(exc) or type(exc).__name__


def retry_after(header):
    header = header.strip()
    if header.isdigit():
        return int(header)
    try:
        return max(0, math.ceil(parsedate_to_datetime(header).timestamp() - time.time()))
    except (OverflowError, TypeError, ValueError):
        return 0


class RequestLimits:
    """One host's Retry-After applies to all its workers, including new jobs."""
    def __init__(self, countdown=None, clock=time.monotonic):
        self.lock = threading.Lock()
        self.clock = clock
        self.next_request, self.cooldown, self.reported = {}, {}, {}
        self.countdown = countdown or (lambda msg: None)

    def defer(self, site, seconds):
        host = urlsplit(site).netloc
        with self.lock:
            self.cooldown[host] = max(self.cooldown.get(host, 0), self.clock() + seconds)

    def wait(self, site, api, stop):
        host = urlsplit(site).netloc
        spacing = (1.5 if api else .45) if host == "hf-mirror.com" else 0
        while True:
            checkpoint(stop)
            with self.lock:
                now = self.clock()
                remaining = self.cooldown.get(host, 0) - now
                delay = max(remaining, self.next_request.get(host, 0) - now)
                if delay <= 0:
                    self.next_request[host] = now + spacing
                    self.reported.pop(host, None)
                    return
                seconds = math.ceil(remaining)
                if seconds > 0 and self.reported.get(host) != seconds:
                    self.reported[host] = seconds
                    self.countdown(f"{host}  ·  HTTP 429 限流，本站暂停新请求，剩余 {seconds} 秒")
            if stop.wait(min(delay, 1)):
                raise Stopped


class Hub:
    def __init__(self, site=OFFICIAL, token="", stop=None, retries=6, notify=None, timeout=35, sources=(), limits=None):
        self.choice = site_choice(site)
        sources = set(sources) - {""}
        if sources - {OFFICIAL, MIRROR}:
            raise ValueError("自定义站点请在下载站点栏手动输入。")
        self.site = self.choice
        if self.choice == AUTO:
            self.site = MIRROR if sources == {MIRROR} else OFFICIAL
        self.token = token.strip()
        if self.token and self.choice == AUTO and MIRROR in sources:
            raise ValueError("镜像链接不能使用 Token。请清空 Token 或手动选择原站。")
        if self.token and self.site != OFFICIAL:
            raise ValueError("为保护账号，Token 仅可用于原站。切换到镜像前请清空 Token。")
        if self.token and not re.fullmatch(r"[A-Za-z0-9_-]+", self.token):
            raise ValueError("Token 格式错误，请直接粘贴令牌。")
        self.stop = stop or threading.Event()
        self.retries, self.notify, self.timeout = retries, notify or (lambda msg: None), timeout
        self._local = threading.local()
        self.limits = limits or RequestLimits()

    def for_source(self, source):
        if self.choice != AUTO or not source or self.site == source:
            return self
        if source not in (OFFICIAL, MIRROR):
            raise ValueError("无法自动识别该站点。")
        return Hub(source, self.token, self.stop, self.retries, self.notify, self.timeout, limits=self.limits)

    def open(self, url, offset=0):
        checkpoint(self.stop)
        if not url.startswith(self.site + "/"):
            raise ValueError("请求地址与下载站点不符。")
        self.limits.wait(self.site, url.startswith(self.site + "/api/"), self.stop)
        headers = {"User-Agent": "HF-Download/1.1", "Accept-Encoding": "identity"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        if offset:
            headers["Range"] = f"bytes={offset}-"
        if not hasattr(self._local, "opener"):
            self._local.opener = build_opener(Redirect())
        return self._local.opener.open(Request(url, headers=headers), timeout=self.timeout)

    def retry(self, fn, label):
        attempt = 0
        while True:
            checkpoint(self.stop)
            try:
                return fn()
            except (HTTPError, URLError, http.client.HTTPException, TimeoutError, ConnectionError, Retryable, ssl.SSLError) as exc:
                wait = 0
                if isinstance(exc, HTTPError):
                    exc.close()
                    if exc.code not in (408, 425, 429, 500, 502, 503, 504, 507, 509) and not 520 <= exc.code <= 599:
                        raise
                    wait = retry_after(exc.headers.get("Retry-After", ""))
                    if exc.code == 429:
                        wait = max(wait, min(120, 10 * 2 ** min(4, attempt)))
                        self.limits.defer(self.site, wait)
                if isinstance(getattr(exc, "reason", exc), ssl.SSLCertVerificationError):
                    raise
                checkpoint(self.stop)
                if self.retries >= 0 and attempt >= self.retries:
                    raise
                wait = max(wait, min(60, 2 ** min(attempt, 6)))
                attempt += 1
                self.notify(f"{urlsplit(self.site).netloc} · {friendly(exc)}，{wait} 秒后第 {attempt} 次重试 · {label}")
                # A 429 is handled by the shared gate on the next request.
                if not (isinstance(exc, HTTPError) and exc.code == 429) and self.stop.wait(wait):
                    raise Stopped from None

    def json_page(self, url, label):
        def request():
            with self.open(url) as response:
                try:
                    data = json.load(response)
                except (json.JSONDecodeError, UnicodeError) as exc:
                    raise Retryable("站点未返回有效 JSON") from exc
                if not isinstance(data, list):
                    raise ValueError("接口应返回文件或仓库列表，请检查下载站点。")
                return data, response.headers.get("Link", "")
        # Connecting sockets cannot be cancelled portably on Windows. Let the
        # scan stop promptly and discard a late response from the old request.
        result = queue.Queue(maxsize=1)

        def read_page():
            try:
                result.put(request())
            except Exception as exc:
                result.put(exc)

        def interruptible():
            checkpoint(self.stop)
            threading.Thread(target=read_page, daemon=True).start()
            while True:
                checkpoint(self.stop)
                try:
                    value = result.get(timeout=.1)
                except queue.Empty:
                    continue
                checkpoint(self.stop)
                if isinstance(value, Exception):
                    raise value
                return value
        return self.retry(interruptible, label)

    def search(self, kind, term, limit=50):
        if kind not in KINDS or not term.strip():
            raise ValueError("请选择类型并输入搜索词。")
        url = f"{self.site}/api/{kind}s?" + urlencode({"search": term, "limit": limit})
        data, _ = self.json_page(url, term)
        return data

    def files(self, target, problem=None):
        prefix = target.subpath.rpartition("/")[0] if target.single else target.subpath
        base = f"{self.site}/api/{target.kind}s/{quote(target.repo)}/tree/{quote(target.rev, safe='')}"
        if prefix:
            base += "/" + quote(prefix)
        query, visited = "recursive=true&expand=false", set()
        while query:
            if query in visited:
                raise ValueError("站点重复返回同一页，清单可能不完整。")
            visited.add(query)
            rows, link = self.json_page(base + "?" + query, target.label)
            for row in rows:
                checkpoint(self.stop)
                if row.get("type") != "file":
                    continue
                path = row["path"]
                if target.single and path != target.subpath:
                    continue
                if prefix and not path.startswith(prefix + "/"):
                    continue
                lfs = row.get("lfs") or {}
                try:
                    item = RemoteFile(target.kind, target.repo, target.rev, path, row["size"],
                                      lfs.get("oid", ""), "" if lfs else row.get("oid", ""),
                                      target.source or (self.site if self.choice == AUTO else ""))
                except ValueError as exc:
                    if target.single or not problem:
                        raise
                    problem(path, str(exc))
                    continue
                yield item
                if target.single:
                    return
            # Mirrors can send an absolute next URL that points to huggingface.co.
            # Keep both the chosen host and the original API path.
            nxt = re.search(r'<([^>]+)>\s*;\s*rel\s*=\s*"?next\b', link, re.I)
            query = urlsplit(nxt[1]).query if nxt else ""
            if nxt and not query:
                raise ValueError("站点未返回有效的分页参数，清单可能不完整。")
        if target.single:
            raise ValueError(f"找不到文件：{target.subpath}")


def scan(hub, targets, update, on_batch=None):
    results, seen, errors = [], {}, []
    published = 0

    def publish():
        nonlocal published
        if on_batch and len(results) > published:
            on_batch(results[published:])
            published = len(results)

    for pos, target in enumerate(targets, 1):
        if hub.stop.is_set():
            break
        client = hub.for_source(target.source)
        host = urlsplit(client.site).netloc
        header = f"{host}   ·   扫描 {pos}/{len(targets)}   {target.label}"
        update(f"{header}   ·   累计 {len(results):,} 个文件")
        try:
            for item in client.files(target, lambda path, why: errors.append((target.label, path, why))):
                key = item.relative.casefold()
                if key in seen:
                    if seen[key] != item:
                        errors.append((target.label, item.path, "Windows 目标路径冲突，已跳过。"))
                    continue
                seen[key] = item
                results.append(item)
                if len(results) % 500 == 0:
                    publish()
                    update(f"{header}   ·   累计 {len(results):,} 个文件")
        except Stopped:
            break
        except Exception as exc:
            errors.append((target.label, target.subpath, f"{host} · {friendly(exc)}"))
        finally:
            publish()
    return results, errors


def search_many(hub, kind, terms, public, update):
    repos, errors = {}, []
    for term in terms:
        update(f"搜索 {term} …")
        try:
            for row in hub.search(kind, term):
                name = row.get("id") or row.get("modelId")
                if not name or row.get("disabled"):
                    continue
                validate_repo(name)
                access = "私有" if row.get("private") else "需授权" if row.get("gated") else "公开"
                if public and access != "公开":
                    continue
                license_name = ", ".join(tag[8:] for tag in row.get("tags", []) if tag.startswith("license:"))
                repos[name] = (name, license_name or "未标注", access, row.get("downloads", 0))
        except Stopped:
            break
        except Exception as exc:
            errors.append(f"{term} · {friendly(exc)}")
    return list(repos.values()), errors
