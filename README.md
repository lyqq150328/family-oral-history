# 家声 · 家族口述史 MVP

家族口述史记录工具的最小可运行版本：本地 FastAPI 后端 + SQLite + 原生 HTML/CSS/JS 前端，无构建工具链，一条命令启动，浏览器打开即用。

- 源码仓库：<https://github.com/lyqq150328/family-oral-history>
- 在线演示页（GitHub Pages，纯静态样例，无需后端）：<https://lyqq150328.github.io/family-oral-history/>（对应仓库 `docs/` 目录）

## 目录结构

```
oral-history-mvp/
├── backend/              # API 与数据库
│   ├── app.py            # FastAPI 入口：家庭/手机绑定、碎片接口、讯飞/LLM 配置、后台转写、/api/generate、/api/generate/illustration、/api/health、静态托管
│   ├── database.py       # 注册库（data/fragments.db）+ 每家庭独立库（data/families/family_{id}.db）与旧数据迁移
│   ├── illustration.py   # 传记画面：按叙事关键词取景 + 按文字温度混色的本地 SVG 水墨记忆画面
│   ├── xfyun_iat.py      # 讯飞语音听写（流式版）WebAPI 客户端（纯标准库 WebSocket + HMAC 鉴权）
│   ├── llm.py            # OpenAI 兼容 Chat Completions 客户端（纯标准库 urllib，POST {base_url}/chat/completions）
│   ├── settings.py       # 本地配置读写：SQLite settings 表 > 环境变量 > .env；对外只回显掩码
│   ├── schema.sql        # 注册库表结构：fragments（旧）、settings、families
│   └── family_schema.sql # 家庭独立库表结构：fragments
├── frontend/             # 页面（原生 HTML / CSS / JS）
│   ├── index.html
│   ├── styles.css        # 基础版式（档案纸 + 墨色 + 朱砂）
│   ├── theme.css         # 第 8 轮视觉升级：顶部工作条、吸顶导航、文字温度、画面、家庭与对话框
│   ├── app.js            # 家庭切换/手机绑定 + 档案列表（标签/展开收起/轮询）+ 编辑弹窗 + 传记生成（温度/画面）+ 对比视角
│   └── recorder.js       # 长辈一键录音：采集 PCM → 16kHz 单声道 WAV Blob → FormData 上传（带 family_id）
├── docs/                 # GitHub Pages 静态演示页（assets/ 复用样式、样例画面与两段示例音频）
├── uploads/
│   ├── audio/            # 录音文件：fragment_{timestamp}.wav（经 /uploads/audio/ 静态访问）
│   └── illustrations/    # 生成的传记画面：illustration_{timestamp}_{rand}.svg（经 /uploads/illustrations/ 访问）
├── data/
│   ├── fragments.db      # 注册库：families（家庭名录与手机绑定）+ settings（全局讯飞/LLM 配置）
│   ├── families/         # 每个家庭一个独立 SQLite：family_{id}.db（仅 fragments 表，不入库）
│   ├── xfyun_iat.log     # 讯飞听写运行日志（成功/失败、错误码 code / message）
│   ├── llm_generate.log  # AI 叙事与画面生成日志（模型、温度、耗时、错误码）
│   └── phone_bind.log    # 手机号绑定日志（本地演示模式：验证码与绑定/解绑记录）
├── requirements.txt
├── start.bat             # Windows 一键启动
├── start.sh              # macOS / Linux 一键启动
└── README.md
```

## 启动

**方式一：一键启动（推荐）**

- Windows：双击 `start.bat`（或在终端执行 `start.bat`）
- macOS / Linux：在项目根目录执行 `./start.sh`

脚本会在项目内自动创建独立的 `.venv` 虚拟环境并安装依赖（仅首次需要联网），随后启动服务并打开浏览器；不会改动系统 Python 环境。若 8000 端口已有本服务在运行，脚本会直接打开页面。

**方式二：手动启动**

```bash
cd oral-history-mvp
python -m venv .venv
# Windows:  .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
python -m pip install -r requirements.txt   # 仅首次需要
python -m backend.app                        # 需自动打开浏览器可加 --open
```

可选参数：`--port 8000`（默认 8000）、`--host 127.0.0.1`（默认本机），也可用环境变量 `PORT` / `HOST`。

## 访问

- 页面：<http://localhost:8000>
- 碎片接口：<http://localhost:8000/api/fragments>
- 健康检查：<http://localhost:8000/api/health>
- 接口文档：<http://localhost:8000/docs>

## 验收（录音保存 → 列表回放 → 讯飞听写）

1. 先在页面底部「配置 / 讯飞听写」展开填写讯飞开放平台应用的 **APPID / APIKey / APISecret**，点「保存到本地」（也可用下面的接口或 `.env` / 环境变量配置）。右上角状态显示「已配置 · 来源：本地数据库」。密钥输入框为 `type=password`，只回显掩码；接口与页面都不会回传明文。
2. 用 Chrome / Edge 打开 <http://localhost:8000>（必须是 `http://localhost:8000`，属于安全上下文，麦克风可用）。
3. 在「01 / 一键录音」填好 **口述者**（如「李秀兰 · 退休教师」）、**视角**（如「妈妈讲外婆」），选一个方言预设，点「进入长辈模式」。页面只剩方言标签和直径 252px（窄屏 184px，均 ≥ 120px）的圆形按钮。
4. 第一次点圆按钮：浏览器地址栏弹出麦克风授权，点允许。随后按钮变红、出现 `mm:ss` 计时和实时音量条。
5. 录 **5—10 秒真实说话**（普通话或方言）后，再点一下按钮停止：按钮变绿显示「已记下」，前端自动用 `FormData` 调 `POST /api/fragments`；约 1.5 秒后自动进入「03 / 保存」。控制台自动打印 `blob.size blob.type`（如 `196652 "audio/wav"`）。
6. 点「返回档案」回到列表：新记录带 `<audio controls src="/uploads/audio/fragment_xxx.wav">` 可回放；「转写文本」列先显示「讯飞听写中…」，页面每 2 秒自动轮询，转写完成后无需刷新即变为转写文本。失败时该列显示「转写失败」+ 讯飞 `code · message`。
7. 命令行验收：

