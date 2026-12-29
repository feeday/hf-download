# HF 下载器 1.1

适用于 Windows 10 / 11 x64 的 Hugging Face 模型及数据集批量下载工具。中文界面，单文件 EXE，无需在使用电脑上安装 Python。

## 导入清单与补下载

「导入清单」支持 TXT 仓库地址、CSV、TSV 和 XLSX 表格。表格按第一行列名读取，XLSX 取第一张工作表。表格会在本地解析，核对列表后直接点击「下载所选」，无需再次扫描。

- 至少包含「仓库」「文件」「字节」三列。可填「仓库类型」「版本」「选择」「匹配词」「SHA256」「Git OID」「来源站点」。仓库使用作者/仓库名，文件填写仓库内相对路径，字节填写非负整数。
- 「选择」列填「是」或「否」，空白表示不勾选。缺少该列时按原示例的「类型」列勾选标注候选，其他文件可手动全选。筛选不会改写导入时的勾选。表格不能指定本机保存路径或任意第三方下载地址。
- 「ZONOS3」下拉菜单包含 4 组可直接下载的预设，以及一个可实时扫描的多语种示例。内置清单取自 [Zyphra 的 ZONOS3 公开目录](https://huggingface.co/datasets/Zyphra/ZONOS3-dataset)，按发布方各库 manifest 核对路径、字节数和 SHA-256。预设是文件快照，远端变更后需要重新扫描。
- 指定六语的目录可匹配粤语、泰语、马来语、越南语和印尼语。未找到独立的闽南语配置。共 375 个文件，约 53.75 GB。其中 33 个 TAR 音频包仅覆盖泰语和越南语。labels 仓库的 YODAS3 部分只提供标注及配套表。
- 已按原示例下载「标注候选」的用户可选补下载模式，包含 33 个音频包和 3 个配套表，共约 49.37 GB。完整音频与配套标注模式包含 69 个文件，约 49.49 GB。解开 TAR 可读取 OPUS 音频和 JSON 标注。
- EXE 文件名包含 ZONOS3 时打开六语清单，包含 ZONOS3-36 时打开补下载清单。只预选文件，下载前仍须确认目录和容量。其他文件名默认打开通用界面。

## 下载和使用

从 [Windows 构建记录](https://github.com/feeday/hf-download/actions/workflows/windows.yml) 中打开最近一次成功构建，下载 **HF-Download-Windows-x64** 并解压，在本机运行 **HF-Download.exe**。下载 Actions 产物可能需要登录 GitHub。

1. 「自动跟随链接」按各行识别原站和 hf-mirror。也可在「下载站点」统一指定原站 https://huggingface.co 或 https://hf-mirror.com 。也可直接在框内输入兼容 Hub API 的自定义站点，例如 https://mirror.example.org/hf 。
2. 选择保存目录。每行粘贴一个仓库地址，可混合填写模型和数据集。仅输入「作者/仓库名」时使用右侧「ID 类型」，也可以加 dataset: 或 model: 前缀。
3. 点击「扫描文件」或按 Ctrl + Enter。只读取文件清单，分页展示完整结果。点「收起设置」可扩大清单区域。
4. 填写包含词、排除词、后缀和类别。**实时扫描模式下调整筛选条件会重新勾选所有匹配项**，请在筛选完成后手动取消不需要的文件。全选、反选、导出均跨页生效。点击列标题排序，双击查看详情。
5. 核对已选数量、总容量和目标路径，点击「下载所选」。可以设置并发数、自动重试次数、下载上限。容量按选中文件标示大小合计，1 GB 为 10 亿字节，0 表示不设上限。

### 地址示例

每行一个，也可使用 UTF-8 或 GB18030 编码的 TXT 批量导入。以 # 开头的行会跳过。仅有仓库 ID 时默认使用原站。列表只有一种已知站点时，简写 ID 跟随该站点。自定义站点需手动输入。手动指定优先于链接来源。

```text
https://huggingface.co/datasets/Zyphra/ZONOS3-dataset-labels
https://hf-mirror.com/openai-community/gpt2/blob/main/config.json
https://huggingface.co/openai-community/gpt2/tree/main/onnx
dataset:Salesforce/wikitext
model:openai-community/gpt2
```

- 「在线搜索」按空格或逗号拆分搜索词，每词最多取 50 个仓库，合并去重，可按 Ctrl 或 Shift 多选添加。默认只显示公开免授权的结果，使用前请查看仓库页面和许可条款。
- 「包含词」在仓库内的完整相对路径上进行不区分大小写的匹配，支持任一命中、全部命中和完整词匹配。「排除词」命中任意一项即排除。多个条件之间取交集。输入为空表示不限制。
- 例如下载越南语、泰语、粤语标注，可以填入包含词 vi th yue，勾选「完整词」，后缀填 parquet,jsonl。只取某个量化版本的模型，可填包含词 Q4_K_M，后缀填 gguf。仅按文件名和路径匹配，无法筛出压缩包内部或表格中的单独记录。
- 「ZONOS3 → 原始示例」载入 Zyphra 的 cc0、cc-by、cc-by-sa、labels 四个数据集与语种缩写，开启完整词匹配，默认只筛标注候选，上限 2000 GB。将类别切换到「全部文件」即可同时匹配音频及混合分片。标注候选按目录和后缀推断，请确认真实内容。
- 私有或需授权的仓库请先在原站获得权限，再使用有读取权限的 Token。程序仅向原站发送 Token，不将其写入设置或任务文件。切换到镜像前请清空 Token。

## 续传与文件位置

- HTTP 429 时同站点的新请求一起等待，按 Retry-After 提示倒计时，已扫描结果可以预览。网络中断、超时、限流或临时服务错误会自动退避重试，默认重试 6 次，可设置为「不限」。暂停后点击「继续下载」。重启后可通过「上次任务」恢复未完成清单。切换站点时，内容标识相同的文件可以复用断点。
- 服务器支持 Range 时从断点继续。如果服务器忽略或拒绝 Range，会从头下载该文件。下载完成后检查字节数和站点提供的 LFS SHA-256 或 Git blob ID。未提供摘要时只能核对大小。已有同名文件不一致时保留原文件并报告冲突。
- 默认保存到用户下载文件夹下的 HF。数据集存为 datasets/作者/仓库/原路径，模型存为 models/作者/仓库/原路径。非 main 版本单独保存到 versions/版本/ 下。无作者前缀时使用 _single_ 子目录。
- 下载目录下的 .hf-download/parts 保存断点，不要移动或清除。完成、失败和扫描错误清单保存在 .hf-download/reports。手动「导出 CSV」包含当前筛选的全部文件及勾选状态。设置和最近一次任务保存在 %LOCALAPPDATA%/HFDownload。
- 自定义站点需实现 Hub 的仓库搜索、tree 分页及 resolve 下载接口。若镜像尚未同步仓库或不能访问文件，切换站点后重试。请勿同时启动多个实例下载同一批文件到同一目录。

## 源码运行和构建

源码使用 Python 3.12 与自带 Tk。读取 XLSX 需要 openpyxl，构建脚本会安装所需依赖。

```powershell
python -m pip install openpyxl==3.1.5 defusedxml==0.7.1
python app.py
python -m unittest discover -s tests -v
.\build.ps1
```

构建脚本在 Windows 中安装 PyInstaller，执行测试并生成 dist/HF-Download.exe，然后启动 EXE 做界面自检。自动化测试使用本地模拟服务，覆盖分页、筛选、续传和异常响应，不需要访问真实仓库。
