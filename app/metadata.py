"""Pull the generation prompt and settings out of an AI image's metadata.

Handles AUTOMATIC1111 / Forge / SD.Next ("parameters" text), ComfyUI ("prompt" node graph),
InvokeAI, NovelAI, SwarmUI, Fooocus, and EXIF UserComment / ImageDescription in JPEG and WebP.
"""

import json
import re

from PIL import Image

EXIF_IFD = 0x8769
USER_COMMENT = 0x9286
IMAGE_DESCRIPTION = 0x010E
XP_COMMENT = 0x9C9C

# AUTOMATIC1111's own pattern for the "Steps: 20, Sampler: Euler a, ..." line.
A1111_PARAM = re.compile(r'\s*([\w ]+):\s*("(?:\\.|[^\\"])+"|[^,]*)(?:,|$)')

SAMPLER_TYPES = ("KSampler", "KSamplerAdvanced", "SamplerCustom", "SamplerCustomAdvanced")
TEXT_KEYS = ("text", "text_g", "text_l", "prompt", "positive", "string", "value",
             "wildcard_text", "populated_text", "text_positive", "text_negative")
SKIP_LINKS = {"clip", "model", "vae", "samples", "latent_image", "image", "pixels", "control_net"}


def read(path):
    """Return {"prompt", "negative", "settings": {k: v}, "raw": {k: str}} for an image file."""
    with Image.open(path) as img:
        raw = _raw_metadata(img)
    result = {"prompt": "", "negative": "", "settings": {}, "raw": raw}
    for parser in (_comfy, _invoke, _novelai, _json_params, _a1111):
        try:
            if parser(raw, result):
                break
        except Exception:  # odd metadata shouldn't stop the viewer showing the image
            continue
    result["prompt"] = (result["prompt"] or "").strip()
    result["negative"] = (result["negative"] or "").strip()
    return result


def _raw_metadata(img):
    raw = {}
    info = dict(img.info)
    if img.format == "PNG":
        try:
            info.update(img.text)  # also reads text chunks stored after the image data
        except Exception:
            pass
    for key, value in info.items():
        if isinstance(value, bytes):
            value = _decode_bytes(value)
        if isinstance(value, str) and value.strip():
            raw[key] = value
    try:
        exif = img.getexif()
    except Exception:
        exif = None
    if exif:
        if exif.get(IMAGE_DESCRIPTION):
            raw.setdefault("ImageDescription", _decode_bytes(exif[IMAGE_DESCRIPTION]))
        if exif.get(XP_COMMENT):
            raw.setdefault("XPComment", _decode_utf16(exif[XP_COMMENT], "utf-16-le"))
        comment = exif.get_ifd(EXIF_IFD).get(USER_COMMENT)
        if comment:
            text = _decode_user_comment(comment)
            if text:
                raw.setdefault("UserComment", text)
    raw.pop("exif", None)
    raw.pop("icc_profile", None)
    return {k: v.strip("\x00").strip() for k, v in raw.items() if isinstance(v, str) and v.strip("\x00").strip()}


def _decode_bytes(value):
    if isinstance(value, str):
        return value
    for enc in ("utf-8", "latin-1"):
        try:
            return value.decode(enc)
        except UnicodeDecodeError:
            continue
    return ""


def _decode_utf16(value, encoding):
    if isinstance(value, str):
        return value
    try:
        return bytes(value).decode(encoding, errors="ignore")
    except Exception:
        return ""


def _decode_user_comment(value):
    if isinstance(value, str):
        return value
    value = bytes(value)
    header, body = value[:8], value[8:]
    if header.startswith(b"UNICODE"):
        # The spec says UTF-16 in the file's byte order, but tools disagree: guess from the zero bytes.
        if len(body) >= 2 and body[0] == 0 and body[1] != 0:
            return body.decode("utf-16-be", errors="ignore")
        return body.decode("utf-16-le", errors="ignore")
    if header.startswith(b"ASCII") or header == b"\x00" * 8:
        return _decode_bytes(body)
    return _decode_bytes(value)


# ---- AUTOMATIC1111 style "parameters" text -------------------------------------------------------