```bash
# 列表中该记录的 transcript 应为非空的转写文本，并带 transcript_status
curl http://localhost:8000/api/fragments

# 单条查看（id 换成实际记录编号）：transcript 非空，transcript_status 为 done
curl http://localhost:8000/api/fragments/1

# 应看到对应的 fragment_{timestamp}.wav 与讯飞听写日志（含成功或错误码原始 code / message）
ls uploads/audio/
tail -n 20 data/xfyun_iat.log
```

控制台验收（录音停止后）：

```js
console.log(blob.size, blob.type)       // => 196652 "audio/wav"（非零字节数 + audio/wav）
window.lastRecording                     // blob、时长、采样率 16000、声道 1、位深 16 等
window.lastRecording.record              // 上传成功后的完整记录（含 id、audio_path、transcript_status: "processing"）
```

> 说明：转写需要录音里有清晰人声。静音、蜂鸣或过短音频会被讯飞判定为空结果，接口状态为 `empty`（日志记录 `EMPTY_RESULT`）；凭据错误、未开通服务等情况会在日志打印讯飞/握手返回的原始 `code` 与 `message`，同时写入该记录的 `transcript_error`。

## 验收（碎片列表：展示 / 展开 / 回放 / 家属编辑 / 长辈只读）

1. 打开 <http://localhost:8000>，档案列表按收录时间倒序（新→旧）展示每条碎片：编号、`<audio controls>` 原始录音回放、转写文本（原样，不润色、不改标点）、**口述者 / 视角 / 方言** 三个胶囊标签、收录时间、操作列「编辑」。
2. 点击每条转写文本下方「展开」→ 文本取消 3 行截断显示全文，按钮变「收起」；再点收起。展开状态在列表自动轮询刷新后仍保留。
3. 点击「编辑」（仅家属端可见）：弹窗内修改口述者 / 视角（最多 40 字，可留空清除）与方言（普通话 / 河南话 / 四川话）→「保存修改」→ 行内标签即时更新。转写文本不受影响，弹窗说明与更新日志均标注「transcript 未改动」。
4. 长辈只读：点「进入长辈模式」后 `body.is-elder-mode` 生效，列表上的「编辑」按钮隐藏且脚本触发也会被拦截；长辈模式与保存页内没有任何输入框 / 下拉框，退出长辈模式后恢复家属端编辑入口。
5. 命令行验收：

```bash
# 数组按 created_at DESC, id DESC 排列；每条含 transcript、audio_path、speaker、perspective、dialect
curl http://localhost:8000/api/fragments

# 家属端编辑（只提交三个可编辑字段；省略字段保持原值，空串清空 speaker/perspective）
curl -X PATCH http://localhost:8000/api/fragments/1 \
  -H "Content-Type: application/json" \
  -d '{"speaker":"李秀兰 · 退休教师","perspective":"妈妈讲外婆","dialect":"henanese"}'

# 试图修改 transcript 会被拒绝（422 extra_forbidden），转写原文保持不变
curl -X PATCH http://localhost:8000/api/fragments/1 \
  -H "Content-Type: application/json" -d '{"transcript":"改写"}'
```

`PATCH /api/fragments/{id}` 规则：只接受 `speaker` / `perspective` / `dialect`；未知字段（含 `transcript`）由 Pydantic `extra="forbid"` 返回 `422`；`dialect` 仅允许 `mandarin` / `henanese` / `sichuanese`（兼容历史值 `lmz`，其余 `400`）；记录不存在 `404`；空请求 `400`；成功后返回完整记录（附转写状态），并在日志写入 `[碎片编辑] id=… 更新字段=… （transcript 未改动）`。

## 验收（AI 叙事生成：`POST /api/generate`）

1. 先准备 3—5 条 **同一 `perspective`** 且 `transcript` 非空的碎片（如视角「外孙讲外婆」）。可用长辈模式录几段，或在页面「编辑」弹窗把碎片视角改成同一个标签。
2. 配置大语言模型（OpenAI 兼容 Chat Completions）：页面底部「配置 / 大语言模型」展开填写 **base_url / api_key / model** → 「保存到本地」；或用接口 / 环境变量：
   ```bash
   curl -X PUT http://localhost:8000/api/settings/llm \
     -H "Content-Type: application/json" \
     -d '{"base_url":"https://api.openai.com/v1","api_key":"sk-...","model":"gpt-4o-mini"}'

   curl http://localhost:8000/api/settings   # xfyun 与 llm 都只回显掩码 / 是否已配置
   ```
3. 在页面「03 / AI 叙事」输入视角（默认取「01 / 一键录音」预设视角或列表中第一条已转写碎片的视角，右上角徽标实时显示该视角可用素材条数）→ 点 **「生成叙事」**。
4. 生成完成后结果**分两块**展示，与碎片列表上下排列、不融合：
   - **叙事正文**：模型按茨威格笔法、只用碎片中明确出现的事实与原话写成的正文；
   - **推断与补充**：模型为叙事连贯而想到、但未写入正文的内容，逐条标注「推断 / 补充」并写明依据的碎片编号或空白。
   两块上方显示本次使用的视角、碎片编号、模型名、接口与耗时；格式异常时显示黄色「格式提示」。
5. 命令行验收：
   ```bash
   # 用该视角下所有 transcript 非空的碎片（按 created_at 升序）生成一次
   curl -X POST http://localhost:8000/api/generate \
     -H "Content-Type: application/json" \
     -d '{"perspective":"外孙讲外婆"}'

   # 查看 AI 叙事日志（调用模型、耗时、成功/失败及原始错误信息）
   tail -n 20 data/llm_generate.log
   ```
6. 人工检查生成结果：
   - **叙事正文**中不出现碎片里没有的直接事实性断言（人名、地名、年份、职业、数字、事件、亲属关系等）；
   - **推断与补充**非空，且每一条都能追溯到具体碎片编号或明确标注为「推断」/ 空白；
   - 碎片里的方言词 / 口语表达在正文中至少保留一处原样引用（如「俺」「啥子」「巴适」）。
   - 提示词已内置硬性约束：「叙事正文中每一个非直接引语的描述性短语，必须能在碎片文本或原始音频转写中找到依据，否则必须归入推断部分」；若更换模型后仍出现“她内心深处的孤独”这类无碎片依据的概括，优先检查是否模型未遵守，并可在 `backend/app.py` 的 `NARRATIVE_SYSTEM_PROMPT` 中继续收紧（例如要求逐句标注碎片编号）。

