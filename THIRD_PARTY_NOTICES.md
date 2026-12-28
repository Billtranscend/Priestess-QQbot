# Third-Party Notices

This repository contains material derived from, or distributed together with, the following
third-party works. Each remains under its own license.

Software that is installed or downloaded at deployment time and is not contained in this repository
(the Python packages from PyPI listed in `requirements.txt`, and the headless Chromium installed by
Playwright) is not covered here; each comes with its own license. The acknowledgements table in `README.md` lists the main ones.

## nonebot-plugin-skland

- Source: https://github.com/FrostN0v0/nonebot-plugin-skland
- Used in:
  - `plugins/skland/`: the requests (`api/`), the errors (`errors.py`), the data tables and their queries
    (`model.py`, `db_handler.py`, `migrations/`), the response models (`schemas/`), accounts, binding,
    sign-in and gacha statistics (`services/`), the commands (`commands/`), the choice of a role and its
    replies (`replies.py`), and the template of the role list with its styles and pictures (`templates/`)
    are adapted from the modules of the same purpose in nonebot-plugin-skland 0.7.4. Pacing, retries,
    checks before a role is deleted and most of the reply texts are this project's own.
  - `plugins/skland_bind_sign/` (`commands.py`, `qrcode_card.py`): adapted from `commands/bind.py` and
    `utils/qrcode.py`.
  - `plugins/ark_tables.py`, `plugins/skland_pools.py` (operator catalog, pool tables) and
    `plugins/skland_resource_resilience/` (their updates, skill icons and operator avatars): adapted
    from `data_source.py`, `download.py` and `schemas/arknights/game_data.py`.
  - `plugins/arknights_garrison/` (`view.py`: what the stronghold pages show; the bond count in
    `season.py`): adapted from `schemas/arknights/garrison.py`.
  - `plugins/arknights_roster/` (`query.py`, `roster.py`: operator filters and the operator list):
    adapted from `schemas/arknights/operator_query.py` and `schemas/arknights/operators.py`.
  - Smaller pieces: names and paths of pictures in `plugins/arknights_roster/tiles.py` and
    `plugins/skland_ark_assets/`, from `filters.py`; the query for default roles in
    `plugins/skland_roles.py`, from `account.py`.
  - `plugins/skland_ef_theme/`: the templates (`ef_gacha.html.jinja2`, `ef_gacha_macros.html.jinja2`)
    started as restyled versions of the templates of the same names in nonebot-plugin-skland 0.7.1; the
    data they are given and the layout are this project's own. Parts of `gacha.py` are adapted from its
    `ef_gacha_history_handler`.
  - The pictures in the `icons/` folders of the plugins (except `plugins/endfield_roster/icons/profession/`, which
    comes from AKEData, and `control.png`, `power.png`, `hire.png` and `training.png` in
    `plugins/arknights_roster/icons/ark_card/building/`, which come from PRTS Wiki) and in `plugins/skland/templates/` come from its `resources/images/`;
    those of the roguelike pages were converted to WebP. They show content of Arknights and Arknights: Endfield and
    belong to Hypergryph; see "Game data and assets" below.
- License: MIT

