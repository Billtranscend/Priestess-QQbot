# Priestess QQbot

给《明日方舟：终末地》和《明日方舟》玩家群用的 QQ 机器人，用 Python 写成。它直接用 QQ 开放平台的官方接口，不用登录 QQ 号，也不需要别的机器人框架。

A QQ group bot for Arknights: Endfield and Arknights players. It talks to the QQ official bot platform directly, in plain Python.

![Python](https://img.shields.io/badge/python-3.12-blue)
![Platform](https://img.shields.io/badge/platform-linux-lightgrey)
![License](https://img.shields.io/badge/license-AGPL--3.0-yellow)

绑定森空岛以后，在群里发一条指令，就能看自己的角色卡和抽卡记录。每晚自动签到，抽卡记录也会自动同步。资料卡、活动日历和榜单不绑定也能看。

这是我给自己的玩家群做的。我自己的机器人用的就是这份代码，线上有改动我会同步过来。想自己跑一个的，照 [部署](#部署) 做。

| 终末地角色卡 | 终末地抽卡记录 | 终末地干员资料卡 |
|---|---|---|
| ![终末地角色卡](docs/images/ef-card.jpg) | ![终末地抽卡记录](docs/images/ef-pulls.jpg) | ![终末地干员资料卡](docs/images/ef-operator.jpg) |

| 明日方舟角色卡 | 活动日历 | 养成统计 |
|---|---|---|
| ![明日方舟角色卡](docs/images/ark-card.jpg) | ![活动日历](docs/images/calendar.jpg) | ![养成统计](docs/images/ef-training.jpg) |

| 我的2026（终末地） | 我的2026（明日方舟） |
|---|---|
| ![我的2026，终末地](docs/images/my-year-ef.jpg) | ![我的2026，明日方舟](docs/images/my-year-ark.jpg) |

角色卡、养成统计、抽卡记录和「我的2026」里的账号、练度和记录都是编的。

## 功能

**两款游戏都有**

- 扫码绑定森空岛。一个 QQ 可以绑好几个账号，指令默认看哪个角色随时能换。
- 每晚自动签到，抽卡记录定期自动同步。记录存下来就不受官方保留期限的影响，更早的可以从小黑盒补回来。
- 角色卡（指令叫「开盒」）：账号概况和全部干员的练度，能翻页、能筛选，也能看还没有的干员。另有一张养成统计：整个账号练得怎么样、谁快练满了、他们还缺哪些材料，也能只看一位干员。
- 我的2026：一个账号这一年的样子，谁在哪个月来的、抽了多少、打过什么、添了哪些时装，一张图。
- 干员资料卡，认昵称和外号。
- 欧非榜、活动日历和开启通知、理智。

**终末地**

- 武器和装备的资料卡。干员资料卡上还有大家装备最多的三把武器、配装和组队统计，套装卡上有哪些干员在穿。
- 高难关卡：战争回响和影拓丰碑的关卡机制、敌人属性、群内竞速榜。
- 查一把武器的基质该去哪个重度能量淤积点刷。

**明日方舟**

- 卫戍协议的战绩和奖杯榜。
- 集成战略战绩，公开招募计算。

## 常用指令

在群里先 @ 机器人再发。`skl` 是森空岛，`zmd` 是终末地，`mrfz` 是明日方舟。

| 指令 | 作用 |
|---|---|
| `/帮助` | 分类看全部指令 |
| `/skl绑定` | 扫码绑定森空岛 |
| `/zmd开盒`、`/mrfz开盒` | 角色卡，后面可以 @ 群友 |
| `/zmd抽卡记录`、`/mrfz抽卡记录` | 抽卡记录，后面可以 @ 群友 |
| `/我的2026` | 你的账号这一年，一张图 |
| `/导入小黑盒 小黑盒ID` | 从小黑盒补回更早的抽卡记录 |
| `/干员 名字` | 干员资料卡，两款游戏都能查 |
| `/武器名`、`/套装名` | 终末地的武器和套装资料卡，例如 `/寒夜`、`/险关` |
| `/欧非榜`、`/竞速榜`、`/卫戍榜` | 抽卡运气榜、终末地高难关卡竞速榜、明日方舟卫戍协议奖杯榜 |
| `/活动`、`/理智` | 日历、现在的理智 |
| `/卫`、`/肉鸽`、`/公招 标签…` | 明日方舟的卫戍协议、集成战略、公开招募 |

全部指令、每条怎么用、榜单怎么算，见 [指令](docs/commands.md)。

## 部署

它连的是 QQ 开放平台，不用登录 QQ 号，也不用 Docker。要准备的：

| 项目 | 说明 |
|---|---|
| QQ 官方机器人 | 在 [QQ 开放平台](https://q.qq.com/) 注册，创建一个机器人，拿到 AppID 和 AppSecret。没有企业认证的机器人，只有创建它的人能把它加进自己是群主或管理员的群 |
| 服务器 | 带 systemd 的 Linux，内存 2 GB 以上，公网 IP 最好固定。我用的是 Ubuntu 24.04，ARM64，2 核 12 GB；x86_64 我没试过 |
| Python | 3.12，只在这个版本上跑过 |
| 数据库 | 默认 SQLite，不用另外装。也可以用 PostgreSQL，我的机器人用的是 PostgreSQL 16 |

步骤见 [部署](docs/deploy-official.md)。从零部署这条路我自己没有完整走过一遍，遇到问题到 [Issues](https://github.com/Billtranscend/Priestess-QQbot/issues) 告诉我。

把机器人拉进群以后，群主要改两项设置：打开「机器人主动在群聊内发言」，不然收不到推送；
「机器人可获取的群聊消息范围」设成「获取群内全部消息」，不然发指令都得 @ 机器人，指令后面也不能 @ 群友。

| 想做什么 | 看哪里 |
|---|---|
| 第一次部署、每项配置的意思 | [部署](docs/deploy-official.md) |
| 更新、备份，每天自动做什么，存了什么 | [运行和维护](docs/operation.md) |
| 从 `with-numbers` 标签以前的版本更新 | [从旧版本更新](docs/operation.md#从旧版本更新)，要先在那一版上启动一次 |
| 推送 B 站动态 | 现在的版本没有，要用的话看 [这里](docs/deploy-official.md#推送-b-站动态) |
| 改代码、了解结构 | [开发说明](docs/development.md) |
| 从 NapCat 版换过来 | [从 NapCat 版迁移](docs/migrate-to-official.md)。NapCat 版登录的是普通 QQ 号，停在旧仓库 [Priestess-bot](https://github.com/Billtranscend/Priestess-bot/tree/napcat-final) 的 `napcat-final` 标签，不再更新 |

## 数据与隐私

- 只能扫码绑定，二维码只私聊发给本人，机器人不收密码，也不收登录凭证。
- 森空岛的登录凭证、角色和抽卡记录存在你自己服务器的数据库里。成员发 `/skl解绑` 就一起删掉。
- 群友可以 @ 你，看你的角色卡、抽卡记录和战绩，角色卡和抽卡记录上有完整的游戏 UID。
- 欧非榜和卫戍榜不分群，别的群会看到上榜者游戏里的角色名。竞速榜只列本群的人，有用时和阵容。每张榜都可以发指令退出。
- 配装、组队、持有率只出汇总，不出现任何人。
- 日志不记聊天内容。

每样东西存在哪、留多久，见 [数据与隐私](docs/operation.md#数据与隐私)；怎么备份，见 [备份](docs/operation.md#备份)。

## 反馈

用的时候遇到问题，或者有改进的想法，到 [Issues](https://github.com/Billtranscend/Priestess-QQbot/issues) 提。先看一眼 [部署](docs/deploy-official.md#常见问题) 和 [运行](docs/operation.md#常见问题) 的常见问题。

提交前把日志和截图里的 Token、Cookie、AppSecret、二维码、QQ 号和群号去掉。

## 致谢

这个机器人是从 FrostN0v0 的 [nonebot-plugin-skland](https://github.com/FrostN0v0/nonebot-plugin-skland)（MIT 许可证）做起来的。
和森空岛打交道的代码（请求和签名、数据表、签到、抽卡统计、干员筛选），还有角色列表和终末地抽卡记录的模板，都改写自它，仓库里的游戏图标大多也来自它。
这部分由我自己维护，部署时不用另外装它。没有它就没有这个机器人，谢谢。

**数据**

| 来源 | 用在哪 | 使用条件 |
|---|---|---|
| [AKEData](https://www.akedata.wiki/)，站长渚汐奏梦 | 终末地的干员、武器、装备、关卡、敌人和活动，还有它们的图；卡池的名称、时间和 UP。技能数值和敌人加成怎么算，也是照它[网站的代码](https://github.com/NagiYume/AKEDatabase)改写的。这个机器人在它的数据合作名单里 | 数据仅供学习、交流和研究；代码按它的 README 是 AGPL-3.0 |
| [PRTS Wiki](https://prts.wiki/) | 明日方舟的干员资料卡、养成要的材料、卡池的 UP、大部分干员外号，还有四个基建图标 | CC BY-NC-SA 4.0，游戏素材归鹰角网络 |
| [企鹅物流数据统计](https://penguin-stats.io/) | 明日方舟养成统计的折合理智。蓝色材料的价钱照它的掉率算，游戏数据每出一个新版本取一次 | CC BY-NC 4.0 |
| [yuanyan3060/ArknightsGameResource](https://github.com/yuanyan3060/ArknightsGameResource) | 明日方舟的游戏数据表、技能图标、头像、半身立绘和卫戍协议的 Boss 图 | AGPL-3.0，游戏素材仅供学习和交流 |
| [FrostN0v0/EndfieldGachaPoolTable](https://github.com/FrostN0v0/EndfieldGachaPoolTable) | 终末地以往卡池的横幅图地址 | 没有写明 |
| [arktools](https://github.com/NumberSir/nonebot_plugin_arktools)、[BWIKI](https://wiki.biligame.com/arknights/)、[萌娘百科](https://zh.moegirl.org.cn/) 和几篇玩家的帖子 | 明日方舟的干员外号；终末地的干员外号有一部分来自萌娘百科 | 见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) |
| [森空岛](https://www.skland.com/)、游戏内的公告和卡池页、[小黑盒](https://www.xiaoheihe.cn/) | 成员自己的角色、战绩和抽卡记录；两款游戏的活动和卡池时间，还有大部分横幅图 | 见各自的用户协议 |

**开源项目**

| 项目 | 用途 | 许可证 |
|---|---|---|
| [he0119/nonebot-plugin-user](https://github.com/he0119/nonebot-plugin-user) | 成员的两张数据表改写自它 | MIT |
| [SQLAlchemy](https://github.com/sqlalchemy/sqlalchemy)、[Alembic](https://github.com/sqlalchemy/alembic)、[APScheduler](https://github.com/agronholm/apscheduler)、[pydantic](https://github.com/pydantic/pydantic)、[loguru](https://github.com/Delgan/loguru) | 数据库访问和升级、定时任务、核对接口返回的数据、日志 | MIT |
| [microsoft/playwright-python](https://github.com/microsoft/playwright-python) | 无头浏览器，出图用，读小黑盒的页面也用它 | Apache-2.0 |
| [python-pillow/Pillow](https://github.com/python-pillow/Pillow) | 图片处理 | MIT-CMU |
| [pallets/jinja](https://github.com/pallets/jinja) | 图片的模板 | BSD-3-Clause |
| [encode/httpx](https://github.com/encode/httpx)、[websockets](https://github.com/python-websockets/websockets) | 网络请求，和 QQ 开放平台的长连接 | BSD-3-Clause |
| [MagicStack/uvloop](https://github.com/MagicStack/uvloop) | 事件循环 | MIT / Apache-2.0 |
| [mozillazg/python-pinyin](https://github.com/mozillazg/python-pinyin) | 同音字检索 | MIT |
| [lincolnloop/python-qrcode](https://github.com/lincolnloop/python-qrcode) | 绑定用的二维码 | BSD-3-Clause |
| [Oswald](https://github.com/googlefonts/OswaldFont) | 明日方舟图上的数字和英文 | SIL OFL 1.1 |
| [思源黑体（Noto Sans SC）](https://github.com/notofonts/noto-cjk) | 明日方舟图上的中文，部署时另外装 | SIL OFL 1.1 |
| [HarmonyOS Sans](https://developer.huawei.com/consumer/cn/design/resource/) | 终末地图上的中文、英文和数字，自己下载，不装就用下面两种 | 华为的字体许可，仓库里没有字体文件 |
| [jpt/barlow](https://github.com/jpt/barlow) | Barlow Condensed 字体，没装 HarmonyOS Sans 时终末地图上的数字和英文 | SIL OFL 1.1 |
| [文泉驿正黑](http://wenq.org/) | 上面的中文字体没装时用它，部署时另外装 | GPL-2.0，允许嵌入 |
| [psycopg/psycopg](https://github.com/psycopg/psycopg) | 用 PostgreSQL 时的驱动 | LGPL-3.0 |

以前这个机器人跑在 [NoneBot2](https://github.com/nonebot/nonebot2) 上，用过它的 QQ 和 OneBot 适配器、[plugin-orm](https://github.com/nonebot/plugin-orm) 和 [plugin-localstore](https://github.com/nonebot/plugin-localstore)，还有 [nonebot-bison](https://github.com/MountainDash/nonebot-bison)、[nonebot-plugin-htmlrender](https://github.com/kexue-z/nonebot-plugin-htmlrender)、[nonebot-plugin-alconna](https://github.com/nonebot/plugin-alconna)、
[nonebot-plugin-waiter](https://github.com/RF-Tar-Railt/nonebot-plugin-waiter) 和 [nonebot-plugin-uninfo](https://github.com/RF-Tar-Railt/nonebot-plugin-uninfo)。现在不用了，也谢谢它们。

改写自别人的代码，仓库里的字体、图标和外号表，出处和许可证见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 免责声明

这是我自己做的非官方工具，和鹰角网络（Hypergryph）、GRYPHLINE、森空岛、小黑盒、腾讯 QQ 都没有关系。
《明日方舟》《明日方舟：终末地》的名称、商标、美术素材和游戏数据归各自的权利人。仓库里的游戏图标是机器人画图用的，截图只用来展示功能。
森空岛接口不是公开接口，用它有账号风险，要你自己承担。
机器人运行时用到的数据大多只供学习和交流（比如 AKEData），PRTS Wiki 的内容还写明不能商用。拿去做商业用途，要自己处理这些数据的授权。

## 许可证

这个仓库自己的代码以 [GNU AGPL-3.0](LICENSE) 发布，版权 © 2026 Billtranscend。第三方组件遵循各自的许可证。有两样东西不在 AGPL-3.0 里：

- 干员外号表 `plugins/arknights_wiki/aliases.json` 和 `plugins/endfield_wiki/aliases.json`。它们整理自 PRTS Wiki、萌娘百科等处，按 CC BY-NC-SA 4.0 使用，不能商用。
  要商用，就把两个文件的内容换成 `{}`，机器人照样能跑，只是不认外号。
- 仓库里的游戏图标，和截图里的游戏素材。它们归鹰角网络，我没有权利授权给别人。

简单说：代码可以用、可以改，也可以商用，上面两样和机器人运行时用到的数据除外。改过的版本也只能按 AGPL-3.0 发布。发给别人，或者拿去运行给别人用（比如开一个机器人），都要把改过的源码也给他们。

自己写的插件可以放进 `local_plugins/`，机器人启动时会自动加载，见 [目录结构](docs/development.md#目录结构)。它们和这个仓库的代码在同一个进程里运行，我把它们算作改过的版本的一部分：拿去运行给别人用的话，这些插件的源码也要给用机器人的人。
