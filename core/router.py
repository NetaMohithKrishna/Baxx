from core.commands import Commands


class Router:

    def __init__(self):
        self.commands = Commands()

    def handle(self, user_input):

        text = user_input.lower().strip()

        # Slash commands
        if text.startswith("/"):
            result = self.commands.run(text)
            if result:
                return ("python", result)

        # Exit
        if text in ["exit", "quit", "/exit"]:
            return ("exit", None)

        # Everything else goes to the LLM
        return ("llm", user_input)
