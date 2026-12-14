"""为 Agentless 的 OpenAI 请求构造器附加仓库图。"""

from collections.abc import Callable

from .plugin_interface import GraphPlugin, GraphQuery, GraphResult


def graph_chat_config(
    create_chatgpt_config: Callable[..., dict],
    plugin: GraphPlugin,
    request: GraphQuery,
    prompt: str,
    **options,
) -> tuple[dict, GraphResult]:
    """在原始阶段提示后附图，交给 Agentless 原有的配置构造器。"""
    result = plugin.query(request)
    messages = [{"role": "user", "content": prompt}, result.image_message()]
    return create_chatgpt_config(messages, **options), result
