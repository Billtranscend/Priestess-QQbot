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
QQ  <-->  QQ 开放平台  <-- WebSocket / HTTP -->  priestess/   长连接、发消息、指令、按钮、定时任务、数据库会话
                                                   ^
                                                   |  bot.py 按次序加载
                                                   v
                                                plugins/    森空岛（skland/）、资料库、榜单、日历……
                                                   |
                                                   +-- 数据：SQLite（data/）或 PostgreSQL
                                                   +-- 出图：无头 Chromium
```

`priestess/` 是机器人自己的底子，插件只跟它打交道，不直接碰平台。它不认识任何一个插件。

- 一条指令写成一个函数，用 `@command("理智")` 登记。函数要什么，就在参数里写上类型：`asked: Asked` 是谁问的、后面写了什么、@ 了谁，
  `session: AsyncSession` 是数据库会话，`owner_id: MemberId` 是他的成员编号（`MemberId` 从 `plugins.members` 导入）。漏写了类型，机器人启动不了。
- 回答用 `answer`，答完就结束用 `finish`，问一句再等回答用 `ask`，发到一个群用 `push`。这些都从 `priestess` 导入，写法看 `plugins/skland_sanity`。
- 定时任务 `scheduler`、启动和停机时要做的事 `on_start` 和 `on_stop` 在 `priestess.app`，数据文件夹 `data_dir` 在 `priestess.paths`，
  自己开数据库会话用 `priestess.database` 的 `get_session`。
- 发消息只有一个出口，`priestess/qq/outbox.py`：挂在谁的消息上、一分钟发多少条、没发成的能不能再发，都在那里定。
- 按钮放不下或被平台拒收时改发文字，菜单用过以后撤回，在 `priestess/buttons.py`。
- 人和群只用平台给的 OpenID 认。插件把一个人的东西存进数据库时，记的是 `plugins/members` 里他的成员编号，不是 OpenID。
- 插件要自己建表的，照 `plugins/members` 写 `model.py`（继承 `priestess.database` 的 `Model`）和旁边的 `migrations/`。
  迁移里该写哪几行，用 `.venv/bin/python deploy/orm_cli.py differences` 看，写好再运行 `upgrade`。只写 `model.py`、没有迁移，机器人不肯启动。
- 机器人只往外连，不开端口；事件循环是 uvloop，启动和停止的步骤写在 `priestess/app.py`。

## 目录结构

```
bot.py                         入口：要加载哪些插件，按什么次序
requirements.txt               代码直接用到的包，固定版本
requirements.lock              线上机器人正在用的全部包版本，安装时用 -c 约束
.env.example                   配置示例
docs/                          指令、部署、运行、迁移和开发说明，README 用到的截图
deploy/
  priestess.service.example    systemd 单元示例
  render_skl_help.py           马上重新生成帮助图（机器人启动时也会按需生成）
  orm_cli.py                   升级、退回数据库；改了 model.py 以后，看迁移里该写哪几行
  restart_when_idle.py         避开定时任务的时段，等到没有指令在处理时，再重启服务
  restore_health_backup.py     把账号体检删掉的账号、角色和抽卡记录从备份写回数据库（先核对，加 --apply 才写）
priestess/                     机器人自己的底子
  app.py                       启动、停止和定时任务
  bot.py                       整个机器人共用的几样东西：连接、发件箱、见过的人和群、超级用户
  settings.py                  读 .env 和 .env.prod
  commands.py                  登记指令，认出一句话是哪条指令
  answers.py                   回答一条指令：文字、图片，可以 @ 发指令的人、引用他的指令；问一句，等他回答
  buttons.py                   按钮和菜单
  database.py                  数据库会话，启动时核对表的样子，升级
  blocked.py                   封禁名单
  log.py、paths.py、watch.py   日志的样子，数据文件夹，垃圾回收和看门狗
  qq/                          和平台打交道：接口（api.py），长连接（gateway.py），读事件和消息（events.py、inbox.py），
                               发消息（content.py、outbox.py），见过的人和群（people.py），群里让不让主动发言（switch.py）
