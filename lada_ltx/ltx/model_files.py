"""LTX model bundle discovery and tensor access (local files only; nothing is downloaded).

A bundle is one transformer file (the model choice x the precision) plus the shared VAE
and tuned decoder. Every file name is unique, so all variants can sit in one folder.
"""
from __future__ import annotations

import json
import logging
import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import get_args


from lada_ltx._frozen import is_frozen
from lada_ltx.session_config import LtxModelName

logger = logging.getLogger(__name__)

LTX_MODELS: tuple[LtxModelName, ...] = get_args(LtxModelName)

@dataclass(frozen=True)
class DownloadableFile:
    name: str
    size_bytes: int
    sha256: str


# Every model choice uses the one local transformer file.
LTX_TRANSFORMER_FILE = "lada-ltx.safetensors"
_TRANSFORMER_NAMES: dict[tuple[LtxModelName, bool], str] = {
    (model, fast): LTX_TRANSFORMER_FILE for model in get_args(LtxModelName) for fast in (False, True)
}
_SHARED_NAMES = ("vae.safetensors", "vae-decoder.safetensors")

@dataclass(frozen=True)
class PlaceholderTensors:
    """The trial's stand-in for one model file: the real tensor names, shapes and dtypes,
    filled with random values. ``part`` is ``int8``/``nvfp4`` (the transformer of
    ``model``), ``vae`` or ``vae-decoder``."""

    part: str
    model: LtxModelName


LTX_TRIAL_NOTICE = "LTX trial mode: output is not restored. Speed matches a real run, except model loading."

# Chosen so a random INT8 / FP4 weight comes out near 1/sqrt(4096), like a trained one.
_PLACEHOLDER_SCALES = {".scales": 2e-4, ".weight_scale_2": 5e-3, ".weight_scale": 1.0}
_TORCH_DTYPES = {
    "BOOL": "bool", "U8": "uint8", "I8": "int8", "I16": "int16", "I32": "int32", "I64": "int64",
    "F16": "float16", "BF16": "bfloat16", "F32": "float32", "F64": "float64",
    "F8_E4M3": "float8_e4m3fn", "F8_E5M2": "float8_e5m2",
}


def _fill_tensor_groups(reader, group_names, groups) -> None:
    for names, destinations in zip(group_names, groups, strict=True):
        if tuple(destinations) != tuple(names):
            raise ValueError("tensor group does not match its declared names")
        for name, destination in destinations.items():
            reader.get_tensor_into(name, destination)


class _PlaintextHandle:
    def __init__(self, path: Path) -> None:
        from safetensors import safe_open
        self._source = safe_open(str(path), framework="pt", device="cpu")

    def __enter__(self):
        self._source.__enter__()
        return self

    def __exit__(self, *exc) -> None:
        self._source.__exit__(*exc)

    def keys(self):
        return self._source.keys()

    def offset_keys(self):
        return self._source.offset_keys()

    def metadata(self):
        return self._source.metadata()

    def get_tensor(self, name: str):
        return self._source.get_tensor(name)

    def tensor_specs(self):
        import torch
        result = {}
        for name in self.keys():
            tensor = self._source.get_slice(name)
            result[name] = (getattr(torch, _TORCH_DTYPES[tensor.get_dtype()]), tuple(tensor.get_shape()))
        return result

    def get_tensor_into(self, name: str, destination) -> None:
        destination.copy_(self._source.get_tensor(name))

    def read_tensors_into(self, group_names, groups) -> None:
        _fill_tensor_groups(self, group_names, groups)


class PlaceholderHandle:
    """``safe_open``-like reader of placeholder tensors. Every tensor of one dtype is a
    fresh copy of the same seeded random pool, so it costs what reading the file costs in
    RAM, not what generating 13 GB of random numbers would."""

    def __init__(self, source: PlaceholderTensors) -> None:
        from lada_ltx.ltx import trial_shapes as S

        if source.part in S.TRANSFORMER:
            parts = S.TRANSFORMER[source.part]
            self._specs = dict(parts["top"])
            for index in range(S.BLOCKS):
                self._specs.update({f"blocks.{index}.{name}": spec for name, spec in parts["block"].items()})
            steps, stg = S.STEPS[source.model]
            self._metadata = {
                "sigmas": json.dumps([round(1 - step / steps, 6) for step in range(steps + 1)]),
                "stg_scale": "1.0" if stg else "0.0",
            }
        elif source.part == "vae":
            self._specs, self._metadata = dict(S.VAE), {"config": json.dumps(S.VAE_CONFIG)}
        else:
            self._specs, self._metadata = dict(S.VAE_DECODER), {}
        self._pools: dict = {}

    def __enter__(self) -> PlaceholderHandle:
        return self

    def __exit__(self, *exc) -> None:
        self._pools.clear()

    def metadata(self) -> dict[str, str]:
        return self._metadata

    def keys(self) -> list[str]:
        return list(self._specs)

    def offset_keys(self) -> list[str]:
        return list(self._specs)

    def tensor_specs(self):
        import torch
        return {name: (getattr(torch, _TORCH_DTYPES[dtype]), tuple(shape))
                for name, (dtype, shape) in self._specs.items()}

    def get_tensor_into(self, name: str, destination) -> None:
        dtype, shape = self._specs[name]
        scale = next((value for suffix, value in _PLACEHOLDER_SCALES.items() if name.endswith(suffix)), None)
        if scale is not None:
            destination.fill_(scale)
        else:
            destination.copy_(self._pool(dtype)[:math.prod(shape)].view(shape))

    def get_tensor(self, name: str):
        import torch

        dtype, shape = self._specs[name]
        scale = next((value for suffix, value in _PLACEHOLDER_SCALES.items() if name.endswith(suffix)), None)
        if scale is not None:
            return torch.full(shape, scale).to(getattr(torch, _TORCH_DTYPES[dtype]))
        return self._pool(dtype)[: math.prod(shape)].view(shape).clone()

    def _pool(self, dtype: str):
        import torch

        if dtype not in self._pools:
            numel = max(math.prod(shape) for kind, shape in self._specs.values() if kind == dtype)
            generator = torch.Generator().manual_seed(0)
            torch_dtype = getattr(torch, _TORCH_DTYPES[dtype])
            if dtype in ("I8", "U8"):
                low, high = (-127, 128) if dtype == "I8" else (0, 256)
                self._pools[dtype] = torch.randint(low, high, (numel,), generator=generator, dtype=torch_dtype)
            else:
                self._pools[dtype] = (torch.randn(numel, generator=generator) * 0.02).to(torch_dtype)
        return self._pools[dtype]

    def read_tensors_into(self, group_names, groups) -> None:
        _fill_tensor_groups(self, group_names, groups)