**`POST /api/generate` 处理规则**：

- 请求体只接受 `perspective`（视角标签，必填，≤ 40 字）、`speaker`（可选，口述者；提供时按口述者聚合素材，≤ 80 字）、`subject_name`（可选，传主姓名，≤ 40 字）（`extra="forbid"`，多余字段 422；`speaker` 显式传空串 400）。
- 取数 SQL：普通模式 `WHERE trim(perspective) = ? AND trim(transcript) != '' ORDER BY created_at ASC, id ASC`；对比模式（传 `speaker`）`WHERE trim(speaker) = ? AND trim(transcript) != '' ORDER BY created_at ASC, id ASC`，此时 `perspective` 只作为本次写作的视角约束，不参与取数。没有可用碎片时返回 `400` 并说明原因（不会把空素材交给模型）。
- 未配置 LLM（缺 `base_url` 或 `model`）返回 `400`，提示到「配置 / 大语言模型」填写。
- 调用 `{base_url}/chat/completions`（`Authorization: Bearer {api_key}`，`api_key` 可为空用于本地模型；`stream: false`，`temperature: 0.3`；默认超时 180s，可用 `LLM_TIMEOUT` 调整）。若 base_url 已是完整地址或以 `/openai` 结尾（如 `https://text.pollinations.ai/openai`）则原样请求，否则追加 `/chat/completions`。
- 模型/网络/HTTP 错误返回 `502`，`detail` 形如 `大语言模型调用失败（HTTP_401）：<服务端原始 message>`，同时写入 `data/llm_generate.log`。
- 返回字段：`perspective`、`selection`（`"perspective"` / `"speaker"`）、`speaker`、`subject_name`、`perspective_rule`（本次实际使用的视角约束说明）、`model`、`endpoint`、`generated_at`、`elapsed_ms`、`fragment_count`、`fragment_ids`、`fragments[]`（素材快照）、`narrative`（叙事正文，原样）、`inferences[]`（逐条推断与补充）、`inferences_raw`、`warnings[]`（模型未按两块格式输出时的提示）、`usage`。
- 视角约束判定（`_perspective_rule`）：`perspective` 含「自述 / 自传 / 自白 / 自叙 / 讲自己…」→ 第一人称自述约束；含「讲 / 说 / 谈 / 忆 / 眼中的 / 记忆中的…」→ 第三人称转述约束（由该视角中承担「讲 / 说 / 忆」的叙述者来讲述传主）；都不命中 → 通用认知边界约束。对比模式下，`speaker` 只决定共用哪一组素材，`perspective` 只决定视角约束，**同组碎片各自调用一次**，后端不做结果合并、调和或缓存。
- 人物主体性：`subject_name`（传主姓名，如「张翠花」）写入 user prompt 的「人物主体性」要求——叙事正文优先直呼传主姓名「{name}」，关系称谓（外婆 / 妈妈 / 她）只作补充性指称；对比模式 user prompt 另含「对比要求：只按当前视角写出你的理解与侧重点，不必兼顾、调和或回应其他视角」。
- 解析规则：按 `【叙事正文】` 与 `【推断与补充】` 两个标记切分；正文去掉首尾空白与 Markdown 强调符号后原样返回，不做改写；推断部分按行（并兼容同一行内的「推断：… 补充：…」）拆成条目，去掉列表序号/圆点与 `**`，保留每条原文。若模型缺少某个标记，不伪造内容，而是在 `warnings` 中说明并把已得到的部分放入对应块。

## 验收（对比视角：同一组碎片 × 两个视角并排 + 原始底稿）

1. 准备同一口述者（同一 `speaker`）的 3—5 条 `transcript` 非空碎片。可在碎片列表「编辑」弹窗里把多条碎片的「口述者」统一为同一个人，例如 `张翠花（外婆）`。
2. 打开 <http://localhost:8000>，找到「04 / 对比视角」卡片：口述者默认取已转写碎片最多的那个人（也可手动输入或从下拉候选选择）；「人物姓名（传主）」自动从口述者去掉关系括注推导（如 `张翠花（外婆）` → `张翠花`），可手动改；右上角徽标显示该口述者的可用原始碎片条数。
3. 两个视角输入框默认分别为「外婆自述」与「妈妈讲外婆」；点击 **「生成视角 A」** 和 **「生成视角 B」**（两次独立请求，各带同一个 `speaker` 和同一个 `subject_name`，只换 `perspective`；可同时点击，模型响应通常需数十秒）。
4. 验收检查：
   - 两栏并排（≤ 900px 自动改为上下堆叠），分别显示朱砂视角标签「外婆自述」与「妈妈讲外婆」，标签下各有一份**叙事正文**与一份**推断与补充**；两块结果各自独立展示，推断不同时并列呈现、不做调和；
   - 两栏的素材行都写着同一组碎片编号（如 `#001 #010 #011 #012`），说明共用同一组原始碎片；
   - 两栏下方 **「原始底稿 · 该口述者的音频与原始转写」** 始终可见、可回放：每条原始碎片一个 `<audio controls>` 播放器 + 原样转写文本 + 碎片编号 / 方言标签 / 收录时间；播放任一音频时 `currentTime` 正常推进（播放期间列表不会被重绘打断）；
   - 人物主体性：两段叙事正文均优先用传主姓名（如「张翠花」）指称，而不是只用「外婆 / 她」；
   - 切换口述者会清空两栏旧结果、重新推导传主姓名并重画原始底稿；再次切回后旧叙事不会串到新口述者身上。
5. 命令行验收：
   ```bash
   # 同一组碎片（speaker 相同）分别生成两个视角；subject_name 为传主姓名
   curl -X POST http://localhost:8000/api/generate \
     -H 'Content-Type: application/json' \
     -d '{"speaker":"张翠花（外婆）","perspective":"外婆自述","subject_name":"张翠花"}'
   curl -X POST http://localhost:8000/api/generate \
     -H 'Content-Type: application/json' \
     -d '{"speaker":"张翠花（外婆）","perspective":"妈妈讲外婆","subject_name":"张翠花"}'

   # 校验：两次返回的 fragment_ids 相同；selection 均为 "speaker"；perspective_rule 分别为第一人称 / 第三人称约束
   tail -n 20 data/llm_generate.log   # 每次调用一条 [AI叙事] 日志（mode / perspective / speaker / subject / 碎片数 / 模型 / 耗时）
   ```
