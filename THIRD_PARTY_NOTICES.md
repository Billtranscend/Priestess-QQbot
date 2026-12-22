# Third-Party Notices

This repository contains material derived from, or distributed together with, the following
third-party works. Each remains under its own license.

Software that is installed or downloaded at deployment time and is not contained in this repository
(the Python packages from PyPI listed in `requirements.txt` and `requirements-official.txt`, such as
nonebot-adapter-qq, and the headless Chromium installed by Playwright) is not covered here; each
comes with its own license. The acknowledgements table in `README.md` lists the main ones.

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
  - `plugins/arknights_garrison/view.py` (what the stronghold pages show): adapted from
    `schemas/arknights/garrison.py`.
  - `plugins/arknights_roster/` (`query.py`, `roster.py`: operator filters and the operator list):
    adapted from `schemas/arknights/operator_query.py` and `schemas/arknights/operators.py`.
  - `plugins/skland_ef_theme/`: the templates (`ef_gacha.html.jinja2`, `ef_gacha_macros.html.jinja2`)
    started as restyled versions of the templates of the same names in nonebot-plugin-skland 0.7.1; the
    data they are given and the layout are this project's own. Parts of `gacha.py` are adapted from its
    `ef_gacha_history_handler`.
  - The icons in `plugins/arknights_roster/icons/`, `plugins/arknights_garrison/icons/` and
    `plugins/endfield_roster/icons/` come from its `resources/images/`. They show content of Arknights
    and Arknights: Endfield and belong to Hypergryph; see "Game data and assets" below.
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

## Tailwind CSS

- Source: https://github.com/tailwindlabs/tailwindcss
- Used in: `plugins/skland/templates/bound_roles.html.jinja2`, whose styles were picked out of a
  stylesheet built by Tailwind CSS 4.2.2.
- License: MIT, Copyright (c) Tailwind Labs, Inc. The license text is the one printed above for
  nonebot-plugin-skland, with this copyright line.

## Barlow Condensed

- Source: https://github.com/jpt/barlow
- Used in: `plugins/ef_theme/fonts/` (`BarlowCondensed-Medium.ttf`, `BarlowCondensed-SemiBold.ttf`,
  `BarlowCondensed-Bold.ttf`), unmodified.
- License: SIL Open Font License 1.1. The full license text is included as
  `plugins/ef_theme/fonts/OFL.txt`.

## Game data and assets

Operator, weapon, stage, enemy, activity and gacha pool data are downloaded at runtime from
AKEData (https://www.akedata.wiki/) and from Skland; they are not stored in this repository.
The exception is `plugins/skland_ef_pools/banners.json`: the addresses of the banner pictures of past
Endfield pools, which the game's own pool page no longer knows. The early ones come from
FrostN0v0/EndfieldGachaPoolTable (https://github.com/FrostN0v0/EndfieldGachaPoolTable).
Arknights operator tables, activity and gacha pool times are downloaded at runtime from
yuanyan3060/ArknightsGameResource (https://github.com/yuanyan3060/ArknightsGameResource) and from
the public API of PRTS Wiki (https://prts.wiki/, content under CC BY-NC-SA 4.0); the rate-up
operators of the pools come from the pool detail file that PRTS Wiki keeps
(https://weedy.prts.wiki/gacha_table.json). None of this is stored in this repository either. Early gacha records are read from Heybox's gacha analysis pages
(https://www.xiaoheihe.cn/) only when a member asks for an import, and are stored in the bot's own
database, not in this repository.

Most pictures used in the rendered images are fetched at runtime as well: game artwork and icons from
the sites that Skland and this project point to (Hypergryph's web CDN, ArknightsGameResource,
AKEData, PRTS Wiki and others); Endfield activity pictures from AKEData,
Endfield pool banners from the game's own pool page, and Arknights activity and pool banners from
PRTS Wiki. They are cached locally (`data/`, `cache/`) and never committed.
The small icons and wordmarks in the `icons/` folders of the plugins and in `plugins/skland/templates/`
are the exception. They come from Arknights and Arknights: Endfield, remain the property of Hypergryph,
and are covered neither by the MIT license above nor by the license of this repository.
The role list picture is laid out for the fonts Akrobat and Bender, which are not distributed with
this repository; without them it uses Barlow Condensed.
The screenshots under `docs/images/` contain names and artwork from Arknights and
Arknights: Endfield, which are the property of their respective rights holders and are shown only
to illustrate the bot's output.
