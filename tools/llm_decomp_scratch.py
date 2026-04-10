#!/usr/bin/env python3

from __future__ import annotations

import argparse
import difflib
import json
import subprocess
import sys
import tempfile
import textwrap
from dataclasses import dataclass
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = ROOT / "conker"
DEFAULT_SCRATCH_ROOT = Path(tempfile.gettempdir()) / "conker-llm-scratch"

OPT_FLAGS = ["-O2", "-g3"]
INCLUDE_FLAGS = [
    "-I",
    ".",
    "-I",
    "include",
    "-I",
    "include/2.0L",
    "-I",
    "include/2.0L/PR",
    "-I",
    "include/libc",
    "-I",
    "src/libultra/os",
    "-I",
    "src/libultra/audio",
    "-I",
    "src/libultra/io",
]
CC_FLAGS = [
    "-c",
    "-32",
    "-G",
    "0",
    "-Xfullwarn",
    "-Xcpluscomm",
    "-signed",
    "-nostdinc",
    "-non_shared",
    "-Wab,-r4300_mul",
    "-D_LANGUAGE_C",
    "-D_FINALROM",
    "-DF3DEX_GBI_2",
    "-D_MIPS_SZLONG=32",
    "-woff",
    "649,838",
]
MIPS_FLAGS = ["-mips2", "-o32"]


@dataclass
class FunctionTarget:
    function: str
    source_path: Path
    asm_rel_path: Path


def default_scratch_dir(function: str) -> Path:
    return DEFAULT_SCRATCH_ROOT / function


def resolve_scratch_dir(path_or_function: str) -> Path:
    candidate = Path(path_or_function)
    if candidate.exists():
        return candidate.resolve()
    return default_scratch_dir(path_or_function)


def find_function_target(repo_project_root: Path, function: str) -> FunctionTarget:
    for source_path in sorted((repo_project_root / "src").rglob("*.c")):
        for line in source_path.read_text(encoding="utf-8").splitlines():
            marker = f'{function}.s")'
            if "#pragma GLOBAL_ASM(" in line and marker in line:
                asm_string = line.split('"')[1]
                return FunctionTarget(function, source_path, Path(asm_string))

    asm_matches = sorted((repo_project_root / "asm" / "nonmatchings").rglob(f"{function}.s"))
    if len(asm_matches) == 1:
        for source_path in sorted((repo_project_root / "src").rglob("*.c")):
            if function in source_path.read_text(encoding="utf-8"):
                return FunctionTarget(
                    function,
                    source_path,
                    asm_matches[0].relative_to(repo_project_root),
                )

    raise FileNotFoundError(f"Could not locate source/asm pair for {function}")


def source_context(source_path: Path, function: str, radius: int = 6) -> str:
    lines = source_path.read_text(encoding="utf-8").splitlines()
    target_index = None
    for index, line in enumerate(lines):
        if function in line:
            target_index = index
            break
    if target_index is None:
        return ""

    start = max(0, target_index - radius)
    end = min(len(lines), target_index + radius + 1)
    rendered = []
    for line_no in range(start, end):
        rendered.append(f"{line_no + 1:4}: {lines[line_no]}")
    return "\n".join(rendered)


def candidate_template(function: str) -> str:
    return textwrap.dedent(
        f"""\
        #include <ultra64.h>

        #include "functions.h"
        #include "variables.h"

        // Add any missing extern declarations above the candidate function.
        // Replace this placeholder with a single candidate implementation for {function}.
        // Keep this file limited to the one function you are testing.
        // TODO: replace this placeholder with a candidate implementation.
        """
    )


def prompt_text(target: FunctionTarget, asm_text: str, context: str, scratch_dir: Path) -> str:
    return textwrap.dedent(
        f"""\
        # LLM Scratch Decomp Prompt

        Target function: `{target.function}`
        Source file: `{target.source_path}`
        ASM file: `{target.asm_rel_path}`
        Scratch dir: `{scratch_dir}`

        Objective:
        - Produce a candidate C implementation for exactly one function.
        - Optimize for byte-accurate matching with the Conker IDO toolchain, not readability.
        - Preserve callback-style unused parameters, signedness, stack behavior, and float operation order.
        - Do not refactor nearby code or invent helper wrappers.

        Workflow:
        1. Write one candidate function into `candidate.c`.
        2. Run `python3 tools/llm_decomp_scratch.py check {scratch_dir}` from the repo root.
        3. If the objdump differs, revise the candidate and repeat.
        4. Only move the function into the real source file after the scratch check reports an exact match.

        Source context:
        ```c
        {context}
        ```

        Original asm:
        ```asm
        {asm_text.rstrip()}
        ```
        """
    )