def open_tensors(path: Path | PlaceholderTensors):
    if isinstance(path, PlaceholderTensors):
        return PlaceholderHandle(path)
    if not is_frozen() and path.suffix != ".enc" and path.is_file():
        return _PlaintextHandle(path)
    from lada_ltx.license_api import require_protection

    require_protection()
    from lada_ltx.protection.protected_tensors import open_ltx_tensors
    return open_ltx_tensors(path)


def bundle_names(model: LtxModelName, *, fast: bool) -> tuple[str, str, str]:
    """(transformer, vae, tuned decoder) file names of one model choice."""
    return (_TRANSFORMER_NAMES[(model, fast)], *_SHARED_NAMES)


def _bundle_paths(directory: Path, model: LtxModelName, *, fast: bool) -> list[Path]:
    paths = [directory / name for name in bundle_names(model, fast=fast)]
    return [path.with_name(path.name + ".enc") if is_frozen() or not path.is_file() else path for path in paths]


@dataclass(frozen=True)
class LtxModelFiles:
    transformer: Path | PlaceholderTensors
    vae: Path | PlaceholderTensors
    tuned_decoder: Path | PlaceholderTensors

    @property
    def transformer_name(self) -> str:
        """The transformer's published file name (it names the model and precision); a
        trial's placeholder gets the name of the file it stands in for."""
        if isinstance(self.transformer, PlaceholderTensors):
            return _TRANSFORMER_NAMES[(self.transformer.model, self.transformer.part == "nvfp4")]
        return self.transformer.name.removesuffix(".enc")

    @classmethod
    def placeholder(cls, model: LtxModelName, *, fast: bool) -> LtxModelFiles:
        """Random weights shaped like ``model``'s files, for the trial: runs every pass at
        full cost with no model files and no license, and restores nothing."""
        return cls(
            PlaceholderTensors("nvfp4" if fast else "int8", model),
            PlaceholderTensors("vae", model),
            PlaceholderTensors("vae-decoder", model),
        )

    @classmethod
    def from_dir(cls, directory: Path, model: LtxModelName, *, fast: bool) -> LtxModelFiles:
        """The bundle of ``model``; ``fast`` picks its NVFP4 transformer over the INT8 one."""
        paths = _bundle_paths(directory, model, fast=fast)
        if any(path.suffix == ".enc" for path in paths):
            from lada_ltx.license_api import require_protection

            require_protection()
            from lada_ltx.protection.protected_tensors import check_ltx_license
            check_ltx_license()
        missing = [str(path) for path in paths if not path.is_file()]
        if missing:
            raise FileNotFoundError(f"LTX model files missing: {', '.join(missing)}")
        return cls(*paths)


def model_installed(directory: Path, model: LtxModelName, *, fast: bool) -> bool:
    """Whether every file of this model choice is on disk; checks no license."""
    return all(path.is_file() for path in _bundle_paths(directory, model, fast=fast))


def bundle_present(directory: Path) -> bool:
    """Whether any LTX model can run from ``directory``; checks no license."""
    return any(model_installed(directory, model, fast=fast) for model in LTX_MODELS for fast in (False, True))


def missing_downloads(directory: Path, model: LtxModelName, *, fast: bool) -> list[DownloadableFile]:
    """The model files this choice needs that are not on disk (no download is offered)."""
    return [DownloadableFile(path.name, 0, "") for path in _bundle_paths(directory, model, fast=fast) if not path.is_file()]


def download_size_text(files: list[DownloadableFile]) -> str:
    return f"{sum(f.size_bytes for f in files) / 1e9:.1f} GB"


