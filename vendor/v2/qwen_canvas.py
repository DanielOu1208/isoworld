"""Persistent Qwen adapter. Importing this file never imports torch or starts a GPU.

Run through worker.py; permissions and compositing live in masks.py. GPU execution
needs a frozen local model/toolkit manifest and explicit --allow-gpu at the worker.
"""

import io
import math
import os
from pathlib import Path
import sys
import tempfile
import time

import numpy as np

from common import atomic_bytes, safe_relative
from jobs import model_extras
from masks import Permissions, validate_sampling, window_starts


def pick_device():
    """The pack fixes the weights, the dtype and every setting. The device is whatever
    this machine has: NVIDIA (and AMD through ROCm) as cuda, Apple Silicon as mps."""
    import torch

    want = os.environ.get("ISOWORLD_DEVICE")
    if want:
        return want
    if torch.cuda.is_available():
        return "cuda:0"
    mps = getattr(torch.backends, "mps", None)
    if mps is not None and mps.is_available():
        return "mps"
    return "cpu"


def release(dev):
    """Hand cached device memory back after a model moved off the device."""
    import torch

    if dev.startswith("cuda"):
        torch.cuda.empty_cache()
    elif dev == "mps":
        torch.mps.empty_cache()


def settle(dev):
    """Wait for queued device work, so step timings are real."""
    import torch

    if dev.startswith("cuda"):
        torch.cuda.synchronize()
    elif dev == "mps":
        torch.mps.synchronize()


