import asyncio
import json
import math
import os
from importlib.util import find_spec
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from urllib.parse import urlsplit
import uuid

import av
from aiohttp import web
from PIL import Image

import folder_paths
from server import PromptServer


EXTENSIONS = {
    ".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi",
    ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif",
    ".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac",
}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
FILE_NAME = re.compile(r"[a-f0-9]{32}\.[a-z0-9]+\Z")
PROJECT_ID = re.compile(r"[a-f0-9]{32}\Z")
TELA_JOB_ID = re.compile(r"[a-f0-9]{32}\Z")
TELA_JOBS = {}
PI_H3_ADAPTER = "pi_h3_1_5_4step_dwd_adapter_int8_convrot.safetensors"
ANSI_ESCAPE = re.compile(r"\x1b(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")


def tela_executable():
    path = Path(__file__).resolve().parent / "tela" / "bin" / "tela-v0.5.19" / "bin" / ("tela.exe" if os.name == "nt" else "tela")
    return path if path.is_file() else None


def _portable_roots():
    roots = []
    plugin_root = Path(__file__).resolve().parent
    models_directory = getattr(folder_paths, "models_dir", None)
    if models_directory:
        models_root = Path(models_directory).resolve()
        roots.append(models_root.parent.parent)
    roots.append(plugin_root.parent.parent.parent)
    executable = Path(sys.executable).resolve()
    roots.append(executable.parent.parent)
    return list(dict.fromkeys(root for root in roots if root.is_dir()))


def bundled_tool(name, required=True):
    executable_name = name + (".exe" if os.name == "nt" else "")
    candidates = []
    for root in _portable_roots():
        candidates.extend((root / executable_name, root / "ComfyUI" / executable_name, root / "python_embeded" / "Scripts" / executable_name, root / "python_embeded" / "bin" / executable_name))
    plugin_tools = Path(__file__).resolve().parent / "tools"
    if name == "ffmpeg":
        package = find_spec("imageio_ffmpeg")
        if package and package.origin:
            binaries = Path(package.origin).parent / "binaries"
            candidates.extend(sorted(binaries.glob("ffmpeg-*.exe" if os.name == "nt" else "ffmpeg-*")))
    system_tool = shutil.which(executable_name)
    if system_tool:
        candidates.append(Path(system_tool))
    if name == "ffprobe":
        candidates.extend((plugin_tools / "ffprobe.bat", plugin_tools / "ffprobe.cmd", plugin_tools / "ffprobe"))
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    if required:
        raise ValueError(f"未找到 {name}，请检查 ComfyUI 便携版环境或将其添加到 PATH 后重启 ComfyUI")
    return None


def link_or_copy(source, destination):
    try:
        os.link(source, destination)
    except OSError:
        shutil.copyfile(source, destination)


def bundled_media_environment(work, base):
    environment = dict(base)
    tools = Path(__file__).resolve().parent / "tools"
    ffmpeg = bundled_tool("ffmpeg")
    ffprobe = bundled_tool("ffprobe", required=False)
    if os.name == "nt":
        # Tela uses CreateProcess to look up bare tool names, which requires .exe files.
        link_or_copy(ffmpeg, work / "ffmpeg.exe")
        nvidia_smi = shutil.which("nvidia-smi.exe")
        native_ffprobe = ffprobe and ffprobe.suffix.lower() == ".exe"
        if nvidia_smi or not native_ffprobe:
            try:
                from pip._vendor.distlib.scripts import ScriptMaker
            except ImportError as error:
                raise ValueError("缺少 pip 启动器，无法准备 Tela 的 Windows 工具") from error
            launcher = ScriptMaker(str(tools), str(work))
        if native_ffprobe:
            link_or_copy(ffprobe, work / "ffprobe.exe")
        else:
            launcher.make("ffprobe.py")
        if nvidia_smi:
            # Tela 0.5.19 expects UTF-8, while the Windows driver can emit ANSI process paths.
            environment["CAPCUT_TELA_NVIDIA_SMI"] = nvidia_smi
            launcher.make("nvidia-smi.py")
        directories = [work]
    else:
        directories = [ffmpeg.parent, ffprobe.parent if ffprobe else tools]
    environment["PATH"] = os.pathsep.join([*map(str, directories), environment.get("PATH", "")])
    return environment


def tela_media_arguments(command, work):
    if os.name != "nt":
        return command
    result = list(command)
    aliases = {}
    for index, option in enumerate(command[:-1]):
        if option not in {"--ref", "--first-frame", "--last-frame", "--canvas", "--audio"}:
            continue
        source = Path(command[index + 1])
        if not source.is_absolute() or str(source).isascii():
            continue
        try:
            relative = os.path.relpath(source, work)
        except ValueError:  # Different drives on Windows.
            relative = str(source)
        if relative.isascii():
            result[index + 1] = relative
        else:
            if source not in aliases:
                alias = work / f"input_{uuid.uuid4().hex}{source.suffix.lower()}"
                link_or_copy(source, alias)
                aliases[source] = alias.name
            result[index + 1] = aliases[source]
    return result


def tela_models_directory():
    plugin_root = Path(__file__).resolve().parent
    models_root = Path(folder_paths.models_dir).resolve()
    candidates = []
    configured = os.environ.get("CAPCUT_TELA_MODELS", "").strip()
    if configured:
        candidates.append(Path(configured))
    candidates.extend([models_root / "tela", models_root.parent / "models" / "tela", plugin_root / "tela" / "models"])
    configured = os.environ.get("TELA_MODELS", "").strip()
    if configured:
        candidates.append(Path(configured))
    for candidate in candidates:
        candidate = candidate.resolve()
        nested = candidate / "telamodels"
        if (nested / "diffusion_models").is_dir():
            return nested
        if (candidate / "diffusion_models").is_dir():
            return candidate
    return None


def tela_model_file(models, folder, names):
    directory = models / folder
    for name in names:
        if Path(name).name != name or any(char in name for char in '/\\:') or not name.lower().endswith('.safetensors'):
            raise ValueError(f"无效的 Tela 模型文件名：{name}")
        path = directory / name
        if path.is_file():
            return path
    available = sorted(path.name for path in directory.glob("*.safetensors")) if directory.is_dir() else []
    if not available:
        raise ValueError(f"Tela 模型目录不存在：{directory}")
    raise ValueError(f"缺少 Tela 模型：{names[0]}")


def tela_media_path(value, label):
    if isinstance(value, list):
        value = value[0] if value else None
    if not isinstance(value, dict) or value.get("type", "input") != "input":
        raise ValueError(f"请从当前工程选择{label}")
    filename = value.get("filename")
    subfolder = value.get("subfolder", "")
    if not isinstance(filename, str) or not isinstance(subfolder, str):
        raise ValueError(f"{label}引用无效")
    base = Path(folder_paths.get_input_directory()).resolve()
    source = (base / subfolder / filename).resolve()
    if not source.is_relative_to(base) or not source.is_file() or source.suffix.lower() not in EXTENSIONS:
        raise ValueError(f"{label}在 ComfyUI input 中不存在")
    return source


