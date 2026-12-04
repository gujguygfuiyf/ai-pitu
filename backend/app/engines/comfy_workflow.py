"""Patch a ComfyUI workflow (API format) for one edit request.

Node ids are never hard-coded. Workflows exported from templates that use
subgraphs get ids like "170:151", and seeds or steps are often wired to
primitive nodes, so instead we follow the links:

* positive prompt: from each sampler's ``positive`` input, walk upstream to
  the nearest node that has a ``prompt``/``text`` input;
* input image: from that node's ``image1`` input, walk upstream to a LoadImage;
* extra reference images (``image2``/``image3``) that come from other
  LoadImage nodes are disconnected, because this app edits one photo;
* every ``seed``/``noise_seed`` input becomes a literal;
* nodes no longer needed by any output are removed, so a leftover LoadImage
  pointing at a missing file cannot fail validation.
"""

from __future__ import annotations

import copy
from collections import deque
from dataclasses import dataclass
from typing import Any

TEXT_KEYS = ("prompt", "text")
EXTRA_IMAGE_KEYS = ("image2", "image3", "image4")
SEED_KEYS = ("seed", "noise_seed")
OUTPUT_CLASSES = {"SaveImage", "PreviewImage", "SaveImageWebsocket"}

Workflow = dict[str, dict[str, Any]]


class WorkflowError(ValueError):
    pass


@dataclass
class PreparedWorkflow:
    workflow: Workflow
    prompt_node: str
    image_node: str
    output_nodes: list[str]


def is_link(value: Any) -> bool:
    return (
        isinstance(value, list)
        and len(value) == 2
        and isinstance(value[0], (str, int))
        and isinstance(value[1], int)
    )


def _node_sort_key(node_id: str) -> tuple:
    parts = []
    for part in str(node_id).split(":"):
        parts.append((0, int(part), "") if part.isdigit() else (1, 0, part))
    return tuple(parts)


def validate_api_format(data: Any) -> Workflow:
    if isinstance(data, dict) and "nodes" in data and "links" in data:
        raise WorkflowError(
            "这是 ComfyUI 的普通工作流格式。请在 ComfyUI 菜单里选择「导出 (API)」/ Export (API) 重新导出。"
        )
    if not isinstance(data, dict) or not data:
        raise WorkflowError("工作流文件是空的或格式不对")
    for node_id, node in data.items():
        if not isinstance(node, dict) or "class_type" not in node or not isinstance(node.get("inputs"), dict):
            raise WorkflowError(f"节点 {node_id} 缺少 class_type 或 inputs，确认导出的是 API 格式")
    return data


def _upstream(wf: Workflow, start: str, max_depth: int = 12):
    """Breadth-first walk upstream from node `start` (inclusive), nearest first."""
    seen = {start}
    queue = deque([(start, 0)])
    while queue:
        node_id, depth = queue.popleft()
        node = wf.get(node_id)
        if node is None:
            continue
        yield node_id, node
        if depth >= max_depth:
            continue
        for value in node["inputs"].values():
            if is_link(value):
                src = str(value[0])
                if src not in seen:
                    seen.add(src)
                    queue.append((src, depth + 1))


def _has_text_input(node: dict) -> str | None:
    for key in TEXT_KEYS:
        if key in node["inputs"]:
            value = node["inputs"][key]
            if isinstance(value, str) or is_link(value):
                return key
    return None


def _is_load_image(node: dict) -> bool:
    return "LoadImage" in node["class_type"] and isinstance(node["inputs"].get("image"), str)


def find_positive_prompt_node(wf: Workflow) -> str:
    samplers = sorted(
        (nid for nid, n in wf.items() if is_link(n["inputs"].get("positive"))),
        key=_node_sort_key,
    )
    for sampler_id in samplers:
        src = str(wf[sampler_id]["inputs"]["positive"][0])
        for node_id, node in _upstream(wf, src):
            if _has_text_input(node) and "Encode" in node["class_type"]:
                return node_id
        for node_id, node in _upstream(wf, src):
            if _has_text_input(node):
                return node_id
    raise WorkflowError("找不到正向提示词节点（采样器的 positive 输入上游没有带 prompt/text 的节点）")


def _trace_load_image(wf: Workflow, link: Any) -> str | None:
    if not is_link(link):
        return None
    for node_id, node in _upstream(wf, str(link[0])):
        if _is_load_image(node):
            return node_id
    return None


def find_primary_image_node(wf: Workflow, prompt_node: str) -> str:
    traced = _trace_load_image(wf, wf[prompt_node]["inputs"].get("image1"))
    if traced:
        return traced
    loaders = sorted((nid for nid, n in wf.items() if _is_load_image(n)), key=_node_sort_key)
    if not loaders:
        raise WorkflowError("工作流里没有 LoadImage（加载图像）节点")
    return loaders[0]


def _output_nodes(wf: Workflow) -> list[str]:
    outs = [
        nid
        for nid, n in wf.items()
        if n["class_type"] in OUTPUT_CLASSES or n["class_type"].startswith("Save")
    ]
    if not outs:
        raise WorkflowError("工作流里没有 SaveImage（保存图像）节点")
    return sorted(outs, key=_node_sort_key)


def _prune_unreachable(wf: Workflow, outputs: list[str]) -> None:
    keep: set[str] = set()
    stack = list(outputs)
    while stack:
        node_id = stack.pop()
        if node_id in keep or node_id not in wf:
            continue
        keep.add(node_id)
        for value in wf[node_id]["inputs"].values():
            if is_link(value):
                stack.append(str(value[0]))
    for node_id in [nid for nid in wf if nid not in keep]:
        del wf[node_id]


def prepare_workflow(
    workflow: Workflow,
    *,
    image_name: str,
    prompt: str,
    seed: int,
    image_node: str = "",
    prompt_node: str = "",
) -> PreparedWorkflow:
    wf: Workflow = copy.deepcopy(validate_api_format(workflow))

    # 1. Positive prompt.
    if prompt_node:
        if prompt_node not in wf or not _has_text_input(wf[prompt_node]):
            raise WorkflowError(f"COMFY_PROMPT_NODE={prompt_node} 不存在或没有 prompt/text 输入")
        p_node = prompt_node
    else:
        p_node = find_positive_prompt_node(wf)
    wf[p_node]["inputs"][_has_text_input(wf[p_node])] = prompt

    # 2. Input image.
    if image_node:
        if image_node not in wf or "image" not in wf[image_node]["inputs"]:
            raise WorkflowError(f"COMFY_IMAGE_NODE={image_node} 不存在或不是加载图像节点")
        i_node = image_node
    else:
        i_node = find_primary_image_node(wf, p_node)
    wf[i_node]["inputs"]["image"] = image_name

    # 3. Disconnect extra reference images coming from other LoadImage nodes.
    for node in wf.values():
        for key in EXTRA_IMAGE_KEYS:
            source = _trace_load_image(wf, node["inputs"].get(key))
            if source is not None and source != i_node:
                del node["inputs"][key]

    # 4. Seeds become literals.
    for node in wf.values():
        for key in SEED_KEYS:
            if key in node["inputs"]:
                node["inputs"][key] = int(seed)

    # 5. Drop everything the outputs no longer depend on.
    outputs = _output_nodes(wf)
    _prune_unreachable(wf, outputs)
    if p_node not in wf or i_node not in wf:
        raise WorkflowError("提示词节点或图像节点没有连到输出节点，检查工作流连线")

    return PreparedWorkflow(workflow=wf, prompt_node=p_node, image_node=i_node, output_nodes=outputs)
