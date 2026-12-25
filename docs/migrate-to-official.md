# 从 NapCat 版迁移

从 NapCat 版换到官方机器人、把原来的绑定带过来，要用 [`migration-final`](https://github.com/Billtranscend/Priestess-QQbot/tree/migration-final) 标签那一版。
两个机器人并行一段时间自动认人、成员私聊扫码认回原来的绑定、没认出的绑定先保留一段时间，这些代码和完整说明都在那一版里，
见那一版的 [从 NapCat 版迁移](https://github.com/Billtranscend/Priestess-QQbot/blob/migration-final/docs/migrate-to-official.md)。
里面 `git clone` 那一行要加上 `--branch migration-final`，不加取到的是最新版，没有这些代码。

之后的版本和那一版不一样的地方：

- 两个机器人并行用的代码和设置（`plugins/official_bridge/coexist/`、`OFFICIAL_BRIDGE_PRIMARY` 等几项、帮助图上给老用户的提示）都去掉了，只按官方机器人一种方式运行；
- 官方机器人一直没认出的成员（通过 NapCat 按 QQ 号绑定、之后没再出现过的），最新版没有办法知道他们是谁。
  有这样的人，升级数据库时会停下来说有几个，怎么办见 [从旧版本更新](operation.md#从旧版本更新)；
- 扫到别人名下的森空岛账号，一律回复已绑定在别的 QQ 上，不能再认领。

还在迁移中的，先在 `migration-final` 上把成员认完，再照 [从旧版本更新](operation.md#从旧版本更新) 更新到最新版：
要先在 `with-numbers` 那一版上启动一次，`git pull` 那一行换成 `git switch main && git pull`。第一次部署的，看 [部署](deploy-official.md)。