def tela_media_paths(values, name, label):
    items = values.get(name, [])
    if not isinstance(items, list):
        items = [items]
    return [tela_media_path(item, f"{label} {index + 1}") for index, item in enumerate(items) if item]


def tela_size(aspect, megapixels):
    ratios = {
        "16:9 (Widescreen)": (16, 9), "9:16 (Portrait Widescreen)": (9, 16), "1:1 (Square)": (1, 1),
        "4:3 (Standard)": (4, 3), "3:4 (Portrait Standard)": (3, 4), "3:2 (Photo)": (3, 2),
        "2:3 (Portrait Photo)": (2, 3), "21:9 (Ultrawide)": (21, 9),
    }
    width_ratio, height_ratio = ratios.get(str(aspect), (16, 9))
    pixels = max(0.01, float(megapixels or 0.4)) * 1024 * 1024
    scale = (pixels / (width_ratio * height_ratio)) ** 0.5
    width = max(32, round(width_ratio * scale / 32) * 32)
    height = max(32, round(height_ratio * scale / 32) * 32)
    return width, height


def tela_duration_frames(seconds):
    return max(1, round(float(seconds or 5) * 24))


def tela_frames(seconds, guide_frames=0):
    frames = tela_duration_frames(seconds) + guide_frames
    return 5 + 17 * max(0, math.ceil((frames - 5) / 17))


def tela_window_flags(values, frames, beats, cfg, dwd, driving_video):
    mode = values.get("tela_window_mode", "auto")
    if mode == "off" or frames <= 73 or cfg > 1 or dwd or (mode == "auto" and beats < 2 and not driving_video):
        return ["--window-frames", "0"]

    requested_frames = int(values.get("tela_window_frames") or 141)
    if mode == "manual" and requested_frames == 0:
        return ["--window-frames", "0"]
    window = max(4, round((requested_frames - 5) / 17))
    overlap = max(1, round((int(values.get("tela_window_overlap") or 39) - 5) / 17))
    total = (frames - 5) // 17
    if mode == "auto" and beats >= 2:
        preferred_overlap = min(total - 1, overlap)
        # For B windows, cover total phases in B strides at the preferred overlap.
        for candidate_overlap in dict.fromkeys((preferred_overlap, 2, 1, 3)):
            target = max(4, candidate_overlap + 1, math.ceil((total + (beats - 1) * candidate_overlap) / beats))
            if target < total and 1 + math.ceil((total - target) / (target - candidate_overlap)) == beats:
                window, overlap = target, candidate_overlap
                break
        else:
            overlap = 1
            window = max(4, math.ceil((total + beats - 1) / beats))
    if window >= total:
        return ["--window-frames", "0"]

    overlap = min(overlap, window - 1)
    blend = str(values.get("tela_window_blend") or "auto")
    rope = str(values.get("tela_window_rope") or "local")
    return ["--window-frames", str(window * 17 + 5), "--window-overlap", str(overlap * 17 + 5),
            "--window-blend", blend, "--window-rope", rope]


def tela_refine_size(aspect, megapixels, base_size):
    if float(megapixels or 0) <= 0:
        return base_size
    base_width, base_height = (int(value) for value in base_size.split("x", 1))
    width, height = tela_size(aspect, megapixels)
    scale = max(base_width / width, base_height / height, 1.0)
    return f"{max(base_width, round(width * scale / 32) * 32)}x{max(base_height, round(height * scale / 32) * 32)}"


def tela_command_value(command, name, default=None):
    try:
        return command[command.index(name) + 1]
    except (ValueError, IndexError):
        return default


def tela_replace_output(command, output):
    result = list(command)
    try:
        result[result.index("-o") + 1] = str(output)
    except (ValueError, IndexError):
        result.extend(["-o", str(output)])
    return result


def tela_lowbit_lora_mode(checkpoint, quant):
    checkpoint_name = Path(str(checkpoint)).name.casefold()
    quant_name = str(quant or "").casefold().split("=", 1)[-1]
    if any(marker in checkpoint_name for marker in ("int4", "w4a4", "w4a8", "nvfp4")):
        return "branch"
    if quant_name in {"w4a4", "w4a8", "nvfp4", "nvfp4a8"}:
        return "branch"
    return "fold"


def tela_enforce_lora_mode(command):
    checkpoint = tela_command_value(command, "--checkpoint")
    quant = tela_command_value(command, "--quant")
    if not checkpoint or not quant or tela_lowbit_lora_mode(checkpoint, quant) != "branch":
        return command
    result = list(command)
    has_lora = False
    for index, value in enumerate(result[:-1]):
        if value != "--lora":
            continue
        has_lora = True
        spec = result[index + 1]
        if not isinstance(spec, str) or ":" not in spec:
            continue
        prefix, mode = spec.rsplit(":", 1)
        if mode in {"fold", "ref"}:
            result[index + 1] = f"{prefix}:branch"
    if not has_lora:
        prompt_index = result.index("--prompt") if "--prompt" in result else len(result)
        result[prompt_index:prompt_index] = ["--lora", "none"]
    return result


def tela_refine_checkpoint(values, first_checkpoint, models):
    task = str(values.get("task_type", "T2VA"))
    requested = str(values.get("tela_refine_checkpoint", "same") or "same").strip()
    if requested.casefold() in {"", "same"}:
        return Path(str(first_checkpoint)).name

    ref_task = task in {"Ref2VA", "V2VA", "V2VARef", "Hybrid", "CharacterSwap", "MotionTransfer"}
    default_names = (
        ("minimax-h3-ref2va-int4.safetensors", "minimax_h3_ref2va_pruned_int8_convrot.safetensors", "Minimax-h3_Singularity_ref2va_Pruned_v1.3_int8.safetensors", "MiniMax_H3_Ref2VA_pruned_nvfp4.safetensors")
        if ref_task else
        ("minimax-h3-fl2va-int4.safetensors", "minimax_h3_fl2va_pruned_int8_convrot.safetensors", "MiniMax_H3_FL2VA_pruned_nvfp4.safetensors")
    )
    names = default_names if requested.casefold() == "auto" else (requested,)
    return tela_model_file(models, "diffusion_models", names).name


def tela_checkpoint_quant(checkpoint):
    checkpoint_name = Path(str(checkpoint)).name.casefold()
    if "nvfp4" in checkpoint_name:
        return "nvfp4"
    if any(marker in checkpoint_name for marker in ("int4", "w4a4", "w4a8")):
        return "w4a8"
    return "int8"


