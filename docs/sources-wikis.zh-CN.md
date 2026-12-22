# Wiki 来源

[English](sources-wikis.md) · **简体中文**

本文档说明 `wikis` 来源类别：`scripts/fetch_wikis.py` 如何读取 Dynamix 社区 wiki，如何判断哪些文件属于原版游戏以及属于什么类型，以及记录保存在哪里。结果位于 `data/sources/wikis.json`（来源、资产记录、失败记录），以及每个来源一份的发现快照 `data/discovery/<source>.json`，后者列出每个候选的处置结果及其依据。

## 来源

| 来源 ID | 网站 | 用途 | 平台 |
| --- | --- | --- | --- |
| `wikis:miraheze` | [Miraheze 上的 Dynamix Wiki](https://dynamix.miraheze.org/wiki/Main_Page) | 文件和曲目元数据；当前的英文社区 wiki | MediaWiki |
| `wikis:fandom` | [Fandom 上的 Dynamix Wiki](https://dynamixc4cat.fandom.com/wiki/Main_Page) | 文件和曲目元数据；旧英文 wiki | MediaWiki |
| `wikis:atwiki-ja` | [atwiki 上的 Dynamix wiki](https://w.atwiki.jp/dynamix2ch/)（日文） | 仅读取原版游戏的曲目列表；不取文件 | atwiki |
| `wikis:rhythmgame-ja` | [音游 wiki：Dynamix](https://wikiwiki.jp/rhythmgame/Dynamix)（日文，wikiwiki.jp） | 一张曲目表，仅作佐证；不取文件 | wikiwiki |

本作的 Fandom wiki 是 `dynamixc4cat.fandom.com`；`dynamix.fandom.com` 属于无关的游戏，不使用。Miraheze wiki 是英文社区在 2026 年迁往的新站；其中大部分文件由维护脚本于 2026-08-09 从 Fandom 导入，因此 Miraheze 上的上传时间是导入时间，而不是最初的上传日期。

## 访问方式

### MediaWiki API（Miraheze 与 Fandom）

两个英文 wiki 都通过公开的 MediaWiki API 读取（`https://dynamix.miraheze.org/w/api.php` 和 `https://dynamixc4cat.fandom.com/api.php`），不登录：

- `list=allimages`：wiki 中每个文件的当前 URL、大小、MIME 类型、SHA-1 和上传时间；
- `generator=allimages` 加 `prop=fileusage|categories`：嵌入每个文件的页面，以及文件本身的分类；
- `generator=allpages`（主命名空间，不含重定向）：每篇条目的当前 wikitext、修订 ID 和分类；
- `prop=imageinfo&iiprop=metadata`：GIF 文件的帧数；
- `action=expandtemplates`：由模板拼出的曲名。

每个列表都会一直翻页，直到 API 不再返回 continuation。只有每个列表都读到末尾，快照才会是 `discovery_complete: true`；否则保留未完成的 continuation 令牌和错误，未读取的部分绝不会被当作“没有文件”。原始 API 响应不提交；使用 `--cache-dir` 可以复用它们来恢复一次中断的发现过程。

Miraheze 从 `static.wikitide.net` 原样提供文件；对抽样文件而言，API 报告的 SHA-1 与实际提供的字节一致。

### Fandom 的 CDN 与 `format=original`

Fandom 的 CDN（`static.wikia.nocookie.net`）默认对 `/revision/latest` 地址返回转换后的 WebP，即使路径以 `.png` 结尾。因此每次从 Fandom 下载都会附加 `format=original`，以取得 Fandom 的 CDN 所存储的文件，而不是那个 WebP；该文件是否就是上传文件，要与 API 的值核对，而不是默认如此。保存的文件按其字节解码出的格式命名，从不依据 URL 后缀。

对于许多 Fandom 文件，Fandom API 为上传文件记录的字节数和 SHA-1 与 `format=original` 返回的字节不同。实测得到的只有以下内容：在 `data/sources/wikis.json` 记录的获取中，除一个文件名外，两个 wiki 都有的每个已接受文件名，Fandom 返回的字节都与 Miraheze 上同名副本逐字节相同，并且这些 Miraheze 副本与 Miraheze API 报告的 SHA-1 一致。因此对这些文件名而言，两个副本都不具有 Fandom API 为上传文件记录的字节数和 SHA-1；差异的原因没有得到确认，两个副本也都不被说成是那个上传文件。记录中写的也是这些：API 的值保留在 `source_reported`，实测值保留在 `download_observed`，`comparisons` 把不一致的字段标为 `false`，Fandom 记录的质量备注说明其字节不是 Fandom API 所记录的上传文件，Miraheze 记录的 `notes` 说明其副本与那个上传文件并非逐字节相同。这种差异不被视为文件的第二个版本。由两个或更多 wiki 来源持有的目录条目数量在[数量](#数量)中生成。

剩下的那个文件名是 `File:Dangerous_Insanity_Comeback_Chart_List.jpg`。对它而言，Fandom API 和 Miraheze API 报告的上传文件 SHA-1 和大小相同，但 Fandom 的 CDN 返回了别的字节，因此可以确定这些字节是存储的上传文件经平台转换的结果：这条 Fandom 记录带有 `transformed: true` 和说明这一点的质量备注，并作为单独的文件与 Miraheze 副本并存。如果某个 Fandom 文件的 API 值与 Miraheze 的也不一致，则不标为转换，因为原因没有得到确认。

### 日文曲目列表

两个日文 wiki 以 HTML 页面读取，每个登记的页面请求一次，并作为不可信 HTML 解析。只读取表头中同时有曲名列和署名列的表格；各行按原文保存。atwiki 读取的页面是 Rank・Share 解禁曲目列表、曲包列表、活动及 frag 解禁曲目列表、联动曲目列表和删除曲目列表；wikiwiki 读取其唯一的 Dynamix 曲目表。附件不做枚举，因此这两个来源只提供曲目列表证据而不提供文件，它们的快照保持 `discovery_complete: false`。失败或被阻止的页面记为错误，绝不当作空列表。

## 分类

wiki 的文件命名空间远不止美术：还有个人资料照片、界面图标、游戏截图、公告图、视频以及 Dynamix Universe 的素材。因此一个 wiki 的文件总数既不是曲绘数量，也不是曲目数量。

### 类型

文件的类型取决于 wiki 在哪里、以什么方式使用它。由于 Miraheze 以相同文件名导入了 Fandom 的文件，证据按文件名在 Miraheze 和 Fandom 之间合并；每个判断都保留证据字符串，写明页面、上下文以及引用的图注或字段。最强的证据起决定作用：

1. 曲目模板的封面字段 `Imgsuffix`，或原版曲包页面中的 “Package …” 图片；
2. 图库或链接的图注、经过审阅的列表页或章节（例如 Characters 和 Parts 页面），或者文件分类；
3. 从原版列表链接的图片、曲目页 Trivia 或 Notes 章节中的图片，或者界面页面上有文档说明的尺寸规则；
4. 文件名惯例（`…Dynamix.png`、`…BG-HQ.png`、`…-Raw.png` 等），只在页面用法无法确定类型时用来补充。`-HQ`、`-Raw` 这类后缀并不能说明图片是否是完整插画。

只有文件名证据的文件，或者被同样多页面指向不同类型而打平的文件，保持 `pending` 并附具体原因，而不是靠猜测分类。大图不因为尺寸大就算作曲绘：`(XD)_D.jpg` 的尺寸为 2048×1152 px，但它所在的页面把它放在游戏音符说明中，因此它是游戏截图。Trivia 章节和界面页面的这一默认判断说明的是 wiki 在哪里展示图片，而不是图片是什么，因此存档者复核文件后看到另一种类型（例如早期封面）时，以复核为准。

按照 2026-10-10 的分类规则，提供信息而非作为插画的图片属于 `reference`：

- 凡是显示谱面难度等级的公告图，无论针对一首曲目还是多首，包括带等级标记的单曲 “Chart List”、“COMING SOON” 或 “i'm back!” 预告图；
- 主要内容是曲目或谱面列表的图片：`*_Chart_List*`、`*_Comeback*`、`*_New_Charts*` 及同类图片，活动和回归曲目阵容，“Upcoming Events” 和 “Comeback Tracks” 图，以及印有多张带曲名封面的曲包或联动阵容卡；
- 更新说明及类似的资料性图片。

官方 X 和 Facebook 帖子中同样设计的图片遵循同一规则（见 [sources-official.zh-CN.md](sources-official.zh-CN.md)）。这类图片中出现的封面美术另行存档为该曲目自己的 `song_art` 文件。`promotional` 保留不含谱面等级信息、关于单首曲目、单个曲包或单个活动的图片：主视觉、活动和周年海报、单张联动主视觉、横幅、标志和字标。游戏截图为 `gameplay_screenshot`。`reference` 和 `gameplay_screenshot` 文件都会存档，但网站上只提供预览图（`archive` 层级）。

### 标题

记录的 `title` 是可读的名称，绝不是单纯的文件名。若曲绘候选以 `confirmed_wiki` 或更强的证据只对应一首曲目，标题就是该曲目的确切曲名。其他文件使用 wiki 自己的图注，没有图注时使用去掉扩展名、下划线显示为空格的 `File:` 标题。上游文件名按原样保留在 `original_filename` 中。

### 游戏

文件的游戏归属是使用它的各个上下文的游戏的并集：`Template:Song` 表示原版游戏，`Template:SongUV` 表示 Dynamix Universe，以某一作命名的页面和分类计入该作。同时讨论两作的页面、艺术家列表或首页本身不确定游戏，文件名也从不确定游戏。在同时带有两作模板的曲目页上，每一作的内容位于各自的标签页中，标签页之后的页面级图库列出原版游戏的活动物品。若文件的类型来自曲目页，且其 Fandom 上传时间早于该 wiki 第一个以 Universe 命名的上传，则计为原版游戏素材，证据字符串会写明这一点。未发布或已取消曲目的封面（`Template:SongOther`）保持待定，因为它们在游戏中的使用没有得到证实。

两作共用的文件以 `mixed` 接受，并在 `game_associations` 中保留 `dynamix_universe`。指明为其他游戏（“Artwork in RAVON”）或其他游戏的活动、周年纪念（“Artwork for the RAVON Collaboration Event”“Artwork for Arcaea's 3rd Anniversary”）制作的图注同样会把该游戏记为关联，但只限于 `scripts/wikis/config.py` 中经审核的列表 `OTHER_GAMES` 所收录的游戏。每个条目给出游戏名称、可接受的写法和关联键，并写明依据哪项证据收录；写法只按完整单词匹配，不区分大小写，其后带所有格（“Arcaea's”）时仍指该游戏。图注中“Artwork”“Cover”“Jacket”或“Illustration”加“in”“for”或“from”之后的其他名称都不记录关联，无论它指的是未收录的游戏、节日还是活动，包括 Dynamix 自身的活动（“Jacket for the Halloween Event”“Artwork for New Year's Eve”）：页面的游戏归属和默认权利人保持不变，证据中写明图注所用的名称，并注明需人工复核。以“Dynamix”开头的名称也遵循同一规则：只有 `scripts/wikis/config.py` 中经审核的列表 `OTHER_GAMES` 所收录的游戏才记为其他游戏（“Artwork for Dynamix x RAVON Collaboration”记录 RAVON），其他任何名称，包括 Dynamix 自身的活动和周年纪念（“Artwork for Dynamix's 5th Anniversary”），都不记录关联，并附上需人工复核的说明。只有游戏本身的名称（可带所有格）之后没有其他内容，或紧接逗号、分号、括号、句末标点或空格后的末尾破折号时（“Artwork in Dynamix”“Jacket from Dynamix (2016)”“Artwork in Dynamix!”“Artwork in Dynamix -”），才没有需要复核的内容；其后直到逗号、分号或括号为止的任何其他文字，包括以破折号隔开的补充说明（“Artwork in Dynamix - original”“Artwork in Dynamix - Halloween Event”），都与其他名称一样处理，除非指明列表收录的游戏，否则附上需人工复核的说明。名称本身之后紧接逗号时，只有列表收录游戏的活动才延续该名称，即列表中的游戏名称加上联动、活动或周年纪念的字样。因此“Artwork in Dynamix, Lanota Collaboration”与“Artwork in Dynamix - Lanota Collaboration”一样记录 Lanota；逗号之后的其他文字，例如署名（“Artwork in Dynamix, by HAT”），既不记录关联，也没有需要复核的内容。新的联动由人工复核者在列表中添加经审核的条目来记录，审核可以添加关联，但不能删除关联。按游戏归属，只有仅在 Universe 上下文中使用的文件才会被排除；为 PABAT 等 BMS 发布活动制作的曲绘（“Artwork in PABAT! 2017”）是该曲目另行发布的作品，以 `external_release_art` 排除；但以“Dynamix”开头的名称（“Artwork for Dynamix PABAT 2017”）从不视为发布活动：该文件仍是曲绘，其名称与其他名称一样按列表判断，除非指明列表收录的游戏，否则附上需人工复核的说明。

### 排除与待定候选

每个候选恰好有一个处置结果：`downloaded`、`duplicate_bytes`、`excluded`、`failed`、`blocked` 或 `pending`。wiki 使用的排除原因包括 `universe_only`、`animated_capture`、`person_photo`（作曲者、艺术家和谱师的个人资料图片）、`site_ui`（wiki 皮肤、标志、导航模板）、`game_ui`（图标、按钮、评级徽章、商店中的 bits；介绍游戏功能的页面所展示的完整游戏画面，经存档者复核确认是完整画面后为 `gameplay_screenshot`，例如兑换码教程截图）、`external_release_art`（独立音乐发行物的封面，以及另一款音游 Hachi Hachi 为与 Dynamix 共有的曲目另行制作的封面）、`video_placeholder`（`video/*` 条目，它们是嵌入的视频而不是文件）和 `out_of_scope_other`。

动态 GIF 录屏默认排除：它们作为候选连同元数据一起记录，但不下载。更大的静态版本（例如角色的 `-Raw.png`）是独立的候选，在其自身证据被接受时存档。`--include-animated` 会把动态文件也一并接受并下载，因此这一排除可以撤销。待定候选的原因为 `awaiting_download`、`unresolved_role` 或 `unresolved_game`，覆盖率报告会列出它们。

## 重复文件、修订与两个英文 wiki

每个 wiki 在自己的路径下保存自己的记录（`assets/public/wikis/miraheze/…` 和 `assets/public/wikis/fandom/…`）。两个 wiki 提供完全相同的字节时，Git 只存储一个 blob，目录把两条记录合并成一个条目，其来源记录列出两个来源；网站也只暂存一份。该条目的主记录是 Miraheze 的记录，因为 Miraheze 是当前的 wiki，保存的正是两个 wiki 提供的字节；除非画师或官方的记录持有相同的字节（见[主记录](../README.zh-CN.md#来源记录模型)）。在同一个 wiki 内，字节相同的第二个文件名记为 `duplicate_bytes`，指向已有记录，而不再写入另一个文件。字节不同的文件即使看起来相似，也始终作为不同文件保留。

重新上传会保留文件名，因此保留同一个候选。新字节成为当前记录，旧字节继续存档并标为 `upstream_status: superseded`，较新的记录已存档时由 `superseded_by` 指向它。从 wiki 消失的文件保留其存档记录，标为 `removed`。`superseded` 和 `removed` 的记录不再从 wiki 读取，但重建曲目索引的运行会让它们保持一致：按其 `song_titles` 重新查出 `song_ids`（已不在索引中的曲名没有 ID，但曲名及其证据保留）；另一个 wiki 中相同字节的记录类型不同时，它们采用当前记录的类型、署名和曲目；两条记录都不是当前记录时，采用 Miraheze 记录的。如果当前证据不再接受某个已存档的文件，且没有经复核的撤回条目涵盖它，抓取脚本不写入任何内容，列出该文件供复核，并以状态码 4 退出。

经复核的撤回是已存档 wiki 文件离开档案的唯一途径。它是 `scripts/wikis/reviews.json` 中 `withdrawals` 下的一条策展条目，写明 `File:` 标题、已存档字节的 SHA-256、排除原因和存档者的证据。当前证据以复核时的原因排除该文件时，进行获取的运行会删除该已存档记录及其文件；`--metadata-only` 运行只报告这一撤回（`WITHDRAWAL PENDING`），保留文件、记录和分类。该候选仍以 `excluded` 及其原因记录。被撤回的字节不再出现在文件树和目录中，但仍保留在 Git 历史中（见[不收录的内容](../README.zh-CN.md#不收录的内容)）；目前已执行的撤回在两个 wiki 上删除了一张放大图（`upscaled`）以及属于独立发行物美术的 eyecatch 图片（`external_release_art`）。

## 曲目索引

`fetch_wikis.py` 提出 `data/discovery/song-index.wikis.json`，维护者把它整合进 `data/sources/song-index.json`；其中 `in_original_game: true` 的曲目构成覆盖率分母，该文件也以 `in_original_game: false` 列出 Universe 曲目和已移除的曲目。曲目按英文页面标题分组，确切曲名取原版 `Template:Song` 的 `Title`（Miraheze 优先）；其他写法作为别名。在 `Template:Song` 中，`Artist`（或 `Compound Artist Link`）是作曲者，`Cover Artist`（或 `Cover Art`）是画师。两者分开按原文保存，`N/A` 等占位符表示未知，作曲者字段中明确标注的画师说明会从作曲署名中去掉，名字从不按 `&`、`,` 或 `x` 拆分。画师只关联到该曲目自己的封面文件，绝不关联到其页面上的每一张图。

只有存在正面证据时，曲目才计为原版游戏的一部分（`in_original_game: true`）：位于非 `Category:Unreleased` 页面上的原版 `Template:Song`，或 atwiki 原版曲目列表中的一行。wikiwiki 的表格只作佐证，单凭它不会加入曲目。只有 `Template:SongUV` 的页面是 Universe 曲目，`Template:SongOther` 页面是未发布曲目；两者都不进入分母。atwiki 的删除曲目列表（“已删除或从未实装”）会把曲目标为 `removed`，但单凭它不会把曲目加入分母；只有原版曲目页同样确认时，这样的曲目才会计入。wiki 之间有分歧时，草案记录分歧而不是默默选择其一（见[元数据分歧](coverage.zh-CN.md#元数据分歧)）。

## 证据级别与访问限制

英文 wiki 通过在线 API 读取（`live_api`）；日文 wiki 是页面读取（`page_read`）。2026-10-10 对两个英文 wiki 的仅元数据发现把每个 continuation 都读到了末尾；之后的快照是否完整，记录在其 `discovery_complete` 字段和覆盖率报告中，而不是默认假定。没有任何 wiki 需要登录，遇到错误也不会设法越过：401、403 或机器人验证记为 `blocked`，不重试。下载失败保留在清单的 `failures` 中，附带阶段、错误类别和尝试次数。

## 数量

下方标记之间的数字在每次构建后由 `scripts/update_docs_stats.py` 根据 `data/coverage.json`（`wikis` 类别的 `sources.records`）和 `data/catalog.json` 生成，不是手工填写的。

<!-- STATS:BEGIN -->
<!-- Generated by scripts/update_docs_stats.py from data/coverage.json and data/catalog.json; rebuild the data and rerun the script instead of editing this block. -->

`wikis` 类别：4 个来源；最近一次获取（清单的 `fetched_at`）2026-12-22T08:02:48Z；候选 9,607；资产记录 6,815，合计 2,252,972,860 字节（2,253.0 MB）；主记录来自本类别的目录条目 3,441，合计 1,126,391,791 字节（1,126.4 MB）。

| 来源 | 状态 | 发现 | 候选 | `downloaded` | `duplicate_bytes` | `excluded` | `failed` | `blocked` | `pending` | 资产记录 | 目录条目（主记录） |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `wikis:atwiki-ja` | `metadata_only` | 不完整 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `wikis:fandom` | `available` | 完整 | 4,958 | 3,361 | 13 | 1,558 | 1 | 0 | 25 | 3,367 | 4 |
| `wikis:miraheze` | `available` | 完整 | 4,649 | 3,442 | 13 | 1,167 | 0 | 0 | 27 | 3,448 | 3,437 |
| `wikis:rhythmgame-ja` | `metadata_only` | 不完整 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

由本类别两个或更多来源持有的目录条目（相同字节：一个条目带多条来源记录）：3,363。

本类别的排除原因：`person_photo` 881，`video_placeholder` 569，`universe_only` 452，`game_ui` 298，`animated_capture` 288，`site_ui` 145，`out_of_scope_other` 40，`external_release_art` 24，`not_dynamix` 22，`fanart` 2，`redirect_or_alias` 2，`upscaled` 2。

<!-- STATS:END -->

## 权利

wiki 上传的是游戏美术的副本，标为 `origin_status: wiki_copy` 和 `master_status: unverified`：即使是找到的最大副本，wiki 文件也不是画师原稿。权利仍属于 C4Cat Entertainment Limited 和/或署名画师；文件同时关联 Dynamix Universe 以外的其他游戏时（其 `game_associations`，例如 RAVON），记录与其他类别一样把 `rights.holder` 留空，因为没有引用的来源写明该美术的权利人。曲目模板写明画师时，记录的 `rights.creator` 为该画师，`rights.license` 保持为空，因为没有确认任何许可证。wiki 的内容许可并不能为其托管的游戏美术确立许可。

## 命令

```sh
.venv/bin/python -I scripts/fetch_wikis.py --metadata-only            # 枚举并分类；不下载
.venv/bin/python -I scripts/fetch_wikis.py --resume                   # 下载已接受的候选；重新校验已存档文件
.venv/bin/python -I scripts/fetch_wikis.py --resume --source miraheze --limit 100
.venv/bin/python -I scripts/fetch_wikis.py --resume --only "File:CosmicPulseDynamix.png"
.venv/bin/python -I scripts/fetch_wikis.py --verify                   # 离线
```

不带 `--source` 的运行，以及带 `--source miraheze` 或 `--source fandom` 的运行，都会枚举两个英文 wiki，因为分类需要合并两者的证据；`--source atwiki-ja` 和 `--source rhythmgame-ja` 只读取该 wiki 的曲目列表。`--source` 限定写入哪个来源的快照、下载哪个来源，而且这样的运行从不改写曲目索引草案。不带 `--resume` 的运行检查已存档文件是否存在且大小与记录一致；`--resume` 会重新计算它们的哈希。`--limit` 限制一次运行的下载尝试次数，`--only` 只下载指定的候选。抓取脚本持有根目录上的排他锁 `<root>/.cache/fetch_wikis/root.lock`，并在工作目录中再持有一把锁（`--lock-file`，默认 `<root>/.cache/fetch_wikis/work/lock`；`--work-dir` 可更改工作目录）。两者都在检出目录之内，但被 Git 忽略，且工作目录必须只属于当前用户。抓取脚本在发出下一个请求之前先把每次下载写入日志，并每隔几分钟原子地重写清单和快照，因此中断的运行最多丢失正在下载的那个文件，下一次运行会先重放日志。`--verify` 离线运行：校验清单和每个快照、核对处置结果、重新计算并解码每个文件、报告没有记录的文件，并检查曲目索引草案。

退出状态：0 完成；1 有下载失败或被阻止，或某个损坏的已存档文件无法修复；2 发现过程不完整；3 另一个运行持有锁，或工作目录、锁文件、日志或某个 wiki 资源目录无法安全使用（属于其他用户、是符号链接、属于另一个根目录的日志，或另一个工作目录中被中断运行的日志）；4 某个已存档文件不再被接受且没有经复核的撤回条目涵盖它（未写入任何内容，需要复核）；5 内部错误（意外异常；输出只写到最后一次完成的写入为止）；130 被中断（输出已写到最后一次完成的下载为止）。对 401、403 或机器人验证作出回应的文件主机，在同一次运行中不再被访问：其余文件不发请求，记录为 `blocked`，由下一次运行再次尝试。
