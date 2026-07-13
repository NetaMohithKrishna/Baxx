import subprocess
import time
import requests


SERVER_URL = "http://127.0.0.1:8080"
MODEL_PATH = "model.gguf"

def start_server():
    # Check if the model is already ready
    while True:
        try:
            response = requests.post(
                f"{SERVER_URL}/v1/chat/completions",
                json={
                    "messages": [
                        {
                            "role": "user",
                            "content": "ping"
                        }
                    ],
                    "max_tokens": 1
                },
                timeout=2
            )

            if response.status_code == 200:
                print("✅ AI ready")
                return

        except:
            break

    print("🚀 Starting llama server...")

    subprocess.Popen(
        [
            "llama-server",
            "-m",
            MODEL_PATH
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL
    )

    print("📦 Loading model...")

    while True:
        try:
            response = requests.post(
                f"{SERVER_URL}/v1/chat/completions",
                json={
                    "messages": [
                        {
                            "role": "user",
                            "content": "ping"
                        }
                    ],
                    "max_tokens": 1
                },
                timeout=2
            )

            if response.status_code == 200:
                print("✅ AI ready")
                return

        except:
            pass

        time.sleep(1)

class LLM:

    def __init__(self, system_prompt):
        self.system_prompt = system_prompt
        self.history = []

    def ask(self, user_input):

        self.history.append(
            {
                "role": "user",
                "content": user_input
            }
        )

        messages = [
            {
                "role": "system",
                "content": self.system_prompt
            }
        ]

        messages.extend(self.history)

        payload = {
            "messages": messages,
            "temperature": 0.7,
            "max_tokens": 512
        }

        response = requests.post(
            f"{SERVER_URL}/v1/chat/completions",
            json=payload,
            timeout=120
        )

        if response.status_code != 200:
            return f"Server error: {response.text}"

        data = response.json()

        answer = data["choices"][0]["message"]["content"]

        self.history.append(
            {
                "role": "assistant",
                "content": answer
            }
        )

        return answer
