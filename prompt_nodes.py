from comfy_api.latest import io

from .prompt_session import run_prompt_node


class _CapCutPromptNode(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id=cls.__name__, category="CapCut", is_dev_only=True, not_idempotent=True,
            inputs=[io.String.Input("session_token"), *cls.prompt_inputs()], outputs=[io.String.Output()],
        )

    @classmethod
    def execute(cls, session_token, **inputs):
        return io.NodeOutput(run_prompt_node(cls.target, session_token, inputs))


class CapCutMiniMaxPrompt(_CapCutPromptNode):
    target = "MiniMaxH3PromptSkill"

    @staticmethod
    def prompt_inputs():
        return [io.String.Input(name) for name in (
            "官方 Skill", "导演", "动作强度", "模型", "H3 模式", "补充上下文", "额外要求", "用户提示词",
        )]


class CapCutImagePrompt(_CapCutPromptNode):
    target = "ChatGPTImagePromptReverseGW"

    @staticmethod
    def prompt_inputs():
        return [io.Image.Input("image"), io.String.Input("reverse_instruction"),
                io.String.Input("system_prompt"), io.String.Input("model")]


class CapCutPromptOptimizer(_CapCutPromptNode):
    target = "ChatGPTPromptOptimizerGW"

    @staticmethod
    def prompt_inputs():
        return [io.String.Input(name) for name in ("user_prompt", "system_prompt", "model")]