6. 本功能不做的事：不对两个视角的推断做合并、投票或「谁更准确」的裁决；不缓存生成结果（页面刷新后需重新生成）；`POST /api/generate` 不写库。

## 第 8 轮功能：视觉升级 · 家庭独立库 · 手机绑定 · 文字温度与传记画面

**视觉与导航（`frontend/theme.css`）**：保留「档案纸 + 墨色 + 朱砂」基调并升级为当代档案编辑部风格——顶部吸顶工作条（品牌印章、当前家庭切换、新建家庭、手机绑定状态）、章节吸顶导航（01 一键录音 / 02 碎片档案 / 03 传记生成 / 04 对比视角 / 05 家庭与手机）、更清晰的字号层级与卡片层次；窄屏（≤680px）工作条折行、导航横向滚动、家庭操作按钮两列等宽。

**每个家庭一个独立 SQLite 库**：
- 注册库 `data/fragments.db` 新增 `families` 表（家庭名、户主手机号、手机验证码哈希/过期、创建时间）；每个家庭对应 `data/families/family_{id}.db`（只含 `fragments` 表），互不相通。
- 首次启动时自动创建默认家庭 `id=1`「张翠花家」，并把旧版 `data/fragments.db` 的 `fragments` 原样复制进 `family_1.db`（保留 id 与时间戳，原库不动）。
- 所有碎片接口与 `/api/generate` 均接受 `family_id`（GET/PATCH 走查询参数，POST 走表单字段或 JSON，默认 1）；家庭不存在返回 `404`；`GET /api/families` 返回每个家庭的碎片数/已转写数/脱敏手机号/库路径；`POST /api/families {"name"}` 新建并立刻建库（`201`，重名/空名/超 30 字 `400`）。
- 前端顶部工作条与「05 / 家庭档案」卡片可切换/新建家庭；切换后清空上一家庭的生成结果与画面、重新按新家庭请求 `/api/fragments`；录音上传（`recorder.js`）与编辑、生成、画面请求都携带当前 `family_id`（默认记在 `localStorage['family-active-id']`）。

**手机号绑定（本地演示模式）**：
- `POST /api/families/{id}/phone/code {"phone"}`：校验 11 位大陆手机号（`^1[3-9]\d{9}$`），生成 6 位验证码，只存哈希与 5 分钟有效期；60 秒内重发返回 `429`；未接入短信网关，验证码写入 `data/phone_bind.log` 并在响应 `dev_code` 返回（`mode: "local_demo"`）。
- `POST /api/families/{id}/phone/verify {"phone","code"}`：校验哈希与有效期，通过后写入 `owner_phone` / `phone_verified_at` 并清空验证码；错误/过期 `400`。
- `DELETE /api/families/{id}/phone`：解除绑定。对外只返回脱敏号码（如 `138****8000`），不返回完整手机号。
- 页面右上角「绑定手机号」胶囊与家庭卡按钮打开绑定对话框：手机号 → 获取验证码 → 页面回显本地演示验证码并自动填入 → 验证并绑定 → 显示已绑定号码与时间，可解除绑定。

**文字温度（`warmth`，0—100）**：
- `/api/generate` 新增 `warmth`（默认 50，`ge=0, le=100`，越界 `422`）；分五档写入提示词：0—24 清冷·档案体、25—44 克制、45—64 温润、65—84 温暖、85—100 炽热；同时按 `0.2 + warmth/100*0.45` 调整采样温度（0.20—0.65）。
- 温度只改变语气、节奏与用词冷暖，**不改变事实边界**（不得添加碎片外事实或心理活动；心理阐释仍归入「推断与补充」）。响应新增 `warmth`、`warmth_label`、`warmth_description`、`sample_temperature`、`family_id`；日志记录 `warmth=…（档位）… temperature=…`。
- 页面「03 / 传记生成」与「04 / 对比视角」均提供温度滑杆与实时档位说明；生成结果 meta 里标注本次文字温度。

**传记画面（`POST /api/generate/illustration`）**：
- 请求体 `{"narrative","subject_name?","warmth?","family_id?"}`（`narrative` 必填 1—4000 字，`subject_name` ≤ 40 字）。`backend/illustration.py` 纯标准库生成 1200×800 SVG 水墨记忆画面：按叙事关键词选景（临水而居 / 田垄与老屋 / 纱厂与三班倒 / 街巷烟火 / 远山故道 / 老屋灯影），按文字温度从青灰冷调到赭红暖调混色，竖排传主姓名题签、朱砂「家」印与首句题句；同一输入与 seed 结果稳定，不依赖外部图片服务。
- SVG 落盘 `uploads/illustrations/illustration_{timestamp}_{rand}.svg`，返回 `url`、`filename`、`scene`、`scene_label`、`motifs`、`palette`、`width`、`height`、`warmth`、`warmth_label`、`generated_at`；日志写入 `data/llm_generate.log`（`[AI画面] ...`）。
- 页面「传记生成」结果下方新增「传记画面」区块：点击「生成画面」用当前叙事正文、传主姓名（自动取对比视角里的人物姓名或由口述者推导）与当前文字温度生成画面并展示，可下载 SVG；重新生成叙事会清空旧画面。
- 「03 / 传记生成」在请求 `/api/generate` 时也会自动附带 `subject_name`（如对比视角里的传主姓名），让普通视角的叙事同样优先以姓名指称传主。

