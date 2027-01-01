"""A plugin of the tests (contract 12.197). Its tool gives what the SDK of Hermes says on the caller."""
from hermes_sdk import Plugin, ToolCall

plugin = Plugin()


@plugin.tool
def sdk_facts(ctx: ToolCall) -> dict[str, object]:
    """Give the facts on the caller."""
    return {"profile": ctx.services.profile, "child": ctx.session.in_delegated_child(include_subprocesses=True),
            "card": ctx.session.kanban_task_id, "role": ctx.services.process_role}
