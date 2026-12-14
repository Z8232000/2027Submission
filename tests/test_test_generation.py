"""运行 python -m tests.test_test_generation，使用固定回复，不访问模型。"""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from test_generation.run import MODEL, prepare, read_suite
from test_generation.benchmark import LIMITS, image, load_tasks
from test_generation.coverup_adapter import cu, generate
from test_generation.openhands_adapter import generate as openhands
from repair.mini_swe_adapter import GraphDockerEnvironment
from litellm import ModelResponse


def reply(text):
    """给宿主返回与真实 API 同结构的固定响应。"""
    return ModelResponse(model="gpt-4o", choices=[dict(index=0, finish_reason="stop",
                         message=dict(role="assistant", content=text))],
                         usage=dict(prompt_tokens=100, completion_tokens=20, total_tokens=120))


def test_generation():
    """用真实 dev 镜像检查隔离、图消息、覆盖率反馈和测试提取。"""
    row = load_tasks("dev", ["marshmallow-code__marshmallow-1359-0"])[0]
    suite = 'from marshmallow import fields\n\ndef test_dict():\n    assert fields.Dict(values=fields.Integer()).deserialize({"x": "4"}) == {"x": 4}\n'
    with TemporaryDirectory() as tmp:
        out = Path(tmp)
        env = GraphDockerEnvironment(image=image(row), cwd="/tmp", interpreter=["bash", "-c"],
                                     run_args=["--rm", "--entrypoint=", *LIMITS], graph_output_dir=out)
        try:
            prepare(env, row)
            assert env.execute({"command": "test ! -e tests/test_fields.py && ! git rev-parse HEAD"})["returncode"] == 0
            candidates = iter(["def test_empty():\n    assert True", suite])

            async def coverup_reply(self, request, ctx):
                """第一次没有增量覆盖，第二次必须收到覆盖图。"""
                image = request["messages"][-1]["content"]
                assert image[1]["type"] == "image_url"
                return reply("```python\n" + next(candidates) + "\n```")

            with patch.object(cu.llm.Chatter, "_send_request", coverup_reply):
                generated = generate(env, row, out, MODEL, True, 1, 2)
            assert "test_dict_segment_0" in generated, generated
            assert list(out.glob("static_calls-*.png")) and list(out.glob("execution_coverage-*.png"))
            env.execute({"command": "rm tests/test_fields.py"})
            actions = iter(['<execute_bash>repo_graph {"target":"src/marshmallow/fields.py","view":"module_imports"}</execute_bash>',
                            "<execute_bash>cat > tests/test_fields.py <<'END'\n" + suite + "END\n</execute_bash>",
                            "<finish></finish>"])
            counts = []

            def agent_reply(**kwargs):
                """检查实际发送给 OpenHands 模型的首轮和后续图片数量。"""
                counts.append(sum(item["type"] == "image_url" for msg in kwargs["messages"] for item in msg["content"]))
                return reply(next(actions))

            with patch("openhands.llm.llm.litellm_completion", agent_reply):
                openhands(env, row, out, MODEL, True)
            assert counts == [1, 2, 2]
            assert read_suite(env, row) == suite
        finally:
            env.cleanup()


if __name__ == "__main__":
    test_generation()
    print("TestGenEval-Lite, CoverUp and OpenHands passed.")