**验收（本机 8000 端口实测）**：
```bash
# 家庭独立库
curl http://localhost:8000/api/families
curl -X POST http://localhost:8000/api/families -H "Content-Type: application/json" -d '{"name":"李秀兰家"}'
curl "http://localhost:8000/api/fragments?family_id=1"   # 张翠花家 5 条
curl "http://localhost:8000/api/fragments?family_id=2"   # 李秀兰家 []（独立库）

# 手机绑定（本地演示，验证码见响应 dev_code 与 data/phone_bind.log）
curl -X POST http://localhost:8000/api/families/1/phone/code -H "Content-Type: application/json" -d '{"phone":"13800138000"}'
curl -X POST http://localhost:8000/api/families/1/phone/verify -H "Content-Type: application/json" -d '{"phone":"13800138000","code":"<dev_code>"}'
curl -X DELETE http://localhost:8000/api/families/1/phone

# 文字温度 85 + 人物姓名
curl -X POST http://localhost:8000/api/generate -H "Content-Type: application/json" \
  -d '{"perspective":"外孙讲外婆","family_id":1,"warmth":85,"subject_name":"张翠花"}'

# 传记画面
curl -X POST http://localhost:8000/api/generate/illustration -H "Content-Type: application/json" \
  -d '{"narrative":"<叙事正文>","subject_name":"张翠花","warmth":85,"family_id":1}'
```
浏览器实测：默认家庭「张翠花家」；温度 85 显示「85 · 炽热」，生成 meta 含「文字温度 85（炽热）」、约 70s 返回正文与 4 条推断；点「生成画面」得到 1200×800 SVG（取景「纱厂与三班倒」，`naturalWidth=1200`）；手机绑定：错误手机号提示、正确手机号获取 `dev_code`、验证后右上角胶囊变绿显示 `138****8000`、家庭卡同步、解除绑定恢复；新建家庭「周明远家」→ 列表为空、库路径 `data/families/family_3.db`、原生成结果隐藏；切回张翠花家 → 5 条碎片、4 张原始底稿恢复；1440 与 390 宽均无横向溢出；无 JS 异常。

## 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/fragments` | 查询参数 `family_id`（默认 1）。按 `created_at DESC, id DESC` 返回该家庭数组；空库返回 `[]`。每条附带 `family_id`、`transcript_status` 与 `transcript_error` |
| `POST` | `/api/fragments` | `multipart/form-data`：`audio`（WAV，必填）、`speaker`、`perspective`、`dialect`、`family_id`（默认 1）。写入该家庭独立库，`201` + 完整记录，同时后台线程启动讯飞听写 |
| `GET` | `/api/fragments/{id}` | 查询参数 `family_id`。单条记录 + 转写状态；不存在 `404` |
| `PATCH` | `/api/fragments/{id}` | 查询参数 `family_id`。家属端编辑 `speaker` / `perspective` / `dialect`；**不接受 `transcript`**；返回更新后的完整记录 |
| `GET` | `/api/families` | 家庭列表：`id / name / owner_phone_masked / phone_bound / phone_verified_at / fragment_count / transcribed_count / database / created_at` |
| `POST` | `/api/families` | JSON `{"name"}` 新建家庭并创建 `data/families/family_{id}.db`；`201` |
| `GET` | `/api/families/{id}` | 单个家庭详情与手机绑定状态；不存在 `404` |
| `POST` | `/api/families/{id}/phone/code` | JSON `{"phone"}` 发送绑定验证码（本地演示模式，响应含 `dev_code` 与 `mode: "local_demo"`；60 秒内重发 `429`） |
| `POST` | `/api/families/{id}/phone/verify` | JSON `{"phone","code"}` 校验并绑定手机号，返回家庭详情 |
| `DELETE` | `/api/families/{id}/phone` | 解除手机号绑定 |
| `POST` | `/api/generate` | JSON `perspective`（必填）、`speaker?`、`subject_name?`、`warmth?`（0—100，默认 50）、`family_id?`（默认 1）。普通模式按 `perspective` 取素材；对比模式按 `speaker` 取同一组素材。返回 `narrative`、`inferences[]`、`warmth`、`warmth_label`、`sample_temperature`、`perspective_rule`、`fragment_ids` 等 |
| `POST` | `/api/generate/illustration` | JSON `narrative`（必填）、`subject_name?`、`warmth?`、`family_id?`。生成本地 SVG 水墨记忆画面，返回 `url`、`scene_label`、`motifs`、`palette`、`warmth` 等 |
| `GET` | `/api/settings` | 本地配置概览：`{"xfyun": {...}, "llm": {...}}`，只含是否已配置、来源、布尔标记与掩码，**不回传明文密钥** |
| `PUT` | `/api/settings/xfyun` | JSON 保存讯飞凭据到 SQLite `settings` 表，留空或省略保持原值；返回脱敏概览 |
| `PUT` | `/api/settings/llm` | JSON 保存大语言模型配置 `{"base_url","api_key","model"}`；`base_url` 须 http/https；返回脱敏概览 |
| `GET` | `/api/health` | 健康检查（含 `families_dir`、`family_count`） |
| `GET` | `/uploads/audio/<文件名>` | 静态访问已保存的 WAV（`audio/wav`，支持 Range 拖动回放） |
| `GET` | `/uploads/illustrations/<文件名>` | 静态访问生成的传记画面 SVG |

**POST 处理规则**：

- 校验 `audio` 必须是 RIFF/WAVE（≥ 44 字节），否则 `400`；缺 `audio` 字段 `422`；超过 50MB `413`。
- 落盘为 `uploads/audio/fragment_{YYYYMMDD_HHMMSS_mmm}.wav`（服务器本地时间毫秒级，重名自动顺延）。
- `audio_path` 存相对项目根目录的路径 `uploads/audio/fragment_xxx.wav`；`transcript` 初始为空字符串 `""`；`speaker` / `perspective` / `dialect` 去首尾空格后入库。
- 入库失败会删除已落盘文件；成功后立即返回 `201`，同时把该 WAV 交给后台线程调用讯飞听写（不阻塞 POST 响应）。成功返回示例：

```json
{
  "id": 1,
  "audio_path": "uploads/audio/fragment_20261220_113304_421.wav",
  "transcript": "",
  "speaker": "李秀兰 · 退休教师",
  "perspective": "妈妈讲外婆",
  "dialect": "henanese",
  "created_at": "2026-12-20T03:33:04.431Z",
  "transcript_status": "processing"
}
```

**转写状态 `transcript_status`**（`GET /api/fragments` 与 `GET /api/fragments/{id}` 都带）：

| 值 | 含义 |
|---|---|
| `done` | `transcript` 已有文本 |
| `processing` | 后台正在调用讯飞听写 |
| `error` | 讯飞/握手返回错误；`transcript_error` 为 `{"code","message","sid"}`（如 `HTTP_401`、`11200` 等） |
| `skipped` | 三项凭据未配置，跳过转写（`code: NOT_CONFIGURED`） |
| `empty` | 已转写但未识别到文字（`code: EMPTY_RESULT`，录音过短或没有清晰人声） |

