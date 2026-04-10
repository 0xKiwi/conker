import sys
import tempfile
import textwrap
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import llm_decomp_scratch


class LlmDecompScratchTests(unittest.TestCase):
    def test_extract_function_block_returns_only_requested_function(self):
        objdump_text = textwrap.dedent(
            """\
            00000000 <func_alpha>:
               0:  00000000  nop
               4:  03e00008  jr  ra

            00000008 <func_beta>:
               8:  24020001  li  v0,1
               c:  03e00008  jr  ra
            """
        )

        block = llm_decomp_scratch.extract_function_block(objdump_text, "func_beta")

        self.assertEqual(
            block,
            "00000008 <func_beta>:\n   8:  24020001  li  v0,1\n   c:  03e00008  jr  ra\n",
        )

    def test_find_function_target_uses_global_asm_reference(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            project_root = Path(temp_dir)
            source_dir = project_root / "src"
            asm_dir = project_root / "asm" / "nonmatchings" / "game_test"
            source_dir.mkdir(parents=True)
            asm_dir.mkdir(parents=True)

            (source_dir / "game_test.c").write_text(
                '#pragma GLOBAL_ASM("asm/nonmatchings/game_test/func_test.s")\n',
                encoding="utf-8",
            )
            (asm_dir / "func_test.s").write_text("glabel func_test\n", encoding="utf-8")

            target = llm_decomp_scratch.find_function_target(project_root, "func_test")

        self.assertEqual(target.function, "func_test")
        self.assertEqual(target.source_path.name, "game_test.c")
        self.assertEqual(target.asm_rel_path, Path("asm/nonmatchings/game_test/func_test.s"))

    def test_find_function_target_falls_back_to_asm_tree_for_decompiled_function(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            project_root = Path(temp_dir)
            source_dir = project_root / "src"
            asm_dir = project_root / "asm" / "nonmatchings" / "game_test"
            source_dir.mkdir(parents=True)
            asm_dir.mkdir(parents=True)

            (source_dir / "game_test.c").write_text(
                "s32 func_done(void) {\n    return 1;\n}\n",
                encoding="utf-8",
            )
            (asm_dir / "func_done.s").write_text("glabel func_done\n", encoding="utf-8")

            target = llm_decomp_scratch.find_function_target(project_root, "func_done")

        self.assertEqual(target.source_path.name, "game_test.c")
        self.assertEqual(target.asm_rel_path, Path("asm/nonmatchings/game_test/func_done.s"))

    def test_prompt_text_mentions_check_command(self):
        target = llm_decomp_scratch.FunctionTarget(
            function="func_test",
            source_path=Path("/repo/conker/src/game_test.c"),
            asm_rel_path=Path("asm/nonmatchings/game_test/func_test.s"),
        )

        prompt = llm_decomp_scratch.prompt_text(
            target,
            "glabel func_test\n    nop\n",
            "  42: #pragma GLOBAL_ASM(...)",
            Path("/tmp/conker-llm-scratch/func_test"),
        )

        self.assertIn("python3 tools/llm_decomp_scratch.py check", prompt)
        self.assertIn("glabel func_test", prompt)
        self.assertIn("Target function: `func_test`", prompt)


if __name__ == "__main__":
    unittest.main()
