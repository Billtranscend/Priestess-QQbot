# 运行和维护

机器人跑起来以后的事：怎么更新，每天自动做什么，存了什么、怎么备份。

- [更新与重启](#更新与重启)
- [从旧版本更新](#从旧版本更新)
- [定时任务](#定时任务)
- [活跃档](#活跃档)
- [账号体检](#账号体检)
- [数据与隐私](#数据与隐私)
- [备份](#备份)
- [常见问题](#常见问题)

## 更新与重启

更新代码的步骤（服务还叫 `nonebot` 的，先 [给它换名字](#先给服务换名字)）：

```bash
cd /opt/priestess-qqbot
sudo systemctl stop priestess
cp -a data ~/data-$(date +%F-%H%M)   # 先备份：数据库也在里面；用 PostgreSQL 的见下面
git pull
.venv/bin/pip install -r requirements.txt -c requirements.lock
.venv/bin/python deploy/orm_cli.py upgrade
sudo systemctl start priestess
```

用 PostgreSQL 的，再备份一份数据库：`sudo -u postgres pg_dump priestess > ~/db-$(date +%F-%H%M).sql`。旧的几份用不着了就删掉。

自己改过仓库里的文件（比如 `help.html`）时，`git pull` 可能会停下来。先 `git stash` 收起改动，更新完再 `git stash pop` 放回来。

`requirements.lock` 跟着线上机器人更新，安装时一直带着 `-c requirements.lock`，不要单独升级其中的包。
锁定文件里 `playwright` 的版本变了的话，把系统库和浏览器再装一次，见 [部署](deploy-official.md#部署步骤) 第 3 步。

`git pull` 不会改你复制到 `/etc/systemd/system/` 的那份服务文件。更新以后和 `deploy/priestess.service.example` 对一下，
里面有、你那份没有的就抄过去，再运行 `sudo systemctl daemon-reload`。比如 `WatchdogSec=180`：机器人卡死 3 分钟，systemd 就把它重启。

只改了插件代码时（`git pull` 列出的文件里没有 `requirements` 开头的，也没有 `migrations/` 里的），不用先停机器人：
`git pull` 之后用 `.venv/bin/python deploy/restart_when_idle.py 1800` 重启。它会避开定时任务的时段，等到没有指令在处理时才重启，免得打断群友。
23:29 到 0:50 多半等不到，别挑这段时间。后面的数字是最多等多少秒，不写是 180，等不到就不重启。
这个脚本只认 `priestess.service` 这个服务名，还要当前用户能免密码执行 `sudo`。
不能免密码的，或者只是改了 `.env`，直接 `sudo systemctl restart priestess`，正在处理的指令会断掉。

自己改代码的，先看 [开发说明](development.md)。

## 从旧版本更新

第一次部署的跳过这一节。先看完下面两段再动手：自己写的插件要先移走，`.env` 里数据库的设置要先改好。

### 先给服务换名字

服务以前叫 `nonebot`，现在叫 `priestess`，说明里的指令和重启脚本都用新名字。没换过的先换一次，里面的设置不用动：

```bash
sudo systemctl disable --now nonebot
sudo mv /etc/systemd/system/nonebot.service /etc/systemd/system/priestess.service
sudo systemctl daemon-reload
sudo systemctl enable --now priestess
```

换名字之前的日志还是用 `journalctl -u nonebot` 看。

### 先经过 `with-numbers` 那一版

更早的版本给每个人、每个群记一个号码：QQ 号、群号，或者自己编的，人从 90 亿起，群从 80 亿起。现在只认平台的 OpenID。
把号码换成 OpenID 的是 `with-numbers` 标签那一版，它启动的时候换。之后的版本不认号码了，升级数据库时把剩下的号码删掉，删掉就回不来。
所以从更早的版本更新，要先在 `with-numbers` 上启动一次：

```bash
cd /opt/priestess-qqbot
sudo systemctl stop priestess
cp -a data ~/data-$(date +%F-%H%M)                  # 整个 data 先拷一份；用 PostgreSQL 的，再用 pg_dump 导出数据库
git pull
git checkout with-numbers
.venv/bin/pip install -r requirements.txt -c requirements.lock
.venv/bin/python deploy/orm_cli.py upgrade
.venv/bin/python bot.py                             # 日志里出现 Application startup complete. 以后按 Ctrl+C 停掉
git checkout -
.venv/bin/pip install -r requirements.txt -c requirements.lock
.venv/bin/python deploy/orm_cli.py upgrade
sudo systemctl start priestess
```

不知道自己是哪一版的，照 [更新与重启](#更新与重启) 直接更新也行。要是跳过了 `with-numbers`，`deploy/orm_cli.py upgrade` 会停下来，
说还有什么没换、接下来怎么做，数据库和文件都不会动。

- `SUPERUSERS` 里写着号码的，换成 OpenID，不然管理指令没有反应，启动时日志里有一行 `SUPERUSERS: … entries are no OpenID`。
  自己的 OpenID 在 `data/official_bridge/idmap.sqlite3` 的 `users` 表里按昵称查，或者照 [部署步骤](deploy-official.md#部署步骤) 第 6 步，从日志里看。
- 封禁名单、谁退出了榜单、竞速成绩，`with-numbers` 都会换好，不用自己改。换上最新版后第一次启动，日志里有几行 `Last numbers: …`，
  说各份名单里去掉了几个谁也不认得的号码。只有这一次。
- `deploy/orm_cli.py upgrade` 停下来，说「… 个绑着账号的成员没有 openid」，而 `with-numbers` 已经启动过了：这些人绑定以后一直没有和官方机器人说过话，
  没有办法知道他们是谁，他们自己来也看不到这些账号，要重新扫码绑定。确定不要了，就把这些账号连同角色和抽卡记录删掉，再升级一次：

  ```bash
  sqlite3 data/nonebot_plugin_orm/db.sqlite3 "PRAGMA foreign_keys = ON; DELETE FROM skland_user WHERE owner_id NOT IN (SELECT bind_id FROM nonebot_plugin_user_bind WHERE platform = 'qq');"
  ```

  没有 `sqlite3` 命令的先 `sudo apt install -y sqlite3`。用 PostgreSQL 的，换成 `sudo -u postgres psql priestess -c "DELETE FROM …"`，引号里从 `DELETE` 开始，后面一样。

### 从用 NoneBot 的版本过来

更新之前 `requirements.txt` 里写着 `nonebot2` 的，以前就是跑在 NoneBot 上，现在的版本不用它了。绑定、角色和抽卡记录都留在原来的数据库里。

- 群友用起来没有区别，指令都一样。接着 nonebot-bison 的例外：现在的版本接不了它。还要用它，就停在 `with-bison` 标签那一版：
  `git pull` 换成 `git fetch --tags && git checkout with-bison`，其余照那一版的说明做。
- 以前插件建的表照样能认，`deploy/orm_cli.py upgrade` 会接上。命令要是停下来，说数据库的版本太旧，照它写的先升级一次，里面的数据不会动。
- 以后要退回去，就用更新前拷的那一份：停下机器人，`git checkout with-nonebot`，照那一版的部署说明装依赖，
  把那份 `data/` 放回去，用 PostgreSQL 的连数据库一起，再启动。`SUPERUSERS` 要改回号码，那一版只认号码。
- 名字像旧插件的文件夹还在用，不要删：`data/nonebot_plugin_orm/` 是数据库，`data/nonebot_plugin_skland/`、`cache/nonebot_plugin_skland/` 里是游戏数据、图片和签到结果，
  `cache/render_image_cache/` 里是图片，`data/official_bridge/` 里是见过的人和群、封禁名单。
- 浏览器不用重装：`data/browsers` 里没有时，会去 `data/nonebot_plugin_htmlrender` 和 `~/.cache/ms-playwright` 找。
- `.env` 里只有 [配置](deploy-official.md#配置) 那张表里的项有用，别的都可以删掉。`QQ_BOTS` 里只要 `id` 和 `secret`，`intent` 里除了 `group_members` 都不用写了。
  数据库只看 `SQLALCHEMY_DATABASE_URL` 和 `SQLALCHEMY_ENGINE_OPTIONS`。写过 `SQLALCHEMY_BINDS`、`SQLALCHEMY_ENGINE_OPTIONS__POOL_SIZE` 这类的，
  要改成这两项，不然打开的是另一个库。用 `LOCALSTORE_DATA_DIR` 把数据放在别处的，把那里面的东西都搬进 `data/`，现在只认这个文件夹。
  启动时日志里会点名说哪几项没有用。
- `NICKNAME` 里的名字，前面带 @ 才算叫机器人，比如 `@小祭司 /skl角色`。只写名字、不带 @ 的不再认。
- 照 NoneBot 写的自己的插件（`local_plugins/`）不能再用，要改成 [现在的写法](development.md#架构)，更新之前先把它们移走，它们建过的表留在数据库里不碍事。不想改的，停在 `with-nonebot` 标签那一版：
  `git pull` 换成 `git fetch --tags && git checkout with-nonebot`，其余照那一版的说明做。那一版不再更新。
- 用不着的旧包留着不影响运行，只有 `h2` 要卸掉，不然每次启动都有一条警告，建网络连接也慢一点：`.venv/bin/pip uninstall h2 hpack hyperframe`。
  想清干净的话，停下机器人，删掉 `.venv`，照 [部署](deploy-official.md#部署步骤) 第 3 步重新建一个最省事。

从 NapCat 版过来的，要先用 `migration-final` 标签那一版认人，再照上面经过 `with-numbers`，见 [从 NapCat 版迁移](migrate-to-official.md)。

## 定时任务

时间都是北京时间。

**每天**

| 时间 | 做什么 | 代码在哪 |
|---|---|---|
| 00:00 | 两款游戏自动签到（零点过半分钟开始） | `skland/nightly` |
| 00:05 | 两款游戏的抽卡记录自动同步，签到没完就等它 | `skland_auto_gacha`、`skland_ark_gacha` |
| 00:09 | 封禁名单上的人还绑着什么的，删掉 | `bans` |
| 00:10 | 收集高难关卡战绩和成员的配装，更新竞速榜和终末地资料卡上的统计；跟在抽卡同步后面 5 分钟 | `endfield_guide` |
| 00:30 | 两款游戏的欧非榜全员重算 | `skland_gacha_rank` |
| 02:10 | 汇总已绑定账号的明日方舟练度，干员资料卡用它 | `arknights_wiki` |
| 04:00 | [账号体检](#账号体检)：细查当晚没签上的账号，失效的解绑 | `skland_health` |
| 04:40 | 补齐缺少的明日方舟技能图标、干员头像和半身立绘 | `skland_resource_resilience` |
| 04:45 | 删掉已解绑的角色留下的小黑盒数据 | `heybox_import` |
| 06:10、18:10 | 续期小黑盒登录，用 `/小黑盒登录` 登录过才运行 | `heybox_import` |
| 09:00 | 更新明日方舟的数据和终末地卡池表 | `skland_resource_resilience`、`skland_ef_pools` |
| 10:30 | 卫戍榜统计 | `arknights_garrison` |
| 23:30 | 签到前先把各账号的森空岛 token 刷新好 | `skland/nightly`、`skland_exits` |
| 23:50 | 查一遍各群的群名，清掉已解散的群 | `group_check` |

**隔一阵查一次**

| 间隔 | 做什么 | 代码在哪 |
|---|---|---|
| 1 分钟 | 两款游戏有没有活动开启，有就往各群发通知图，不 @全体成员，半夜开启的也准点发 | `game_calendar` |
| 1 分钟 | 明日方舟的游戏内公告列表，有新的、改过的才读正文 | `game_calendar` |
| 10 分钟 | AKEData 的数据版本，有新版本马上重建资料库；新增了干员或武器时通知各群，不分时段 | `endfield_wiki` |
| 10 分钟 | 资料库重建后刷新终末地卡池表，补取缺少的卡池横幅 | `skland_ef_pools` |
| 30 分钟 | 活动日历的其余数据：终末地的游戏内公告，明日方舟的游戏数据版本 | `game_calendar` |
| 1 小时 | PRTS 的明日方舟数据版本，有新版本就重建干员资料 | `arknights_wiki` |
| 6 小时 | 预先下载明日方舟干员的头像 | `skland_ark_assets` |

推送只发到群主打开了「机器人主动在群聊内发言」的群。

几点说明：

- **停机错过的**：签到、抽卡同步、查群名和更新游戏数据，启动后会补做。战绩收集、欧非榜和卫戍榜的统计、账号体检这些等下一次；
  从来没有过数据的，启动后几分钟内先收集一次。
- **限速和出口 IP**：森空岛的防火墙会数每个 IP 每分钟发来多少请求，超了就拦 3 分钟，所以每晚的任务都按每分钟的请求数限速。
  出口 IP 就是服务器连外网用的 IP，一般只有一个。有几个的，把额外那几个的本机地址写进 `data/skland_health/exits.json`，
  例如 `["10.0.0.12"]`，连默认的在内最多 3 个。token 刷新、签到、抽卡同步、战绩收集、账号体检和卫戍榜统计会按账号分到各个出口，
  出口多一个，总速度多一份。连不上的出口当晚自动跳过；被拦住的那几分钟，它的请求自动改走别的出口。
  成员的指令不排队，任务会自动给它们让位。每刻钟日志里有一行 `Skland exits: busiest minute`，写着每个出口最忙的一分钟发了多少次。
- **签到**：一轮签完两款，每个出口同时签 20 个账号。被拦时自动放慢，没签上的最后重签一遍。
  token 是森空岛的临时登录凭证，实测都在每小时的第 20 分钟一起失效，所以 23:30 先刷新好，零点那一轮就只剩签到本身。
- **抽卡同步**：终末地每次只拉新记录，每人每 30 天完整核对一次。新绑定的账号马上排进队列。
- **卫戍榜统计**：读每个成员的每个明日方舟角色，奖杯最多的角色上榜，没打过的不上榜。网络出错没读到的，全部读完后隔 30 秒再读一遍，
  还没读到才沿用上一次的数字。读到的对局存下来给 `/卫` 统计。

## 活跃档

活跃档是按最近玩得多不多给每个人分的档，决定每晚要不要更新他的抽卡记录和战绩（`skland_activity`）。每人每款游戏按下面三项打分，每项 1 分：

- 最近 7 天里至少 3 天，最后在线时理智不到一半；
- 最近 14 天里至少 3 天发过这款游戏的指令（两款通用的指令不算）；
- 这款游戏 3 天内开了新卡池；终末地还看 2 天内新开的战争回响、影拓丰碑轮次。

分数怎么用：

- 2 分以上每晚更新，1 分隔一晚，0 分每 7 晚一次。上次更新之后没上过线的先跳过，但每人至少 30 天更新一次。
- 刚绑定的、自己发指令更新的，照样马上更新。
- 在线状态的记录还不满 7 天的，还有这一晚读不到在线状态的，也照样更新。
- 一晚里读不到在线状态的角色超过 20 个或十分之一（取大的），这一晚这款游戏剩下的人就都更新，不再跳过。

## 账号体检

每天 04:00 自动做。夜里的签到已经把每个账号过了一遍，所有角色都签上的，登录和角色就都是好的，不用再查。
所以每天只细查没签上的；另外每个账号一周轮到一次，更新角色、看下面的 14 天规则。
超级用户发 `/森空岛体检` 可以随时把全部账号看一遍。按下面几条处理：

| 情况 | 怎么处理 | 备份 |
|---|---|---|
| 登录已失效 | 解绑。还绑着别的森空岛账号的，过期那个先留 5 天，这几天签到、更新角色和用到它的指令会叫他重新扫码。要森空岛明确答复过期才算；只回了说不清的错误的，满 5 天都这样才算。只说限流、繁忙的，第二天再查 | 有 |
| 森空岛标着已删除或已封禁的角色 | 连同抽卡记录清除。账号下一个有效的明日方舟、终末地角色都不剩的，整个账号清除 | 没有 |
| 不在森空岛绑定列表里、签到状态查询又被拒的角色 | 满 5 天都这样才删，中间好过一次就从头算；账号的角色都这样，就解绑整个账号。只是列表里没有、签到状态还查得到的，照样保留：森空岛有时返回的列表不全 | 有 |
| 本人不在机器人任何群里，也不是机器人好友 | 一发现就停掉为他跑的定时任务，满 7 天还是这样就解绑。在那之前他发言、进群或加好友，任务就恢复。超级用户不受影响 | 有 |
| 账号下每个明日方舟、终末地角色都超过 14 天没登录游戏 | 连同全部抽卡记录清除 | 没有 |

- 在不在群是推断的，见部署页的 [平台的限制](deploy-official.md#平台的限制)。只在私聊里用过机器人、后来又删了好友的人，
  即使还在某个群里也会被当成离开，重新绑定就能再用。哪次查不清，或者像是走了的人超过 30 个、也超过绑定人数的 5%，
  这次谁都不按这一条解绑，加了 `不限` 也一样。
- 14 天规则看的是游戏里的最后登录时间，用机器人、自动签到都不算；最近 14 天有官方抽卡记录的算登录过。
  读不到登录时间的不清，超级用户名下的账号也不清。
- 每种原因一次最多删 10 个或绑定总数的 1%，取大的，多出来的留到下次。确认没问题，发 `/森空岛体检 清理 不限` 放行。
  14 天规则不留备份，所以更小心：超过上限时一个都不清，要发 `/森空岛体检 清理 不限` 才放行；登录时间问不清的太多时也一个都不清，加了 `不限` 也不放行。
- 结果平时只写日志。超过上限先留着的、有账号报错跳过的、没查清谁走了的、备份核对不上的，才会私聊超级用户；
  他自己的账号过期被解绑了也会说。
- 被解绑的人不会收到通知。登录过期解绑的，14 天内再发指令，机器人会说登录过期了、重新扫码抽卡记录会补回来。

要留备份的，每删一个都先把删掉的行追加进备份，留 14 天。这 14 天里重新扫码绑定，抽卡记录会自动补回来，
一份备份只补一次；要连绑定一起恢复，见 [备份](#备份)。

## 数据与隐私

**存了什么**

| 在哪 | 是什么 |
|---|---|
| 数据库（SQLite 的在 `data/nonebot_plugin_orm/`） | 森空岛登录凭证、角色、抽卡记录，每个成员的 OpenID 和成员编号 |
| `.env.prod` | 机器人的 AppSecret |
| `data/official_bridge/idmap.sqlite3` | 见过的人和群：OpenID、昵称、群名、群名片、是不是好友、最后一次发言和退群的时间。机器人离开一个群，这个群的部分就删掉 |
| `data/endfield_guide/` | 高难关卡的最佳通关和阵容，配装和持有的干员，按成员编号记 |
| `data/arknights_garrison/board.json` | 卫戍榜，有上榜者游戏里的名字 |
| `data/arknights_garrison/history.sqlite3` | 卫戍协议的对局：策略、盟约层数、Boss、时长。不存阵容和名字，角色只记哈希。换赛季也留着，角色解绑后，下一次 10:30 统计完就删；账号体检解绑的，和它的备份一起留 14 天 |
| `data/arknights_wiki/members.sqlite3` | 干员的练度，资料卡上的练度统计用，留 14 天，不存名字 |
| `data/skland_activity/activity.sqlite3` | 活跃档用的：角色上次在线的时间、每天的理智、成员哪天发过哪款游戏的指令。理智和指令只留 14 天，不存凭证、昵称和游戏 ID |
| `data/skland_gacha_rank/` | 欧非榜用的：每个人的平均抽数和 UP 数，按成员编号记 |
| 上面几个文件夹里的 `optout.json`、`arknights_optout.json` | 谁不参加哪张榜，按成员编号记 |
| `data/skland_auto_gacha/` | 每个人上次同步抽卡记录的时间、成没成、新增了几条，按成员编号记 |
| `data/official_bridge/blocked.json`、`data/shared/blocked_skland.json` | 封禁名单：OpenID，森空岛账号 |
| `data/heybox_import/` | 导入时从小黑盒「抽卡分析」读到的数据，有小黑盒 ID 和游戏 UID，以后有新的官方记录时要拿它核对；`login/` 里是专用小黑盒账号的登录状态 |
| `cache/nonebot_plugin_skland/` 里的两个签到结果 | 上一轮签到每个角色的昵称、UID 和结果 |
| `backups/skland-health/` | 账号体检删除前的备份，留 14 天。里面有登录凭证 |

这些都已经在 `.gitignore` 里排除，不要提交或公开，目录权限保持只有自己能读。

**别人能看到什么**

- 角色卡、抽卡记录、肉鸽和卫戍战绩，群友可以 @ 着看。角色卡和抽卡记录上有完整的游戏 UID。
- 竞速榜只列本群的人。同群的人能看到你每关最快的用时、日期和阵容，包括干员的等级和潜能。发 `/攻略统计 退出` 就不上榜。
- 欧非榜和卫戍榜不分群，其他群的人会看到上榜者游戏里的角色名，群名片只在本群显示。都可以发指令退出，见 [榜单和统计怎么算](commands.md#榜单和统计怎么算)。
- 配装、组队和练度统计只出汇总，不出现任何人。
- 小黑盒导入只在本人发出指令时，读他小黑盒的「抽卡分析」页面。
- 机器人日志不记聊天内容，也不记是谁发的，只记用了哪条指令、花了几秒。例外是 `SUPERUSERS` 空着的时候，
  私聊它的人的 OpenID 会写进日志，所以部署好就填上。
- 日志由 systemd 收着。想只留一段时间，在 `/etc/systemd/journald.conf` 的 `[Journal]` 下面写一行 `MaxRetentionSec=30day`，
  再运行 `sudo systemctl restart systemd-journald`，整台机器的日志都按它。

**怎么删**

- 本人发 `/skl解绑`，凭证、角色和抽卡记录马上删掉，不留备份。
- 榜单和统计里的，欧非榜和卫戍榜马上不显示，其余的到第二天上午全部清掉。小黑盒的数据第二天凌晨删。
- 只剩成员编号、OpenID、昵称、「不参加哪张榜」的名单和上次同步抽卡记录的时间会留着。哪天发过哪款游戏的指令，满 14 天才删。
- 解绑不等于离开机器人：还在同一个群里说话，昵称和最后发言的时间照样记。

## 备份

数据库和 `data/` 要用同一次的备份：谁的成绩、谁退出了榜单，`data/` 里按成员编号记，编号在数据库里。
恢复的是更早版本的备份，启动之前先运行一次 `.venv/bin/python deploy/orm_cli.py upgrade`，它要是停下来，照它写的做。
只恢复数据库的话，启动之前把成员编号往后挪，不然新来的人会分到别人用过的编号，连同他的成绩：

```bash
# SQLite。没有 sqlite3 这个命令的，先 sudo apt install -y sqlite3
sqlite3 data/nonebot_plugin_orm/db.sqlite3 "INSERT INTO nonebot_plugin_user_user (id, name, created_at) SELECT max(id) + 10000, '-', current_timestamp FROM nonebot_plugin_user_user"
# PostgreSQL
sudo -u postgres psql -d priestess -c "SELECT setval(pg_get_serial_sequence('nonebot_plugin_user_user', 'id'), max(id) + 10000) FROM nonebot_plugin_user_user"
```

仓库里没有自动备份，要自己安排。先停下机器人再拷，或者用数据库自己的备份命令：SQLite 的文件在运行中直接拷可能不完整。
放回 SQLite 的文件时也先停下机器人，旁边有同名的 `-wal`、`-shm` 就先删掉，不然打开会出错。

最省事的是把 `.env`、`.env.prod` 和整个 `data/` 拷走，`data/browsers` 不用拷。用 PostgreSQL 的，数据库另外导出。
自己写过插件的，`local_plugins/` 也要拷，它不在仓库里。
只想拷要紧的，是这些：

- 数据库、`.env` 和 `.env.prod`；
- `data/official_bridge/`：谁叫什么、在哪个群，封禁了谁；
- `data/shared/`：封禁的森空岛账号；
- `data/arknights_garrison/`：卫戍协议的对局，谁退出了卫戍榜；
- `data/endfield_guide/`、`data/skland_gacha_rank/`：竞速榜的成绩，谁退出了竞速榜和欧非榜。丢了的话，退出过的人会重新上榜，森空岛不再给的旧成绩也回不来；
- `data/heybox_import/`：小黑盒的数据和登录；
- 自己写的 `data/skland_health/exits.json` 和 `~/.config/heybox/login`。

别的丢了会重新下载，或者重新算：`data/skland_activity/` 丢了，之后 7 天每人每晚都更新。

账号体检的备份是 `backups/skland-health/<UTC 时间>.jsonl`，一行是一次删除，含账号、角色和抽卡记录。目录权限 700，文件 600。运行中途出错也不会丢。
要把它写回数据库，先停掉机器人，然后（用 PostgreSQL 的，第二个参数换成 `SQLALCHEMY_DATABASE_URL` 的值）：

```bash
# 只核对、报数，什么都不写
.venv/bin/python deploy/restore_health_backup.py backups/skland-health/<备份文件>.jsonl data/nonebot_plugin_orm/db.sqlite3
# 写回；有任何冲突就一行都不写
.venv/bin/python deploy/restore_health_backup.py backups/skland-health/<备份文件>.jsonl data/nonebot_plugin_orm/db.sqlite3 --apply
```

加 `--apply` 之前，先看列出的成员该不该回来：之后自己解绑过的人，也会连同凭证被写回。写回后再启动机器人，启动时会给这些成员补上默认角色。

## 常见问题

**图都发不出来，日志里有 `Render browser not started`。** 出图用的浏览器没装好。
照 [部署](deploy-official.md#部署步骤) 第 3 步的最后两条命令再装一次，装在 `data/browsers` 里。

**群里发指令没有反应、收不到推送、管理指令没反应。** 见部署页的 [常见问题](deploy-official.md#常见问题)。

**出图很慢。** 一张图通常要 5 到 20 秒，别重复发同一条指令。
清晰度和体积在哪里调，见 [开发说明](development.md#图片清晰度与体积)。

**升级了某个依赖之后起不来。** 按 `requirements.txt` 加 `-c requirements.lock` 装，不要单独升级。
有几个包的内部函数被这里的代码换掉了，版本不对会起不来，或者悄悄失效，见 [开发说明](development.md#固定的依赖版本)。

**图里的中文显示成方块。** 装上 `fonts-wqy-zenhei`，然后重启。

**刚部署好，`/mrfz开盒` 里有些技能图标是空的，养成统计里画的是头像。** 图片有五千多张，每天凌晨和每次启动时各下载一批，要十来天才齐；半身立绘最后下载，没有的先用头像。

**活动、卡池或下期轮换没有显示。** 终末地的来自 AKEData 和游戏内的公告，明日方舟的来自游戏内的公告和 ArknightsGameResource，卡池的 UP 有一部分来自 PRTS Wiki。
游戏更新后这些数据可能晚一阵才有，以游戏里的公告为准。

[返回首页](../README.md)