命令行直接上传示例（需要 python-multipart，已写入 requirements.txt）：

```bash
curl -X POST http://localhost:8000/api/fragments \
  -F "audio=@some.wav;type=audio/wav" \
  -F "speaker=李秀兰 · 退休教师" \
  -F "perspective=妈妈讲外婆" \
  -F "dialect=henanese"
```

## 长辈一键录音

**家属预设页（主页面「01 / 一键录音」）**：填写口述者、视角并选方言预设，点「进入长辈模式」。预设会同时写入地址栏 URL 参数与 `localStorage`，长辈模式页面按「URL 参数 > localStorage > 默认值」读取：

- 进入后地址栏变为 `/?elder=1&speaker=李秀兰+·+退休教师&perspective=妈妈讲外婆&dialect=henanese`（正常退出时恢复为 `/`）。
- 直接打开带 `?elder=1&speaker=...&perspective=...&dialect=xxx` 的链接会跳过主页面直接进入长辈模式（适合把链接发到长辈的设备上）；按 `Esc` 退出并清掉参数。
- 无参数打开主页面时，会用上次保存在 `localStorage`（键 `family-recorder-preset`）的值回填输入框。

| 可选预设 | 传入的 `dialect` 值 |
|---|---|
| 普通话（默认） | `mandarin` |
| 河南话 | `henanese` |
| 四川话 | `sichuanese` |

**长辈模式交互**：进入后全屏只显示静态方言标签 + 超大圆形按钮（无任何可编辑控件）。点一下开始录音 → 按钮变红、计时 `mm:ss`、实时音量条；再点一下停止 → 显示「已记下」→ 自动上传保存 → 约 1.5 秒后进入「03 / 保存」（显示保存结果与回放播放器）。停止后不需要任何文字确认。

**保存逻辑（`recorder.js`）**：停止时把 WAV Blob 暂存在 `window.blob` / `window.lastRecording.blob`，随即自动 `FormData` POST `/api/fragments`（`audio` = `fragment_{时间戳}.wav`、`speaker`、`perspective`、`dialect`）。成功后派发 `family:fragments-changed` 事件让 `app.js` 立即刷新碎片列表，并进入保存页。保存失败会在按钮下方提示原因并提供「重试保存」（复用内存中的 Blob，不会丢失录音）。

**采集实现（`frontend/recorder.js`）**：

| 环节 | 实现 |
|---|---|
| 权限 | 在按钮点击事件内调用 `navigator.mediaDevices.getUserMedia({ audio: true })`；首次弹窗授权，之后由浏览器按 origin 缓存，不再重复弹窗 |
| 采样率 | `new AudioContext({ sampleRate: 16000 })`；若浏览器不支持指定采样率抛错，则退回默认采样率创建，停止后用线性插值手动重采样到 16000Hz |
| PCM 采集 | `createScriptProcessor(4096, 1, 1)`（缓冲区 4096、单声道），`onaudioprocess` 里拷贝 `inputBuffer.getChannelData(0)` 的 Float32 数据；`outputBuffer` 写 0 静音防回声；连接到 `destination` 以驱动回调 |
| 实时音量条 | 额外挂一个 `AnalyserNode`，每帧取时域数据算 RMS → dB → 0..1，驱动进度条宽度（仅用于展示，不影响 PCM） |
| 编码 | 停止后合并 Float32 分块 →（必要时）重采样 16kHz → Float32 转 Int16（小端）→ 拼 44 字节 RIFF/WAVE 头（PCM=1、单声道、16000Hz、16bit）→ `new Blob([buffer], { type: 'audio/wav' })` |
| 暂存与上传 | `window.blob` / `window.lastRecording`；停止后自动 `FormData` 调 `POST /api/fragments`，成功后 `window.lastSavedFragment` 与 `lastRecording.record` 保存服务端返回的完整记录 |
| 刻意不用 | `MediaRecorder`（默认输出 WebM/Opus，不符合讯飞听写 16kHz / 16bit / 单声道 PCM 要求） |

**退出方式**：`Esc` 或浏览器返回键退出长辈模式 / 保存页；保存页有「再录一段」「返回档案」。权限被拒绝、没有麦克风、被占用等异常会在按钮下方显示中文提示并回到待机状态。

## 讯飞语音听写（流式版）

**配置（三选一，优先级从高到低）**

1. 页面底部「配置 / 讯飞听写」面板，或 `PUT /api/settings/xfyun`：写入 `data/fragments.db` 的 `settings` 表（键 `xfyun_app_id` / `xfyun_api_key` / `xfyun_api_secret`）。
2. 进程环境变量：`XFYUN_APPID`、`XFYUN_API_KEY`、`XFYUN_API_SECRET`。
3. 项目根目录 `.env`（`KEY=VALUE` 格式，同名键）。

凭据只在后端读取使用，前端与 `GET /api/settings` 只拿到掩码（如 `77ec••••••d201`）。`.env`、`data/*.db`、`data/*.log` 已加入 `.gitignore`。

```bash
# 命令行写入本地配置示例（留空字段保持原值）
curl -X PUT http://localhost:8000/api/settings/xfyun \
  -H "Content-Type: application/json" \
  -d '{"app_id":"你的APPID","api_key":"你的APIKey","api_secret":"你的APISecret"}'

curl http://localhost:8000/api/settings   # 只返回掩码与 configured / source
```

**调用流程（`backend/xfyun_iat.py`，纯标准库实现）**

