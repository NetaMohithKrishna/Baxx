from datetime import datetime
from core.commands import Commands

class Router:

    def __init__(self):
        self.commands = Commands()

    def handle(self, user_input):

        text = user_input.lower().strip()

        # Commands
        if text.startswith("/"):
            result = self.commands.run(text)
            if result:
                return ("python", result)

        # Exit
        if text in ["exit", "quit", "/exit"]:
            return ("exit", None)

        # Date
        if "date" in text:
            return ("python", datetime.now().strftime("%A, %d %B %Y"))

        # Time
        if "time" in text:
            return ("python", datetime.now().strftime("%I:%M %p"))

        # Calculator
        if any(op in text for op in ["+", "-", "*", "/"]):
            try:
                expr = text.replace(" ", "")
                return ("python", str(eval(expr)))
            except Exception:
                pass

        # Everything else goes to the LLM
        return ("llm", user_input)
