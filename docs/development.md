# 开发说明

想改代码、或者想知道代码怎么组织的，看这一页。部署看 [部署](deploy-official.md)。

- [架构](#架构)
- [目录结构](#目录结构)
- [固定的依赖版本](#固定的依赖版本)
- [修改帮助图](#修改帮助图)
- [图片清晰度与体积](#图片清晰度与体积)
- [改完以后](#改完以后)

## 架构

```
QQ  <-->  QQ 开放平台  <-- WebSocket / HTTP -->  priestess/  -->  plugins/official_bridge
                                                                      |
                                               OneBot v11 事件与接口  |
                                                                      v
                                                         NoneBot2 (bot.py, systemd)
                                                           +-- plugins/: 森空岛 (skland/)、资料库、榜单、日历 ...
                                                           +-- 通用插件: nonebot-plugin-orm、localstore
                                                           +-- SQLite (data/) 或 PostgreSQL，无头 Chromium 出图
```

和平台的连接、收消息、发消息都在 `priestess/`。插件大多还是按 OneBot v11 写的：`plugins/official_bridge` 把收到的事转成 OneBot v11 事件交给它们，
它们调用的 OneBot 接口由 `priestess/` 去办。我正在把插件一个个搬到 `priestess/`，不再绕这一圈；`/公招`、`/理智`、`/本周任务` 已经搬过去了。
桥接层各文件的分工写在 `official_bridge/__init__.py` 开头。

`bot.py` 加载桥接层，所以 `QQ_BOTS` 必须设置。它还注册 OneBot v11 适配器：还没搬的插件和桥接层的机器人都按它写。
机器人只往外连，不开端口；事件循环是 uvloop，由 `bot.py` 自己跑，用哪个 NoneBot 驱动也写在那里。

发消息只有一个出口，`priestess/qq/outbox.py`：挂在谁的消息上、一分钟发多少条、没发成的能不能再发，都在那里定。
按钮放不下或被平台拒收时改发文字，菜单用过以后撤回，在 `priestess/buttons.py`；还没搬的插件经 `plugins/quick_buttons.py` 用它。

插件里和桥接层打交道的地方不多：

- 几处用 `sys.modules` 查找桥接层，从不直接导入它：`old_numbers.py` 问一个旧编号是谁，`group_notice.py` 问哪些群能主动发言，
  `skland_bind_sign` 私聊发二维码前问是不是好友。
- 谁还在场、封禁了谁，都按平台的 OpenID 认，在 `priestess/qq/people.py` 和 `priestess/blocked.py`。

## 目录结构

```
bot.py                         入口，按顺序加载插件
requirements.txt               代码直接用到的包，固定版本
requirements-official.txt      连平台用的 websockets，和 NoneBot 的客户端驱动
requirements.lock              线上机器人正在用的全部包版本，安装时用 -c 约束
.env.example                   配置示例
docs/                          指令、部署、运行、迁移和开发说明，README 用到的截图
deploy/
  nonebot.service.example      systemd 单元示例
  render_skl_help.py           马上重新生成帮助图（机器人启动时也会按需生成）
  orm_cli.py                   数据库迁移命令行
  restart_when_idle.py         避开定时任务的时段，等到没有指令在处理时，再重启服务
  restore_health_backup.py     把账号体检删掉的账号、角色和抽卡记录从备份写回数据库（先核对，加 --apply 才写）
priestess/                     机器人自己的底子，插件从这里拿：启动和停止的步骤、定时任务（app.py），数据库会话（database.py），
                               数据文件夹（paths.py），登记指令（commands.py），回答和问话（answers.py），按钮和菜单（buttons.py），
                               封禁名单（blocked.py）
  qq/                          和平台打交道：接口（api.py），发消息（outbox.py、content.py），见过的人和群（people.py），
                               群里让不让主动发言（switch.py），长连接（gateway.py），读事件和消息（events.py、inbox.py）
plugins/
  official_bridge/             QQ 官方机器人桥接层
  members/                     成员：每个人一个编号，记着他在平台上的 OpenID；两张数据表（model.py）和建表的迁移
  group_check.py               每天查一遍各群的群名，清掉已解散的群；/群检查
  bans/                        /封禁
  answers.py                   回答一条指令：文字、图片，可以 @ 发指令的人、引用他的指令
  quick_buttons.py             还没搬到 priestess 的插件用的快捷按钮，由 priestess/buttons.py 办
  command_words.py             指令后面写了什么：选哪个角色、问的是谁，搬过去的插件用
  friend_welcome/              加好友时的欢迎语和可点的指令，机器人进群时的设置说明；/抽卡记录 问看哪一款游戏
  ef_theme/                    共用的终末地风格样式和字体
  ark_theme/                   共用的明日方舟风格样式
  endfield_wiki/               终末地资料库（AKEData 同步、检索、资料卡）
  arknights_wiki/              明日方舟干员资料卡（数据和图来自 PRTS）和练度统计；/干员 两款游戏一起查也在这里
  endfield_guide/              高难关卡资料、竞速榜、干员统计
  endfield_roster/             终末地角色卡、分页干员列表和未拥有的干员（/zmd开盒）
  open_box.py                  两款游戏的开盒共用：读筛选词和页码，翻页和筛选按钮
  arknights_roster/            明日方舟角色卡和分页干员列表（/mrfz开盒，query.py 认筛选词，roster.py 选出干员）、
                               肉鸽战绩（rogue.py）
  arknights_recruit/           公开招募计算（/公招）
  arknights_garrison/          卫戍协议战绩（/卫，读到的对局存进 history.sqlite3，按整个赛季统计）
                               和卫戍榜（每天 10:30 统计，结果在 data/arknights_garrison/board.json）；
                               server.py 是 /卫戍统计
  skland_gacha_rank/           两款游戏的欧非榜，全部绑定用户一起排；统计结果缓存在 data/skland_gacha_rank/，
                               snapshot.json 是终末地的，arknights_snapshot.json 是明日方舟的
  heybox_import/               从小黑盒导入早期抽卡记录
  weekly_report/               本周任务（/本周任务，发指令时生成）
  game_calendar/               两款游戏的活动日历和活动开启通知：读游戏内的公告（api/），认出活动和卡池，
                               再和解包的游戏数据合在一起（services/）
  group_notice.py              一条通知发到各个群（活动开启、资料库更新）：能主动发言的群一起发，中途重启也不重复
  skland/                      森空岛层：请求、登录、重试和限速（api/、pace.py），接口返回的数据（schemas/，一个接口一个文件），
                               数据表（model.py、db_handler.py、migrations/），凭证刷新、账号和角色的同步、绑定、签到、
                               抽卡统计（services/，gacha.py 是记录页和欧非榜共用的），角色和签到的指令（commands/），
                               每晚的签到（nightly/，00:05 一轮签完两款），回复里的下一步按钮（next_steps.py），用模板画的图（render.py、templates/）
  skland_health/               账号体检；inactive.py 是 14 天规则的判断；
                               backup.py 是删除前的备份（backups/skland-health/ 下只追加的 .jsonl）
  skland_away.py               疑似已离开的成员（不在机器人任何群里、也不是好友）：先停掉为他跑的定时任务，周一体检时解绑
  skland_activity/             活跃档：每晚的抽卡同步、竞速和配装按最近玩得多不多决定读不读一个成员（tiers.py 打分定档，
                               status.py 读角色状态，记录在 data/skland_activity/activity.sqlite3）
  skland_sanity/               /理智 查询
  skl_help/                    帮助图：help.html 按配置生成图片（render.py）；分类按钮和 /帮助 分类名 的文字版（guide.py）
  skland_ef_theme/             终末地抽卡记录的指令、排版和模板（/zmd抽卡记录、/zmd抽卡记录更新）
  browser/                     机器人的浏览器：随机器人启动，坏了换一个，开页面、截整页图；页面里的游戏图片（头像、图标、横幅）
                               存到本地，下次直接读，出图更快（cache.py，文件夹是 cache/render_image_cache/）
  skland_ark_assets/           明日方舟干员的头像存在本地，画图前补上缺的，免得外站慢时出图超时
  ark_images.py                明日方舟图片的下载：各处共用名额，同一张图只下一次
  ark_tables.py                明日方舟的游戏数据：干员图鉴、卡池表、卡池详情
  skland_auto_gacha/           终末地抽卡记录每天自动同步
  skland_ef_pools/             用 AKEData 的数据生成终末地卡池表；banners.json 是以往卡池的横幅图地址，游戏的卡池页已经查不到
  skland_ark_gacha/            明日方舟抽卡记录：按卡池类型看已保存的记录（自己画的明日方舟风格页面）、手动更新、每天自动同步
  skland_bind_sign/            /skl绑定、/skl添加账号、/skl解绑，绑定后的签到、卫戍榜更新和抽卡同步通知；asking.py 问一句、等成员回答
  skland_roles.py              取成员默认角色的公共查询
  skland_pools.py              终末地卡池表的读取，游戏卡池页的接口地址
  skland_exits.py              机器有几个出口 IP 时，每晚的全员任务按出口分开发请求，各自限速
  sqlite_foreign_keys/         给 SQLite 打开外键约束，解绑时角色和抽卡记录跟着账号一起删
  log_privacy/                 日志不记聊天内容，只留消息编号、发送者和群号；群里的普通聊天连这一行也不留，只有指令才留
  skland_resource_resilience/  明日方舟和终末地的游戏数据、图片：启动时先读本地，联网检查放到启动以后，每天更新
  command_tolerance/           指令进来前统一写法：去掉开头的文字版「@机器人」、「角色2」换成 -r 2；指令自己没接住的错误回一句
  strict_command.py            指令严格匹配的规则
  shared.py                    共用的小工具：原子写 JSON、取当前的 OneBot 机器人、私聊通知超级用户、
                               机器人离开群的判断、群里没开主动发言的拒收判断
local_plugins/                 只在本机用的插件：放进来的包会被 bot.py 自动加载，目录不进仓库（可选）
```

运行时生成、不进仓库的目录：`data/`（数据库和各插件的数据）、`cache/`、`backups/`（账号体检的备份）。

## 固定的依赖版本

`requirements.txt` 和 `requirements-official.txt` 列出代码直接用到的每一个包，`requirements.lock` 是线上机器人正在用的完整版本表，
安装时带上 `-c requirements.lock`。大多数包固定版本只是为了和线上一样；下面几个的内部函数被这里的代码换掉或直接用到，
升级前要先看过对应的代码：

| 包 | 哪里用到它的内部 | 版本不对时 |
|---|---|---|
| playwright | `browser` 要看它的驱动进程还在不在、卡住时结束它，没有公开的办法 | 日志里 `Render browser not started`，出不了图 |
| httpx | `shared.py` 让所有客户端共用一份证书配置 | 日志里一条警告，不换，每次建客户端慢一点。装了 h2 也一样 |
| nonebot2 | `bot.py` 自己跑它的启动、停机钩子，`skland_resource_resilience` 用它没有公开的启动完成钩子，`official_bridge` 用到驱动里没有公开的机器人表 | 启动报错 |
| nonebot-plugin-orm | `deploy/orm_cli.py` 用到它没有公开的数据目录 | 升级数据库的命令报错 |

Python 也只在 3.12 上跑过：`bot.py` 的垃圾回收阈值是按它调的。

## 修改帮助图

帮助图来自 `plugins/skl_help/help.html`。生成时有两处会换掉：

| 标记 | 换成什么 |
|---|---|
| `BOT_NAME` | `.env` 的 `HELP_BOT_NAME`，默认「机器人」 |
| `<!--own_rows-->` | 你自己写的插件要列在图里的几行（`skl_help/render.py` 的 `own_rows`），没有就什么都不加 |

机器人启动时比较这次生成的页面和上次的是否一样，
不一样才重新出图，所以改完重启就行。

只改了 `help.html` 时，可以不重启，用运行机器人的那个用户运行 `.venv/bin/python deploy/render_skl_help.py` 马上生成。
加一个文件路径参数，就只输出到那个文件，不影响机器人在用的图。改了 `.env` 里的设置必须重启：
运行中的机器人按启动时的设置判断，会把脚本按新设置生成的图再盖回去。

`/帮助` 的分类按钮和 `/帮助 分类名` 的文字版，都由 `guide.py` 从生成后的页面结构读出来，不另写一份。
分区是 `ef-sec`（`auto`、`warn`、`sec`），标题是其中的 `h3` 和 `small`，指令表的单元格类名是 `cmd`、`fn`、`note`，
说明文字在普通的 `div`、`div.dim`、`div.alias` 里。自动任务那一节（`auto`）和 `div.alias` 里的 `div.legend`（表格各列的说明）只留在图片里。
改版式时保留这些类名，不然文字版会缺内容。

## 图片清晰度与体积

所有图片都用 WebP 发送，同样清晰时大约是 JPEG 的四成大小。上传速度随时段变化很大，图越大等得越久。
清晰度和体积在这几处调：

- 自己画的页面：`plugins/ef_theme/__init__.py` 的 `PAGE_SCALE` 和 `PAGE_QUALITY`
- `/zmd开盒`、`/mrfz开盒`：`plugins/endfield_roster/page.py`、`plugins/arknights_roster/operators.py` 顶部的常量，共用的说法在 `plugins/open_box.py`
- `/skl角色`、`/zmd抽卡记录`：`plugins/skland/render.py` 的 `QUALITY`；两款游戏的抽卡记录按列数定清晰度，在 `plugins/skland_ef_theme/gacha.py` 的 `SCALE`
- `/卫`、`/卫戍榜`、`/卫戍统计`：`plugins/arknights_garrison/render.py`；`/mrfz欧非榜`：`plugins/skland_gacha_rank/arknights.py`；肉鸽：`plugins/arknights_roster/rogue.py`；
  关卡封面：`plugins/endfield_guide/stages.py`

`/skl角色` 的图按 Akrobat 和 Bender 两种字体排，这两种字体不随仓库分发。把 `Akrobat-Bold.otf` 和 `Bender.otf` 放进
`plugins/skland/templates/` 就会用上，没有时用自带的 Barlow Condensed。

## 改完以后

先在测试群里把改动涉及的指令真的发一遍，没问题再更新到正式的机器人上。仓库里没有自动检查，改坏了不会有提醒。

[返回首页](../README.md)