plugins/
  members/                     成员：每个人一个编号，记着他在平台上的 OpenID；两张数据表（model.py）和迁移，
                               退出榜单的名单怎么写（lists.py），更早的版本按号码记的东西第一次启动时收拾掉（last_numbers.py）
  group_check.py               每天查一遍各群的群名，清掉已解散的群；/群检查
  bans/                        /封禁
  command_words.py             指令后面写了什么：选哪个角色、问的是谁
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
  my_year/                     我的2026（/我的2026、/zmd2026、/mrfz2026）：两款游戏的名片和存下的记录各自变成同样的几件事
                               （story.py，抽卡在 pulls.py），再用一个版式画（page.py）；每年十二月换一次年份
  game_calendar/               两款游戏的活动日历和活动开启通知：读游戏内的公告（api/），认出活动和卡池，
                               再和解包的游戏数据合在一起（services/）
  group_notice.py              一条通知发到各个群（活动开启、资料库更新）：能主动发言的群一起发，中途重启也不重复
  skland/                      森空岛层：请求、登录、重试和限速（api/、pace.py），接口返回的数据（schemas/，一个接口一个文件），
                               数据表（model.py、db_handler.py、migrations/），凭证刷新、账号和角色的同步、绑定、签到、
                               抽卡统计（services/，gacha.py 是记录页和欧非榜共用的），角色和签到的指令（commands/），
                               每晚的签到（nightly/，00:05 一轮签完两款），回复里的下一步按钮（next_steps.py），用模板画的图（render.py、templates/）
  skland_health/               账号体检；inactive.py 是 14 天规则的判断；returning.py 给 14 天内重新绑定的补回抽卡记录；
                               backup.py 是删除前的备份（backups/skland-health/ 下只追加的 .jsonl）
  skland_away.py               疑似已离开的成员（不在机器人任何群里、也不是好友）：先停掉为他跑的定时任务，满 7 天还是这样，体检时解绑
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
  skland_bind_sign/            /skl绑定、/skl添加账号、/skl解绑，绑定后的签到、卫戍榜更新和抽卡同步通知
  skland_roles.py              取成员默认角色的公共查询
  skland_pools.py              终末地卡池表的读取，游戏卡池页的接口地址
  skland_exits.py              机器有几个出口 IP 时，每晚的全员任务按出口分开发请求，各自限速
  skland_resource_resilience/  明日方舟和终末地的游戏数据、图片：启动时先读本地，联网检查放到启动以后，每天更新
  members_file.py              竞速成绩、配装这样一人一份的大文件：一行一个成员，读写时不卡住机器人
  shared.py                    共用的小工具：原子写 JSON、私聊通知超级用户、所有网络客户端共用一份证书
local_plugins/                 只在本机用的插件（可选）：一个插件一个文件夹，里面要有 __init__.py，启动时自动加载；目录不进仓库
```

运行时生成、不进仓库的目录：`data/`（数据库和各插件的数据）、`cache/`、`backups/`（账号体检的备份）。

## 固定的依赖版本

`requirements.txt` 列出代码直接用到的每一个包，`requirements.lock` 是线上机器人正在用的完整版本表，
安装时带上 `-c requirements.lock`。大多数包固定版本只是为了和线上一样；下面几个的内部函数被这里的代码换掉或直接用到，
升级前要先看过对应的代码：

| 包 | 哪里用到它的内部 | 版本不对时 |
|---|---|---|
| playwright | `browser` 要看它的驱动进程还在不在、卡住时结束它，没有公开的办法 | 日志里 `Render browser not started`，出不了图 |
| httpx | `shared.py` 让所有客户端共用一份证书配置 | 日志里一条警告，不换，每次建客户端慢一点。装了 h2 也一样 |
| alembic | `priestess/database.py` 自己算升级要跑哪些迁移 | 升级数据库的命令报错 |

Python 也只在 3.12 上跑过：`priestess/watch.py` 的垃圾回收阈值是按它调的。

## 修改帮助图

帮助图来自 `plugins/skl_help/help.html`。生成时有两处会换掉：

| 标记 | 换成什么 |
|---|---|
| `BOT_NAME` | `.env` 的 `HELP_BOT_NAME`，默认「机器人」 |
| `<!--own_rows-->` | 你自己写的插件要列在图里的几行。在插件里 `from plugins.skl_help import render`，再写 `render.own_rows = "<tr>…</tr>"`，格式照 `help.html` 里「其他」那张表。没有就什么都不加 |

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

除了二维码，图片都用 WebP 发送，同样清晰时大约是 JPEG 的四成大小。上传速度随时段变化很大，图越大等得越久。
清晰度和体积在这几处调：

- 自己画的页面：`plugins/ef_theme/__init__.py` 的 `PAGE_SCALE` 和 `PAGE_QUALITY`
- `/zmd开盒`、`/mrfz开盒`：`plugins/endfield_roster/page.py`、`plugins/arknights_roster/operators.py` 顶部的常量
- `/skl角色`、`/zmd抽卡记录`：`plugins/skland/render.py` 的 `QUALITY`；两款游戏的抽卡记录按列数定清晰度，在 `plugins/skland_ef_theme/gacha.py` 的 `SCALE`
- `/卫`、`/卫戍榜`、`/卫戍统计`：`plugins/arknights_garrison/render.py`；`/mrfz欧非榜`：`plugins/skland_gacha_rank/arknights.py`；肉鸽：`plugins/arknights_roster/rogue.py`；
  关卡封面：`plugins/endfield_guide/stages.py`

`/skl角色` 的图按 Akrobat 和 Bender 两种字体排，这两种字体不随仓库分发。把 `Akrobat-Bold.otf` 和 `Bender.otf` 放进
`plugins/skland/templates/` 就会用上，没有时用自带的 Barlow Condensed。

## 改完以后

先在测试群里把改动涉及的指令真的发一遍，没问题再更新到正式的机器人上。仓库里没有自动检查，改坏了不会有提醒。

测试用另外建的一个机器人：代码装到另一个文件夹，写它自己的 `.env` 和 `.env.prod`，用 PostgreSQL 的再换一个数据库，就和正式的互不相干。
同一个文件夹里只能开一个。

[返回首页](../README.md)
