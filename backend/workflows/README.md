# 准备 ComfyUI 工作流（天选6 Pro / RTX 5070 Laptop 8GB）

后端在 `ENGINE=comfyui` 时，会把图片和指令交给本机的 ComfyUI 去跑。它需要一份 **API 格式**的工作流文件：`backend/workflows/qwen_edit_api.json`。

后端会顺着连线自动找到「正向提示词」和「输入图」节点，所以不用手动记节点编号。

## 1. 装 ComfyUI 和 GGUF 插件

1. 安装最新版 ComfyUI（Windows 桌面版或便携版都行，RTX 50 系显卡需要新版本）。
2. 在 ComfyUI Manager 里搜索并安装 **ComfyUI-GGUF**（作者 city96），装完重启。

## 2. 下载模型，放到对应文件夹

| 文件 | 放到 | 说明 |
|---|---|---|
| `qwen-image-edit-2511-Q4_K_M.gguf`（12.8 GB）<br>或 `Q3_K_M`（9.9 GB） | `ComfyUI/models/unet/` | 来自 Hugging Face `unsloth/Qwen-Image-Edit-2511-GGUF`。内存 32 GB 用 Q4_K_M；内存 16 GB 用 Q3_K_M |
| `qwen_2.5_vl_7b_fp8_scaled.safetensors` | `ComfyUI/models/text_encoders/` | 文本编码器 |
| `qwen_image_vae.safetensors` | `ComfyUI/models/vae/` | VAE |
| `Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors` | `ComfyUI/models/loras/` | 4 步加速 LoRA，来自 `lightx2v/Qwen-Image-Edit-2511-Lightning` |

8GB 显存放不下整个模型，ComfyUI 会自动把一部分权重放到内存里。如果还是爆显存，用 `--lowvram` 参数启动 ComfyUI。

## 3. 在 ComfyUI 里先跑通一次

1. 打开模板库，搜索 **Qwen-Image-Edit-2511**，打开官方模板。
2. 进入子图，把「Load Diffusion Model（UNETLoader）」换成 **Unet Loader (GGUF)**，选择你下载的 `.gguf`，再把连线接回原来的位置。
3. 打开 4 步加速：在子图节点上找到控制 Lightning / Turbo 的开关并打开。找不到开关的话，就进入子图，把 KSampler 的 `steps` 改成 4、`cfg` 改成 1，并确认 LoRA 节点加载的是 Lightning LoRA。
4. 在第一个「加载图像」节点上传一张人像，写一句指令（比如「把背景换成海边」），点运行，确认能正常出图。
   - 模板里第二张参考图可以不管，后端会自动断开它。

## 4. 导出 API 格式

菜单 **Workflow → Export (API)**（中文界面是「导出 (API)」），保存为：

```
backend/workflows/qwen_edit_api.json
```

注意：普通的「导出」或「保存」得到的是界面格式，后端会提示你重新导出。

## 5. 改后端配置

`backend/.env` 里：

```
ENGINE=comfyui
COMFY_URL=http://127.0.0.1:8188
```

端口以 ComfyUI 启动日志或设置里显示的为准。桌面版和便携版的默认端口可能不同；你其他项目常用的 8000 端口如果被占了，就把 ComfyUI 换一个端口。

启动后端后打开 `http://127.0.0.1:8765/api/health`，看到 `"ready": true` 就说明连上了。

## 自动识别出错时

如果你的工作流结构比较特殊，自动识别找错了节点，可以在 `.env` 里手动指定 API 工作流里的节点 ID：

```
COMFY_IMAGE_NODE=41
COMFY_PROMPT_NODE=170:151
```
