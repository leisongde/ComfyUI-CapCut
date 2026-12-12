import secrets
from threading import Lock
from time import monotonic


PROMPT_NODES = {
    "MiniMaxH3PromptSkill": ("generate_prompt", "API 密钥", "ComfyUI-MiniMax-prompt"),
    "ChatGPTImagePromptReverseGW": ("reverse_prompt", "api_key", "ComfyUI_ChatGpt_GW"),
    "ChatGPTPromptOptimizerGW": ("optimize_prompt", "api_key", "ComfyUI_ChatGpt_GW"),
}
SESSION_TTL = 30 * 60
MAX_PENDING_TOKENS = 1024
MAX_PROMPT_NODES = 10  # Nine character references plus one optimizer.
_tokens = {}
_lock = Lock()


def register_prompt_session(api_key, targets):
    if not isinstance(api_key, str) or not api_key.strip() or len(api_key) > 4096:
        raise ValueError("请先登录会员中心并绑定 Plus")
    if (not isinstance(targets, list) or not 1 <= len(targets) <= MAX_PROMPT_NODES
            or any(not isinstance(target, str) or target not in PROMPT_NODES for target in targets)):
        raise ValueError("提示词增强的节点列表无效")
    api_key = api_key.strip()
    with _lock:
        now = monotonic()
        for token, (_, _, expires) in list(_tokens.items()):
            if expires <= now:
                del _tokens[token]
        if len(_tokens) + len(targets) > MAX_PENDING_TOKENS:
            raise ValueError("提示词增强任务过多，请稍后重试")
        tokens = [secrets.token_urlsafe(32) for _ in targets]
        for token, target in zip(tokens, targets):
            _tokens[token] = (api_key, target, now + SESSION_TTL)
    return tokens


def take_prompt_key(token, target):
    with _lock:
        session = _tokens.get(token)
        if session is not None and session[2] <= monotonic():
            del _tokens[token]
            session = None
        if session is None or session[1] != target:
            raise ValueError("提示词增强会话已失效，请重新生成")
        del _tokens[token]
    return session[0]


def run_prompt_node(target, token, inputs):
    from nodes import NODE_CLASS_MAPPINGS

    method, key_input, plugin = PROMPT_NODES[target]
    node_class = NODE_CLASS_MAPPINGS.get(target)
    if node_class is None:
        raise ValueError(f"提示词增强需要安装 {plugin} 并重启 ComfyUI")
    api_key = take_prompt_key(token, target)
    # Only the adapter sees the real key. ComfyUI queues and remembers the one-use token.
    try:
        text = getattr(node_class(), method)(**{**inputs, key_input: api_key})[0]
    except Exception as error:
        raise ValueError(str(error).replace(api_key, "[已隐藏]")) from None
    return text.replace(api_key, "[已隐藏]")
