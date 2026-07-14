import subprocess
import time
import requests


def start_server():
    try:
        requests.get("http://127.0.0.1:8080/health")
        return
    except:
        pass

    print("🚀 Starting llama server...")

    subprocess.Popen(
        ["llama-server", "-m", "model.gguf"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    time.sleep(5)


URL = "http://127.0.0.1:8080/v1/chat/completions"


class LLM:
    def __init__(self, system_prompt):
        self.messages = [{"role": "system", "content": system_prompt}]

    def ask(self, user_message):
        self.messages.append({"role": "user", "content": user_message})

        response = requests.post(
            URL, json={"messages": self.messages, "temperature": 0.7}, timeout=120
        )

        data = response.json()

        answer = data["choices"][0]["message"]["content"]

        self.messages.append({"role": "assistant", "content": answer})

        return answer

    def complete(self, prompt):

        response = requests.post(
            URL,
            json={
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.0,
            },
            timeout=120,
        )

        data = response.json()

        return data["choices"][0]["message"]["content"]
