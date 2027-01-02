# 部署

这一页讲怎么从零把机器人部署成 QQ 官方机器人。我自己的机器人就是这样跑的，不过它以前用 NapCat 登录普通 QQ 号，后来才换过来，
从零部署这条路我没有完整走过一遍。照着做遇到问题，到 [Issues](https://github.com/Billtranscend/Priestess-QQbot/issues) 告诉我。

已经按旧仓库的 NapCat 版部署过、想把数据带过来的，先看 [从 NapCat 版迁移](migrate-to-official.md)。

- [工作方式](#工作方式)
- [运行环境](#运行环境)
- [部署步骤](#部署步骤)
- [群主需要做的](#群主需要做的)
- [按钮和 markdown](#按钮和-markdown)
- [平台的限制](#平台的限制)
- [群名，和机器人退出的群](#群名和机器人退出的群)
- [帮助图](#帮助图)
- [配置](#配置)
- [换字体](#换字体)
- [推送 B 站动态](#推送-b-站动态)
- [常见问题](#常见问题)

## 工作方式

机器人直接连 QQ 开放平台，不用登录任何 QQ 号，也不需要别的机器人框架。收发消息、定时任务和数据库在 `priestess/`，
各种指令在 `plugins/`，大多一项功能一个文件夹，见 [目录结构](development.md#目录结构)。

```
QQ  <-->  QQ 开放平台  <-- WebSocket / HTTP -->  priestess/  <-->  plugins/
```

要设的只有 `QQ_BOTS`，机器人的 AppID 和 AppSecret，第 4 步填。

## 运行环境

| 项目 | 要求 | 说明 |
|---|---|---|
| 操作系统 | 带 systemd 的 Linux | 我用的是 Ubuntu 24.04 LTS，下面的命令也按它写。别的 Linux 要自己装好 Python 3.12，Chromium 要的系统库在 Ubuntu 和 Debian 以外也得自己装。Windows 和 macOS 没试过 |
| CPU 架构 | ARM64 | 我的机器人长期跑在一台 2 核 12 GB 的 ARM 云服务器上；x86_64 我没试过 |
| 内存 | 2 GB 以上 | 平时用 1 GB 左右，出图用的是无头 Chromium |
| 硬盘 | 留 3 GB | 装好约 1 GB，以后还会存游戏图片 |
| Python | 3.12 | 只在 3.12 上跑过，建议用同一个版本 |
| Python 依赖 | `requirements.txt` | 照 `requirements.lock` 里的版本装，见第 3 步 |
| 数据库 | 不用另外装 | 默认是 SQLite。我的机器人用的是 PostgreSQL 16，见 [用 PostgreSQL](#用-postgresql) |
| 无头浏览器 | Playwright 的 Chromium | 出图用。装完 Python 依赖后要单独装一次，连同系统库，见第 3 步 |
| 中文字体 | 思源黑体（`fonts-noto-cjk`）、文泉驿正黑（`fonts-wqy-zenhei`） | 明日方舟的图用思源黑体，终末地的图和少数字用文泉驿；数字和英文的字体仓库自带。终末地的图可以换成 HarmonyOS Sans，见 [换字体](#换字体) |
| 公网 IP | 最好固定 | 在平台上设了 IP 白名单的，IP 一变就连不上。机器人只往外连，不用开放端口，也不用域名 |
| 网络 | 能访问下面这些网站 | QQ 开放平台必须连得上，其余的哪个连不上，就少哪一部分 |

机器人要访问的网站：

- QQ 开放平台：`qq.com`，头像在 `qlogo.cn`；
- 森空岛和鹰角网络：`skland.com`、`hypergryph.com`、`hycdn.cn`；
- AKEData：`akedata.wiki`；
- PRTS Wiki：`prts.wiki`；
- GitHub：`raw.githubusercontent.com`、`api.github.com`；
- 小黑盒：`xiaoheihe.cn`、`max-c.com`。

安装和更新时还要访问 `github.com`、PyPI 和 Playwright 的浏览器下载地址。

## 部署步骤

1. 在 [QQ 开放平台](https://q.qq.com/) 注册账号，创建一个机器人，拿到 AppID 和 AppSecret，然后在它的管理端：
   - 「事件订阅与回调地址」选 WebSocket。要收哪些消息不用在那里挑，机器人连上时自己会订；
   - IP 白名单可以不设，平台建议设。设了就要把服务器的公网 IP 加进去，名单以外的地址会被拒绝。

   不用等审核：创建机器人的人用最新版手机 QQ，就能把它加进自己是群主或管理员的群。
   平台的界面和规则会变，以 [官方文档](https://bot.q.qq.com/wiki/) 为准。

2. 装系统依赖，建好目录

   这一步和后面每一步都用同一个普通用户执行，不要用 root，systemd 服务也用这个用户运行。
   服务器只给了 root 的，先用 root 建一个：`adduser priestess && usermod -aG sudo,adm priestess`，再用 `su - priestess` 换成它。

   ```bash
   sudo apt update
   sudo apt install -y python3.12-venv fonts-noto-cjk fonts-wqy-zenhei git
   sudo install -d -m 700 -o "$(id -un)" -g "$(id -gn)" /opt/priestess-qqbot
   ```

3. 取代码，装 Python 依赖和出图用的浏览器

   ```bash
   git clone https://github.com/Billtranscend/Priestess-QQbot.git /opt/priestess-qqbot
   cd /opt/priestess-qqbot
   python3.12 -m venv .venv
   .venv/bin/pip install -r requirements.txt -c requirements.lock
   sudo apt install -y libatomic1                    # Playwright 自己要用，精简版的 Ubuntu 里没有
   sudo .venv/bin/playwright install-deps chromium   # Chromium 需要的系统库
   PLAYWRIGHT_BROWSERS_PATH="$PWD/data/browsers" .venv/bin/playwright install --only-shell chromium   # 浏览器本身，不要加 sudo
   ```

   `requirements.lock` 是我的线上机器人正在用的全部包版本。安装时一直带着 `-c requirements.lock`，不要单独升级其中的包。

   浏览器装在 `data/browsers` 里，机器人自己会去那里找。没装也能启动，只是所有的图都画不出来，日志里是 `Render browser not started`。
   想马上试一下，运行 `.venv/bin/python deploy/render_skl_help.py /tmp/help.webp`，几秒后画出一张帮助图。

4. 写配置

   ```bash
   cp .env.example .env
   touch .env.prod
   chmod 600 .env .env.prod
   ```

   - 在 `.env.prod` 里填 `QQ_BOTS`，写法照 `.env.example` 里的那一行，把 AppID、AppSecret 换成你的。这个文件不要提交。
   - `SUPERUSERS` 先空着，第 6 步再填。
   - 其他项保持 `.env.example` 的写法就行，每项的意思见下面的 [配置](#配置)。

   这两项的值是 JSON，里面的引号都要写，AppID 也要加引号，不然起不来，日志里是 `Input should be a valid …`。

5. 初始化数据库，第一次启动

   ```bash
   .venv/bin/python deploy/orm_cli.py upgrade
   .venv/bin/python bot.py
   ```

   数据库默认是 SQLite，存在 `data/nonebot_plugin_orm/db.sqlite3`。想用 PostgreSQL，要在这一步之前写好
   `SQLALCHEMY_DATABASE_URL`，见下面的 [配置](#配置)。

   第一条命令最后一行是 `The database is at the latest migration.` 就好了。启动以后看日志：

   - `Connected to the platform as <机器人的昵称>`：连上平台了。第一次启动要先从 GitHub 下载明日方舟的数据表，下完才连，网慢的要等几分钟，以后一般几秒。
     一直没有出现的话，见下面的 [常见问题](#常见问题)；
   - `Endfield wiki index built`：终末地的资料库建好了，不到一分钟，在这之前查资料没有回应。

   第一次启动会有几行 WARNING，说哪个数据还没有、要去下载，是正常的。
   把机器人加进一个你自己是群主或管理员的群，然后 @机器人 发 `/帮助` 试一下。

6. 把自己设成超级用户

   平台不给 QQ 号，每个人只有一个 32 位的标识，叫 OpenID。`SUPERUSERS` 里填的就是它。

   加机器人为好友，私聊发一句话。`SUPERUSERS` 空着的时候，日志里会有这样一行：

   ```
   SUPERUSERS is not set. The one who has just written to me in private is <你的 OpenID>
   ```

   把它填进 `.env`，例如 `SUPERUSERS=["<你的 OpenID>"]`，按 Ctrl+C 停掉机器人再启动，管理指令就能用了。
   填过以后日志里就不再写 OpenID 了。要再加一个超级用户，让他先在群里发一条指令，再到 `data/official_bridge/idmap.sqlite3` 的 `users` 表里
   按昵称查他的 OpenID，几个 OpenID 用逗号隔开。
   超级用户本来就要加机器人为好友，私聊的提醒才收得到。注册成服务之后，日志用 `journalctl -u priestess` 看。

   OpenID 只在这一个机器人里有效：换了 AppID，同一个人的 OpenID 就变了，原来的绑定也就认不出是谁的。

   谁叫什么、谁在哪个群，记在 `data/official_bridge/idmap.sqlite3` 里，要和数据库一起备份。它丢了的话，机器人不肯启动：
   空着跑起来，它不知道自己在哪些群、群里有谁、谁是好友，通知发不出去，竞速榜上也会少人，要等大家再说话才慢慢记回来。
   从备份里恢复就行，先把旁边的 `idmap.sqlite3-wal` 和 `idmap.sqlite3-shm` 删掉；真要从头来，把旁边的 `idmap.sqlite3.used` 也删掉。

7. 注册成系统服务

   终端里手动启动的机器人按 Ctrl+C 停掉，先把示例复制过去：

   ```bash
   sudo cp deploy/priestess.service.example /etc/systemd/system/priestess.service
   sudo nano /etc/systemd/system/priestess.service
   ```

   在复制出来的那份里按注释改：User 和 Group 填第 2 步的那个用户，没装在 `/opt/priestess-qqbot` 的把路径也换掉。
   仓库里的示例不要直接改，改了以后 `git pull` 可能会被拒绝。改好之后：

   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable --now priestess
   systemctl status priestess      # 看有没有起来
   journalctl -u priestess -f      # 接着看日志，按 Ctrl+C 退出
   ```

   和第 5 步一样，日志里出现 `Connected to the platform` 就好了。

以后怎么更新、怎么重启，见 [更新与重启](operation.md#更新与重启)。

## 群主需要做的

把机器人拉进群，然后群主用手机 QQ 在群成员列表里点开机器人，进「设置」打开两项：

- 打开「机器人主动在群聊内发言」：活动通知、资料库更新通知这些推送要靠它。
- 「机器人可获取的群聊消息范围」选「获取群内全部消息」：不 @ 机器人发指令、在指令里 @ 别人，都要靠它。
  另外两档「获取@机器人的最近10条消息」「仅获取@机器人的消息」下，机器人只收到 @ 它的消息。

两项都不开，也能 @ 机器人用指令，只是收不到推送，也不能在指令后面 @ 群友。怎么 @ 才算，见 [怎么发](commands.md#怎么发)。

机器人被拉进群时，会在群里把这两项说明一次，下面带「查看帮助」「绑定账号」两个按钮。之后不再重复，已经在的群也不会补发。

## 按钮和 markdown

很多回复下面带按钮，点一下就等于发了那条指令，哪些地方有见 [按钮](commands.md#按钮)。按钮挂在 markdown 消息下面发。群聊和私聊里的 markdown 和按钮，平台对所有机器人都开放，不用申请。
群里的 @ 是真正的 @，能点，对方也有提醒：带 @ 的文字也用 markdown 发，图片上 @ 不了人，就挪到后面的按钮消息或者单独一条。

平台不让发的时候：菜单改成文字；`/zmd抽卡记录`、`/mrfz抽卡记录` 直接出第一类卡池的图，其他几类写在图后面；
`/活动` 两款游戏的日历都发，`/帮助` 直接发帮助图；图后面的那些按钮就不发了。

有人加机器人为好友时，机器人发一句欢迎语，下面带 `/skl绑定`、`/抽卡记录`、`/帮助` 三个点一下就能发送的指令。

## 平台的限制

官方机器人有些地方和普通 QQ 号不一样：

- 没有企业认证的机器人不能公开：只有创建它的人能把它加进自己是群主或管理员的群。别人要私聊它，得先在管理端的「开发设置」里
  把他的 QQ 号加成体验号码，最多 20 个。绑定用的二维码只私聊发，所以这时能绑定的也只有这些人。
- 平台不给 QQ 号和群号，每个人、每个群只有一个 32 位的标识（OpenID），机器人就用它认人认群。
- 机器人不读群成员列表（那要平台另外开通），榜单上的「本群」标记和群里的统计，按它在这个群里见过的成员算。
- 成员在不在群也是推断的：看机器人在哪些群里见过他，是不是好友。平台给了群成员变动事件的机器人，
  在 `QQ_BOTS` 里加上 `"intent": {"group_members": true}`，有人退群就马上知道。没有这个权限的不要加，加了会一直连不上平台，日志里是 `code 4014`。
  推断错了会怎样，见 [账号体检](operation.md#账号体检)。
- 一条消息只能带一张图片或一个文件，没有合并转发卡片、表情回应和精华消息。好几页的结果一次出一页，用按钮翻；
  `/全部活动` 这类有好几张图的，逐张发。
- 机器人自己发出去、不是回复谁的消息（平台叫主动消息，比如活动通知）有上限：每个群每天 1000 条、每分钟 20 条，
  整个机器人每分钟 60 条，没有认证的 30 条。
- @全体成员 要用平台的标签单独发：机器人得是这个群的管理员，每个群每天一次。不满足时消息照常发出，只是不 @全体。

这些限制平台会改，以它的说明为准。

## 群名，和机器人退出的群

- 平台不给群号，但给群名。机器人进群时和每天北京时间 23:50，向平台查一遍各群的群名，记在 `data/official_bridge/idmap.sqlite3` 的 `groups` 表里，
  群改名后第二天跟上。日志里的 `group XXXX` 是群的 OpenID 的前四位，对着这张表就知道是哪个群。超级用户发 `/群检查` 可以马上查一遍。
- 机器人被移出的群，以及平台说已经不存在的群，它的记录马上全部删掉。
  之后再被拉进来，就是一个新群。

## 帮助图

`/帮助` 先回复各分类的按钮，点「完整帮助图」发帮助图。机器人启动时按 `.env` 自动出图：`HELP_BOT_NAME` 是图里「@机器人」处显示的名字，默认是「机器人」。
改了它要重启才生效。

想改图里的内容，比如标题「普瑞赛斯系统」，见 [修改帮助图](development.md#修改帮助图)。

## 配置

配置写在 `.env` 和 `.env.prod`，从 `.env.example` 复制，不要提交。用到的项如下，写法见 `.env.example`。

| 配置项 | 说明 |
|---|---|
| `QQ_BOTS` | AppID 和 AppSecret。写在 `.env.prod`，不要提交。平台开通了群成员变动事件的，再加上 `intent`，见 [平台的限制](#平台的限制) |
| `SUPERUSERS` | 超级用户的 OpenID，见部署步骤第 6 步 |
| `SQLALCHEMY_DATABASE_URL` | 数据库地址。不设时用 SQLite。用 PostgreSQL 的见 [下面](#用-postgresql)。第一次启动前就要定好，仓库里没有换库时搬数据的脚本 |
| `SQLALCHEMY_ENGINE_OPTIONS` | 不用写。数据库连接池的大小，用 PostgreSQL、人又多的时候才要，见 [下面](#用-postgresql) |
| `HELP_BOT_NAME` | 帮助图里「@机器人」处显示的名字 |
| `NICKNAME` | 不用写。群友还会怎么叫它，例如 `["小普"]`：手打的「@小普 /指令」也认，平台上的昵称本来就认。只在设了「获取群内全部消息」的群里有用，别的群里手打的 @，机器人收不到 |
| `GC_TUNING` | 不用写。默认让 Python 少做垃圾回收，省 CPU；设为 `false` 用回 Python 原来的做法。两种都每小时在日志里记一行 `GC: …` |
| `ENVIRONMENT`、`LOG_LEVEL` | 不用写。`ENVIRONMENT` 默认是 `prod`，机器人才会读 `.env.prod`。`LOG_LEVEL` 不要调高，调高了部署步骤里要找的那几行日志就没了，`deploy/restart_when_idle.py` 也看不出有没有指令在处理 |

### 用 PostgreSQL

人多了以后，SQLite 同时只能有一个在写，会慢。我的机器人用的是 PostgreSQL 16：

```bash
sudo apt install -y postgresql
sudo -u postgres createuser --pwprompt priestess
sudo -u postgres createdb -O priestess priestess
```

然后在 `.env` 里写上，密码里的 `@` 写成 `%40`，`/` 写成 `%2F`：

```
SQLALCHEMY_DATABASE_URL=postgresql+psycopg://priestess:密码@127.0.0.1/priestess
SQLALCHEMY_ENGINE_OPTIONS='{"pool_size": 20, "max_overflow": 80}'
```

第二行是连接池的大小，加起来最多开 100 个连接，我用的就是这两个数，人少可以不写。数据库自己的 `max_connections` 要比它大，我设的是 120：默认只有 100，用满了备份就连不进去。

### 时区

- 定时任务都按北京时间跑，和服务器的系统时区无关。机器人正忙时错过的会补跑：夜间签到 30 分钟内，榜单统计一小时内，
  抽卡同步一天内，没有单独规定的 15 分钟内。
- 图上有几处时间按机器人进程的本地时间写：开盒的苏醒日和入职日，肉鸽和卫戍的对局时间，图底下的生成时间。
  服务器不在东八区时，给机器人进程设 `TZ=Asia/Shanghai`，示例 systemd 单元里已经有了。不设的话，北京时间 0 点到 8 点之间的日期会早一天。

## 换字体

我的机器人画终末地的图用的是 HarmonyOS Sans。它的许可不让单独分发，所以仓库里没有，不装也能用。

想换的话，从华为开发者联盟的[设计资源](https://developer.huawei.com/consumer/cn/design/resource/)下载，
把 `HarmonyOS_SansSC` 里的 Regular、Medium、Semibold、Bold 四个 `.ttf` 放进 `~/.local/share/fonts/`，运行 `fc-cache`，再重启机器人。

## 推送 B 站动态

现在的版本不带 B 站推送，也不能接 [nonebot-bison](https://github.com/MountainDash/nonebot-bison)（把 B 站等平台的动态推到群里的程序）。
要接 Bison 的，用 [`with-bison`](https://github.com/Billtranscend/Priestess-QQbot/tree/with-bison) 这个标签，照那里的部署说明装，怎么接也写在那里。
其中 `git clone` 那一行要加上 `--branch with-bison`，不加取到的是最新版，接不了。那个版本不再更新。

## 常见问题

**群里发指令没有反应。** 要真正 @ 机器人：输入 @ 之后从列表里点选，复制来的或者手打的「@机器人名」不算。
群主把「机器人可获取的群聊消息范围」设成「获取群内全部消息」之后，可以不 @。

**收不到活动通知、资料库更新通知。** 群主要在群的机器人设置里打开「机器人主动在群聊内发言」。

**管理指令没有反应。** `SUPERUSERS` 里要填你的 OpenID，不是 QQ 号。填错了的，启动时日志里有一行
`SUPERUSERS: … entries are no OpenID`。先改回 `[]`，重启，再照部署步骤第 6 步填。

**日志里一直没有出现 `Connected to the platform`。** 看日志里有没有下面这几句：

| 日志 | 多半是 |
|---|---|
| `QQ_BOTS is not set` | `.env.prod` 里没有写 `QQ_BOTS`，或者那一行还带着 `#` |
| `Gateway: address not read (no token (code …))` | AppID 或者 AppSecret 不对 |
| `Gateway: address not read (status 401, …)` | 平台上设了 IP 白名单，服务器的公网 IP 不在里面 |
| `Gateway: address not read (…)`，括号里有 `Connect` | 服务器连不上 `api.bot.qq.com` |
| `Gateway: closed by the platform (code 4014)` | `QQ_BOTS` 的 `intent` 里写了 `group_members`，机器人没有这个权限，删掉 |

除了第一种，机器人都会自己一直重试。在平台上改好的不用重启，改了 `.env.prod` 的要重启。

**启动不了，日志里是 `the database is not at the latest migration`。** 数据库那一步没做，更新以后也要做一次：`.venv/bin/python deploy/orm_cli.py upgrade`。

**文字的指令正常，图都发不出来，日志里有 `Render browser not started`。** 浏览器没装，或者装在了机器人找不到的地方。
用运行机器人的用户，重做部署步骤第 3 步的最后两条命令。不用重启，下一张图就会再试，帮助图最多要等 5 分钟。

更多问题见 [运行和维护](operation.md#常见问题)。

[返回首页](../README.md)
