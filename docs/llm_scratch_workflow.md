# LLM Scratch Workflow

This repo now has a disposable workflow for testing LLM-generated decomp candidates without touching the real matching source files.

## Prepare a scratch workspace

From the repo root:

```sh
python3 tools/llm_decomp_scratch.py prepare func_15143044
```

That creates a scratch directory under your system temp directory, in `conker-llm-scratch/<function>/`
(for example `/tmp/conker-llm-scratch/<function>/` on Linux, or a `/var/folders/.../T/conker-llm-scratch/<function>/`
path on macOS), with:

- `candidate.c`: paste one candidate implementation here
- `prompt.md`: ready-to-send prompt with source context and original asm
- `metadata.json`: paths for the checker
- `verify.sh`: convenience wrapper around the checker

## Check a candidate

After editing `candidate.c`, run:

```sh
python3 tools/llm_decomp_scratch.py check func_15143044
```

Or point directly at the scratch directory:

```sh
python3 tools/llm_decomp_scratch.py check /path/to/conker-llm-scratch/func_15143044
```

The checker:

1. Builds a temporary `GLOBAL_ASM` wrapper for the original function.
2. Compiles both the wrapper and your candidate with the repo's asm-processor and IDO toolchain inside Docker.
3. Objdumps both objects.
4. Compares the single function block and writes a unified diff if they differ.

## Docker image

The checker expects the repo's amd64 build image:

```sh
docker build --platform linux/amd64 . -t conker-amd64
```