def metadata_text(target: FunctionTarget) -> str:
    data = {
        "function": target.function,
        "source_path": str(target.source_path),
        "asm_rel_path": str(target.asm_rel_path),
        "project_root": str(PROJECT_ROOT),
    }
    return json.dumps(data, indent=2, sort_keys=True) + "\n"


def load_metadata(scratch_dir: Path) -> dict:
    metadata_path = scratch_dir / "metadata.json"
    return json.loads(metadata_path.read_text(encoding="utf-8"))


def extract_function_block(objdump_text: str, function: str) -> str:
    lines = objdump_text.splitlines()
    start = None
    for index, line in enumerate(lines):
        if line.endswith(f"<{function}>:"):
            start = index
            break
    if start is None:
        raise ValueError(f"Could not find function block for {function}")

    end = len(lines)
    for index in range(start + 1, len(lines)):
        if lines[index].endswith(">:") and lines[index].startswith("0000"):
            end = index
            break
        if not lines[index].strip():
            end = index
            break
    return "\n".join(lines[start:end]).rstrip() + "\n"


def docker_image_exists(image: str) -> bool:
    result = subprocess.run(
        ["docker", "image", "inspect", image],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    return result.returncode == 0


def run_docker_check(scratch_dir: Path, metadata: dict, docker_image: str) -> tuple[str, str]:
    scratch_dir = scratch_dir.resolve()
    candidate_path = scratch_dir / "candidate.c"
    if "TODO: replace this placeholder" in candidate_path.read_text(encoding="utf-8"):
        raise SystemExit("candidate.c still has the placeholder text; add a candidate function first.")

    expected_wrapper = scratch_dir / "expected_wrapper.c"
    expected_wrapper.write_text(
        textwrap.dedent(
            f"""\
            #include <ultra64.h>

            #include "functions.h"
            #include "variables.h"

            #pragma GLOBAL_ASM("/conker/conker/{metadata['asm_rel_path']}")
            """
        ),
        encoding="utf-8",
    )

    script = textwrap.dedent(
        """\
        set -euo pipefail
        mkdir -p /scratch/out
        cd /conker/conker

        python3 ../tools/asm-processor/asm_processor.py -O2 -g3 /scratch/expected_wrapper.c > /scratch/out/expected.processed.c
        ../ido/ido5.3_recomp/cc -c -32 -G 0 -Xfullwarn -Xcpluscomm -signed -nostdinc -non_shared -Wab,-r4300_mul -D_LANGUAGE_C -D_FINALROM -DF3DEX_GBI_2 -D_MIPS_SZLONG=32 -woff 649,838 -I . -I include -I include/2.0L -I include/2.0L/PR -I include/libc -I src/libultra/os -I src/libultra/audio -I src/libultra/io -O2 -g3 -mips2 -o32 -o /scratch/out/expected.o /scratch/out/expected.processed.c
        python3 ../tools/asm-processor/asm_processor.py -O2 -g3 /scratch/expected_wrapper.c --post-process /scratch/out/expected.o --assembler "mips-linux-gnu-as -EB -mtune=vr4300 -march=vr4300 -mabi=32 -I include" --asm-prelude ../tools/asm-processor/prelude.inc

        python3 ../tools/asm-processor/asm_processor.py -O2 -g3 /scratch/candidate.c > /scratch/out/candidate.processed.c
        ../ido/ido5.3_recomp/cc -c -32 -G 0 -Xfullwarn -Xcpluscomm -signed -nostdinc -non_shared -Wab,-r4300_mul -D_LANGUAGE_C -D_FINALROM -DF3DEX_GBI_2 -D_MIPS_SZLONG=32 -woff 649,838 -I . -I include -I include/2.0L -I include/2.0L/PR -I include/libc -I src/libultra/os -I src/libultra/audio -I src/libultra/io -O2 -g3 -mips2 -o32 -o /scratch/out/candidate.o /scratch/out/candidate.processed.c
        python3 ../tools/asm-processor/asm_processor.py -O2 -g3 /scratch/candidate.c --post-process /scratch/out/candidate.o --assembler "mips-linux-gnu-as -EB -mtune=vr4300 -march=vr4300 -mabi=32 -I include" --asm-prelude ../tools/asm-processor/prelude.inc

        mips-linux-gnu-objdump -drz /scratch/out/expected.o > /scratch/out/expected.objdump.txt
        mips-linux-gnu-objdump -drz /scratch/out/candidate.o > /scratch/out/candidate.objdump.txt
        """
    )

    subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "--platform",
            "linux/amd64",
            "-v",
            f"{ROOT}:/conker",
            "-v",
            f"{scratch_dir}:/scratch",
            "-w",
            "/conker",
            docker_image,
            "bash",
            "-lc",
            script,
        ],
        check=True,
    )

    expected_text = (scratch_dir / "out" / "expected.objdump.txt").read_text(encoding="utf-8")
    candidate_text = (scratch_dir / "out" / "candidate.objdump.txt").read_text(encoding="utf-8")
    return expected_text, candidate_text


