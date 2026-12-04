"""API-format workflows used by the tests.

QWEN_2511_API mirrors what ComfyUI exports for the official
"Qwen-Image-Edit-2511" template after swapping in a GGUF loader: subgraph
nodes are flattened to "170:xxx" ids, the seed/steps/cfg come from primitive
and switch nodes, and a second LoadImage (node 83) feeds image2.
"""

import copy

QWEN_2511_API = {
    "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "Qwen_Edit_2511", "images": ["170:158", 0]}},
    "41": {"class_type": "LoadImage", "inputs": {"image": "leather_sofa.png"}},
    "83": {"class_type": "LoadImage", "inputs": {"image": "texture_fur.png"}},
    "170:145": {"class_type": "ModelSamplingAuraFlow", "inputs": {"shift": 3.1, "model": ["170:163", 0]}},
    "170:146": {"class_type": "VAELoader", "inputs": {"vae_name": "qwen_image_vae.safetensors"}},
    "170:147": {
        "class_type": "FluxKontextMultiReferenceLatentMethod",
        "inputs": {"reference_latents_method": "index_timestep_zero", "conditioning": ["170:149", 0]},
    },
    "170:148": {
        "class_type": "FluxKontextMultiReferenceLatentMethod",
        "inputs": {"reference_latents_method": "index_timestep_zero", "conditioning": ["170:151", 0]},
    },
    "170:149": {
        "class_type": "TextEncodeQwenImageEditPlus",
        "inputs": {
            "prompt": "",
            "clip": ["170:162", 0],
            "vae": ["170:146", 0],
            "image1": ["170:160", 0],
            "image2": ["83", 0],
        },
    },
    "170:151": {
        "class_type": "TextEncodeQwenImageEditPlus",
        "inputs": {
            "prompt": "Change the leather of the sofa in image 1 to the fur in image 2.",
            "clip": ["170:162", 0],
            "vae": ["170:146", 0],
            "image1": ["170:160", 0],
            "image2": ["83", 0],
        },
    },
    "170:152": {"class_type": "CFGNorm", "inputs": {"strength": 1, "model": ["170:145", 0]}},
    "170:153": {
        "class_type": "LoraLoaderModelOnly",
        "inputs": {
            "lora_name": "Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors",
            "strength_model": 1,
            "model": ["170:161", 0],
        },
    },
    "170:154": {"class_type": "PrimitiveFloat", "inputs": {"value": 4}},
    "170:155": {"class_type": "PrimitiveFloat", "inputs": {"value": 1}},
    "170:156": {"class_type": "VAEEncode", "inputs": {"pixels": ["170:160", 0], "vae": ["170:146", 0]}},
    "170:158": {"class_type": "VAEDecode", "inputs": {"samples": ["170:169", 0], "vae": ["170:146", 0]}},
    "170:160": {"class_type": "FluxKontextImageScale", "inputs": {"image": ["41", 0]}},
    "170:161": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": "qwen-image-edit-2511-Q4_K_M.gguf"}},
    "170:162": {
        "class_type": "CLIPLoader",
        "inputs": {"clip_name": "qwen_2.5_vl_7b_fp8_scaled.safetensors", "type": "qwen_image", "device": "default"},
    },
    "170:163": {
        "class_type": "ComfySwitchNode",
        "inputs": {"switch": ["170:168", 0], "on_false": ["170:161", 0], "on_true": ["170:153", 0]},
    },
    "170:164": {
        "class_type": "ComfySwitchNode",
        "inputs": {"switch": ["170:168", 0], "on_false": ["170:166", 0], "on_true": ["170:165", 0]},
    },
    "170:165": {"class_type": "PrimitiveInt", "inputs": {"value": 4}},
    "170:166": {"class_type": "PrimitiveInt", "inputs": {"value": 40}},
    "170:167": {
        "class_type": "ComfySwitchNode",
        "inputs": {"switch": ["170:168", 0], "on_false": ["170:154", 0], "on_true": ["170:155", 0]},
    },
    "170:168": {"class_type": "PrimitiveBoolean", "inputs": {"value": True}},
    "170:169": {
        "class_type": "KSampler",
        "inputs": {
            "seed": ["170:171", 0],
            "steps": ["170:164", 0],
            "cfg": ["170:167", 0],
            "sampler_name": "euler",
            "scheduler": "simple",
            "denoise": 1,
            "model": ["170:152", 0],
            "positive": ["170:148", 0],
            "negative": ["170:147", 0],
            "latent_image": ["170:156", 0],
        },
    },
    "170:171": {"class_type": "PrimitiveInt", "inputs": {"value": 677909188488042}},
}

# A plain img2img graph: CLIPTextEncode positive/negative, one LoadImage.
SIMPLE_IMG2IMG_API = {
    "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "model.safetensors"}},
    "2": {"class_type": "LoadImage", "inputs": {"image": "example.png"}},
    "3": {"class_type": "VAEEncode", "inputs": {"pixels": ["2", 0], "vae": ["1", 2]}},
    "4": {"class_type": "CLIPTextEncode", "inputs": {"text": "positive", "clip": ["1", 1]}},
    "5": {"class_type": "CLIPTextEncode", "inputs": {"text": "negative", "clip": ["1", 1]}},
    "6": {
        "class_type": "KSampler",
        "inputs": {
            "seed": 1,
            "steps": 20,
            "cfg": 7,
            "sampler_name": "euler",
            "scheduler": "normal",
            "denoise": 0.6,
            "model": ["1", 0],
            "positive": ["4", 0],
            "negative": ["5", 0],
            "latent_image": ["3", 0],
        },
    },
    "7": {"class_type": "VAEDecode", "inputs": {"samples": ["6", 0], "vae": ["1", 2]}},
    "8": {"class_type": "SaveImage", "inputs": {"filename_prefix": "out", "images": ["7", 0]}},
}


def qwen_2511():
    return copy.deepcopy(QWEN_2511_API)


def simple_img2img():
    return copy.deepcopy(SIMPLE_IMG2IMG_API)
