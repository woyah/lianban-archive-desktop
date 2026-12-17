# 本机 my-dev 原生版安装流程

本流程用于在这台 Mac 上试用 `my-dev` 当前工作区代码，包含尚未提交的应用源码。它不等同于公开正式版发布。默认安装 Apple 芯片原生独立窗口应用；Intel Mac 将下文 `arm64` 替换为 `x86_64`。

## 1. 确认工作区和版本

从项目根目录开始，确认分支和版本：

```sh
git branch --show-current
cat VERSION.json
```

分支必须是 `my-dev`。版本使用 `VERSION.json` 中的值。版本号已用于构建或安装时，不要复用同一版本号打包不同内容；先按项目版本规则更新 `VERSION.json`。

## 2. 构建当前工作区

先检查 `git status --short`，确认本机及其他人的未提交内容都属于应测试的当前工作区；构建会包括这些源码修改。不要 reset、stash、checkout 覆盖或清理用户改动。

```sh
python3 tools/build_macos_app.py arm64 --app-only
```

构建脚本会生成并验证分发清单、打包本机运行环境，签署应用，并将实际构建信息写入 `.runtime/native-app-build.json`。只有脚本成功且构建记录里的版本等于 `VERSION.json`，才继续。构建的应用路径取自该 JSON 的 `application` 字段；不要猜测 `.build/` 下的随机目录名。

如需可分发的安装介质，而不只是本机快速测试，构建后使用：

```sh
python3 tools/build_macos_app.py arm64 --package-only
```

按项目的正式介质流程核对 DMG 与 SHA-256 后再安装。工作区预览构建不是公开 Release。

## 3. 停止旧版并保留回退入口

先确认安装位置、当前活动运行目录及数据目录；使用旧版应用自己的退出菜单或 `launcher-macos.command stop` 停止它。不要杀掉不属于本应用的进程，也不要在运行期间搬移其运行目录。旧应用包的移动是可恢复的入口清理；其他旧运行目录、安装包和构建缓存仍须等新版验收通过后再归档。

为避免新旧入口并存，安装前先把用户 Applications 中已识别的旧版 `.app`（仅应用包，不含运行目录或数据）移入：

```text
~/Library/Application Support/LianbanArchive/旧版本归档.noindex/升级到-<新版本>/用户应用/
```

保留旧版运行目录、数据库、偏好、快照和其他个人文件。仅归档用途已确认、已停用、没有数据库或个人文件的旧运行目录、旧安装包和构建缓存；先运行 `.runtime/retire-old-macos.py` 预览。它的 `--apply` 会在新版本完成原生窗口、实际版号和数据目录验收后才执行归档，禁止提前运行。

## 4. 安装并启动新应用

以构建记录中的 `application` 为源，将应用完整复制到用户应用目录，文件名带版本号，避免覆盖回退副本：

```text
~/Applications/连板档案-v<版本号>.app
```

用 macOS `open` 启动这个确切路径。首次启动由应用内 bootstrap 校验内置载荷、创建独立版本运行目录，并经项目升级器沿用已选数据目录。若安装根目录未识别、迁移或启动校验失败，停止后续清理，保留旧版可用状态并处理实际错误。

## 5. 验收，再归档可确认的旧构建物

必须同时确认：

- 原生应用自己的窗口可见，窗口页面实际显示 `私人版 · v<版本号>`；界面检查只用 Mac 原生应用窗口，禁止浏览器测试。
- `~/Library/Application Support/LianbanArchive/active.txt` 指向 `versions/` 中的新运行目录；`data/desktop-session.json` 状态为 `running`。
- 对活动目录的 `/api/meta` 查询返回的应用版号与 `VERSION.json` 一致；主页、历史档案可正常显示。
- 新版实际选用的数据目录仍是原目录；已有 `archive.sqlite3`、个人偏好及快照保留，不能用随包初始库覆盖它们。
- 可正常退出并再次启动；退出只停止本应用所属的服务。

确认新版通过验收后，运行旧版归档工具预览：

```sh
python3 .runtime/retire-old-macos.py
```

核对候选路径无个人数据、无正在使用进程且当前应用和活动目录确为新版后，再执行：

```sh
python3 .runtime/retire-old-macos.py --apply
```

该工具将识别出的旧应用、运行目录、安装包和构建缓存移动到 `旧版本归档.noindex` 并写入原路径清单，不物理删除。被跳过或未识别的路径保留原状。

## 6. 启动台与旧入口

应用注册以实际 `.app` 路径为单位。使用系统工具 `/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister`：移动旧应用后，对其新的归档路径执行 `-u` 注销，再对新版路径执行 `-f` 登记，之后可刷新 Dock。命令中的路径必须是实际完整路径，不要使用通配符批量注销。不要清空或重建整个 Dock/启动台数据库，不要注销系统范围内其他应用。

刷新后从启动台搜索应用并确认打开的窗口显示新版本。若旧图标仍显示，先确认它对应的确切旧 `.app` 路径；无法确定时不要删归档。可在启动台界面仅移除旧版图标，或向用户说明需要的手动一步。Launch Services 登记、启动台展示和应用运行版号是不同状态，不能仅凭刷新命令声称旧图标已消失。

## 下次安装的必读约束

每次都从当前 `my-dev` 工作区构建，确认新窗口和数据目录后才归档旧版本。启动台清理必须按具体旧 `.app` 路径处理，不作全局重置。绝不删除或覆盖数据库、个人偏好、快照、旧版本归档及未识别文件。遇到路径所有权、版本、活动目录或数据归属不明确时停止该路径的清理，保留现状并报告具体位置。