```
MIT License

Copyright (c) 2025 FrostN0v0

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## nonebot-plugin-user

- Source: https://github.com/he0119/nonebot-plugin-user
- Used in: `plugins/members/`: the two tables (`model.py`, `migrations/fc352174a592_tables.py`) are adapted
  from its `models.py` and its migrations, so that a database made with it is used as it is; creating a
  member (`__init__.py`) follows its `utils.py`.
- License: MIT, Copyright (c) 2023 hemengyang. The license text is the one printed above for
  nonebot-plugin-skland, with this copyright line.

## AKEDatabase (the AKEData website)

- Source: https://github.com/NagiYume/AKEDatabase
- Author: NagiYume (渚汐奏梦), who agreed to this use.
- Used in: `plugins/endfield_wiki/data.py`. How skill values, potentials and base skills are filled in and
  worded, and how the bonuses of enemies are added up, is ported to Python from its JavaScript
  (`character.js`, `ake-stats.js`, `ake-enemy-renderer.js` and `dungeon-stage.js` in `apps/web/src/runtime/`).
  The order in which the edges of the potential star light up in `plugins/endfield_roster/page.py` follows its
  `BusinesscardPreview.vue`.
- License: GNU Affero General Public License v3.0 according to its README, which is also the license of this
  repository (see `LICENSE`). The `LICENSE` file in its repository holds the GNU General Public License v3.0.

## Nicknames of the operators

`plugins/arknights_wiki/aliases.json` was compiled, with changes, mostly from PRTS Wiki (https://prts.wiki/,
CC BY-NC-SA 4.0: the redirects to the operator pages and the operator list), and from

- the nickname table of nonebot_plugin_arktools (https://github.com/NumberSir/nonebot_plugin_arktools, MIT,
  Copyright (c) 2022 Number_Sir; the license text is the one printed above for nonebot-plugin-skland, with this
  copyright line),
- the page 趣味知识 of the Arknights wiki on BWIKI (https://wiki.biligame.com/arknights/趣味知识; its copyright page
  names CC BY-SA 4.0 and asks for non-commercial use),
- Moegirlpedia (内容来源于“萌娘百科”: https://zh.moegirl.org.cn/明日方舟/梗 and the pages of the operators,
  CC BY-NC-SA 4.0),
- posts of players on Bilibili (https://www.bilibili.com/read/cv24332099), TapTap
  (https://www.taptap.cn/moment/443531803379106759, https://www.taptap.cn/moment/464732177255366709) and
  Tieba (https://tieba.baidu.com/p/9009935645).

`plugins/endfield_wiki/aliases.json`: some of the nicknames of the Endfield operators come from the pages of the
operators on Moegirlpedia (内容来源于“萌娘百科”, for example https://zh.moegirl.org.cn/庄方宜, CC BY-NC-SA 4.0).

The program only reads these two files and also runs with an empty table (`{}`) in their place. They are not covered
by the license of this repository. Use them under CC BY-NC-SA 4.0
(https://creativecommons.org/licenses/by-nc-sa/4.0/).

## Barlow Condensed

- Source: https://github.com/jpt/barlow
- Used in: `plugins/ef_theme/fonts/` (`BarlowCondensed-Medium.ttf`, `BarlowCondensed-SemiBold.ttf`,
  `BarlowCondensed-Bold.ttf`): the files of Google Fonts
  (https://github.com/google/fonts/tree/main/ofl/barlowcondensed), unmodified.
- License: SIL Open Font License 1.1. The full license text is included as
  `plugins/ef_theme/fonts/OFL.txt`.

## Oswald

- Source: https://github.com/googlefonts/OswaldFont
- Used in: `plugins/ark_theme/fonts/Oswald.ttf`: the file `Oswald[wght].ttf` of Google Fonts
  (https://github.com/google/fonts/tree/main/ofl/oswald), unmodified.
- License: SIL Open Font License 1.1. The full license text is included as `plugins/ark_theme/fonts/OFL.txt`.

## Noto Sans SC

- Source: https://github.com/notofonts/noto-cjk
- Used in: `plugins/ark_theme/__init__.py` names the installed font for the Arknights pictures. The font files are not
  part of this repository.
- License: SIL Open Font License 1.1.

## HarmonyOS Sans

- Source: Huawei Device Co., Ltd., https://developer.huawei.com/consumer/cn/design/resource/
- Used in: `plugins/ef_theme/__init__.py` names the installed font HarmonyOS Sans SC for the Endfield pictures. The font
  files are not part of this repository; without them the pictures use WenQuanYi Zen Hei and Barlow Condensed.
- License: HarmonyOS Sans Fonts License Agreement, Copyright 2021 Huawei Device Co., Ltd.

## Game data and assets

The game data the bot shows is fetched at runtime and is not stored in this repository:

- Arknights: Endfield: operators, weapons, gear, stages, enemies and activities with their pictures, and the gacha
  pools, from AKEData (https://www.akedata.wiki/), which offers them for study, exchange and research only. The times of
  activities and pools are also read from the bulletins of the game. The banners of the pools come from the pool pages
  of the game.
- Arknights: tables, skill icons, avatars and boss pictures from yuanyan3060/ArknightsGameResource
  (https://github.com/yuanyan3060/ArknightsGameResource, AGPL-3.0; its game assets are for study and exchange only).
  The operator cards, operator profiles and the rate-up operators of the pools from PRTS Wiki (https://prts.wiki/ and
  its hosts torappu.prts.wiki, weedy.prts.wiki and media.prts.wiki). The times and banners of activities and pools
  are read from the bulletins of the game.
  Game pictures and original texts there belong to Hypergryph, the other content is under CC BY-NC-SA 4.0.
- Accounts, roles, battle records and gacha records from Skland and the services of the games, for members who
  bound their account. Early gacha records from Heybox (https://www.xiaoheihe.cn/), only when a member asks for an
  import. They are stored in the bot's own database, not in this repository.

What the Arknights materials are worth in sanity is worked out from the drop rates of Penguin Statistics
(https://penguin-stats.io/, CC BY-NC 4.0), fetched once with every new version of the game data. The page that shows it
names the source.

One table of addresses is stored: `plugins/skland_ef_pools/banners.json`, the banner pictures of past Endfield pools,
which the game's own pool page no longer knows. Most of them are the ones listed in FrostN0v0/EndfieldGachaPoolTable
(https://github.com/FrostN0v0/EndfieldGachaPoolTable, no license stated). The pictures themselves are on Hypergryph's
servers.

Pictures fetched at runtime are cached locally (`data/`, `cache/`) and never committed. The pictures in the `icons/`
folders of the plugins and in `plugins/skland/templates/` are contained in the repository. They come from Arknights and
Arknights: Endfield, remain the property of Hypergryph, and are covered neither by the MIT license above nor by the
license of this repository.

The screenshots under `docs/images/` contain names and artwork from Arknights and
Arknights: Endfield, which are the property of their respective rights holders and are shown only
to illustrate the bot's output.