def _a1111(raw, result):
    text = raw.get("parameters") or raw.get("UserComment") or raw.get("ImageDescription") \
        or raw.get("XPComment") or raw.get("Description") or raw.get("Comment") or raw.get("Dream")
    if not text:
        return False
    lines = text.strip().split("\n")
    settings_line = ""
    if lines and A1111_PARAM.findall(lines[-1]) and len(A1111_PARAM.findall(lines[-1])) >= 3:
        settings_line = lines.pop()
    prompt, negative, in_negative = [], [], False
    for line in lines:
        if line.startswith("Negative prompt:"):
            in_negative = True
            line = line[len("Negative prompt:"):].strip()
        (negative if in_negative else prompt).append(line)
    result["prompt"] = "\n".join(prompt)
    result["negative"] = "\n".join(negative)
    for key, value in A1111_PARAM.findall(settings_line):
        value = value.strip()
        if value.startswith('"') and value.endswith('"'):
            value = value[1:-1]
        result["settings"][key.strip()] = value
    return True


# ---- ComfyUI node graph --------------------------------------------------------------------------

def _comfy(raw, result):
    graph = _json(raw.get("prompt"))
    if not isinstance(graph, dict) or not any(isinstance(n, dict) and "class_type" in n for n in graph.values()):
        return False
    samplers = [n for n in graph.values() if isinstance(n, dict) and n.get("class_type") in SAMPLER_TYPES]
    if not samplers:
        samplers = [n for n in graph.values()
                    if isinstance(n, dict) and "positive" in n.get("inputs", {})]
    positive, negative = [], []
    for sampler in samplers:
        inputs = sampler.get("inputs", {})
        if "guider" in inputs:  # SamplerCustomAdvanced: prompts live on the guider node
            guider = _node(graph, inputs["guider"])
            if guider:
                inputs = {**inputs, **guider.get("inputs", {})}
        _add_unique(positive, _comfy_text(graph, inputs.get("positive") or inputs.get("conditioning")))
        _add_unique(negative, _comfy_text(graph, inputs.get("negative")))
        settings = result["settings"]
        for key, label in (("seed", "Seed"), ("noise_seed", "Seed"), ("steps", "Steps"), ("cfg", "CFG scale"),
                           ("sampler_name", "Sampler"), ("scheduler", "Scheduler"), ("denoise", "Denoise")):
            value = inputs.get(key)
            if value is not None and not isinstance(value, list):
                settings.setdefault(label, str(value))
    if not positive:  # no sampler to trace from: fall back to every text-encode node
        for node in graph.values():
            if isinstance(node, dict) and "CLIPTextEncode" in str(node.get("class_type", "")):
                _add_unique(positive, _node_text(graph, node, set()))
    loras, inputs_used = [], []
    for node in graph.values():
        if not isinstance(node, dict):
            continue
        inputs = node.get("inputs", {})
        for key in ("ckpt_name", "unet_name"):
            if isinstance(inputs.get(key), str):
                result["settings"].setdefault("Model", inputs[key])
        if isinstance(inputs.get("lora_name"), str):
            strength = inputs.get("strength_model", inputs.get("strength"))
            _add_unique(loras, [_lora(inputs["lora_name"], strength)])
        for value in inputs.values():  # rgthree Power Lora Loader: {"on": true, "lora": ..., "strength": ...}
            if isinstance(value, dict) and isinstance(value.get("lora"), str) and value.get("on", True):
                _add_unique(loras, [_lora(value["lora"], value.get("strength"))])
        if node.get("class_type") == "LoadImage" and isinstance(inputs.get("image"), str):
            _add_unique(inputs_used, [inputs["image"]])
        if isinstance(inputs.get("width"), int) and isinstance(inputs.get("height"), int):
            result["settings"].setdefault("Size", f"{inputs['width']}x{inputs['height']}")
    if loras:
        result["settings"]["LoRA"] = ", ".join(loras)
    if inputs_used:
        result["settings"]["Input image"] = ", ".join(inputs_used)
    negative = [text for text in negative if text not in positive]  # a zeroed-out positive is no negative
    result["prompt"] = "\n\n".join(positive)
    result["negative"] = "\n\n".join(negative)
    return bool(positive or negative or result["settings"])


def _node(graph, link):
    if isinstance(link, list) and link:
        node = graph.get(str(link[0]))
        return node if isinstance(node, dict) else None
    return None


