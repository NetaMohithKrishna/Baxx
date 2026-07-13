class Planner:

    def plan(self, user_input):

        text = user_input.lower()

        if "search" in text or "internet" in text:
            return [
                {
                    "tool": "internet",
                    "permission": "internet",
                    "reason": "Need current information",
                    "query": user_input
                }
            ]

        if "date" in text:
            return [
                {
                    "tool": "date"
                }
            ]

        if "time" in text:
            return [
                {
                    "tool": "time"
                }
            ]

        return []
