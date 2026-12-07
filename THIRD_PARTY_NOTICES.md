# 第三方组件与来源

- BoardUI 免费组件及主题采用 MIT 许可。完整许可见 [LICENSE-BOARDUI](ui/home/LICENSE-BOARDUI)，来源见 [BoardUI 公开仓库](https://github.com/BoardUI/boardui)。
- 「777」种子由已校验的公开分时和破板结果生成。历史 5 分钟价格来自 [BaoStock](https://baostock.com/)，日期、证券代码及收盘价格通过校验后入库。

- Windows Python 运行环境：Python Software Foundation 官方 CPython 3.13.16 x64 嵌入包，完整原始 ZIP 随项目提供；安装时解包的 `LICENSE.txt` 保留其许可及第三方声明。官方发布页：https://www.python.org/downloads/release/python-31316/ 。
- Python 依赖：`requests`、`xlrd`、`truststore`、`pypinyin`、`urllib3`、`certifi`、`charset-normalizer`、`idna`。固定版本见 `requirements.txt`，未经改写的 wheel 来自 PyPI；其 `.dist-info` 元数据和许可证随安装完整保留。来源及文件散列见 `vendor/SOURCES.json`。
- 网页字体：Google Fonts / Adobe 的 Noto Sans SC，SIL OFL 1.1。完整许可证和来源见 `web/fonts/OFL.txt`、`web/fonts/SOURCE.md`。
- 站点标题图片：沿用用户提供并已用于本地版本的原始页面资源，未改变图片与布局。
- 历史事实数据、行业及省份等字段：来源与边界由程序和页面“说明”列出，个人设置及原始来源响应不在初始档案中。

第三方名称与许可不表示其作者对本项目的推荐、背书或数据准确性保证。

## 历史股票分时及开盘撮合（2026.12.07）

通过公开通达信行情连接按交易日读取历史分时（0x0fb4）和历史成交（0x0fb5），只保存可核验日期的公开价量。报文事实参考 [pytdx 历史成交解析说明](https://github.com/rainx/pytdx/blob/master/pytdx/parser/get_history_transaction_data.py)；项目未引入该依赖或分发其代码。原有 `tdx_minutes.py` 保留 tdxrs 的完整 MIT 许可声明。

v2026.12.07.3 增加公开历史竞价过程（0x056a），报文布局、数量单位和专用节点事实参考 [ELTDX 公开接口说明](https://github.com/electkismet/eltdx/blob/main/docs/methods/7709-%E9%9B%86%E5%90%88%E7%AB%9E%E4%BB%B7%E6%98%8E%E7%BB%86.md)，以标准库独立实现并通过真实历史响应核验。本项目没有引入、复制或分发该库的实现及二进制，不包含付费 Level-2 资料。使用者取得的竞价快照和原始响应只保存在本地，不随安装包分发。实测范围和缺失边界见 docs/STOCK-CARD-CHARTS.md。
# Mac 运行环境补充（2026.11.03）

Mac 完整安装包另附 Astral 维护的 [Python Standalone Builds](https://github.com/astral-sh/python-build-standalone)，固定来源和 SHA-256 见 `macos-runtimes.json`。它包含 CPython 和其构建所需组件；原有许可随运行环境一并提供，解压后保留，不改变本项目代码或既有依赖的许可。

## 2026.11.25 公开交易状态及开盘价

BaoStock 0.9.2 用于核对停牌交易状态和不复权开盘价，随附原始发行包及许可；其依赖 pandas、NumPy、python-dateutil、tzdata 分别按目标系统打包，固定版本与 PyPI 原始下载地址、SHA-256 见 requirements.txt、vendor/SOURCES.json、macos-wheels.json。保留各 wheel 内的许可证和第三方声明。本版继续使用公开分钟来源，不分发本地测试环境的 ELTDX。v2026.11.25.1 起由标准库读取同一通达信报表的自由流通股本，来源、协议事实参考与日期规则见 docs/FREE-FLOAT.md。
