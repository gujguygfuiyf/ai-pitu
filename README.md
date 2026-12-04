# AI P图（网页版 Demo）

浏览器里实时美颜，加上用一句话改图。

- **美颜**完全在浏览器里完成，照片不上传。用 MediaPipe 识别人脸关键点，再用 WebGL 着色器处理：磨皮、美白、红润、清晰、瘦脸、大眼。
- **一句话改图**交给后端。后端可以调用云端模型（阿里云百炼、fal.ai、Google Gemini、MiniMax），也可以在自己的显卡上跑 Qwen-Image-Edit-2511：本机用 ComfyUI，或者在租来的 A100 上用 diffusers。
- **锁定五官**：换背景或换衣服之后，把原来的脸对齐、调色后贴回去，保证"还是本人"。用哪个引擎都能开。
- 每次应用美颜或改图都会生成一个版本，点缩略图就能回到任意一步；拖动画面上的分割线可以对比前后。

## 目录

```
ai-pitu/
├── frontend/                React + Vite + TypeScript
│   ├── src/lib/beauty/      美颜：着色器、皮肤蒙版、瘦脸/大眼控制点、WebGL 渲染器
│   ├── src/lib/facePaste.ts 锁定五官（对齐 + 调色 + 羽化贴回）
│   ├── src/lib/api.ts       调后端：提交任务、轮询进度
│   ├── src/components/      对比视图、美颜面板、改图面板、历史记录
│   └── tests/               美颜和贴回的渲染测试（无头 Chrome）
└── backend/                 FastAPI
    ├── app/engines/         云端：dashscope / fal / gemini / minimax；本机：comfyui / diffusers；调界面用：mock
    ├── workflows/           ComfyUI 工作流说明（API 格式的工作流放这里）
    └── tests/               pytest（含假的 ComfyUI 和假的云端服务）
```

## 最快的跑法：云端模型

不用装 ComfyUI，不用下十几 GB 的模型，也不占显卡。Mac 上就能跑，按张付费。

1. 选一家云端服务（见下一节），注册并创建 API Key。
2. 启动后端：

   ```bash
   cd backend
   python3 -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
   pip install -r requirements.txt
   cp .env.example .env
   ```

   打开 `backend/.env`，改两行，比如用 MiniMax（国际站、国内站的 Key 都行，后端会自己识别）：

   ```
   ENGINE=minimax
   MINIMAX_API_KEY=sk-你的key
   ```

   用阿里云百炼就改成 `ENGINE=dashscope` 和 `DASHSCOPE_API_KEY=...`，其他服务同理，变量名见 `.env.example`。

   然后运行 `python run.py`，打开 `http://127.0.0.1:8765/api/health`，看到 `"ready": true` 就好了。

3. 启动前端：

   ```bash
   cd frontend
   npm install                   # 会自动把 MediaPipe 的 WASM 拷到 public/
   npm run fetch-model           # 把人脸模型（约 4 MB）下载到本地，可选但推荐
   npm run dev                   # 打开 http://localhost:5173
   ```

   前端开发服务器会把 `/api` 转发到 8765 端口。没有运行 `fetch-model` 的话，页面会直接从 Google 下载人脸模型；在访问不了 Google 的网络里，先在能访问的网络里运行一次 `fetch-model`。

只想调界面、不想花钱的话，保持 `ENGINE=mock`：不调用模型，只返回调色后的图片。

API Key 只放在后端的 `.env` 里，浏览器拿不到。`.env` 已经写进 `.gitignore`，不会被提交到 GitHub。

## 选哪家云端

下面是 2026 年 12 月初查到的价格，按输出约 100 万像素（`CLOUD_RESOLUTION=1k`）计算。价格会变，以各家官网为准。