| 步骤 | 实现 |
|---|---|
| 读取 PCM | `wave` 读取 WAV 裸 PCM，校验 16000Hz / 16bit / 单声道，否则抛 `WAV_FORMAT` / `WAV_INVALID` |
| 鉴权签名 | `host`、RFC1123 GMT `date`、`GET /v2/iat HTTP/1.1` 拼出 `signature_origin` → APIKey+APISecret 的 HMAC-SHA256 → Base64 得 `signature`；再拼 `api_key="…", algorithm="hmac-sha256", headers="host date request-line", signature="…"` 并 Base64 得 `authorization`，作为 query 拼到 `wss://iat-api.xfyun.cn/v2/iat` |
| WebSocket | 标准库 `socket` + `ssl` 完成握手（校验 101；非 101 读取响应体并抛 `HTTP_<状态码>` + 服务端原文），文本帧按 RFC 6455 掩码发送，自动合并分片、回 pong、处理 close |
| 方言 → accent | `mandarin → mandarin`、`henanese → henanese`、`sichuanese`（及历史值 `lmz`）`→ lmz`；未知值回退 `mandarin` 并打印警告 |
| 分帧发送 | 每帧 1280 字节 PCM（40ms），Base64 放入 `data.audio`（`format: audio/L16;rate=16000`、`encoding: raw`）。第一帧 `status: 0`（同时带 `common.app_id` 与 `business: {language:"zh_cn", domain:"iat", accent}`），中间帧 `status: 1`，最后一帧 `status: 2`；帧间隔默认 40ms（可用 `XFYUN_IAT_INTERVAL` 调整），整段一次发完，不做实时流式 |
| 拼接结果 | 逐帧读取 JSON，取 `data.result.ws[].cw[].w` 按顺序拼接；收到 `data.status == 2` 结束，写入 `fragments.transcript` |

**错误与日志**：

- 讯飞响应 `code != 0`、握手失败、超时、WAV 格式不符等都会抛出 `XfyunIatError(code, message, sid)`，由后台线程统一 `logger.error` 记录到后端控制台与 `data/xfyun_iat.log`，格式：`[讯飞听写] 错误 id=<碎片id> code=<错误码> message=<原始描述> sid=<sid>`。
- 同时该错误保存在内存并随 `GET /api/fragments/{id}` 的 `transcript_error` 返回，页面「转写文本」列直接显示「转写失败 + code · message」。
- 未配置凭据时记录 `NOT_CONFIGURED`（状态 `skipped`）；音频里没有可识别语音时记录 `EMPTY_RESULT`（状态 `empty`）。

**降级方案（若线上持续卡住/超时）**：先用 `ffmpeg -i input.wav -f s16le -ac 1 -ar 16000 out.pcm`（或浏览器离线转码）得到 16kHz 裸 PCM，再按每帧 3200–6400 字节分帧发送；`backend/xfyun_iat.py` 的 `FRAME_BYTES`（默认 1280 字节）与 `XFYUN_IAT_INTERVAL` 可按需调整。

## 大语言模型（AI 叙事，OpenAI 兼容）

**配置（三选一，优先级从高到低）**

1. 页面底部「配置 / 大语言模型」面板，或 `PUT /api/settings/llm`：写入 `data/fragments.db` 的 `settings` 表（键 `llm_base_url` / `llm_api_key` / `llm_model`）。
2. 进程环境变量：`LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL`。
3. 项目根目录 `.env`（同名键）。

`base_url` 与 `model` 必填，`api_key` 可留空（本地模型 / 免密钥网关）；`GET /api/settings` 只返回 `llm.api_key_masked` 与 `configured` / `source`。另外可用 `LLM_TIMEOUT`（秒，默认 180）调整单次生成等待上限。

**系统提示词（`backend/app.py` 的 `NARRATIVE_SYSTEM_PROMPT`）**

- 角色与笔法：以斯蒂芬·茨威格心理传记笔法写作的叙事者——不罗列生平事件，而是从碎片中选取揭示人物性格的瞬间，追问内在动机、矛盾与选择；具体、有场景感，避免“善良”“坚强”“伟大”这类概括性形容词。
- 固定输出格式，不得合并：先 `【叙事正文】`（只使用碎片中明确出现的事实、原话和细节；心理阐释、场景连接、氛围描写、因果推断一律不得写入），后 `【推断与补充】`（逐条列出未写入正文、但为了叙事连贯而想到的内容，每条标注“推断”或“补充”，并说明基于哪条碎片或哪个空白）。
- 视角约束：严格以指定视角的认知边界叙述，不写入该视角不可能知道的信息；碎片中的方言词汇或口语表达至少保留一处原样引用，不全部转成标准书面语。
- 补充硬性要求：**叙事正文中每一个非直接引语的描述性短语，必须能在碎片文本或原始音频转写中找到依据，否则必须归入推断部分**；正文不得出现碎片中没有的具体事实（人名、地名、年份、职业、事件、数字、亲属关系等），也不把不同碎片中未说明是同一对象的事物直接合并；按视角转换称呼时只能换称谓、不能换所指的人（如「你妈」不能写成「我」）；引号内必须逐字照录碎片原文，不得改写人称代词或方言词；正文要写成连贯的叙事散文，可保留一两处方言原话引用，但不得整段照抄或逐条罗列碎片；`【推断与补充】` 至少 2 条，每条单独一行，以“推断：”或“补充：”开头并写明依据的碎片编号（如 `#001`）或空白之处，不得只写“无”。

**调用与日志**：标准库 `urllib.request` 调用 `POST {base_url}/chat/completions`，`Authorization: Bearer {api_key}`（key 为空则不带），请求体 `model / messages[system,user] / stream:false / temperature`（采样温度随文字温度在 0.20—0.65 之间变化）；读取 `choices[0].message.content`。请求、耗时、字数、错误码与服务端原始报错均写入控制台与 `data/llm_generate.log`（`[AI叙事] ...`）。

## 数据库

**两层存储**：

- 注册库 `data/fragments.db`：`families` 表（家庭名录与手机绑定）+ `settings` 表（全局讯飞 / LLM 配置，所有家庭共用同一套模型配置）；旧版遗留的 `fragments` 表保留不再读写（首次启动时已复制进 `family_1.db`）。
- 家庭库 `data/families/family_{id}.db`：每个家庭一个独立 SQLite 文件，表 `fragments`（结构同上），互不相通；新建家庭时自动创建。

注册库 `families` 表：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | INTEGER PK AUTOINCREMENT | 家庭 id，同时决定库文件名 `family_{id}.db` |
| `name` | TEXT | 家庭名称（如「张翠花家」） |
| `owner_phone` | TEXT | 已验证的户主手机号（仅后端内部使用，接口只回脱敏值） |
| `phone_verified_at` | TEXT | 绑定时间（UTC ISO-8601） |
| `phone_code_hash` / `phone_code_expires_at` / `phone_code_sent_at` | TEXT | 最近一次短信验证码的 SHA-256 哈希、过期时间与发送时间（不存明文验证码） |
| `created_at` | TEXT | 创建时间 |

