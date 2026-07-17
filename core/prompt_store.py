from pathlib import Path


class PromptStore:

    def __init__(self):

        self.root = Path("config/planner")

        self.prompts = {}

        self.load_prompts()

    def load_file(self, relative_path):

        path = self.root / relative_path

        return path.read_text(encoding="utf-8")

    def load_prompts(self):

        # Core prompts
        self.prompts["identity"] = self.load_file("core/01_identity.txt")

        self.prompts["phases"] = self.load_file("core/02_phases.txt")

        self.prompts["actions"] = self.load_file("core/03_actions.txt")

        self.prompts["output_format"] = self.load_file("core/04_output_format.txt")

        self.prompts["general_rules"] = self.load_file("core/05_general_rules.txt")

        self.prompts["response_rules"] = self.load_file("core/06_response_rules.txt")

        self.prompts["checklist"] = self.load_file("core/07_planner_checklist.txt")

        # Action prompts
        for action in [
            "respond",
            "tool",
            "clarify",
            "permission",
        ]:

            self.prompts[f"{action}_rules"] = self.load_file(
                f"actions/{action}/rules.txt"
            )

            self.prompts[f"{action}_examples"] = self.load_file(
                f"actions/{action}/examples.txt"
            )

        # Tool prompts
        for tool in [
            "calculator",
            "memory",
        ]:

            self.prompts[f"{tool}_description"] = self.load_file(
                f"tools/{tool}/description.txt"
            )

            self.prompts[f"{tool}_rules"] = self.load_file(f"tools/{tool}/rules.txt")

            self.prompts[f"{tool}_examples"] = self.load_file(
                f"tools/{tool}/examples.txt"
            )

    def get(self, name):

        return self.prompts.get(name)

    def combine(self, *names):

        parts = []

        for name in names:

            prompt = self.get(name)

            if prompt:

                parts.append(prompt)

        return "\n\n".join(parts)