def build_tela_command(values, output, work, guide_frames=0):
    task = str(values.get("task_type", "T2VA"))
    if task in {"BodyRender", "RelayVSR"}:
        raise ValueError("tela H3 不支持此处理模式")
    if task not in {"T2VA", "I2VA", "FL2VA", "L2VA", "Ref2VA", "V2VA", "V2VARef", "Hybrid", "CharacterSwap", "MotionTransfer"}:
        raise ValueError(f"tela H3 不支持生成方式：{task}")
    executable = tela_executable()
    models = tela_models_directory()
    if executable is None:
        raise ValueError("插件内未找到 Tela 可执行文件，请将运行时放入 tela/bin/tela-v0.5.19")
    if models is None:
        raise ValueError("未找到 Tela 模型，请设置 CAPCUT_TELA_MODELS，或将模型放入 ComfyUI/models/tela")
    ref_task = task in {"Ref2VA", "V2VA", "V2VARef", "Hybrid", "CharacterSwap", "MotionTransfer"}
    default_checkpoints = (
        ("minimax-h3-ref2va-int4.safetensors", "minimax_h3_ref2va_pruned_int8_convrot.safetensors", "Minimax-h3_Singularity_ref2va_Pruned_v1.3_int8.safetensors", "MiniMax_H3_Ref2VA_pruned_nvfp4.safetensors")
        if ref_task else
        ("minimax-h3-fl2va-int4.safetensors", "minimax_h3_fl2va_pruned_int8_convrot.safetensors", "MiniMax_H3_FL2VA_pruned_nvfp4.safetensors")
    )
    tela_mode = str(values.get("tela_mode", "beginner"))
    preset = str(values.get("tela_preset", "lightx2v8"))
    dwd_adapter = str(values.get("tela_dwd_adapter", "none"))
    if tela_mode != "pro" and preset == "pih34":
        dwd_adapter = PI_H3_ADAPTER
    pi_vae_enabled = dwd_adapter == PI_H3_ADAPTER and values.get("tela_pi_decode") == "vae"
    dwd_enabled = not pi_vae_enabled and dwd_adapter not in {"", "none", "auto"}
    if pi_vae_enabled:
        default_checkpoints = tuple(name for name in default_checkpoints if "int8" in name.lower())

    requested_checkpoint = str(values.get("tela_checkpoint", "auto"))
    if pi_vae_enabled and tela_lowbit_lora_mode(requested_checkpoint, "int8") == "branch":
        requested_checkpoint = "auto"
    if tela_mode != "pro" or requested_checkpoint in {"", "auto"}:
        checkpoint_names = default_checkpoints
    else:
        checkpoint_names = (requested_checkpoint,)
    checkpoint = tela_model_file(models, "diffusion_models", checkpoint_names)
    default_loras = ("minimax_h3_ref2v_turbo_8step_v1.0_768p_comfyui_bf16.safetensors", "pika_h3_flex_ref2va_v1_bf16.safetensors") if ref_task else ("minimax_h3_fl2v_turbo_8step_v1.0_768p_comfyui_bf16.safetensors", "minimax_h3_fl2v_turbo_4step_v1.0_768p_comfyui_bf16.safetensors", "pika_h3_flex_fl2va_v1_bf16.safetensors")
    requested_lora = str(values.get("tela_lora", "auto"))
    if pi_vae_enabled:
        lora_names = (PI_H3_ADAPTER,)
    elif tela_mode != "pro" and preset == "pika6":
        lora_names = ("pika_h3_flex_ref2va_v1_bf16.safetensors",) if ref_task else ("pika_h3_flex_fl2va_v1_bf16.safetensors",)
    elif tela_mode != "pro" and preset == "lightx2v8":
        lora_names = ("minimax_h3_ref2v_turbo_8step_v1.0_768p_comfyui_bf16.safetensors",) if ref_task else ("minimax_h3_fl2v_turbo_8step_v1.0_768p_comfyui_bf16.safetensors",)
    elif tela_mode != "pro" or requested_lora in {"", "auto"}:
        lora_names = () if preset in {"native15", "native25", "pih34"} else default_loras
    elif requested_lora == "none":
        lora_names = ()
    else:
        lora_names = (requested_lora,)
    lora = tela_model_file(models, "loras", lora_names) if lora_names else None
    requested_encoder = str(values.get("tela_text_encoder", "auto"))
    encoder_names = ("qwen3vl_32b_minimax_h3_int8_convrot.safetensors", "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors") if requested_encoder in {"", "auto"} else (requested_encoder,)
    encoder = tela_model_file(models, "text_encoders", encoder_names)
    optimized = values.get("optimized_prompt")
    if values.get("enhance_prompt") == "on" and isinstance(optimized, str) and optimized.strip():
        prompt = optimized.strip()
    else:
        prompt = "\n".join(part.strip() for part in (values.get("system_prompt"), values.get("prompt")) if isinstance(part, str) and part.strip())
        if task == "CharacterSwap" and values.get("subject_prompt"):
            prompt = f"Replace only the person described as {values['subject_prompt']}. Preserve the source motion, camera, background and timing.\n{prompt}".strip()
        if task == "MotionTransfer":
            prompt = f"Preserve the source video motion, timing, camera and composition while applying {len(values.get('character_images') or values.get('ref_images') or [])} reference characters.\n{prompt}".strip()
    beats = [part.strip() for part in prompt.split("||") if part.strip()]
    if not beats:
        raise ValueError("请填写提示词")
    if task in {"V2VA", "V2VARef"} and not re.search(r"<Video\s+1\s*>", prompt, re.IGNORECASE):
        beats[0] = f"<Video 1> {beats[0]}"
    prompt_file = work / "prompt.txt"
    width, height = tela_size(values.get("aspect_ratio"), values.get("megapixels"))
    frames = tela_frames(values.get("duration", 5), guide_frames)
    if dwd_enabled:
        if tela_lowbit_lora_mode(checkpoint, "dit=w4a8") == "branch":
            checkpoint_names = (
                "minimax_h3_ref2va_pruned_int8_convrot.safetensors",
                "Minimax-h3_Singularity_ref2va_Pruned_v1.3_int8.safetensors",
            ) if ref_task else ("minimax_h3_fl2va_pruned_int8_convrot.safetensors",)
            checkpoint = tela_model_file(models, "diffusion_models", checkpoint_names)
        lora = None

    if tela_mode != "pro":
        preset_values = {
            "lightx2v8": ("euler", 8, 1, "6/3"),
            "pika6": ("lcm", 6, 1, "6/3"),
            "native15": ("euler", 15, 1, "6/3"),
            "native25": ("euler", 25, 1, "6/3"),
            "pih34": ("euler", 4, 1, "12/3"),
        }
        sampler, steps, cfg, shift = preset_values.get(preset, preset_values["lightx2v8"])
        quant = "nvfp4" if "nvfp4" in checkpoint.name.lower() else "w4a8" if "int4" in checkpoint.name.lower() else "int8"
        lora_strength = 1
    else:
        sampler = str(values.get("tela_sampler", "euler"))
        steps = max(1, int(values.get("tela_steps") or 8))
        cfg = max(0, float(values.get("tela_cfg") or 1))
        shift = str(values.get("tela_shift", "6/3"))
        quant = str(values.get("tela_quant", "auto"))
        if quant == "auto":
            quant = "nvfp4" if "nvfp4" in checkpoint.name.lower() else "w4a8" if "int4" in checkpoint.name.lower() else "int8"
        if dwd_enabled:
            quant = "int8"
        lora_strength = max(0, float(values.get("tela_lora_strength") or 1))
    if pi_vae_enabled:
        sampler, quant, lora_strength = "piflow", "int8", 1
    windows = tela_window_flags(values, frames, len(beats), cfg, dwd_enabled, task in {"CharacterSwap", "MotionTransfer"})
    prompt_file.write_text(("\n" if windows[1] == "0" else " || ").join(beats), encoding="utf-8")
    command = [str(executable), "render", "--models", str(models), "--checkpoint", checkpoint.name,
               "--text-encoder", encoder.name, "--quant", f"dit={quant}", "--sampler", sampler, "--steps", str(steps), "--cfg", f"{cfg:g}", "--shift", shift, "--size", f"{width}x{height}",
               "--frames", str(frames), "--seed", str(int(values.get("seed") or -1)), "--preview", "on", *windows, "--prompt", f"@{prompt_file}"]
    if lora:
        command.extend(["--lora", f"{lora.name}:{lora_strength:g}:{tela_lowbit_lora_mode(checkpoint, quant)}"])
    else:
        command.extend(["--lora", "none"])
    if dwd_enabled:
        adapter = tela_model_file(models, "loras", (dwd_adapter,))
        command.extend(["--dwd-adapter", str(adapter)])
    if tela_mode == "pro":
        vram_budget = str(values.get("tela_vram_budget", "auto"))
        if vram_budget != "auto": command.extend(["--vram-budget", vram_budget])
    if task == "I2VA":
        command.extend(["--first-frame", str(tela_media_path(values.get("first_frame"), "first frame"))])
    elif task == "FL2VA":
        command.extend(["--first-frame", str(tela_media_path(values.get("first_frame"), "first frame")), "--last-frame", str(tela_media_path(values.get("last_frame"), "last frame"))])
    elif task == "L2VA":
        command.extend(["--last-frame", str(tela_media_path(values.get("last_frame"), "last frame"))])
    elif task == "Hybrid":
        if values.get("first_frame"):
            command.extend(["--first-frame", str(tela_media_path(values.get("first_frame"), "first frame"))])
        if values.get("last_frame"):
            command.extend(["--last-frame", str(tela_media_path(values.get("last_frame"), "last frame"))])
    elif task in {"V2VA", "V2VARef", "CharacterSwap", "MotionTransfer"}:
        source_value = values.get("source_video") if task in {"CharacterSwap", "MotionTransfer"} else (values.get("ref_videos") or [None])[0]
        source = tela_media_path(source_value, "source video")
        command.extend(["--ref", str(source)])
        if task in {"CharacterSwap", "MotionTransfer"}:
            command.extend(["--remake", "on"])
    if task in {"Ref2VA", "V2VARef", "Hybrid", "CharacterSwap", "MotionTransfer"}:
        if task == "CharacterSwap":
            command.extend(["--ref", str(tela_media_path(values.get("character_image"), "character image"))])
        else:
            for source in tela_media_paths(values, "ref_images", "reference image"):
                command.extend(["--ref", str(source)])
        if task in {"Ref2VA", "V2VARef"}:
            for source in tela_media_paths(values, "ref_videos", "reference video"):
                if task == "V2VARef" and str(source) == str(tela_media_path((values.get("ref_videos") or [None])[0], "source video")):
                    continue
                command.extend(["--ref", str(source)])
            if values.get("audio_mode") != "mute":
                for source in tela_media_paths(values, "ref_audios", "reference audio"):
                    command.extend(["--ref", str(source)])
    if task in {"V2VA", "V2VARef", "CharacterSwap", "MotionTransfer"} and values.get("audio_mode") in {"source", "lock_source", "remix_source"}:
        source_value = values.get("source_video") if task in {"CharacterSwap", "MotionTransfer"} else (values.get("ref_videos") or [None])[0]
        command.extend(["--audio", str(tela_media_path(source_value, "source video")), "--audio", "forced"])
    else:
        command.extend(["--audio", "none" if values.get("audio_mode") == "mute" else "generate"])
    command.extend(["-o", str(output)])
    return executable, tela_enforce_lora_mode(command), models