def _comfy_text(graph, link, seen=None):
    node = _node(graph, link)
    return _node_text(graph, node, seen if seen is not None else set()) if node else []


def _lora(name, strength):
    name = name.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    if name.endswith(".safetensors"):
        name = name[: -len(".safetensors")]
    return f"{name} ({strength:g})" if isinstance(strength, (int, float)) else name


def _node_text(graph, node, seen):
    if id(node) in seen or len(seen) > 50 or node.get("class_type") == "ConditioningZeroOut":
        return []
    seen.add(id(node))
    inputs = node.get("inputs", {})
    texts = []
    for key in TEXT_KEYS:
        value = inputs.get(key)
        if isinstance(value, str) and value.strip():
            texts.append(value.strip())
        elif isinstance(value, list):
            texts.extend(_comfy_text(graph, value, seen))
    if texts:
        return texts
    for key, value in inputs.items():  # pass-through nodes (concat, combine, ControlNet apply, ...)
        if key not in SKIP_LINKS and isinstance(value, list) and value and isinstance(value[0], (str, int)):
            for text in _comfy_text(graph, value, seen):
                _add_unique(texts, [text])
    return texts


def _add_unique(target, texts):
    for text in texts:
        if text and text not in target:
            target.append(text)


# ---- Other tools ---------------------------------------------------------------------------------

def _invoke(raw, result):
    data = _json(raw.get("invokeai_metadata"))
    if not isinstance(data, dict):
        data = _json(raw.get("sd-metadata"))
        if isinstance(data, dict) and isinstance(data.get("image"), dict):
            image = data["image"]
            prompt = image.get("prompt")
            if isinstance(prompt, list) and prompt:
                prompt = prompt[0].get("prompt", "")
            result["prompt"] = prompt or ""
            for key in ("seed", "steps", "cfg_scale", "sampler", "width", "height"):
                if key in image:
                    result["settings"][key.replace("_", " ").title()] = str(image[key])
            if data.get("model_weights"):
                result["settings"]["Model"] = str(data["model_weights"])
            return True
        return False
    result["prompt"] = data.get("positive_prompt", "")
    result["negative"] = data.get("negative_prompt", "")
    model = data.get("model")
    if isinstance(model, dict):
        result["settings"]["Model"] = model.get("name") or model.get("model_name") or ""
    for key in ("seed", "steps", "cfg_scale", "scheduler", "width", "height"):
        if key in data:
            result["settings"][key.replace("_", " ").title()] = str(data[key])
    return True


def _novelai(raw, result):
    if raw.get("Software", "").lower().find("novelai") < 0 and "NovelAI" not in raw.get("Source", ""):
        return False
    comment = _json(raw.get("Comment")) or {}
    result["prompt"] = raw.get("Description") or comment.get("prompt", "")
    result["negative"] = comment.get("uc", "")
    for key in ("steps", "scale", "seed", "sampler", "strength", "noise"):
        if key in comment:
            result["settings"][key.title()] = str(comment[key])
    if raw.get("Source"):
        result["settings"]["Model"] = raw["Source"]
    return True


def _json_params(raw, result):
    """SwarmUI, Fooocus and other tools that store JSON in "parameters" or a comment."""
    for key in ("parameters", "UserComment", "Comment", "fooocus_scheme"):
        data = _json(raw.get(key))
        if not isinstance(data, dict):
            continue
        data = data.get("sui_image_params", data)
        prompt = data.get("prompt") or data.get("Prompt") or data.get("positive_prompt")
        if not isinstance(prompt, str):
            continue
        result["prompt"] = prompt
        negative = data.get("negativeprompt") or data.get("negative_prompt") or data.get("Negative Prompt") or ""
        result["negative"] = negative if isinstance(negative, str) else ""
        for k, v in data.items():
            if k.lower() in ("prompt", "negativeprompt", "negative_prompt", "negative prompt", "positive_prompt"):
                continue
            if isinstance(v, (str, int, float)) and str(v).strip():
                result["settings"][k.replace("_", " ").strip().capitalize()] = str(v)
        return True
    return False


def _json(value):
    if not isinstance(value, str) or not value.lstrip().startswith(("{", "[")):
        return None
    try:
        return json.loads(value)
    except ValueError:
        return None
