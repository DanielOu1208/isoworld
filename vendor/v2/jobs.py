"""Content-addressed bundles and a fenced, recoverable directory job queue."""

import shutil
import tempfile
import time
import uuid
from pathlib import Path

from common import (
    atomic_json,
    atomic_npy,
    code_hash,
    digest,
    file_hash,
    locked,
    read_json,
    safe_relative,
)
from processor_check import check_offline_processor


class LostLease(RuntimeError):
    pass


def model_identity(spec):
    return digest(spec)


QWEN_EXTRAS_REPO = "Qwen/Qwen-Image-2.1"


def model_extras(root, spec):
    """Keep the registered Comfy repo key; local full checkpoints still use paths."""
    if spec["extras"] == QWEN_EXTRAS_REPO:
        if not spec.get("hf_home"):
            raise ValueError(
                "repo extras require a frozen hf_home under the model root"
            )
        return QWEN_EXTRAS_REPO
    return str(safe_relative(root, spec["extras"]))


def check_asset_link(path, base):
    if not path.is_symlink():
        return
    if not path.exists():
        raise ValueError(
            f"dangling symlink in staged model assets: {path.relative_to(base)}"
        )
    if path.is_dir():
        # rglob does not descend directory links. Reject them rather than
        # accepting required files that were never included in the manifest.
        raise ValueError(
            f"directory symlink in staged model assets; copy its contents: {path.relative_to(base)}"
        )


def qwen_cache(root, spec):
    cache = safe_relative(root, f"{spec['hf_home']}/hub/models--Qwen--Qwen-Image-2.1")
    for path in cache.rglob("*"):
        check_asset_link(path, cache)
    ref = cache / "refs/main"
    if not ref.is_file():
        raise ValueError("missing cached Qwen refs/main")
    revision = ref.read_text().strip()
    if len(revision) != 40 or any(c not in "0123456789abcdef" for c in revision):
        raise ValueError("cached Qwen refs/main must name an exact snapshot revision")
    snapshot = cache / "snapshots" / revision
    for name in (
        "transformer/config.json",
        "text_encoder/config.json",
        "vae/config.json",
        "processor/tokenizer.json",
        "processor/config.json",
        "processor/preprocessor_config.json",
    ):
        if not (snapshot / name).is_file():
            raise ValueError(f"missing cached Qwen config/processor: {name}")
    return cache


def model_files(root, spec):
    """Enumerate every local asset actually eligible for loading, including toolkit source."""
    names = set()
    extras = model_extras(root, spec)
    paths = {
        field: safe_relative(root, spec[field])
        for field in ("config", "lora", "transformer", "toolkit")
    }
    paths["extras"] = (
        qwen_cache(root, spec) if extras == QWEN_EXTRAS_REPO else Path(extras)
    )
    for field, path in paths.items():
        if path.is_file():
            names.add(str(path.relative_to(Path(root).resolve())))
        elif path.is_dir():
            for p in path.rglob("*"):
                check_asset_link(p, path)
                relative_parts = p.relative_to(path).parts
                if not p.is_file() or {".git", "__pycache__"} & set(relative_parts):
                    continue
                if (
                    field == "toolkit"
                    and p.suffix != ".py"
                    and path / "models" not in p.parents
                ):
                    continue
                names.add(str(p.relative_to(Path(root).resolve())))
        else:
            raise ValueError(f"missing model asset: {field}")
    return names


def freeze_model(root, spec):
    if spec["backend"] != "qwen" or not spec.get("runtime"):
        raise ValueError("Qwen model specification and runtime versions required")
    names = sorted(model_files(root, spec))
    processor = check_offline_processor(root, spec, model_extras(root, spec))
    return {
        **spec,
        "processor_check": processor,
        "files": {n: file_hash(safe_relative(root, n)) for n in names},
    }


def verify_model(root, spec):
    if not spec.get("files") and spec.get("backend") != "mock":
        raise ValueError(
            "model manifest must hash the weights, config, tokenizer and toolkit code"
        )
    if spec.get("backend") == "qwen" and set(spec["files"]) != model_files(root, spec):
        raise ValueError(
            "model manifest does not cover the complete local model/toolkit inputs"
        )
    for name, sha in spec.get("files", {}).items():
        if file_hash(safe_relative(root, name)) != sha:
            raise ValueError(f"model input changed: {name}")


def verify_job(folder):
    folder = Path(folder)
    job = read_json(folder / "job.json")
    claimed_id = job.pop("id")
    if digest(job) != claimed_id or folder.name != claimed_id:
        raise ValueError("job manifest identity mismatch")
    job["id"] = claimed_id
    if job["code"] != code_hash():
        raise ValueError("job was prepared with different v2 code")
    for name, sha in job["inputs"].items():
        if file_hash(safe_relative(folder / "inputs", name)) != sha:
            raise ValueError(f"job input changed: {name}")
    return job