def build_tela_refine_command(values, first_command, first_output, output, work, models):
    first_checkpoint = tela_command_value(first_command, "--checkpoint")
    text_encoder = tela_command_value(first_command, "--text-encoder")
    if not first_checkpoint or not text_encoder:
        raise ValueError("无法从 Tela 一采命令恢复二采模型配置")
    checkpoint = tela_refine_checkpoint(values, first_checkpoint, models)
    quant = tela_checkpoint_quant(checkpoint)
    requested_lora = str(values.get("tela_refine_lora") or "auto").strip()
    lora_spec = "none"
    if requested_lora.casefold() != "none":
        if requested_lora.casefold() in {"", "auto"}:
            requested_lora = "minimax_h3_fl2v_turbo_4step_v1.0_768p_comfyui_bf16.safetensors"
        lora = tela_model_file(models, "loras", (requested_lora,))
        lora_spec = f"{lora.name}:1:{tela_lowbit_lora_mode(checkpoint, quant)}"
    width, height = tela_size(values.get("aspect_ratio"), values.get("megapixels"))
    size = tela_refine_size(values.get("aspect_ratio"), values.get("tela_refine_megapixels", 1.0), f"{width}x{height}")
    prompt_file = work / "refine_prompt.txt"
    prompt_file.write_text(
        "Preserve the existing scene, subjects, camera motion and timing. Refine fine visual details.",
        encoding="utf-8",
    )
    shift = 12.0
    beta_timesteps = (124, 78, 41, 14)
    knots = [shift * step / (1000 + (shift - 1) * step) for step in beta_timesteps]
    command = [
        first_command[0], "render", "--models", str(models), "--checkpoint", checkpoint,
        "--text-encoder", text_encoder, "--quant", f"dit={quant}", "--sampler", "euler", "--steps", "4",
        "--cfg", "1", "--shift", "12/3", "--knots", ",".join(f"{value:.9g}" for value in [*knots, 0.0]),
        "--canvas", str(first_output), "--denoise", "0.2", "--size", size,
        "--seed", str(int(values.get("seed") or -1)), "--preview", "on",
        "--lora", lora_spec,
        "--prompt", f"@{prompt_file}",
    ]
    for option in ("--vram-budget", "--window-frames", "--window-overlap", "--window-blend", "--window-rope"):
        value = tela_command_value(first_command, option)
        if value is not None:
            command.extend([option, value])
    command.extend(["--audio", str(first_output), "--audio", "forced", "-o", str(output)])
    return tela_enforce_lora_mode(command)


