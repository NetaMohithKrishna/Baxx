import requests

URL = "http://127.0.0.1:8080/v1/chat/completions"


class LLM:
    def __init__(self, system_prompt):
        self.messages = [
            {
                "role": "system",
                "content": system_prompt
            }
        ]

    def ask(self, user_message):
        self.messages.append({
            "role": "user",
            "content": user_message
        })

        response = requests.post(
            URL,
            json={
                "messages": self.messages,
                "temperature": 0.7
            },
            timeout=120
        )

        data = response.json()

        answer = data["choices"][0]["message"]["content"]

        self.messages.append({
            "role": "assistant",
            "content": answer
        })

        return answer