| 服务 | `.env` 设置 | 默认模型 | 每张大约多少钱 | 适合 |
|---|---|---|---|---|
| 阿里云百炼 | `ENGINE=dashscope` | `qwen-image-3.0-pro` | 0.25 元（北京、法兰克福等），新加坡 0.30 元；3.0 系列另收输入图 0.02 元 | 中文指令；以后做国内产品；同一个 Key 能换多个 Qwen 模型 |
| | | `qwen-image-2.1-turbo` | 0.10 元（新加坡 0.11 元） | 最便宜、最快，先试效果 |
| fal.ai | `ENGINE=fal` | `fal-ai/qwen-image-edit-2511` | $0.03／百万像素，即每张约 $0.03 | 和本机方案同一个开源模型，结果可以对照；也能换 fal 上的其他模型 |
| Google Gemini | `ENGINE=gemini` | `gemini-3-pro-image`（Nano Banana Pro，默认） | $0.134 | 画质最好，最复杂的编辑；换装、换背景时人物一致性强 |
| | | `gemini-3.1-flash-image`（Nano Banana 2） | $0.067 | 更快、更便宜 |
| | | `gemini-3.1-flash-lite-image`（Nano Banana 2 Lite） | 最便宜 | 只支持 1K，不擅长多轮编辑 |
| MiniMax | `ENGINE=minimax` | `MiniMax-H3-Image` | 约 $0.027（官方按 token 计费的估算，随指令长度浮动）；Token Plan 套餐的 Key 也能用，见下 | 已有 MiniMax 账号；评测说人像皮肤质感自然、不过度磨皮 |
| | | `MiniMax-H3-Image-Highspeed` | 约 $0.045 | 更快 |

注册和地域：

- **阿里云百炼**：API Key 只能用在创建它的地域。国际站默认新加坡，`DASHSCOPE_BASE_URL` 保持默认就行。也可以选法兰克福，地址格式见 `.env.example`；国内站用北京地址，新开通的 Qwen 图像模型各送 10 张免费额度（只有北京有，90 天内有效）。
- **fal.ai**：在后台创建 Key，填到 `FAL_KEY`。换别的模型时改 `FAL_MODEL`，如果报参数错误，看看 `.env.example` 里 `FAL_IMAGE_FIELD` 的说明。
- **Google Gemini**：在 Google AI Studio 创建 Key。图像模型没有免费额度，要给项目开通结算才能用。Gemini API 在中国大陆不能用，以后后端放在国内的话，选阿里云百炼。
- **MiniMax**：Key 只能用在申请它的站点（国际站 `api.minimax.io` 或国内站 `api.minimax.cn`）。`MINIMAX_BASE_URL` 留空时后端自己识别：先试国际站，被拒就换国内站。被拒是立刻返回的 401，不生成也不扣费，找到后就一直用那个站点。套餐 Key（`sk-cp-` 开头）可以直接用，费用从套餐额度里扣；如果你的套餐档位不含 H3-Image，会报"套餐档位不支持这个模型"（错误码 2068），这时换按量付费的 Key。
  2026-12-04 用国内站的 Token Plan Key 实测过：国际站 1 秒内返回 401（`invalid api key (2049)`），国内站约 15 秒把 900×1100 的照片改好，返回 912×1120 的 JPEG。指令是"把背景换成傍晚的海边，给他戴上一副圆框眼镜，其他保持不变"，背景和眼镜都按要求改了，人物没变。

### 用云端之前要知道的

- **照片会离开你的电脑**：点「开始改图」后，照片经后端发给你选的服务，界面上会写明发给了谁。美颜不受影响，始终在浏览器里完成。如果以后给别人用，要在隐私说明里写清楚这一点，在德国还要考虑 GDPR。
- **数据政策各家不同**：Google 的价格页写明，付费层的数据不会用来改进他们的产品。阿里云百炼的结果图片链接 24 小时后失效，后端拿到结果后会马上下载。
- **内容审核**：三家都有审核，个别照片或指令会被拒绝，界面会显示具体原因（比如百炼的 `DataInspectionFailed`、Gemini 的 `IMAGE_SAFETY`）。
- **随机种子**：百炼和 fal 支持固定种子复现结果；Gemini 和 MiniMax 不支持，界面会自动隐藏种子选项。
- **MiniMax 的几个特点**：它总会先把你的指令自动改写一遍（关不掉），改写后的指令可能比你写的多改一些东西，换背景、换衣服时建议打开"锁定五官"。同一个请求只要服务端生成成功就会计费，客户端断开也算，所以后端不会自动重试，最长会等 10 分钟。
- **MiniMax 不能本机跑**：H3-Image 虽然开放了权重，但许可证不覆盖欧盟、英国、美国和韩国，在德国不能下载到自己电脑上用。API 受平台条款约束，从欧盟调用有没有限制，官方没写清楚，以实际调用为准。
- **水印**：Gemini 生成的每张图都带不可见的 SynthID 水印。后端调用百炼时设了 `watermark: false`。

## 在天选6 Pro 上跑本机模型（ComfyUI）

RTX 5070 Laptop 只有 8GB 显存，放不下 20B 的完整模型，所以用 GGUF 量化版加 ComfyUI。ComfyUI 会自动把一部分权重放到内存里。

