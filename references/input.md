# 输入与运行

## JSON 字段

Agent 看原图后填写 JSON 数据，不要求用户手写，也不临时编程检测或计算标注。

| 字段 | 要求 | 格式与含义 |
|---|---|---|
| `source` | 必填 | 原照片在沙箱中的真实路径；脚本按 EXIF 校正方向。 |
| `mask` | 必填 | 现成抠图产物路径；灰度遮罩或透明 PNG，与原图等尺寸、同位置。 |
| `head_box` | 人物照片正常填写 | `[left, top, right, bottom]`，包含发顶、两侧发型、耳朵、脸和下巴。 |
| `upper_body_box` | 人物照片正常填写 | 同格式，包含整个头框及完整头顶到至少腰部。原图不到腰部时覆盖全部已有上半身。 |
| `protected_boxes` | 默认省略 | 仅在用户明确要求额外保留某个区域时填写，最多 8 个同格式区域。不为手指或指尖单独加框；不能补回 `mask` 漏物。 |
| `title` | 默认省略 | 中央加粗主标题，默认内置 `希望2027的我`；仅用户明确要求更改时填写（单行，最多 24 字符）。 |
| `words` | 默认省略 | 环绕主标题逐个弹出的词表，默认内置参考视频完全一致的 91 个中文祝福词（`assets/copy/wishes_2027.json`）；仅用户明确提供自定义词表时填写（10–140 条单行短词）。 |
| `theme` | 默认省略 | `#RRGGBB` 下半区纸纹色；`letterhead` 风格默认 `#F0E1C6`（暖杏洒金宣纸），`classic` 风格默认 `#EDE5D3`。 |
| `paper_style` | 默认省略 | 下半区背景风格，可选 `"letterhead"`（默认，手绘年画洒金信笺 + 朱红双细框 + 微风轻晃极简手绘灯笼 + 祥云 + 「岁岁常欢愉·2027」竖排边识 + 人物光学包边融光）或 `"classic"`（纯暖米白纤维纸纹）。 |
| `accent` | 默认省略 | `#RRGGBB` 主标题深朱红色；默认 `#7A1812`。 |
| `word_color` | 默认省略 | `#RRGGBB` 91 个祝福词轻雾水印暖赤茶色；默认 `#C29589`。 |
| `connector_color` | 默认省略 | `#RRGGBB` 红虚线颜色；默认 `#94221B`。 |
| `silhouette` | 默认省略 | `#RRGGBB` 上方剪影填充色；默认 `#FCF4E0`（暖奶油白）。 |
| `glow` | 默认省略 | 可选 `#RRGGBB` 剪影外发光；默认关闭以保持参考视频干净剪影边缘。 |
| `loop_side` | 默认省略 | 可选 `"left"` 或 `"right"`；默认自动优先选择左侧开放留白区（同参考视频），左侧空间不足时自动切右侧。 |
| `video_size` | 默认省略 | 可选 3:4 偶数分辨率 `[width, height]`，默认 `[1080, 1440]`（也支持 `[720, 960]`、`[1200, 1600]`）。 |
| `fireworks` | 默认省略 | 布尔值，默认 `true`，在视频中后段及尾声开启暖光浮尘与全屏新年烟花特效；仅用户明确不要烟花时传 `false`。 |
| `fireworks_style` | 默认省略 | 全屏烟花视觉风格，可选 `"handdrawn-foil"`（默认，A+D 手绘蜡笔拼贴烟花 + 烫金星芒与金箔碎）、`"handdrawn"`（仅手绘蜡笔烟花）、`"foil"`（仅烫金星芒与金箔碎）或 `"none"`（关闭）。 |
| `anchor` | 默认省略 | 由脚本自动沿下方人物外侧轮廓选点。仅用户明确指定红虚线收口点时填写 `[x, y]`。 |
| `seed` | 可选 | 整数，默认 `29`，用于复现，不用于循环尝试。 |
| `background` | 可选 | [背景补全配置](#背景补全)。只有上方缺少环境时才使用。 |

兼容字段：若调用方仍传入旧版 `english` / `japanese` 字段，脚本静默兼容不报错，渲染仍严格遵循动态祝福词云视频规范。

区域和锚点采用方向校正后原图的 0–1 坐标。原点在左上，x 向右、y 向下。区域满足 `0 ≤ left < right ≤ 1`、`0 ≤ top < bottom ≤ 1`；像素坐标对应 `[px / 图宽, py / 图高]`。

`upper_body_box` 不能画成窄带，也不能将有腰部的照片标成仅头肩。垂到胸腰的长发放入上半身区域。不要为了保留手指而将此框额外扩展到腰部以下；规定上半身范围之外的手部可随整体取景裁剪。未填此字段时，脚本保守保护整个已有 alpha 范围，不猜腰部。原图缺失的发顶或身体不能补造。

## 宿主工具与路径

使用宿主实际提供的工具 schema，不猜参数或创建命令适配器。常见能力对应如下：

| 操作 | 已有工具与使用边界 |
|---|---|
| 抠图 | `subject_cutout`；选择目标人物及应保留的物品，包括手持物及身前或膝上的包。取得等尺寸、同位置的遮罩或透明 PNG；选择方式以真实工具 schema 为准。 |
| 投放图片 | `sandbox_upload_files`；按工具 schema 提供 `files` 中的 `alias`、`target_path`。原图、遮罩及必要的背景生成结果都须取得可用沙箱路径。 |
| 投放包 | `sandbox_upload_skills`；上传完整 Skill 包并使用返回的包路径。 |
| 固定合成 | `sandbox_exec_command`；传 `command`，工作区根目录用 `cwd: "."`。 |
| 外部背景生成 | `submit_gen_image` 或宿主现成编辑工具；按真实 schema 选择 Seedream 5.0 Pro，提供返回的参考图和提示词。不要推测参数名。 |
| 查看与发布 | `sandbox_download_files`；查看时读取 `work/review-sheet.jpg`（及必要时的 `work/frame-end.png`），不发布内部图片；最终发布时将 `outputs/final.mp4` 加入 `publish_file_paths`（若要求同时列入读取列表则一并加入）。 |

文件工具返回的 `hostpath` 属于该工具指定的环境。将其交给支持该来源的上传或编辑工具；只有上传结果确认可在沙箱访问后，才用于 `source`、`mask` 或 `background.image`。素材编号、alias、URL 和宿主路径都不能直接假设为沙箱本地路径。

## 路径与命令

```text
python3 '<包路径>/scripts/render.py' --out '<工作区内本次输出目录>' --config-json '<本次任务的 JSON 对象>'
```

- 工作目录是沙箱工作区根目录；相对图片路径和 `--out` 都从这里解析。首次使用本次新输出目录；背景续接使用同一目录。
- 完整包包含 `scripts/` 和 `assets/`（含字体、纸纹、词表、红虚线模板和固定 BGM `assets/audio/bgm.m4a`）。只读到 SKILL 文本不足以运行。使用宿主已有 Python 3.10+ / Pillow 9.1+ 及 `ffmpeg`。
- 整个 JSON 作为一个参数。Bash 中用单引号引用路径和 JSON，内部 ASCII 单引号在 Shell 层写成 `'\''`。
- 不增加写 JSON 文件、依赖探测、源码读取或额外 `ffmpeg` 转码/截帧步骤。不使用命令替换、内联 Python、新脚本或临时适配器拼参数。

兼容接口 `--config -` 从标准输入读取，图片路径相对调用目录；`--config 文件路径` 从已有 JSON 文件读取，图片相对路径按该文件所在目录解析。三种接口只选一种，普通任务使用 `--config-json`。

## 现成抠图结果

脚本只读取遮罩或 alpha，人物 RGB 始终取自原照片。分割工具不能生成、重绘或美化人物像素。

| 分割产物 | 读取方式 |
|---|---|
| `L` / `1` 灰度图 | 白色为主体，黑色为背景，灰色为边缘透明度。 |
| RGB 三通道逐像素相同的灰度图 | 读取灰度。 |
| RGBA、LA 或含透明度的调色板 PNG，存在透明像素 | 读取 alpha，忽略文件颜色。 |
| 完全不透明的灰度 RGBA / LA | 读取灰度，不把全白 alpha 当作主体。 |

脚本校正 EXIF 后检查尺寸。分割产物须保留原画布，不得裁切、移动或缩放。不手写代码转换或重新粘贴。彩色不透明图片、空遮罩和全白遮罩不合法。误选主体、漏物或背景残片须用现成抠图工具修正。

## 背景补全

固定内部画布为 1200×1600，上下各 1200×800。脚本先寻找能保留保护范围的原照片满幅取景。只有环境不足时，才等比放入受保护原图并补上方空缺。源图已有切口仍须贴对应画布边缘。背景生成不能补造身体或道具。

背景配置字段（`provider`、`prefer_side`、`image`、`scene`、`model`、`timeout`、`base_url`）与两阶段续接机制与原版 `redthread-classic-simple` 完全一致：

- 不要将密钥写入 JSON 或命令。固定 API 从沙箱环境读取 `ARK_API_KEY`（兼容 `SEEDREAM_API_KEY`），模型读取 `background.model` / `REDTHREAD_SEEDREAM_MODEL` / `ARK_IMAGE_MODEL`。
- 没有完整 API 配置时，stdout 返回 `status: needs_background`，退出码 `2`，包含 `background.request_image`、`background.reference_image`、`background.prompt`、`background.requested_model`（`Seedream 5.0 Pro`）和 `background.target_size`（`[1200, 800]`）。
- 按顺序续接：读取内部参考图 → 调用宿主现成生图编辑工具选择 Seedream 5.0 Pro 生成一次（3:2，优先 1200×800 或同比例 2K）→ 上传结果至沙箱 → 在原 JSON 中增加 `"background":{"image":"<上传返回的真实路径>"}` 并保持 `--out` 与其余参数不变 → 重新执行同一固定命令。
- 请求图 `work/background-request.png` 使用纯净中性留白（优先纯白 `#FFFFFF` 或纯黑 `#000000`，避免高饱和荧光色块导致白平衡偏色），且竖图无侧边裁切时自动将人物摆放在偏左黄金位（约 `43%` 处），避免死贴单侧边缘。
- 直接采用 Seedream 5.0 Pro 返回的完整无缝 3:2 扩图作为上方环境底图（不做矩形硬切拼接，彻底消除笔直竖缝），同时上方人物区域由不透明奶油白剪影完全覆盖、下方真实人物像素仍 100% 来自未改动的原图 `canonical`。

## 返回与检查

| 成功 stdout 字段 | 含义 |
|---|---|
| `status: success` | 最终 MP4 与三联审图已生成并通过程序检查，尚未完成视觉检查或发布。 |
| `artifact` | 最终视频描述：`type: "video"`、`mime_type: "video/mp4"`、`path`、`relative_path`、`width`、`height`、`duration`、`fps`、`has_audio`、`size_bytes`、`sha256`。 |
| `review` | 内部审图路径：`sheet_path` / `sheet_relative_path`（首/中/尾三联图 `work/review-sheet.jpg`）以及 `frame_start`、`frame_mid`、`frame_end`。仅用于私下视觉验收，严禁发布。 |
| `wordcloud` | 主标题、字号、行数、成功排入词数（默认 91/91）、首尾弹出词及时间区间（1.292s–17.667s）。 |
| `connector` | 红虚线模板 ID、所在侧（`left`/`right`）、起止点与碰撞像素（必为 `0`）。 |
| `letterhead` | 下半区年画信笺风格、自动放置的轻晃灯笼数、祥云数及边识所在侧。 |
| `fireworks` | 全屏烟花启用状态、`style`、上下两区手绘烟花绽放点数量/坐标/时间及烫金星芒数量。 |
| `checks` | 字形覆盖、主体 alpha 复用、词云容纳、音频流存在性、头部与上半身检查结果。 |
| `composition` | 取景模式、下方位置与 `adaptive` 状态。 |
| `visual_review: not_performed` | Agent 仍须私下查看 `review.sheet_relative_path` 完成视觉检查。 |

## 自适应排版

自适应阶段只在原版规则失败时自动运行，在同一固定命令内完成，不需要新字段。触发错误为 `SOURCE_EDGE_CONFLICT`、`ORIGINAL_LAYOUT_CONFLICT`、`NO_SAFE_LAYOUT`、`WORDCLOUD_DOES_NOT_FIT`、`SUBJECT_TOO_SMALL`。放宽顺序：

| 顺序 | 放宽内容 | 始终保持 |
|---|---|---|
| 1 | 远景小人物等比放大取景以保证剪影面积可容纳 91 词；画面过满时 `upper_body_box` 底边按 100%→84%→70%→58%→48%→40% 逐步上移（不高于头框下方），优先保持原照片满幅。 | 完整 `head_box`、用户指定的 `protected_boxes` 和原人物像素。 |
| 2 | 下方人物整体等比缩放 1.0→0.90→0.82→0.74→0.66→0.58，为单环红虚线留出空白纸面；不能贴边的原图切口自动柔化淡出。 | 同一主体像素和 alpha，只缩放与平移，红虚线零碰撞。 |
| 3 | 完整头部仍大于满幅范围时，等比缩小照片，原图切口可不贴画布边，并走正常 `needs_background` 背景补全。 | 生成图只提供缺区背景。 |

## 有限修正

背景两阶段续接不计为错误修正。全任务最多进行一次有明确原因的输入修正，然后执行同一固定命令：

| 问题 | 处理 |
|---|---|
| 字段格式或标注明确错误 | 对照原图修正 JSON，保留完整头部、规定上半身和道具要求。 |
| 遮罩格式、位置、误抠或残片问题 | 用现成工具重新导出等尺寸同位置结果，更新 `mask`。 |
| 自定义文案缺字或过长 | 缩短或改写短词，或省略字段使用内置默认 91 词与 `希望2027的我`。 |
| 布局未找到或原图切口冲突 | 脚本已自动尝试自适应排版。仅修正可指出的输入错误；否则如实报告 `error.code` 与 `error.details`，不要求用户换图或临时写代码。 |
| API、ffmpeg、依赖或资产故障 | 报告实际故障，不临时写脚本或替换固定资产。 |
| 发布路径错误 | 修正发布路径，不重新合成。 |

## 可选的命令接入

仅供已配置固定入口的宿主或平台维护者。分割优先级为 `mask` → JSON 中 `segmentation` → 环境变量 `REDTHREAD_SEGMENTATION` → 包内 macOS 14+ Apple Vision（`segment_macos.swift`）。接口格式与 `shell=False` 安全约束与原版一致。