class TelaOutput:
    def __init__(self):
        self.rows = []
        self.cursor = 0

    def write_line(self, raw):
        raw = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        parts = raw.split("\r")
        for index, part in enumerate(parts):
            move = re.search(r"\x1b\[(\d+)A", part)
            if move:
                self.cursor = max(0, self.cursor - int(move.group(1)))
            line = ANSI_ESCAPE.sub("", part).strip()
            line = re.sub(r"^[▀▄█]{2,}\s*", "", line)
            if line or "\x1b[K" in part:
                if self.cursor == len(self.rows):
                    self.rows.append("")
                self.rows[self.cursor] = line[:800]
            if line:
                yield line
            if index == len(parts) - 1 and self.cursor < len(self.rows):
                self.cursor += 1
                if self.cursor == 36:
                    self.rows.pop(0)
                    self.cursor -= 1


def parse_tela_progress(text):
    step = re.search(r"\bstep\s+(\d+)/(\d+)\b", text)
    if step and int(step[2]) > 0:
        return min(90, round(int(step[1]) * 90 / int(step[2])))
    percent = re.match(r"(\d{1,3})%", text)
    if percent:
        return min(99, int(percent[1]))
    if re.match(r"^(?:\S+ )?decode\s", text):
        return 96
    if re.match(r"^(?:\S+ )?done\s+\d", text):
        return 99
    return None


async def run_tela_job(job_id, executable, command, work, output, models, values, guide_path=None, guide_frames=0):
    job = TELA_JOBS[job_id]
    job.update(status="running", stage="正在启动 Tela H3", sampling_pass=1)
    first_output = work / "first_pass.mp4"
    rendered = work / output.name

    async def run_process(process_command, progress_start, progress_span):
        process_command = await asyncio.to_thread(tela_media_arguments, tela_enforce_lora_mode(process_command), work)
        process = await asyncio.create_subprocess_exec(
            *process_command,
            cwd=str(work),
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        errors = []
        oom = last_line = ""
        stdout, stderr = TelaOutput(), TelaOutput()

        async def read_stream(stream, output):
            nonlocal oom, last_line
            async for raw in stream:
                for line in output.write_line(raw):
                    lower = line.casefold()
                    last_line = job["log"] = line[-500:]
                    if "out of memory" in lower:
                        oom = oom or line
                        continue
                    if output is stderr and (line.startswith("tela:") or "error" in lower):
                        errors.append(last_line)
                        del errors[:-6]
                    progress = parse_tela_progress(line)
                    if progress is not None:
                        job["percent"] = max(job["percent"], min(99, progress_start + round(progress * progress_span / 100)))
                    if lower.startswith("model "):
                        job["stage"] = "正在加载 Tela 模型"
                    elif re.match(r"^(?:\S+ )?encode\s", lower):
                        job["stage"] = "正在编码"
                    elif re.search(r"\bstep\s+\d+/\d+\b", lower):
                        job["stage"] = "正在生成视频"
                    elif re.match(r"^(?:\S+ )?decode\s", lower) or lower.startswith(("saved ", "write ")):
                        job["stage"] = "正在写入视频"
                job["logs"] = "\n".join(line for line in [*stdout.rows, *stderr.rows] if line)

        await asyncio.gather(read_stream(process.stdout, stdout), read_stream(process.stderr, stderr))
        returncode = await process.wait()
        if returncode and oom:
            hint = "请等其他占用显存的任务结束后重试。" if "[preflight]" in oom else "可在专业模式中尝试降低显存预算后重试。"
            return returncode, f"{oom}\n{hint}"
        return returncode, "\n".join(errors) or last_line

    try:
        refine_flag = values.get("tela_refine_enabled")
        refine_enabled = (refine_flag is True or str(refine_flag).casefold() in {"true", "1", "on"}) and float(values.get("tela_refine_megapixels") or 0) > 0
        env = await asyncio.to_thread(bundled_media_environment, work, {**os.environ, "TELA_MODELS": str(models), "TELA_OVERWRITE": "1", "TELA_PREVIEW_PROTO": "ansi", "TELA_OUTPUT_DIR": "."})
        first_result = first_output if refine_enabled else rendered
        # A relative filename also keeps Tela's temporary .f32 audio path ASCII.
        first_command = tela_replace_output(command, first_result.name)
        guide_mask = None
        if guide_path is not None:
            from .ai_video import prepare_tela_guide, trim_tela_guide

            job["stage"] = f"正在读取上一段的末尾 {guide_frames} 帧"
            width, height = map(int, tela_command_value(command, "--size").split("x"))
            total_frames = int(tela_command_value(command, "--frames"))
            canvas, guide_mask, audio = await asyncio.to_thread(
                prepare_tela_guide, guide_path, work, width, height, guide_frames, total_frames, values.get("audio_mode") != "mute"
            )
            first_command.extend(["--canvas", canvas.name, "--mask", guide_mask.name, "--denoise", "1"])
            if audio is not None:
                first_command.extend(["--ref", audio.name])
                with (work / "prompt.txt").open("a", encoding="utf-8") as prompt_file:
                    prompt_file.write("\nContinue voices and ambience from the preceding segment's audio reference, following the scene's audio instructions.")
        if refine_enabled:
            refine_command = build_tela_refine_command(values, command, first_output.name, rendered.name, work, models)
            if guide_mask is not None:
                refine_command.extend(["--mask", guide_mask.name])
            job.update(percent=0, stage="正在执行 Tela 一采")
        returncode, error = await run_process(first_command, 0, 70 if refine_enabled else 100)
        if returncode or not first_result.is_file() or not first_result.stat().st_size:
            job.update(status="failed", stage="Tela 一采失败" if refine_enabled else "Tela 生成失败", error=error or f"Tela 未写出视频（退出码 {returncode}）")
            return

        if refine_enabled:
            job.update(percent=70, stage="正在执行 Tela 二采", sampling_pass=2, logs="")
            audio_mode = str(values.get("audio_mode", ""))
            if audio_mode == "mute":
                audio_index = refine_command.index("--audio")
                del refine_command[audio_index:audio_index + 4]
                prompt_index = refine_command.index("--prompt")
                refine_command[prompt_index:prompt_index] = ["--audio", "none"]
            returncode, error = await run_process(refine_command, 70, 30)
            if returncode or not rendered.is_file() or not rendered.stat().st_size:
                job.update(status="failed", stage="Tela 二采失败", error=error or f"Tela 二采未写出视频（退出码 {returncode}）")
                return

        if guide_path is not None:
            job["stage"] = "正在裁掉段间引导"
            trimmed = work / "trimmed.mp4"
            await asyncio.to_thread(trim_tela_guide, rendered, trimmed, guide_frames, tela_duration_frames(values.get("duration")))
            rendered = trimmed
        await asyncio.to_thread(shutil.move, rendered, output)
        job.update(status="completed", percent=100, stage="视频已保存", file={"filename": output.name, "subfolder": "", "type": "output"})
    except (OSError, ValueError, av.error.FFmpegError, asyncio.CancelledError) as error:
        if isinstance(error, asyncio.CancelledError):
            raise
        job.update(status="failed", stage="Tela 生成失败", error=str(error))
    finally:
        job.pop("logs", None)
        shutil.rmtree(work, ignore_errors=True)


def same_origin(request):
    origin = request.headers.get("Origin")
    if request.headers.get("Sec-Fetch-Site") == "cross-site" or (origin and urlsplit(origin).netloc.lower() != request.host.lower()):
        raise web.HTTPForbidden(text="不允许跨站请求")


def root(request):
    path = PromptServer.instance.user_manager.get_request_user_filepath(request, "capcut/.keep")
    if path is None:
        raise web.HTTPForbidden(text="无法访问当前用户的工程目录")
    return Path(path).parent


def media_path(directory, name):
    if not isinstance(name, str) or not FILE_NAME.fullmatch(name) or Path(name).suffix not in EXTENSIONS:
        raise ValueError("无效的素材文件名")
    result = (directory / name).resolve()
    if not result.is_relative_to(directory.resolve()):
        raise ValueError("素材路径超出工程目录")
    return result


def project_path(directory, project_id):
    if not isinstance(project_id, str) or not PROJECT_ID.fullmatch(project_id):
        raise ValueError("无效的工程 ID")
    return directory / "projects" / f"{project_id}.json"


def media_directory(directory, project_id):
    project_path(directory, project_id)
    input_directory = Path(folder_paths.get_input_directory()).resolve()
    result = (input_directory / "CapCut" / directory.parent.name / project_id).resolve()
    if not result.is_relative_to(input_directory):
        raise ValueError("素材路径超出 input 目录")
    return result


def number(value, name, minimum=None):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} 必须是有限数值")
    if minimum is not None and value < minimum:
        raise ValueError(f"{name} 不能小于 {minimum}")
    return value