class Queue:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = self.root / ".queue.lock"

    def submit(self, arrays, model, settings, sources, metadata=None, max_attempts=3):
        if max_attempts < 1:
            raise ValueError("max_attempts must be positive")
        stage = Path(tempfile.mkdtemp(prefix=".stage-", dir=self.root))
        try:
            hashes = {}
            for name, value in arrays.items():
                path = safe_relative(stage / "inputs", name)
                atomic_npy(path, value)
                hashes[name] = file_hash(path)
            metadata = dict(metadata or {})
            binding = metadata.pop("assembler_claim", None)
            job = {
                "schema": 2,
                "inputs": hashes,
                "model": model,
                "settings": settings,
                "sources": sources,
                "metadata": metadata,
                "code": code_hash(),
            }
            identity = digest(job)
            job["id"] = identity
            atomic_json(stage / "job.json", job)
            with locked(self.lock):
                destination = self.root / identity
                if destination.exists():
                    verify_job(destination)
                    if (
                        read_json(destination / "state.json")["max_attempts"]
                        != max_attempts
                    ):
                        raise ValueError("existing job has different retry policy")
                    if binding:
                        atomic_json(
                            destination / "binding.json", {"assembler_claim": binding}
                        )
                    return identity
                atomic_json(
                    stage / "state.json",
                    {
                        "status": "pending",
                        "attempts": 0,
                        "max_attempts": max_attempts,
                        "history": [],
                        "expires": 0,
                    },
                )
                if binding:
                    atomic_json(stage / "binding.json", {"assembler_claim": binding})
                stage.rename(destination)
                from common import fsync_dir

                fsync_dir(self.root)
            return identity
        finally:
            if stage.exists():
                shutil.rmtree(stage)

    def claim(self, worker, model_id, lease=180, now=None):
        now = time.time() if now is None else now
        with locked(self.lock):
            if (self.root / "STOP").exists():
                return None
            for folder in sorted(self.root.iterdir()):
                if folder.name.startswith(".") or not folder.is_dir():
                    continue
                state = read_json(folder / "state.json")
                if state["status"] in ("done", "failed"):
                    continue
                if state["status"] == "running" and state["expires"] > now:
                    continue
                if model_identity(read_json(folder / "job.json")["model"]) != model_id:
                    continue
                if state["attempts"] >= state["max_attempts"]:
                    state.update(
                        status="failed",
                        error="retry budget exhausted after expired lease",
                    )
                    atomic_json(folder / "state.json", state)
                    continue
                try:
                    job = verify_job(folder)
                except (ValueError, OSError) as error:
                    state.update(
                        status="failed", error=f"invalid frozen inputs: {error}"
                    )
                    atomic_json(folder / "state.json", state)
                    continue
                state["attempts"] += 1
                token = uuid.uuid4().hex
                state.update(
                    status="running", worker=worker, token=token, expires=now + lease
                )
                attempt = f"attempts/{state['attempts']}-{token}"
                state["workspace"] = attempt
                state["history"].append({"workspace": attempt, "token": token})
                atomic_json(folder / "state.json", state)
                return {
                    "job": job,
                    "token": token,
                    "folder": str(folder),
                    "workspace": str(folder / attempt),
                }
        return None

    def _owned(self, claim):
        folder = Path(claim["folder"])
        state = read_json(folder / "state.json")
        if (
            state["status"] != "running"
            or state["token"] != claim["token"]
            or state["expires"] <= time.time()
        ):
            raise LostLease(
                "worker lost its queue lease; its results cannot be published"
            )
        return folder, state

    def heartbeat(self, claim, lease=180):
        with locked(self.lock):
            folder, state = self._owned(claim)
            state["expires"] = time.time() + lease
            atomic_json(folder / "state.json", state)

    def finish(self, claim, completion):
        with locked(self.lock):
            folder, state = self._owned(claim)
            if completion["job"] != claim["job"]["id"]:
                raise ValueError("completion belongs to another input identity")
            for name, sha in completion["outputs"].items():
                if file_hash(safe_relative(Path(claim["workspace"]), name)) != sha:
                    raise ValueError("completion output changed")
            atomic_json(Path(claim["workspace"]) / "complete.json", completion)
            state.update(
                status="done", completion=f"{state['workspace']}/complete.json"
            )
            atomic_json(folder / "state.json", state)

    def fail(self, claim, error):
        with locked(self.lock):
            folder, state = self._owned(claim)
            state.update(
                status="pending"
                if state["attempts"] < state["max_attempts"]
                else "failed",
                error=str(error),
                expires=0,
            )
            atomic_json(folder / "state.json", state)

    def completed(self, identity):
        folder = self.root / identity
        verify_job(folder)
        with locked(self.lock):
            state = read_json(folder / "state.json")
            if state["status"] != "done":
                return None
            path = safe_relative(folder, state["completion"])
            rec = read_json(path)
            if rec["job"] != identity:
                raise ValueError("cached completion identity mismatch")
            for name, sha in rec["outputs"].items():
                if file_hash(safe_relative(path.parent, name)) != sha:
                    raise ValueError("cached completion is corrupt")
            return path.parent, rec
