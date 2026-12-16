"""

Everything this needs now lives inside this directory:

    runtime/                     the release's CPython 3.13.13 (conda-forge) runtime:
                                 python.exe, the stdlib zip, torch 2.12.1+cu130, Triton
                                 3.7.1, TensorRT 10.16, av 18.1, cv2, onnxruntime, ...
    runtime/tools/               ffmpeg 8 / ffprobe 8 (the pipeline rejects other majors)
    runtime/triton_prebuilt/     the shipped ``cuda_utils`` build helper module
    runtime/assets/              logos and the sample clips
    .pydeps/                     pure-Python deps the embedded distribution lacks
    model_weights/               plaintext safetensors, TRT engines, both compile caches
    lada_ltx/                       the unmodified 0.11.3 source tree

The release ships a Nuitka-built ``lada-ltx.exe`` that gets several things from its frozen
bootstrap (``lada_ltx._frozen``) which a plain source run does not.  This launcher reproduces
them so the tree computes the same way the shipped binary does:

* ``TRITON_BACKENDS_IN_TREE=1`` and the shipped ``triton_prebuilt`` helper modules, so
  Triton finds its backend without package metadata and without a C compiler;
* ``codecache.torch_key`` pinned to the frozen build's constant, ``compile_threads = 1``
  and the frozen config-module patch, which together keep Inductor's caching and codegen
  identical to the frozen build's;
* ``LADA_LTX_NATIVE=0``: the release ships no ``lada_ltx_native`` extension, so the
  frozen build always took the torch.compile path.  Without this the toolchain probe
  raises on conda-forge's ``sys.version`` string (``platform._sys_version`` cannot parse
  ``3.13.13 | packaged by conda-forge | ...``).

The cheap trick that made the tree usable as-is: it is *not* frozen, so ``is_frozen()`` is
false, ``lada_ltx.protection`` is never imported, ``model_weights_dir()`` is CWD-relative and
``model_files.open_tensors()`` reads the plaintext safetensors instead of the ``.enc``
blobs.  Run with CWD set to this tree (``model_weights_dir()`` is CWD-relative).

Autotune note: the release pins its Triton tile choices in the signed
``model_weights/torch-compile-cache/ltx-worker/autotune.signed`` snapshot, and ships the
compiled kernels as ``lada-triton-kernel-v1`` bundles.  Neither can be replayed here --
those cache keys are salted with a per-run temporary libdevice path and the pin keys are
opaque -- and it would not make the output bit-stable anyway: for a whole-video restore the
decoder's tile layout comes from the *live* free VRAM (``free_vram_budget``), and the
transformer's resident block count comes from the same budget, so the arithmetic depends on
machine state.  ``model_weights/compile-cache-src`` simply keeps this build's own Inductor
decisions, which makes repeated runs in a stable state byte-identical.

Environment overrides: ``LADA_LTX_INDUCTOR_CACHE`` and ``LADA_LTX_TRITON_CACHE`` repoint the two
cache directories (e.g. at empty ones for a from-scratch measurement).
"""
import hashlib
import os
import runpy
import sys
from pathlib import Path

LADA_LTX = Path(__file__).resolve().parent
RUNTIME = LADA_LTX / "runtime"
PYDEPS = LADA_LTX / ".pydeps"


def _use_bundled_python() -> None:
    """Re-exec under ``runtime/python.exe`` when started by any other interpreter."""
    exe = RUNTIME / "python.exe"
    if not exe.is_file() or os.environ.get("LADA_LTX_REEXECED") == "1":
        return
    try:
        if Path(sys.executable).resolve() == exe.resolve():
            return
    except OSError:
        pass
    os.environ["LADA_LTX_REEXECED"] = "1"
    os.execv(str(exe), [str(exe), *sys.argv])


_use_bundled_python()

# Import order matches the release run: the tree first, then the pure-Python deps, then
# whatever the runtime's own prefix contributes.
sys.path.insert(0, str(LADA_LTX))
sys.path.insert(1, str(PYDEPS))

# The pipeline resolves ffmpeg/ffprobe through PATH and refuses any major version but 8;
# the bundled tools directory has exactly the pair the release shipped.
os.environ["PATH"] = str(RUNTIME / "tools") + os.pathsep + os.environ.get("PATH", "")

os.environ.setdefault("TRITON_BACKENDS_IN_TREE", "1")
os.environ.setdefault("LADA_LTX_NATIVE", "0")
# The ambient environment may already export TORCHINDUCTOR_CACHE_DIR (a shared tool cache);
# lada-ltx's configure_torch_compile_cache() only uses setdefault, so it must be overridden
# here or every run would compile into that unrelated cache.
os.environ["TORCHINDUCTOR_CACHE_DIR"] = os.environ.get(
    "LADA_LTX_INDUCTOR_CACHE", str(LADA_LTX / "model_weights" / "compile-cache-src")
)
os.environ["TRITON_CACHE_DIR"] = os.environ.get(
    "LADA_LTX_TRITON_CACHE", str(LADA_LTX / "model_weights" / "triton-cache-ref")
)


def _reset_caches_from_another_install() -> None:
    """Inductor and Triton store absolute paths in their caches (saved graphs point at kernel
    files, Triton's group files list absolute child paths). Caches made by a copy of this tree
    at another location (e.g. C:\\Intel\\lada-ltx) therefore keep writing autotune results into
    that old folder, re-creating it, and never really hit. A stamp records which install built
    the caches; when it is missing or names another folder, both default caches are cleared so
    this install rebuilds them in its own folder. Overridden cache dirs are left alone."""
    import shutil

    defaults = (
        ("LADA_LTX_INDUCTOR_CACHE", "TORCHINDUCTOR_CACHE_DIR"),
        ("LADA_LTX_TRITON_CACHE", "TRITON_CACHE_DIR"),
    )
    caches = [Path(os.environ[var]) for override, var in defaults if override not in os.environ]
    if not caches:
        return
    here = os.path.normcase(str(LADA_LTX))
    stamp = LADA_LTX / "model_weights" / ".compile-cache-root"
    try:
        if os.path.normcase(stamp.read_text(encoding="utf-8").strip()) == here:
            return
    except OSError:
        pass
    try:
        for cache in caches:
            if cache.is_dir():
                shutil.rmtree(cache, ignore_errors=True)
            cache.mkdir(parents=True, exist_ok=True)
        stamp.write_text(str(LADA_LTX), encoding="utf-8")
        print(f"Compile caches were built at another install location; cleared them for {LADA_LTX} "
              "(the first run compiles and tunes its kernels again).", file=sys.stderr)
    except OSError as e:
        print(f"Could not reset the compile caches: {e}", file=sys.stderr)


_reset_caches_from_another_install()

import torch  # noqa: E402
import torch._inductor.config as inductor_config  # noqa: E402
from torch._inductor import codecache  # noqa: E402
from torch.utils import _config_module  # noqa: E402

from lada_ltx._frozen import use_prebuilt_triton_modules  # noqa: E402

use_prebuilt_triton_modules(RUNTIME / "triton_prebuilt")

inductor_config.compile_threads = 1
codecache.torch_key.set(
    hashlib.sha256(f"frozen torch {torch.__version__}".encode()).digest()
)
_config_module.get_assignments_with_compile_ignored_comments = lambda module: set()

sys.argv = ["lada_ltx", *sys.argv[1:]]
runpy.run_module("lada_ltx", run_name="__main__")
