from datetime import datetime

class Router:
    def handle(self, user_input):
        text = user_input.lower().strip()

        # Exit
        if text in ["exit", "quit", "/exit"]:
            return ("exit", None)

        # Date
        if "date" in text:
            return ("python", datetime.now().strftime("%A, %d %B %Y"))

        # Time
        if "time" in text:
            return ("python", datetime.now().strftime("%I:%M:%S %p"))

        # Calculator (very simple for now)
        if any(op in text for op in ["+", "-", "*", "/"]):
            try:
                expr = text.replace(" ", "")
                return ("python", str(eval(expr)))
            except:
                pass

        return ("llm", user_input)
