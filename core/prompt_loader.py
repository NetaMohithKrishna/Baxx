from core.prompt_store import PromptStore


def load_planner_prompt():

    store = PromptStore()

    prompt = store.combine(
        "identity",
        "phases",
        "actions",
        "output_format",
        "general_rules",
        "response_rules",
        "checklist",
        "respond_rules",
        "respond_examples",
        "tool_rules",
        "tool_examples",
        "clarify_rules",
        "clarify_examples",
        "permission_rules",
        "permission_examples",
        "calculator_description",
        "calculator_rules",
        "calculator_examples",
        "memory_description",
        "memory_rules",
        "memory_examples",
    )

    print(f"\nPlanner prompt size: {len(prompt)} characters")

    return prompt
