import pytest

from app.engines.comfy_workflow import WorkflowError, prepare_workflow

from .fixtures import qwen_2511, simple_img2img


def test_qwen_2511_template_is_patched_by_following_links():
    original = qwen_2511()
    prepared = prepare_workflow(original, image_name="aipitu_x.png", prompt="把背景换成海边", seed=42)
    wf = prepared.workflow

    assert prepared.prompt_node == "170:151"  # positive, reached through FluxKontextMultiReferenceLatentMethod
    assert wf["170:151"]["inputs"]["prompt"] == "把背景换成海边"
    assert wf["170:149"]["inputs"]["prompt"] == ""  # negative untouched

    assert prepared.image_node == "41"  # traced from image1 through FluxKontextImageScale
    assert wf["41"]["inputs"]["image"] == "aipitu_x.png"

    # The reference image (node 83) is disconnected from both encoders and pruned.
    assert "image2" not in wf["170:151"]["inputs"]
    assert "image2" not in wf["170:149"]["inputs"]
    assert "83" not in wf

    # Seed wired to a primitive becomes a literal; the primitive is pruned.
    assert wf["170:169"]["inputs"]["seed"] == 42
    assert "170:171" not in wf

    # Steps/CFG switches stay as the user configured them in ComfyUI.
    assert wf["170:169"]["inputs"]["steps"] == ["170:164", 0]
    assert prepared.output_nodes == ["9"]

    # Every remaining link points at an existing node.
    for node in wf.values():
        for value in node["inputs"].values():
            if isinstance(value, list) and len(value) == 2 and isinstance(value[1], int):
                assert str(value[0]) in wf

    # The template itself is not mutated.
    assert original == qwen_2511()


def test_simple_img2img_uses_positive_clip_text_encode():
    prepared = prepare_workflow(simple_img2img(), image_name="in.png", prompt="new prompt", seed=7)
    wf = prepared.workflow
    assert prepared.prompt_node == "4"
    assert wf["4"]["inputs"]["text"] == "new prompt"
    assert wf["5"]["inputs"]["text"] == "negative"
    assert wf["2"]["inputs"]["image"] == "in.png"
    assert wf["6"]["inputs"]["seed"] == 7


def test_explicit_node_overrides():
    prepared = prepare_workflow(
        qwen_2511(), image_name="a.png", prompt="p", seed=1, image_node="41", prompt_node="170:151"
    )
    assert prepared.workflow["170:151"]["inputs"]["prompt"] == "p"
    with pytest.raises(WorkflowError):
        prepare_workflow(qwen_2511(), image_name="a.png", prompt="p", seed=1, prompt_node="999")


def test_ui_format_is_rejected_with_a_hint():
    with pytest.raises(WorkflowError, match="API"):
        prepare_workflow({"nodes": [], "links": []}, image_name="a.png", prompt="p", seed=1)


def test_missing_save_node_is_reported():
    wf = simple_img2img()
    del wf["8"]
    with pytest.raises(WorkflowError, match="SaveImage"):
        prepare_workflow(wf, image_name="a.png", prompt="p", seed=1)