def validate_project(project):
    if not isinstance(project, dict) or project.get("version") != 1:
        raise ValueError("仅支持版本 1 的剪辑工程")
    if not isinstance(project.get("id"), str) or not PROJECT_ID.fullmatch(project["id"]):
        raise ValueError("无效的工程 ID")
    if not isinstance(project.get("name"), str):
        raise ValueError("工程名称必须是文本")
    if not isinstance(project.get("assets"), list) or not isinstance(project.get("clips"), list):
        raise ValueError("工程缺少素材或时间线")
    tracks = project.get("tracks", {})
    if not isinstance(tracks, dict) or any(not isinstance(settings, dict) for settings in tracks.values()):
        raise ValueError("无效的轨道设置")
    if any(not isinstance(value, bool) for settings in tracks.values() for key, value in settings.items() if key in ("muted", "hidden")):
        raise ValueError("轨道静音和隐藏设置必须是布尔值")
    for key in ("width", "height", "fps"):
        if number(project.get(key), key, 0) <= 0:
            raise ValueError(f"{key} 必须大于零")
    assets = {}
    for asset in project["assets"]:
        if not isinstance(asset, dict) or asset.get("kind") not in ("video", "image", "audio"):
            raise ValueError("无效的素材类型")
        if not isinstance(asset.get("file"), str) or not FILE_NAME.fullmatch(asset["file"]) or Path(asset["file"]).suffix not in EXTENSIONS:
            raise ValueError("无效的素材文件名")
        if not isinstance(asset.get("id"), str) or asset["id"] in assets:
            raise ValueError("素材 ID 缺失或重复")
        assets[asset["id"]] = asset
    clip_ids = set()
    for clip in project["clips"]:
        if not isinstance(clip, dict) or not isinstance(clip.get("id"), str) or clip["id"] in clip_ids:
            raise ValueError("片段 ID 缺失或重复")
        clip_ids.add(clip["id"])
        if clip.get("assetId") not in assets or clip.get("track") not in ("video1", "video2", "audio1"):
            raise ValueError("片段引用了无效的素材或轨道")
        if clip["track"] == "audio1" and assets[clip["assetId"]]["kind"] == "image":
            raise ValueError("图片不能添加到音频轨道")
        if clip["track"] != "audio1" and assets[clip["assetId"]]["kind"] == "audio":
            raise ValueError("音频素材需要放在音频轨道")
        for key in ("start", "in", "duration", "speed", "volume", "opacity", "scale"):
            number(clip.get(key), key, 0)
        if clip["duration"] <= 0 or clip["speed"] <= 0 or clip["scale"] <= 0 or clip["opacity"] > 1:
            raise ValueError("片段的时长、速度、缩放或透明度无效")
        number(clip.get("x"), "x")
        number(clip.get("y"), "y")
    return project


def probe(path, name):
    if path.suffix.lower() in IMAGE_EXTENSIONS:
        with Image.open(path) as image:
            info = {"kind": "image", "width": image.width, "height": image.height, "duration": 5, "hasAudio": False}
    else:
        with av.open(str(path), options={"protocol_whitelist": "file,pipe"}) as container:
            video = next(iter(container.streams.video), None)
            audio = next(iter(container.streams.audio), None)
            duration = container.duration / av.time_base if container.duration is not None else 0
            if duration <= 0:
                stream = video or audio
                duration = float(stream.duration * stream.time_base) if stream and stream.duration else 0
            if not video and not audio:
                raise ValueError("素材不包含可读取的视频或音频")
            if duration <= 0:
                raise ValueError("无法读取素材时长")
            info = {
                "kind": "video" if video else "audio", "duration": duration,
                "width": video.width if video else 0, "height": video.height if video else 0,
                "fps": float(video.average_rate or 0) if video else 0, "hasAudio": audio is not None,
            }
    return {"id": path.stem, "file": path.name, "name": name, "source": "import", **info}


