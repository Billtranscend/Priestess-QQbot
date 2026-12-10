# 从 NapCat 版迁移

从 NapCat 版换到官方机器人、把原来的绑定带过来，要用 [`migration-final`](https://github.com/Billtranscend/Priestess-QQbot/tree/migration-final) 标签那一版。
两个机器人并行一段时间自动认人、成员私聊扫码认回原来的绑定、没认出的绑定先保留一段时间，这些代码和完整说明都在那一版里，
见那一版的 [从 NapCat 版迁移](https://github.com/Billtranscend/Priestess-QQbot/blob/migration-final/docs/migrate-to-official.md)。

之后的版本去掉了这些：

- 两个机器人并行用的全部代码和设置（`plugins/official_bridge/coexist/`、`OFFICIAL_BRIDGE_PRIMARY` 等几项、帮助图上给老用户的提示），机器人只按官方机器人一种方式运行；
- 不再为官方机器人没认出的成员（通过 NapCat 按 QQ 号绑定、之后一直没出现的）保留绑定，这些绑定会被解除，连同角色和抽卡记录删除；
- 扫到别人名下的森空岛账号，一律回复已绑定在别的 QQ 上，不再认领。

还在迁移中的，先在 `migration-final` 上把成员认完，再更新到最新版。第一次部署的，看 [部署](deploy-official.md)。