1. 按 [backend/workflows/README.md](backend/workflows/README.md) 准备好 ComfyUI、模型和 API 格式的工作流。
2. 改 `backend/.env`：

   ```
   ENGINE=comfyui
   COMFY_URL=http://127.0.0.1:8188
   ```

3. Windows 上启动后端：

   ```powershell
   cd backend
   python -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements.txt
   python run.py
   ```

改图速度取决于选的量化档位和内存大小，我没有在这台电脑上实测过。Lightning 4 步 LoRA 比官方的 40 步快很多，建议先用它。

## 租 A100 跑全精度（diffusers）

```bash
cd backend
pip install torch --index-url https://download.pytorch.org/whl/cu128
pip install -r requirements-diffusers.txt
cp .env.example .env
# 改 .env：ENGINE=diffusers，OFFLOAD=none（80GB 显卡）或 model（40GB）
python run.py
```

- 第一次启动会从 Hugging Face 下载约 58GB 的模型。加载完成前，`/api/health` 显示"正在加载"，这时提交的任务会排队等加载结束。
- 默认 `DIFFUSERS_PRESET=lightning`：4 步、CFG 1、Lightning LoRA，调度器参数和 Qwen-Image-Lightning 官方脚本一致。想用官方 40 步就改成 `full`。
- 前端连远程后端有两种方式：在本机执行 `ssh -L 8765:127.0.0.1:8765 你的服务器`，前端就什么都不用改；或者在「一句话改图 → 高级设置 → 后端地址」里填服务器地址，同时在后端 `.env` 里设 `HOST=0.0.0.0`。

## 部署成一个网址

```bash
cd frontend && npm run build
cd ../backend && python run.py
```

`frontend/dist` 存在时，后端会把前端一起托管，打开 `http://<主机>:8765` 就是完整的应用。

- **多模型自由切换**：在 `backend/.env`（或云端环境变量）中设置 `EXTRA_ENGINES=gemini`（或任意其他已配置 Key 的云端引擎），前端「一句话改图」面板会自动出现引擎切换卡片与模型版本下拉框（例如同时启用 `MiniMax` 与 `Google Gemini`）。
- **一键部署到公网（Render / Docker）**：仓库已包含多阶段 `Dockerfile` 与 `render.yaml`（自动打包前端、MediaPipe 模型与 FastAPI 后端）。在 Render 导入本仓库后，只需在环境变量中填入 `MINIMAX_API_KEY` / `GEMINI_API_KEY` 即可获得公网 HTTPS 域名，密钥始终保存在服务端不会暴露给浏览器。

## 工作原理

**美颜**（`frontend/src/lib/beauty/`）

```
照片 ─▶ 双边滤波（横）─▶ 双边滤波（竖）─▶ 合成 ─▶ 变形 ─▶ 屏幕
                                         │          │
              皮肤蒙版（脸部轮廓减去眼、眉、嘴，羽化）  瘦脸 / 大眼控制点（来自人脸关键点）
```

- **磨皮**：双边滤波只模糊颜色相近的像素，能抹掉毛孔和痘印，眼睛、头发的边缘不受影响。另外会保留 28% 的细节，避免塑料感。双边滤波的结果会缓存，拖滑杆时只重跑后两步。
- **美白**：用对数曲线提亮肤色。判断"是不是皮肤"时加了亮度门槛，因为深棕色头发的色度和皮肤很像，不加门槛头发会被提亮发灰。
- **瘦脸 / 大眼**：局部平移和局部放大，衰减函数是 (1−d²/r²)²。这个函数在圆的边界处斜率为 0，所以不会出现接缝。经典的 Gustafsson 公式在位移远小于半径时，会在边界内 1 像素处从 0 跳到 0.6 左右，这正是瘦脸的情况，背景上会出现断层。

**改图后端**（`backend/app/`）：任务排进内存队列，一次只跑一张；前端每 0.6 秒查一次进度。各引擎的输出尺寸会被修整到和原图完全相同的宽高比（只在差别很小时裁掉几个像素），这样前后对比能严丝合缝。

- **云端引擎**：照片先缩到约 100 万像素再上传，既快又省钱。百炼请求里明确指定和原图同比例的输出尺寸；MiniMax 也明确指定输出尺寸（它默认会出 4K 图，又慢又贵）；fal 先把照片传到它的 CDN，再排队，按排队和生成状态显示进度；百炼、Gemini 和 MiniMax 不报告进度，进度条按时间缓慢前进，但不会走到头。MiniMax 没指定站点时，先找到 Key 所属的站点，再一直用它。常见错误（Key 不对、欠费、额度用完、审核拒绝）都会翻译成中文提示，并附上服务返回的原始错误码。
- **ComfyUI 引擎**：先连上 websocket 再提交任务，因为 ComfyUI 不会补发错过的进度消息。它也不写死节点编号，而是顺着连线去找正向提示词和输入图：官方模板用了子图，导出后节点编号会变成 `170:151` 这种形式。