def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(f".{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False), encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def prepare_project_media(directory, project, source_id=None):
    destination = media_directory(directory, project["id"])
    if source_id is not None and project["assets"]:
        source = load_project(directory, source_id)
        source_directory = media_directory(directory, source["id"])
    elif project.get("mediaStorage") != "input":
        source_directory = directory / "media"
    else:
        return destination
    destination.mkdir(parents=True, exist_ok=True)
    for asset in project["assets"]:
        target = media_path(destination, asset["file"])
        if target.is_file():
            continue
        original = media_path(source_directory, asset["file"])
        if not original.is_file():
            raise ValueError(f"找不到工程素材：{asset.get('name', asset['file'])}。工程 JSON 不包含素材文件")
        temporary = target.with_suffix(f".{uuid.uuid4().hex}.tmp")
        try:
            shutil.copy2(original, temporary)
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
    project["mediaStorage"] = "input"
    return destination


def load_project(directory, project_id):
    path = project_path(directory, project_id)
    if not path.is_file():
        raise FileNotFoundError("工程不存在")
    project = validate_project(json.loads(path.read_text(encoding="utf-8")))
    if project["id"] != project_id:
        raise ValueError("工程 ID 与保存位置不一致")
    if project.get("mediaStorage") != "input":
        prepare_project_media(directory, project)
        save_json(path, project)
    return project


def export_command(project, directory, destination, executable):
    validate_project(project)
    if not project["clips"]:
        raise ValueError("时间线为空，请先添加素材")
    width, height = int(project["width"]), int(project["height"])
    if width % 2 or height % 2:
        raise ValueError("MP4 导出的宽度和高度需要是偶数")
    fps = project["fps"]
    duration = max(clip["start"] + clip["duration"] for clip in project["clips"])
    assets = {asset["id"]: asset for asset in project["assets"]}
    tracks = project.get("tracks", {})
    command = [executable, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-filter_complex_threads", "1"]
    clips = sorted(project["clips"], key=lambda clip: (clip["track"] == "video2", clip["start"]))
    for clip in clips:
        asset = assets[clip["assetId"]]
        path = media_path(directory, asset["file"])
        if not path.is_file():
            raise ValueError(f"素材文件不存在：{asset.get('name', asset['file'])}")
        if asset["kind"] == "image":
            command += ["-loop", "1", "-framerate", str(fps)]
        command += ["-protocol_whitelist", "file,pipe", "-i", str(path)]
    filters = [f"color=c=black:s={width}x{height}:r={fps}:d={duration},format=rgba[base]"]
    visual = "base"
    audio_labels = []
    for index, clip in enumerate(clips):
        asset = assets[clip["assetId"]]
        actual = probe(media_path(directory, asset["file"]), asset.get("name", ""))
        start, length, offset, speed = clip["start"], clip["duration"], clip["in"], clip["speed"]
        track = tracks.get(clip["track"], {})
        source_end = offset + length * speed
        if actual["kind"] != "image" and source_end > actual["duration"] + 1 / fps:
            raise ValueError(f"片段超出素材时长：{asset.get('name', asset['file'])}")
        if clip["track"] != "audio1" and not track.get("hidden", False):
            scaled_width = max(2, round(width * clip["scale"] / 2) * 2)
            scaled_height = max(2, round(height * clip["scale"] / 2) * 2)
            filters.append(
                f"[{index}:v]trim=start={offset}:end={source_end},setpts=(PTS-STARTPTS)/{speed}+{start}/TB,"
                f"scale={scaled_width}:{scaled_height}:force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1,"
                f"format=rgba,colorchannelmixer=aa={clip['opacity']}[v{index}]"
            )
            filters.append(
                f"[{visual}][v{index}]overlay=x=(W-w)/2+{clip['x']}:y=(H-h)/2+{clip['y']}:"
                f"enable='gte(t,{start})*lt(t,{start + length})':eof_action=pass:repeatlast=0[m{index}]"
            )
            visual = f"m{index}"
        if actual["hasAudio"] and not track.get("muted", False) and clip["volume"] > 0:
            factors = []
            remainder = speed
            while remainder > 2:
                factors.append(2)
                remainder /= 2
            while remainder < 0.5:
                factors.append(0.5)
                remainder /= 0.5
            factors.append(remainder)
            tempo = ",".join(f"atempo={value}" for value in factors)
            filters.append(
                f"[{index}:a]atrim=start={offset}:end={source_end},asetpts=PTS-STARTPTS,{tempo},"
                f"volume={clip['volume']},adelay={round(start * 1000)}:all=1[a{index}]"
            )
            audio_labels.append(f"[a{index}]")
    filters.append(f"[{visual}]format=yuv420p[outv]")
    if audio_labels:
        filters.append(f"{''.join(audio_labels)}amix=inputs={len(audio_labels)}:duration=longest:normalize=0,apad,atrim=duration={duration}[outa]")
    command += ["-filter_complex", ";".join(filters), "-map", "[outv]"]
    if audio_labels:
        command += ["-map", "[outa]", "-c:a", "aac", "-b:a", "192k"]
    command += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-r", str(fps), "-t", str(duration), "-movflags", "+faststart", str(destination)]
    return command


def register_routes():
    routes = PromptServer.instance.routes
    tela_lock = asyncio.Lock()

    async def run_queued_tela_job(job_id, executable, command, work, output, models, values, guide_path, guide_frames):
        async with tela_lock:
            await run_tela_job(job_id, executable, command, work, output, models, values, guide_path, guide_frames)

    @routes.get("/capcut/status")
    async def status(request):
        return web.json_response({"version": 1, "ffmpeg": bundled_tool("ffmpeg", required=False) is not None, "ffprobe": bundled_tool("ffprobe", required=False) is not None})

    @routes.post("/capcut/tela/generate")
    async def tela_generate(request):
        same_origin(request)
        try:
            data = await request.json()
            values = data.get("values")
            project_id = data.get("project_id")
            if not isinstance(values, dict) or not isinstance(project_id, str):
                raise ValueError("Tela 请求参数无效")
            project_dir = root(request)
            project_path(project_dir, project_id)
            guide_path, guide_frames = None, 0
            if values.get("continuity_video") is not None:
                from .ai_video import GUIDE_FRAMES, video_path

                if values.get("task_type", "T2VA") not in {"T2VA", "Ref2VA"}:
                    raise ValueError("Tela 段间引导适用于文生视频和多参考生视频")
                guide_frames = values.get("continuity_frames", GUIDE_FRAMES)
                if not isinstance(guide_frames, int) or not 5 <= guide_frames <= 56:
                    raise ValueError("段间引导帧数无效")
                guide_file = values["continuity_video"]
                guide_path = video_path(guide_file, ("input", "output", "temp"))
                if guide_file["type"] == "input" and guide_path.parent != media_directory(project_dir, project_id):
                    raise ValueError("引导视频不在当前工程素材目录")
            job_id = uuid.uuid4().hex
            work = project_dir / "tela" / job_id
            work.mkdir(parents=True, exist_ok=True)
            output = Path(folder_paths.get_output_directory()).resolve() / f"capcut_tela_{job_id}.mp4"
            try:
                executable, command, models = await asyncio.to_thread(build_tela_command, values, output, work, guide_frames)
            except (ValueError, OSError, TypeError):
                shutil.rmtree(work, ignore_errors=True)
                raise
            TELA_JOBS[job_id] = {"status": "queued", "percent": 0, "stage": "等待 Tela H3 执行", "owner": project_dir}
            asyncio.create_task(run_queued_tela_job(job_id, executable, command, work, output, models, values, guide_path, guide_frames))
        except (ValueError, OSError, TypeError) as error:
            raise web.HTTPBadRequest(text=str(error))
        return web.json_response({"job_id": job_id})

    @routes.get("/capcut/tela/status/{id}")
    async def tela_status(request):
        job_id = request.match_info["id"]
        job = TELA_JOBS.get(job_id) if TELA_JOB_ID.fullmatch(job_id) else None
        if job is None or job["owner"] != root(request):
            raise web.HTTPNotFound(text="Tela job not found")
        return web.json_response({key: value for key, value in job.items() if key != "owner"}, headers={"Cache-Control": "no-store"})

    @routes.get("/capcut/projects")
    async def projects(request):
        directory = root(request) / "projects"
        result = []
        for path in directory.glob("*.json"):
            try:
                project = json.loads(await asyncio.to_thread(path.read_text, encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            result.append({"id": path.stem, "name": project.get("name", "未命名工程"), "updated": path.stat().st_mtime})
        return web.json_response(sorted(result, key=lambda project: project["updated"], reverse=True))

    @routes.get("/capcut/projects/{id}")
    async def read_project(request):
        try:
            project = await asyncio.to_thread(load_project, root(request), request.match_info["id"])
        except FileNotFoundError as error:
            raise web.HTTPNotFound(text=str(error))
        except (ValueError, OSError) as error:
            raise web.HTTPBadRequest(text=str(error))
        return web.json_response(project, headers={"Cache-Control": "no-store"})

    @routes.put("/capcut/projects/{id}")
    async def write_project(request):
        same_origin(request)
        try:
            project = validate_project(await request.json())
            directory = root(request)
            path = project_path(directory, request.match_info["id"])
            if project.get("id") != path.stem:
                raise ValueError("工程 ID 与保存位置不一致")
            source_id = request.query.get("source_project")
            if source_id == project["id"]:
                raise ValueError("导入工程需要使用新的工程 ID")
            await asyncio.to_thread(prepare_project_media, directory, project, source_id)
            await asyncio.to_thread(save_json, path, project)
        except (ValueError, TypeError, OSError) as error:
            raise web.HTTPBadRequest(text=str(error))
        return web.json_response({"saved": True, "updated": time.time()})

    @routes.post("/capcut/media")
    async def upload(request):
        same_origin(request)
        try:
            directory = media_directory(root(request), request.query.get("project_id"))
        except ValueError as error:
            raise web.HTTPBadRequest(text=str(error))
        reader = await request.multipart()
        part = await reader.next()
        if part is None or part.name != "file" or not part.filename:
            raise web.HTTPBadRequest(text="请选择需要导入的素材")
        extension = Path(part.filename).suffix.lower()
        if extension not in EXTENSIONS:
            raise web.HTTPBadRequest(text="不支持此素材文件类型")
        path = media_path(directory, uuid.uuid4().hex + extension)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("wb") as stream:
                while chunk := await part.read_chunk(1024 * 1024):
                    await asyncio.to_thread(stream.write, chunk)
            asset = await asyncio.to_thread(probe, path, Path(part.filename.replace("\\", "/")).name)
        except (av.error.FFmpegError, OSError, ValueError) as error:
            path.unlink(missing_ok=True)
            raise web.HTTPBadRequest(text=f"无法读取素材：{error}")
        return web.json_response(asset)

    @routes.post("/capcut/media/from-comfy")
    async def import_comfy(request):
        same_origin(request)
        try:
            directory = media_directory(root(request), request.query.get("project_id"))
            data = await request.json()
            folder = folder_paths.get_directory_by_type(data.get("type", "output"))
            if folder is None:
                raise ValueError("不支持此 ComfyUI 素材目录")
            source = (Path(folder) / data.get("subfolder", "") / data["filename"]).resolve()
            if not source.is_relative_to(Path(folder).resolve()) or source.suffix.lower() not in EXTENSIONS or not source.is_file():
                raise ValueError("ComfyUI 素材不存在或路径无效")
            destination = media_path(directory, uuid.uuid4().hex + source.suffix.lower())
            destination.parent.mkdir(parents=True, exist_ok=True)
            await asyncio.to_thread(shutil.copyfile, source, destination)
            try:
                asset = await asyncio.to_thread(probe, destination, source.name)
            except (av.error.FFmpegError, OSError, ValueError):
                destination.unlink(missing_ok=True)
                raise
            asset["source"] = "generated"
        except (av.error.FFmpegError, OSError, ValueError, KeyError, TypeError) as error:
            raise web.HTTPBadRequest(text=f"无法导入生成结果：{error}")
        return web.json_response(asset)

    @routes.get("/capcut/media/{name}")
    async def read_media(request):
        try:
            directory = media_directory(root(request), request.query.get("project_id"))
            path = media_path(directory, request.match_info["name"])
        except ValueError as error:
            raise web.HTTPBadRequest(text=str(error))
        if not path.is_file():
            raise web.HTTPNotFound(text="素材文件不存在")
        return web.FileResponse(path)

    @routes.post("/capcut/export")
    async def export(request):
        same_origin(request)
        try:
            executable = bundled_tool("ffmpeg")
        except ValueError as error:
            raise web.HTTPBadRequest(text=str(error))
        directory = root(request)
        destination = directory / "exports" / f"{uuid.uuid4().hex}.mp4"
        destination.parent.mkdir(parents=True, exist_ok=True)
        try:
            project = validate_project(await request.json())
            media = await asyncio.to_thread(prepare_project_media, directory, project)
            command = await asyncio.to_thread(export_command, project, media, destination, executable)
        except (ValueError, TypeError, av.error.FFmpegError, OSError) as error:
            raise web.HTTPBadRequest(text=str(error))
        process = await asyncio.create_subprocess_exec(*command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        try:
            _, errors = await process.communicate()
        except asyncio.CancelledError:
            process.kill()
            await process.wait()
            destination.unlink(missing_ok=True)
            raise
        if process.returncode:
            destination.unlink(missing_ok=True)
            raise web.HTTPBadRequest(text="导出失败：" + errors.decode("utf-8", errors="replace")[-1800:])
        return web.json_response({"file": destination.name, "name": project["name"] + ".mp4"})

    @routes.get("/capcut/exports/{name}")
    async def read_export(request):
        name = request.match_info["name"]
        if not FILE_NAME.fullmatch(name) or not name.endswith(".mp4"):
            raise web.HTTPBadRequest(text="无效的导出文件名")
        path = root(request) / "exports" / name
        if not path.is_file():
            raise web.HTTPNotFound(text="导出文件不存在")
        return web.FileResponse(path)
