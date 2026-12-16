# 观讯引擎 · Guanxun Engine

面向多市场的新闻研究工作台。可按国家、品牌和时间范围设置采集任务，对照季度指标查找新闻证据，复核 NPS 异动原因并导出报告。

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