家庭库 `fragments` 表：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | INTEGER PK AUTOINCREMENT | 自增主键 |
| `audio_path` | TEXT | 相对项目根目录的音频路径，如 `uploads/audio/fragment_20261220_113304_421.wav` |
| `transcript` | TEXT | 转写文本，初始为空字符串 |
| `speaker` | TEXT | 口述者标签（姓名+身份，如「王秀兰 · 外婆」，之后可改） |
| `perspective` | TEXT | 视角标签，如「妈妈讲外婆」 |
| `dialect` | TEXT | 方言参数：`mandarin` 普通话 / `henanese` 河南话 / `sichuanese` 四川话（历史值 `lmz` 保留原样展示） |
| `created_at` | TEXT | 收录时间（UTC ISO-8601，页面按本地时间展示） |

表 `settings`（本地配置，保存讯飞听写凭据与大语言模型配置）：

| 字段 | 类型 | 说明 |
|---|---|---|
| `key` | TEXT PRIMARY KEY | 讯飞：`xfyun_app_id` / `xfyun_api_key` / `xfyun_api_secret`；LLM：`llm_base_url` / `llm_api_key` / `llm_model` |
| `value` | TEXT | 配置值（明文仅存本机数据库，接口不回传） |
| `updated_at` | TEXT | 最近更新时间（UTC ISO-8601） |

服务启动时会幂等执行 `schema.sql`（`CREATE TABLE IF NOT EXISTS`），不会清空已有数据。也可单独初始化：

```bash
python -m backend.database
```

## 当前范围

1. 项目目录结构：`backend/`、`frontend/`、`uploads/audio/`
2. SQLite 数据库 `data/fragments.db` 与 `fragments`、`settings` 表
3. 碎片列表页面：展示记录（倒序），每条带 `<audio controls>` 回放播放器、口述者 / 视角 / 方言胶囊标签、原样转写文本（每条可展开 / 收起全文，不润色、不改标点）、收录时间；转写文本列同时展示听写中 / 成功文本 / 失败错误码
4. 长辈一键录音：家属预设（口述者 / 视角 / 方言，经 URL 参数 + localStorage 传入）→ 全屏圆按钮 → 16kHz/16bit/单声道 WAV Blob；长辈模式与保存页只读，无编辑入口
5. 家属端编辑：`PATCH /api/fragments/{id}` + 页面编辑弹窗，可修改并保存 `speaker` / `perspective` / `dialect`；`transcript` 接口层禁止修改（422），页面保留原始转写
6. `POST /api/fragments`：multipart 上传 WAV → `uploads/audio/fragment_{timestamp}.wav` 落盘 + 入库 → 返回完整记录；前端停止后自动上传，成功进「已记下 / 保存」页并刷新列表
7. 讯飞语音听写（流式版）：`POST` 保存后后台线程读取 WAV PCM → WebSocket 连 `wss://iat-api.xfyun.cn/v2/iat` → 按 `dialect` 传 `accent` → `ws[].cw[].w` 拼接写入 `transcript`；失败时错误码 `code` / `message` 打印到后端日志与 `data/xfyun_iat.log`，并在页面与 `GET /api/fragments/{id}` 可见
8. 本地配置：页面「配置 / 讯飞听写」与「配置 / 大语言模型」面板 + `GET /api/settings` / `PUT /api/settings/xfyun` / `PUT /api/settings/llm`，凭据存本地 SQLite `settings` 表（或环境变量 / `.env`），不回传明文
9. AI 叙事生成：`POST /api/generate` 按 `perspective` 聚合 `transcript` 非空的碎片（`created_at` 升序）→ 拼接素材 → 调用 OpenAI 兼容大语言模型 → 返回并展示分开的「叙事正文」与「推断与补充」（茨威格心理传记笔法系统提示词 + 无依据描述短语归入推断的硬性约束）；日志写入 `data/llm_generate.log`
10. 对比视角：「04 / 对比视角」卡片按口述者（`speaker`）聚合同一组原始碎片，分别以两个 `perspective`（默认「外婆自述」「妈妈讲外婆」）各自调用一次 `/api/generate`，两栏并排展示叙事正文与推断与补充（不调和、不合并）；下方「原始底稿」始终保留同一组碎片的 `<audio controls>` 与原始转写；支持「人物姓名（传主）」`subject_name`，提示词要求优先以姓名指称传主，保留人物主体性
11. 页面设计升级：顶部吸顶工作条（印章品牌、家庭切换、新建家庭、手机绑定状态）+ 章节导航 + 重订的纸张/墨色/朱砂 tokens、字号层级、卡片层次与移动端布局（`frontend/theme.css`）
12. 每个家庭一个独立数据库：`data/families/family_{id}.db` + 注册库 `families` 表 + 自动迁移旧数据；全接口支持 `family_id`；页面可切换 / 新建家庭，切换后清空旧结果并按新家庭重载
13. 手机号绑定：`/api/families/{id}/phone/code · verify · DELETE`，验证码哈希存储、5 分钟有效、60 秒重发冷却、只回脱敏号码；页面右上角胶囊与家庭卡打开绑定对话框（本地演示模式：验证码回显并写入 `data/phone_bind.log`）
14. 文字温度与传记画面：`/api/generate` 新增 `warmth` 0—100（五档提示词 + 采样温度 0.20—0.65，只改语气不改事实边界）；`/api/generate/illustration` 生成 1200×800 本地 SVG 水墨记忆画面（按关键词取景 + 按温度混色 + 姓名题签）；「03 / 传记生成」结果分正文 / 推断 / 画面三块，可下载 SVG
15. GitHub Pages 静态演示页：`docs/index.html`（复用 `theme.css`，内置样例叙事、两段示例音频、可拖动的文字温度与三张样例画面、模拟绑定手机与新建家庭）

尚未实现：碎片删除、转写失败后的一键重试、实时流式听写（当前为保存后整段分帧发送）、编辑后按新方言重跑转写、叙事结果持久化 / 历史版本、按碎片编号自动校验叙事正文的引用忠实度、对比视角结果导出 / 多视角（超过两个）并排、真实短信网关与登录鉴权（当前手机绑定为本地演示模式）、家庭重命名 / 删除、云端同步。