**锁定五官**（`frontend/src/lib/facePaste.ts`）：用 14 个稳定的关键点算相似变换（旋转 + 缩放 + 平移），把原图的脸对齐到新图上，再按新图的光线调色，最后用羽化的蒙版贴回。如果对齐后的误差超过脸宽的 5%（说明姿态或表情变了），这张脸就跳过，不会硬贴。

## 测试

```bash
cd backend && pytest                    # 43 个：工作流识别、mock 全流程、假 ComfyUI、四家云端的假服务
cd frontend && npm run test:render      # 19 项检查，在无头 Chrome 里跑合成人脸
```

- 后端的云端测试按各家文档里的请求和响应格式模拟服务，覆盖成功、Key 不对、欠费、审核拒绝、额度用完、超时取消，以及 Gemini 返回思考草图时要跳过草图。MiniMax 的假服务按真实调用的响应校准过，还测了自动识别站点：Key 属于国内站、两个站点都不认、第一个站点连不上。
- 渲染测试会检查这些情况：参数全为 0 时逐像素不变、磨皮降噪且不影响背景和眼睛、美白不提亮头发也没有光晕、瘦脸对称且没有接缝、大眼、没有人脸时什么都不做、贴回后的纹理来自原图、背景不变、颜色跟随新图、姿态变化时跳过。对比图会写到 `frontend/tests/output/`。需要本机装有 Chrome；找不到时用 `CHROME_PATH` 指定路径。

## 已知限制

- MiniMax 已经用真实 Key 跑通（见上文）。百炼、fal、Gemini 还只对着按文档做的假服务测试过，第一次接真服务时，留意后端日志和界面上的报错。
- 「为这张照片推荐」：上传照片后，后端把缩小到 768 像素的照片发给 `GEMINI_SUGGEST_MODEL`（默认 `gemini-3.1-flash-lite`），让它写 4 条针对这张照片的改图指令，并标出哪些该开「锁定五官」。同一张照片只问一次。没有 `GEMINI_API_KEY`、Key 无效或调用失败时，界面显示固定推荐。
- 改第二次起，会先问「基于哪一张改」，还能勾选其他版本作参考图（Gemini 最多 13 张，MiniMax 最多 15 张，就是两家接口的上限；其他引擎不支持）。参考图在发送前缩小到约 50 万像素。多带参考图很便宜：Nano Banana Pro 每张参考图约 $0.0011，MiniMax 约 $0.004（按官方 token 价和实测 token 数估算）。勾了超过 5 张时界面会提醒：人物参考太多，像不像可能会下降。改得不好时，选改坏的那张来改、勾上原图作参考，在指令里用版本编号说明哪里不好，比如「眼睛变形了，参考 01 把眼睛恢复」。后端会告诉模型图1是要改的、图2起是哪个版本的参考图。
- 照片里识别到人脸时，后端会在指令后面加一句「除了上面要求的改动，人物的长相和身份保持不变」，减少改完不像本人的情况。用户写的指令本身原样发送，不再让模型改写（MiniMax 会自己改写）。
- Gemini 默认用画质最好的 Nano Banana Pro（`gemini-3-pro-image`），每张约是 Nano Banana 2 的两倍价钱。想省钱就把 `GEMINI_MODEL` 换成 `gemini-3.1-flash-image`，或者在界面里切换。
- 美颜参数目前是在合成人脸上验证的。拿到真实照片后，磨皮强度、美白曲线、瘦脸幅度可能还要再调。
- MediaPipe 用的是近距离人脸模型，适合自拍和半身照；合影里很小的脸可能识别不到。
- 瘦脸和大眼最多作用于最大的两张脸。
- 编辑器会把照片最长边缩到 2048 像素；改图结果默认约 100 万像素。
- 后端任务存在内存里，重启就没了。

## 用到的开源项目和服务

开源：Qwen-Image-Edit-2511（Apache 2.0）、Qwen-Image-Edit-2511-Lightning（Apache 2.0）、MediaPipe Tasks Vision（Apache 2.0）、ComfyUI、ComfyUI-GGUF、diffusers、fal-client、FastAPI、React、Vite。

云端服务：阿里云百炼（Alibaba Cloud Model Studio）、fal.ai、Google Gemini API、MiniMax API。
