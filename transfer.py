"""Streaming download, verification, and local queue persistence."""
from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from urllib.error import HTTPError

from hub import RemoteFile, Retryable, Stopped, checkpoint, friendly, KINDS, site_choice

BLOCK = 512 * 1024


def output_root(folder):
    path = str(Path(folder).expanduser().resolve())
    if os.name == "nt" and not path.startswith("\\\\?\\"):
        path = "\\\\?\\UNC\\" + path[2:] if path.startswith("\\\\") else "\\\\?\\" + path
    return Path(path)


def guarded(root, relative):
    dest = root / relative
    for component in relative.split("/"):
        root = root / component
        if root.is_symlink() or (hasattr(root, "is_junction") and root.is_junction()):
            raise ValueError(f"为避免写入其他目录，已跳过链接：{relative}")
    return dest


def locations(root, item, site):
    # A changed file gets a different partial. Identical objects survive a host switch.
    key = (item.relative, item.size, item.sha256, item.oid, "" if item.sha256 or item.oid else site)
    tag = hashlib.sha256(json.dumps(key).encode()).hexdigest()
    return guarded(root, item.relative), guarded(root, f".hf-download/parts/{tag}.part")


def verify(path, item, stop):
    if path.stat().st_size != item.size:
        return False
    if item.sha256:
        digest, expected = hashlib.sha256(), item.sha256
    elif item.oid:
        digest = hashlib.sha1(f"blob {item.size}\0".encode(), usedforsecurity=False)
        expected = item.oid
    else:
        return True
    with path.open("rb") as stream:
        while chunk := stream.read(2 * BLOCK):
            checkpoint(stop)
            digest.update(chunk)
    return digest.hexdigest() == expected


def fetch_part(hub, item, part, progress):
    offset = part.stat().st_size if part.exists() else 0
    if offset > item.size:
        part.unlink()
        offset = 0
    while offset < item.size or not part.exists():
        progress(offset, "连接中")
        try:
            response = hub.open(item.url(hub.site), offset)
        except HTTPError as exc:
            if not offset or exc.code != 416:
                raise
            exc.close()
            # A range was explicitly refused. Retry once without it, keeping
            # the old partial until a complete response has been accepted.
            response = hub.open(item.url(hub.site))
            offset = 0
        with response:
            if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                raise Retryable("站点返回了额外的压缩编码")
            mime = response.headers.get_content_type()
            if mime == "text/html" and not item.path.lower().endswith((".html", ".htm")):
                raise ValueError("站点返回了网页，请检查访问权限或改用其他站点。")
            end = item.size
            if response.status == 206:
                match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("Content-Range", ""), re.I)
                if not match:
                    raise Retryable("缺少有效的 Content-Range")
                start, last, total = map(int, match.groups())
                if total != item.size or start != offset or not start <= last < total:
                    raise Retryable("分段起点或总大小与清单不符")
                end = last + 1
            elif response.status == 200:
                # Server ignored Range. Never append a full response to a partial.
                offset = 0
            else:
                raise Retryable(f"意外的 HTTP 状态 {response.status}")
            length = response.headers.get("Content-Length")
            if length is not None and int(length) != end - offset:
                raise Retryable("文件大小与扫描结果不符，请检查版本")
            checkpoint(hub.stop)
            with part.open("ab" if offset else "wb") as fp:
                while offset < end:
                    checkpoint(hub.stop)
                    try:
                        data = response.read1(min(BLOCK, end - offset))
                    except OSError as exc:
                        raise Retryable(f"连接中断：{exc}") from exc
                    if not data:
                        raise Retryable(f"连接提前结束，保留了 {offset:,} 字节")
                    fp.write(data)
                    offset += len(data)
                    progress(offset, "下载中")
                if length is None and response.read(1):
                    raise Retryable("响应数据超过清单大小")


def download(hub, root, item, progress=lambda size, state: None):
    dest, part = locations(root, item, hub.site)
    if dest.exists():
        if dest.is_file() and dest.stat().st_size == item.size:
            progress(0, "核对已有")
            if verify(dest, item, hub.stop):
                return "已跳过"
        raise FileExistsError("本地同名文件与清单不符，已保留原文件。请改名或选择其他目录。")
    part.parent.mkdir(parents=True, exist_ok=True)
    dest.parent.mkdir(parents=True, exist_ok=True)

    def attempt():
        fetch_part(hub, item, part, progress)
        checkpoint(hub.stop)
        progress(item.size, "校验中")
        if not verify(part, item, hub.stop):
            part.unlink()
            progress(0, "校验失败")
            raise Retryable("文件校验不一致，将从头重下")
        checkpoint(hub.stop)
        if dest.exists():
            raise FileExistsError("下载期间目标文件已出现，请重新核对。")
        part.rename(dest)
        return "完成"
    return hub.retry(attempt, item.path)


def run_batch(hub, root, indexed_files, workers, report):
    """Consume a bounded number of jobs. No per-file threads or future backlog."""
    pending = iter(indexed_files)
    lock = threading.Lock()

    def worker():
        while not hub.stop.is_set():
            with lock:
                job = next(pending, None)
            if job is None:
                return
            index, item = job

            def progress(done, state):
                report(index, done, state, "")
            try:
                result = download(hub.for_source(item.source), root, item, progress)
            except Stopped:
                report(index, None, "暂停", "")
                return
            except Exception as exc:
                report(index, None, "失败", friendly(exc))
            else:
                report(index, item.size, result, "")

    with ThreadPoolExecutor(max_workers=workers) as pool:
        tasks = [pool.submit(worker) for _ in range(workers)]
        for task in tasks:
            task.result()


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as fp:
        temp = Path(fp.name)
        try:
            json.dump(data, fp, ensure_ascii=False, separators=(",", ":"))
        except Exception:
            fp.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def save_queue(path, site, folder, files, unfinished=True):
    write_json(path, {"site": site_choice(site), "folder": str(folder), "unfinished": unfinished,
                      "files": [asdict(f) for f in files]})


def load_queue(path):
    task = json.loads(path.read_text(encoding="utf-8"))
    return (site_choice(task["site"]), task["folder"], [RemoteFile(**f) for f in task["files"]],
            bool(task["unfinished"]))


def excel_safe(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def write_csv(path, headers, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.writer(fp)
        writer.writerow(headers)
        for row in rows:
            writer.writerow([excel_safe(cell) for cell in row])


def export_files(path, rows):
    write_csv(path, ["选择", "仓库类型", "仓库", "版本", "文件", "字节", "匹配词", "类型", "状态", "错误", "相对保存路径", "SHA256", "Git OID", "来源站点"],
              (("是" if selected else "否", KINDS[f.kind], f.repo, f.rev, f.path, f.size, hit,
                f.category, state, error, f.relative, f.sha256, f.oid, f.source)
               for f, selected, hit, state, error in rows))