def write_diff(scratch_dir: Path, function: str, expected_block: str, candidate_block: str) -> Path:
    diff_path = scratch_dir / "out" / f"{function}.diff.txt"
    diff = difflib.unified_diff(
        expected_block.splitlines(),
        candidate_block.splitlines(),
        fromfile="expected",
        tofile="candidate",
        lineterm="",
    )
    diff_path.write_text("\n".join(diff) + "\n", encoding="utf-8")
    return diff_path


def prepare(args: argparse.Namespace) -> int:
    target = find_function_target(PROJECT_ROOT, args.function)
    scratch_dir = resolve_scratch_dir(args.scratch_dir or args.function)
    scratch_dir.mkdir(parents=True, exist_ok=True)

    asm_path = PROJECT_ROOT / target.asm_rel_path
    asm_text = asm_path.read_text(encoding="utf-8")
    context = source_context(target.source_path, target.function)

    (scratch_dir / "metadata.json").write_text(metadata_text(target), encoding="utf-8")

    candidate_path = scratch_dir / "candidate.c"
    if args.force or not candidate_path.exists():
        candidate_path.write_text(candidate_template(target.function), encoding="utf-8")

    (scratch_dir / "prompt.md").write_text(
        prompt_text(target, asm_text, context, scratch_dir),
        encoding="utf-8",
    )
    (scratch_dir / "verify.sh").write_text(
        textwrap.dedent(
            f"""\
            #!/usr/bin/env bash
            set -euo pipefail
            python3 "{ROOT / 'tools' / 'llm_decomp_scratch.py'}" check "{scratch_dir}"
            """
        ),
        encoding="utf-8",
    )

    print(f"Prepared scratch workspace: {scratch_dir}")
    print(f"Function: {target.function}")
    print(f"Source:   {target.source_path}")
    print(f"Asm:      {target.asm_rel_path}")
    print(f"Next: edit {candidate_path} and run `python3 tools/llm_decomp_scratch.py check {scratch_dir}`")
    return 0


def check(args: argparse.Namespace) -> int:
    scratch_dir = resolve_scratch_dir(args.path_or_function)
    metadata = load_metadata(scratch_dir)

    if not docker_image_exists(args.docker_image):
        raise SystemExit(
            f"Docker image `{args.docker_image}` is missing. Build it with "
            f"`docker build --platform linux/amd64 . -t {args.docker_image}`."
        )

    expected_text, candidate_text = run_docker_check(scratch_dir, metadata, args.docker_image)
    function = metadata["function"]
    expected_block = extract_function_block(expected_text, function)
    candidate_block = extract_function_block(candidate_text, function)

    (scratch_dir / "out" / f"{function}.expected.txt").write_text(expected_block, encoding="utf-8")
    (scratch_dir / "out" / f"{function}.candidate.txt").write_text(candidate_block, encoding="utf-8")

    if expected_block == candidate_block:
        print(f"Exact objdump match for {function}.")
        return 0

    diff_path = write_diff(scratch_dir, function, expected_block, candidate_block)
    print(f"Objdump differs for {function}. Unified diff written to {diff_path}")
    return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Scratch workflow for LLM-assisted decomp candidates.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    prepare_parser = subparsers.add_parser("prepare", help="Create a scratch workspace for one function.")
    prepare_parser.add_argument("function", help="Function name, e.g. func_15143044")
    prepare_parser.add_argument("--scratch-dir", help="Optional scratch directory override")
    prepare_parser.add_argument("--force", action="store_true", help="Overwrite candidate.c if it already exists")
    prepare_parser.set_defaults(func=prepare)

    check_parser = subparsers.add_parser("check", help="Compile and diff a scratch candidate against GLOBAL_ASM.")
    check_parser.add_argument("path_or_function", help="Scratch directory path or function name under the default scratch root")
    check_parser.add_argument("--docker-image", default="conker-amd64", help="Docker image to use for the scratch check")
    check_parser.set_defaults(func=check)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
