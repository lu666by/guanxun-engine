# 观讯引擎 · Guanxun Engine

面向多市场的新闻研究工作台。可按国家、品牌和时间范围设置采集任务，对照季度指标查找新闻证据，复核 NPS 异动原因并导出报告。

[▶ 观看 35 秒中文演示](https://github.com/lu666by/guanxun-engine/raw/refs/heads/main/docs/walkthrough.mp4) · [查看原图](docs/create-task.jpg)

[![新建抓取任务，选择市场、时间范围和 AI 模型](docs/create-task.jpg)](https://github.com/lu666by/guanxun-engine/raw/refs/heads/main/docs/walkthrough.mp4)

演示沿用《观讯引擎操作说明书》的中文配音和界面画面。前 15 秒介绍工作台菜单，随后以日本市场为例，演示如何命名任务、选择国家、设置日期和抓取模式。

## 在 Windows 上运行

使用 Python 3.12，在仓库根目录执行以下命令。

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r 新闻网站/requirements.txt
.\启动新闻网站.cmd
~~~

浏览器会打开 http://127.0.0.1:8003/ 。在「帮助」中可查看建任务的步骤或返回本仓库。动态网页采集需要 Edge 或 Playwright Chromium。首次使用请自行配置来源、账号和模型服务。公开版中的 Azure 地址为占位符。

## 原始版本与数据恢复

[2026-12-16 加密快照](https://github.com/lu666by/guanxun-engine/releases/tag/snapshot-20261216) 包括原版代码、说明书、演示文件、模型、配置、数据库和历史输出。解密需要单独保管的本机密钥。请在仓库之外恢复，避免把还原后的私有数据提交到 Git。

~~~powershell
gh release download snapshot-20261216 -R lu666by/guanxun-engine -D ../assets
python -m pip install cryptography
python restore.py ../assets ../观讯引擎-恢复密钥.key ../restored
~~~

目标目录必须尚不存在。快照不含虚拟环境、依赖目录、Git 历史、运行日志和开发缓存。恢复后请在新目录按上面的步骤安装依赖。
## Python 与 C++ 混合计算

网站、任务调度、抓取和模型接口由 Python 负责。新闻网站/gx_core.hpp 实现显著性计算、相似度阈值判断、按品牌和日期筛选候选、段落混合评分以及证据排序。gx_native.pyx 是 Cython 绑定。原始文本解析、分词、向量计算与业务流程仍在 Python 中。没有扩展时会自动使用 Python 实现。

在项目虚拟环境中安装支持 C++17 的编译器后，可从仓库根目录执行以下命令。Windows 可使用 Visual Studio Build Tools 的 C++ 桌面开发组件。

~~~powershell
.\.venv\Scripts\python.exe -m pip install setuptools Cython==3.1.6
.\.venv\Scripts\python.exe 新闻网站/build_native.py build_ext --inplace
.\.venv\Scripts\python.exe 新闻网站/tests/compare_native.py
~~~

对照测试使用合成数据，计时仅覆盖去重候选生成。切换 Python 版本或系统架构后需重新编译。仓库不包含运行时的账号、问卷配置或本地模型明文。
