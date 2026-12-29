"""Read exported download manifests locally, without listing repositories."""
import csv
from io import StringIO
from pathlib import Path

from hub import KINDS, MIRROR, OFFICIAL, ZONOS, RemoteFile, parse_target

YES = {"是", "选中", "下载", "1", "y", "yes", "true", "√", "✓", "☑"}
NO = {"", "否", "不选", "未选择", "未勾选", "不下载", "0", "n", "no", "false", "×", "☐"}


def read_rows(path):
    if path.suffix.lower() == ".xlsx":
        from openpyxl import load_workbook
        book = load_workbook(path, read_only=True, data_only=False, keep_links=False)
        try:
            yield from book.worksheets[0].iter_rows(values_only=True)
        finally:
            book.close()
        return
    if path.suffix.lower() not in (".csv", ".tsv"):
        raise ValueError("请选择 CSV、TSV 或 XLSX 文件。")
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = raw.decode("utf-16")
    else:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("gb18030")
    header = text.split("\n", 1)[0]
    delimiter = max((",", "\t", ";"), key=header.count)
    yield from csv.reader(StringIO(text, newline=""), delimiter=delimiter)


def parse_row(row, default):
    kind = row.get("仓库类型") or default
    kind = {**{v: k for k, v in KINDS.items()}, **{k: k for k in KINDS}}.get(kind.lower())
    if not kind:
        raise ValueError("仓库类型应为数据集或模型。")
    target = parse_target(row["仓库"], kind)
    source = row.get("来源站点") or target.source
    if source not in ("", OFFICIAL, MIRROR):
        raise ValueError("来源站点只支持原站和 hf-mirror。自定义镜像请在界面中指定。")
    if not source and target.kind == "dataset" and target.repo in ZONOS:
        source = MIRROR
    size = row["字节"].replace(",", "")
    if not size.isascii() or not size.isdigit():
        raise ValueError("字节列应填写文件字节数（非负整数）。")
    name = row["文件"]
    if name.startswith(("'=", "'+", "'-", "'@")):
        name = name[1:]
    item = RemoteFile(target.kind, target.repo, row.get("版本") or target.rev, name, int(size),
                      row.get("SHA256", "").lower(), row.get("Git OID", "").lower(), source)
    if "选择" in row:
        flag = row["选择"].lower()
        if flag not in YES | NO:
            raise ValueError("选择列请填写「是」或「否」。")
        selected = flag in YES
    else:
        selected = row.get("类型") == "标注候选"
    return item, selected, row.get("匹配词") or row.get("匹配标签", "")


def load_manifest(path, default="dataset"):
    """Reject the entire import on malformed or conflicting rows."""
    source = read_rows(Path(path))
    try:
        headers = [str(v or "").strip() for v in next(source, ())]
        missing = {"仓库", "文件", "字节"} - set(headers)
        if missing:
            raise ValueError("缺少列：" + "、".join(sorted(missing)) + "。只有仓库地址时，请使用 TXT 导入。")
        nonempty = [v for v in headers if v]
        if len(nonempty) != len(set(nonempty)):
            raise ValueError("清单中有重名列，请检查首行。")
        items, selected, hits, seen = [], set(), {}, {}
        for n, values in enumerate(source, start=2):
            if all(v is None or not str(v).strip() for v in values):
                continue
            row = {name: "" if k >= len(values) or values[k] is None else str(values[k]).strip()
                   for k, name in enumerate(headers) if name}
            try:
                if "选择" in headers and len(values) <= headers.index("选择"):
                    raise ValueError("选择列缺失。")
                file, checked, match = parse_row(row, default)
                key = file.relative.casefold()
                if key in seen:
                    i = seen[key]
                    if items[i] != file or (i in selected) != checked:
                        raise ValueError("重复文件的勾选或文件信息不一致。")
                    continue
                i = len(items)
                seen[key] = i
                if checked:
                    selected.add(i)
                hits[i] = match
                items.append(file)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"清单第 {n} 行：{exc}") from exc
        if not items:
            raise ValueError("清单中没有文件。")
        return items, selected, hits
    finally:
        source.close()