class QwenBackend:
    def __init__(self, root, spec):
        self.root, self.spec = Path(root), spec
        self.device = None
        self.model = None
        self.full_loaded = False
        self.loads = 0
        self.converted = tempfile.TemporaryDirectory(prefix="qwen-v2-lora-")

    def _shell(self):
        if self.model is not None:
            return
        # No implicit downloads or provider calls on workers.
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
        toolkit = safe_relative(self.root, self.spec["toolkit"])
        os.environ["MODELS_PATH"] = str(toolkit / "models")
        if self.spec.get("hf_home"):
            hf_home = safe_relative(self.root, self.spec["hf_home"])
            os.environ["HF_HOME"] = str(hf_home)
            os.environ["HF_HUB_CACHE"] = str(hf_home / "hub")
            os.environ["HUGGINGFACE_HUB_CACHE"] = str(hf_home / "hub")
        sys.path.insert(0, str(toolkit))
        import yaml
        from safetensors.torch import load_file, save_file
        from toolkit.config_modules import ModelConfig
        from extensions_built_in.diffusion_models.qwen_image_2 import QwenImage2Model
        from importlib.metadata import version

        if not self.spec.get("runtime"):
            raise ValueError(
                "Qwen manifest must pin installed runtime package versions"
            )
        for package, expected in self.spec["runtime"].items():
            # The build tag after "+" names the hardware (cu130, rocm, none on a Mac).
            if version(package).split("+")[0] != expected:
                raise ValueError(f"runtime version differs: {package}")
        self.device = pick_device()
        proc = yaml.safe_load(
            safe_relative(self.root, self.spec["config"]).read_text()
        )["config"]["process"][0]
        self.caption = proc["sample"]["samples"][0]["prompt"]
        lora = safe_relative(self.root, self.spec["lora"])
        sd = load_file(str(lora))
        if not any(k.endswith("lora_A.weight") for k in sd):
            sd = {
                k.replace("lora_down", "lora_A").replace("lora_up", "lora_B"): v
                for k, v in sd.items()
                if not k.endswith(".alpha")
            }
            lora = Path(self.converted.name) / "adapter.safetensors"
            save_file(sd, str(lora))
        mc = dict(proc["model"])
        mc.setdefault("dtype", "bf16")
        # The repo key selects toolkit's quantized Comfy encoder/VAE candidates.
        # Its configs/processor resolve only through the frozen offline cache.
        mc.update(
            name_or_path=str(safe_relative(self.root, self.spec["transformer"])),
            extras_name_or_path=model_extras(self.root, self.spec),
            assistant_lora_path=str(lora),
            low_vram=True,
        )
        self.model = QwenImage2Model(
            device=self.device, model_config=ModelConfig(**mc), dtype="bf16"
        )

    # The toolkit's load_model, in two halves. Loading everything at once puts the text
    # encoder (8.8 GB) and the transformer (6.8 GB) in memory together. In halves, with
    # the text encoder dropped in between, a 16 GB machine is enough. Same weights, same
    # calls, same order within each half.
    def _paths(self):
        import extensions_built_in.diffusion_models.qwen_image_2.qwen_image_2 as q2

        mc = self.model.model_config
        model_path, base = mc.name_or_path, mc.extras_name_or_path
        if base == model_path and not os.path.isdir(base):
            base = q2.BASE_REPO
        elif os.path.isdir(model_path) and os.path.isdir(
            os.path.join(model_path, "text_encoder")
        ):
            base = model_path
        return q2, model_path, base

    def _load_conditioners(self):
        """Text encoder, processor and VAE: all that conditioning needs."""
        m = self.model
        q2, _, base = self._paths()
        processor = q2.QwenImage21TextEncoder.load_processor(base)
        te = q2.QwenImage21TextEncoder.load_model(
            base, dtype=m.torch_dtype, subfolder="text_encoder"
        )
        te.patch_vision_patch_embed()
        te.aitk_post_load(**m.component_load_kwargs("te"))
        te.requires_grad_(False)
        te.eval()
        q2.flush()
        vae = q2.AutoencoderKLQwenImage21.load(base, **m.component_load_kwargs("vae"))
        vae.requires_grad_(False)
        vae.eval()
        m.noise_scheduler = q2.QwenImage2Model.get_train_scheduler()
        m.vae = vae
        m.text_encoder = [te]
        m.tokenizer = [processor.tokenizer]
        m.processor = processor
        m.prompt_encoder = q2.QwenImage21PromptEncoder(te, processor)
        m.pipeline = q2.QwenImage21Pipeline(m)

    def _load_transformer(self):
        """The transformer with the LoRA attached."""
        m = self.model
        q2, model_path, base = self._paths()
        kw = m.component_load_kwargs("transformer")
        if m.model_config.assistant_lora_path is None:
            transformer = q2.QwenImage21Transformer2DModel.load(
                model_path, config_path=base, **kw
            )
        else:
            offload = kw.pop("offload", 0.0)
            transformer = q2.QwenImage21Transformer2DModel.load_model(
                model_path,
                dtype=kw["dtype"],
                config_path=base,
                qtype=(kw.get("qtype") or "").split("|", 1)[0] or None,
                quantize_on_load=False,
            )
            transformer.aitk_post_load(offload=0.0, **kw)
            m.load_training_adapter(transformer)
            if offload and offload > 0:
                import torch
                from toolkit.memory_management import MemoryManager

                MemoryManager.attach(
                    transformer,
                    torch.device(kw["quantize_device"]),
                    offload_percent=offload,
                    ignore_modules=list(transformer.get_offload_ignore_modules() or []),
                )
        q2.flush()
        m.model = transformer

    def sample(self, inputs, settings, workspace):
        self._shell()
        import gc
        import torch
        from extensions_built_in.diffusion_models.qwen_image_2.src.pipeline import (
            TURBO_SAMPLE_SIGMAS,
            VAE_SCALE_FACTOR,
            run_transformer,
        )

        model = self.model
        t0 = time.monotonic()
        resident = settings.get("resident", True)
        # Staged: a non-resident job in a fresh process loads one half at a time.
        staged = not resident and not self.full_loaded
        if staged:
            self._load_conditioners()
        elif not self.full_loaded:
            model.load_model()
            self.full_loaded = True
            self.loads += 1
        timings = {"load": time.monotonic() - t0}
        render, base = inputs["render.npy"], inputs["base.npy"]
        h, w = render.shape[:2]
        validate_sampling((h, w), settings["stride"], settings["steps"])
        p = Permissions(
            inputs["labels.npy"],
            inputs["write.npy"],
            inputs["immutable.npy"],
            settings["margin"],
            settings["context"],
        ).validate()
        f, win, dev = VAE_SCALE_FACTOR, 1024, self.device
        core = p.latent_core
        pin = torch.from_numpy(
            core.reshape(h // f, f, w // f, f).all(axis=(1, 3)).astype(np.float32)
        )
        wins = [
            (y, x)
            for y in window_starts(h, settings["stride"])
            for x in window_starts(w, settings["stride"])
            if not core[y : y + win, x : x + win].all()
        ]
        if not wins:
            raise ValueError("no sampling windows")

        def crop(y, x):
            return (
                torch.from_numpy(
                    render[y : y + win, x : x + win].astype(np.float32) / 255
                )
                .permute(2, 0, 1)
                .unsqueeze(0)
            )

        te, vae = model.text_encoder[0], model.vae
        dit = None if staged else model.model
        start = time.monotonic()
        with torch.no_grad():
            if resident:
                te.to(dev)
                vae.to(dev)
                dit.to(dev)
            elif staged:
                te.to(dev)
            else:
                dit.to("cpu")
                vae.to("cpu")
                te.to(dev)
                release(dev)
            prompt = settings.get("prompt", self.caption)
            embs = [
                model.get_prompt_embeds(
                    [prompt], control_images=[[crop(y, x)]], target_size=(win, win)
                ).to("cpu")
                for y, x in wins
            ]
            if staged:
                # The text encoder has done its work for this process.
                model.text_encoder, model.prompt_encoder = [], None
                del te
                gc.collect()
                release(dev)
                vae.to(dev)
            elif not resident:
                te.to("cpu")
                vae.to(dev)
                release(dev)
            conditions = []
            for y, x in wins:
                c = model._prepare_control_images(
                    model._normalize_control_images([[crop(y, x)]], 1),
                    target_pixels=win * win,
                )
                lat, shapes = model.encode_condition_images(c)
                conditions.append((lat.to("cpu"), shapes))
            known_latent = None
            if pin.any():
                fill = np.where((p.labels == 2)[..., None], base, render)
                img = torch.from_numpy(fill.astype(np.float32) / 127.5 - 1).permute(
                    2, 0, 1
                )
                vae.enable_tiling(
                    tile_sample_min_height=1024,
                    tile_sample_min_width=1024,
                    tile_sample_stride_height=768,
                    tile_sample_stride_width=768,
                )
                try:
                    known_latent = model.encode_images(
                        [img], device=dev, dtype=torch.bfloat16
                    ).to("cpu")
                finally:
                    vae.disable_tiling()
            timings["conditioning"] = time.monotonic() - start
            if staged:
                vae.to("cpu")
                release(dev)
                start = time.monotonic()
                self._load_transformer()
                dit = model.model
                dit.to(dev)
                timings["load_transformer"] = time.monotonic() - start
            elif not resident:
                te.to("cpu")
                vae.to("cpu")
                dit.to(dev)
                release(dev)
            channels, lh, lw, n = dit.config.in_channels, h // f, w // f, win // f
            noise = torch.randn(
                (1, channels, lh, lw),
                generator=torch.Generator("cpu").manual_seed(settings["seed"]),
                dtype=torch.float32,
            )
            sigmas = settings.get("sigmas", list(TURBO_SAMPLE_SIGMAS) + [0.0])
            if (
                len(sigmas) != settings["steps"] + 1
                or sigmas[-1] != 0
                or sigmas[0] != 1
                or not all(a > b for a, b in zip(sigmas, sigmas[1:]))
            ):
                raise ValueError(
                    "steps must match an explicit strictly decreasing 1..0 sigma schedule"
                )
            sched = model.get_sample_scheduler()
            # ai-toolkit's scheduler appends the terminal zero itself.
            sched.set_timesteps(sigmas=np.array(sigmas[:-1], np.float32), device=dev)
            sig = sched.sigmas.float().cpu()
            hann = torch.sin(math.pi * (torch.arange(n) + 0.5) / n) ** 2
            weights = (hann[:, None] * hann[None, :]).clamp_min(1e-3).to(dev)
            x, noise_d, pin_d = (
                noise.to(dev, torch.bfloat16),
                noise.to(dev),
                pin.to(dev),
            )
            known_d = known_latent.to(dev).float() if known_latent is not None else None
            timings["steps"] = []
            for i, ts in enumerate(sched.timesteps):
                start = time.monotonic()
                acc = torch.zeros((1, channels, lh, lw), device=dev)
                total = torch.zeros((lh, lw), device=dev)
                for (y, xx), embedding, (cl, cs) in zip(wins, embs, conditions):
                    ly, lx = y // f, xx // f
                    velocity = run_transformer(
                        dit,
                        x[:, :, ly : ly + n, lx : lx + n].contiguous(),
                        ts.expand(1).to(dev, torch.bfloat16) / 1000,
                        *model.pad_prompt_embeds(embedding.to(dev)),
                        condition_latents=cl.to(dev),
                        condition_shapes=cs,
                    )
                    acc[:, :, ly : ly + n, lx : lx + n] += velocity.float() * weights
                    total[ly : ly + n, lx : lx + n] += weights
                if torch.any((total == 0) & (pin_d == 0)):
                    raise ValueError("uncovered unpinned latent cells")
                xn = x.float() + (sig[i + 1] - sig[i]) * acc / total.clamp_min(1e-6)
                if known_d is not None:
                    s = float(sig[i + 1])
                    xn = pin_d * ((1 - s) * known_d + s * noise_d) + (1 - pin_d) * xn
                x = xn.to(torch.bfloat16)
                settle(dev)
                timings["steps"].append(time.monotonic() - start)
            b = io.BytesIO()
            torch.save(x.cpu(), b)
            atomic_bytes(workspace / "latents.pt", b.getvalue())
            # Full model remains loaded once, on CPU during decode, ready for the next job.
            if not staged:
                te.to("cpu")
                dit.to("cpu")
            release(dev)
        return "latents.pt", timings

    def decode(self, checkpoint, workspace, settings):
        self._shell()
        import torch

        model = self.model
        with torch.no_grad():
            if getattr(model, "vae", None) is None:
                from extensions_built_in.diffusion_models.qwen_image_2.src.vae import (
                    AutoencoderKLQwenImage21,
                )

                model.vae = AutoencoderKLQwenImage21.load(
                    model_extras(self.root, self.spec),
                    **model.component_load_kwargs("vae"),
                )
                model.vae.requires_grad_(False)
                model.vae.eval()
            if self.full_loaded:
                model.text_encoder[0].to("cpu")
                model.model.to("cpu")
            dev = self.device
            release(dev)
            model.vae.to(dev)
            latent = torch.load(checkpoint, map_location="cpu", weights_only=True).to(
                dev, torch.bfloat16
            )
            image = model.decode_to_images(latent)[0]
            model.vae.to("cpu")
            release(dev)
        return np.asarray(image.convert("RGB"))
