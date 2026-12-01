"""CPU-only, offline processor preflight in a fresh copy of the freezing runtime."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from common import safe_relative

_LOAD_PROCESSOR = """
import json, sys, transformers
from transformers import AutoProcessor
processor = AutoProcessor.from_pretrained(
    sys.argv[1], subfolder="processor", local_files_only=True, trust_remote_code=False)
tokenizer = getattr(processor, "tokenizer", None)
if tokenizer is None or len(tokenizer) < 1000:
    raise ValueError("offline processor returned an incomplete tokenizer")
print(json.dumps({"status": "ready", "processor_class": type(processor).__name__,
    "tokenizer_class": type(tokenizer).__name__, "vocab_size": len(tokenizer),
    "transformers_version": transformers.__version__}))
"""


def check_offline_processor(root, spec, source):
    """No model weights or GPU are loaded. Missing dependencies fail the freeze."""
    env = dict(os.environ)
    env.update(
        CUDA_VISIBLE_DEVICES="",
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
        TOKENIZERS_PARALLELISM="false",
    )
    # A fresh process makes HF cache constants obey the staged environment even
    # if the parent already imported transformers against a different cache.
    with tempfile.TemporaryDirectory(prefix="qwen-v2-processor-") as private_cache:
        home = (
            safe_relative(root, spec["hf_home"])
            if spec.get("hf_home")
            else Path(private_cache)
        )
        env.update(
            HF_HOME=str(home),
            HF_HUB_CACHE=str(home / "hub"),
            HUGGINGFACE_HUB_CACHE=str(home / "hub"),
        )
        try:
            result = subprocess.run(
                [sys.executable, "-I", "-c", _LOAD_PROCESSOR, str(source)],
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
            )
        except subprocess.TimeoutExpired as error:
            raise ValueError(
                "offline processor preflight timed out in the freezing runtime"
            ) from error
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()[-2000:]
        raise ValueError(
            f"offline processor preflight failed in the freezing runtime: {detail}"
        )
    try:
        record = json.loads(result.stdout)
        if (
            record["status"] != "ready"
            or not record["processor_class"]
            or record["vocab_size"] < 1000
        ):
            raise ValueError("incomplete tokenizer")
    except (ValueError, KeyError, TypeError) as error:
        raise ValueError(
            "offline processor preflight returned no complete processor/tokenizer"
        ) from error
    return record
