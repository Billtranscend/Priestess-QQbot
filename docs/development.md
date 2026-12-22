# 开发说明

想改代码、或者想知道代码怎么组织的，看这一页。部署看 [部署](deploy-official.md)。

- [架构](#架构)
- [目录结构](#目录结构)
- [固定的依赖版本](#固定的依赖版本)
- [修改帮助图](#修改帮助图)
- [图片清晰度与体积](#图片清晰度与体积)
- [测试](#测试)

## 架构

```
QQ  <-->  QQ 开放平台  <-- WebSocket / HTTP -->  nonebot-adapter-qq  -->  plugins/official_bridge
                                                                              |
                                                       OneBot v11 事件与接口  |
                                                                              v
                                                         NoneBot2 (bot.py, systemd)
                                                           +-- plugins/: 森空岛 (skland/)、资料库、榜单、日历 ...
                                                           +-- 通用插件: nonebot-plugin-orm、user、htmlrender ...
                                                           +-- SQLite (data/) 或 PostgreSQL，无头 Chromium 出图
```

插件都是按 OneBot v11 写的。`plugins/official_bridge` 把官方平台的事件转成 OneBot v11 事件交给插件，
再把插件调用的 OneBot 接口换成平台的接口，插件不用知道自己跑在官方机器人上。
桥接层还能替其他 OneBot v11 程序连官方机器人，我用它接 [nonebot-bison](https://github.com/MountainDash/nonebot-bison)，见 `relay.py`。
桥接层各文件的分工写在 `official_bridge/__init__.py` 开头。

`bot.py` 注册官方适配器、加载桥接层，同时注册 OneBot v11 适配器：插件和桥接层的机器人都按它写，`relay.py` 也用它。
所以 `QQ_BOTS` 必须设置。

插件里和桥接层打交道的地方不多：

- `plugins/quick_buttons.py`：按钮放不下或被平台拒收时，改发调用方给的文字（`fallback`）。
  按钮菜单和带 `recall_text` 的文字菜单的撤回也在这里。
- 少数插件用 `sys.modules` 查找桥接层，从不直接导入它：`skland_away` 问谁还在场，`skland_health` 和 `skland_bind_sign` 封禁成员，
  以及 `endfield_guide` 收集战绩和配装时，一个人绑着几个号只算一次，记在官方机器人认的那个号下。
- `plugins/skl_help/help.html` 里用注释标出只在某种情况下出现的内容，见 [修改帮助图](#修改帮助图)。

## 目录结构

```
bot.py                         入口，按顺序加载插件
requirements.txt               代码直接用到的包，固定版本
requirements-official.txt      官方机器人要的依赖：nonebot-adapter-qq 和客户端驱动
requirements.lock              线上机器人正在用的全部包版本，安装时用 -c 约束
.env.example                   配置示例
docs/                          部署、迁移和开发说明，README 用到的截图
deploy/
  nonebot.service.example      systemd 单元示例
  render_skl_help.py           马上重新生成帮助图（机器人启动时也会按需生成）
  orm_cli.py                   数据库迁移命令行
  restart_when_idle.py         等到没有指令在处理、也没有战绩收集、卫戍榜统计、账号体检或夜间签到在进行时，再重启服务
  restore_health_backup.py     把账号体检删掉的账号、角色和抽卡记录从备份写回数据库（先核对，加 --apply 才写）
plugins/
  official_bridge/             QQ 官方机器人桥接层
  quick_buttons.py             快捷按钮；按钮发不出时的文字；按钮菜单和带 recall_text 的文字菜单的撤回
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
                               和卫戍榜（每天 10:30 统计，结果在 data/arknights_garrison/board.json）；server.py 是全服统计（/卫戍统计）
  skland_gacha_rank/           两款游戏的欧非榜（全部绑定用户一起排名，统计结果缓存在 data/skland_gacha_rank/ 下的 snapshot.json 和 arknights_snapshot.json）
  heybox_import/               从小黑盒导入早期抽卡记录
  weekly_report/               本周任务（/本周任务，发指令时生成）
  game_calendar/               两款游戏的活动日历和活动开启通知
  skland/                      森空岛层：请求、登录、重试和限速（api/、pace.py），接口的回答（schemas/，一个接口一个文件），
                               数据表（model.py、db_handler.py、migrations/），凭证刷新、账号和角色的同步、绑定、签到、
                               抽卡统计（services/，gacha.py 是记录页和欧非榜共用的），角色和签到的指令（commands/），
                               回复里的下一步按钮（next_steps.py），用模板画的图（render.py、templates/）
  skland_health/               账号体检；每晚签到（00:05 一轮签完两款）；backup.py 是删除前的备份（backups/skland-health/ 下只追加的 .jsonl）；
                               inactive.py 是 14 天规则的判断
  skland_away.py               疑似已离开的成员（不在机器人任何群里、也不是好友）：先停掉为他跑的定时任务，周一体检时解绑
  skland_activity/             活跃档：每晚的抽卡同步、竞速和配装按最近玩得多不多决定读不读一个成员（tiers.py 打分定档，
                               status.py 读角色状态，记录在 data/skland_activity/activity.sqlite3）
  skland_sanity/               /理智 查询
  skl_help/                    帮助图：help.html 按配置生成图片（render.py）；分类按钮和 /帮助 分类名 的文字版（guide.py）
  skland_ef_theme/             终末地抽卡记录的指令、排版和模板（/zmd抽卡记录、/zmd抽卡记录更新）
  render_image_cache/          渲染页面里的游戏图片（头像、图标、横幅）存到本地，下次直接读，出图更快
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
  sqlite_foreign_keys/         给 SQLite 打开外键约束，解绑时角色和抽卡记录跟着账号一起删
  log_privacy/                 日志不记聊天内容，只留消息编号、发送者和群号；群里的消息只记指令
  skland_resource_resilience/  明日方舟和终末地的游戏数据、图片：启动时先读本地，联网检查放到启动以后，每天更新
  command_tolerance/           指令进来前统一写法：去掉开头的文字版「@机器人」、「角色2」换成 -r 2；指令自己没接住的错误回一句
  strict_command.py            指令严格匹配的规则
  shared.py                    共用的小工具：原子写 JSON、取当前的 OneBot 机器人、私聊通知超级用户、
                               机器人离开群的判断、群里没开主动发言的拒收判断
local_plugins/                 只在本机用的插件：放进来的包会被 bot.py 自动加载，目录不进仓库（可选）
```

运行时生成、不进仓库的目录：`data/`（数据库和各插件的数据）、`cache/`、`config/`、`backups/`（账号体检的备份）。

## 固定的依赖版本

`requirements.txt` 和 `requirements-official.txt` 列出代码直接用到的每一个包，`requirements.lock` 是线上机器人正在用的完整版本表，
安装时带上 `-c requirements.lock`。大多数包固定版本只是为了和线上一样；下面几个的内部函数被这里的代码换掉或直接用到，
升级前要先看过对应的代码：

| 包 | 哪里用到它的内部 | 版本不对时 |
|---|---|---|
| nonebot-plugin-htmlrender、playwright | `render_image_cache`、`ef_theme` 换掉开页函数，共用浏览器和截图会话 | 启动报错，或者出不了图 |
| nonebot-adapter-qq | `official_bridge` 换掉它连网关、收事件和写日志的函数 | 启动报错，或者收不到消息 |
| nonebot-plugin-uninfo | `official_bridge` 换掉它取头像的函数 | 启动报错，或者绑定二维码中间没有头像 |
| nonebot-plugin-user | `skland/commands/closed.py` 挡住它自带的 `/user`、`/bind` | 它新加的指令会直接回应成员 |
| httpx | `shared.py` 让所有客户端共用一份证书配置 | 日志里一条警告，不换，每次建客户端慢一点。装了 h2 也一样 |
| nonebot2 | `skland_resource_resilience` 用它没有公开的启动完成钩子 | 启动报错 |

Python 也只在 3.12 上跑过：`bot.py` 的垃圾回收阈值是按它调的。

## 修改帮助图

帮助图来自 `plugins/skl_help/help.html`。只在某种情况下出现的内容用注释包起来，生成时按配置保留或去掉：

| 标记 | 保留的条件 |
|---|---|
| `<!--bison-->…<!--/bison-->` | `HELP_BISON=true`。Bison 的指令不属于这个项目，没装 Bison 时不应该出现 |

文中的 `BOT_NAME` 会换成 `.env` 的 `HELP_BOT_NAME`，默认「机器人」。机器人启动时比较这次生成的页面和上次的是否一样，
不一样才重新出图，所以改完重启就行。

只改了 `help.html` 时，可以不重启，用装浏览器的那个用户运行 `.venv/bin/python deploy/render_skl_help.py` 马上生成。
加一个文件路径参数，就只输出到那个文件，不影响机器人在用的图。改了 `.env` 里的设置必须重启：
运行中的机器人按启动时的设置判断，会把脚本按新设置生成的图再盖回去。

`/skl帮助` 的分类按钮和 `/帮助 分类名` 的文字版，都由 `guide.py` 从生成后的页面结构读出来，不另写一份。
分区是 `ef-sec`（`auto`、`warn`、`sec`），标题是其中的 `h3` 和 `small`，指令表的单元格类名是 `cmd`、`fn`、`note`，
说明文字在 `div.colh`、`div.dim`、`div.alias` 里。`div.alias` 里的 `div.legend` 是表格各列的说明，只留在图片里。
改版式时保留这些类名，不然文字版会缺内容。

## 图片清晰度与体积

所有图片都用 WebP 发送，同样清晰时大约是 JPEG 的四成大小。上传速度随时段变化很大，图越大等得越久。
清晰度和体积在这几处调：

- 自己画的页面：`plugins/ef_theme/__init__.py` 的 `PAGE_SCALE` 和 `PAGE_QUALITY`
- `/zmd开盒`、`/mrfz开盒`：`plugins/endfield_roster/page.py`、`plugins/arknights_roster/operators.py` 顶部的常量，共用的说法在 `plugins/open_box.py`
- `/skl角色`、`/zmd抽卡记录`：`plugins/skland/render.py` 的 `QUALITY`

`/skl角色` 的图按 Akrobat 和 Bender 两种字体排，这两种字体不随仓库分发。把 `Akrobat-Bold.otf` 和 `Bender.otf` 放进
`plugins/skland/templates/` 就会用上，没有时用自带的 Barlow Condensed。

## 测试

这个仓库不带测试，也没有 CI，没有任何自动检查。

改了代码要自己验证：先在测试群里把改动涉及的指令真的发一遍。

[返回首页](../README.md)
