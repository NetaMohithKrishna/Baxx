import os


class Router:

    def handle(self, user_input):

        text = user_input.lower().strip()

        if text in ["exit", "quit", "/exit"]:
            return {
                "action": "exit"
            }

        elif text in ["clear", "/clear"]:
            return {
                "action": "clear"
            }

        elif text in ["settings", "/settings"]:
            return {
                "action": "settings"
            }

        elif text in ["reset memory", "/reset"]:
            return {
                "action": "reset_memory"
            }

        return {
            "action": "planner",
            "input": user_input
        }
