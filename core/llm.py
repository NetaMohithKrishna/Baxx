import subprocess
import time

import requests

SERVER_URL = "http://127.0.0.1:8080"
CHAT_URL = f"{SERVER_URL}/v1/chat/completions"

MODEL_PATH = "model.gguf"


def start_server():

    print("🚀 Starting local AI server...")

    try:

        subprocess.Popen(
            [
                "llama-server",
                "-m",
                MODEL_PATH,
                "--host",
                "127.0.0.1",
                "--port",
                "8080",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    except FileNotFoundError:

        raise RuntimeError(
            "llama-server was not found. "
            "Make sure llama-server is installed and available in PATH."
        )

    print("⏳ Waiting for AI server...")

    for _ in range(30):

        try:

            response = requests.get(
                f"{SERVER_URL}/health",
                timeout=2,
            )

            if response.status_code == 200:

                print("✅ AI server is ready.")
                return

        except requests.RequestException:

            pass

        time.sleep(1)

    raise RuntimeError("The AI server did not become ready in time.")


class LLM:

    def __init__(self, system_prompt):

        self.system_prompt = system_prompt
        self.request_count = 0

        self.history = []

    def _send_request(
        self,
        messages,
        temperature=0.0,
        max_tokens=512,
    ):

        payload = {
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }

        max_attempts = 2

        for attempt in range(max_attempts):

            try:

                response = requests.post(
                    CHAT_URL,
                    json=payload,
                    timeout=(
                        10,
                        90,
                    ),
                )

                response.raise_for_status()

                data = response.json()

                return data["choices"][0]["message"]["content"]

            except requests.exceptions.ConnectTimeout:

                print(
                    f"\n⚠️ AI server connection timeout "
                    f"(attempt {attempt + 1}/{max_attempts})"
                )

                if attempt < max_attempts - 1:

                    time.sleep(1)

                    continue

                raise RuntimeError("The AI server could not be reached.")

            except requests.exceptions.ReadTimeout:

                print(
                    f"\n⚠️ AI server response timeout "
                    f"(attempt {attempt + 1}/{max_attempts})"
                )

                if attempt < max_attempts - 1:

                    print("🔄 Retrying the AI request...")

                    time.sleep(1)

                    continue

                raise RuntimeError("The AI server took too long to respond.")

            except requests.exceptions.ConnectionError:

                print(
                    f"\n⚠️ AI server connection error "
                    f"(attempt {attempt + 1}/{max_attempts})"
                )

                if attempt < max_attempts - 1:

                    print("🔄 Retrying the AI request...")

                    time.sleep(1)

                    continue

                raise RuntimeError("The AI server is unavailable.")

            except requests.exceptions.HTTPError as e:

                print(
                    "\n⚠️ AI server HTTP error:",
                    e,
                )

                raise RuntimeError("The AI server returned an error.")

            except requests.exceptions.RequestException as e:

                print(
                    "\n⚠️ AI request failed:",
                    repr(e),
                )

                raise RuntimeError("The AI request failed.")

            except (KeyError, IndexError, TypeError, ValueError):

                print("\n⚠️ Invalid response received from AI server.")

                raise RuntimeError("The AI server returned an invalid response.")

    def complete(self, prompt):
        self.request_count += 1

        print(f"\n🧠 LLM REQUEST #{self.request_count}")
        
        messages = [
            {
                "role": "system",
                "content": self.system_prompt,
            },
            {
                "role": "user",
                "content": prompt,
            },
        ]

        return self._send_request(
            messages,
            temperature=0.0,
            max_tokens=512,
        )

    def ask(self, user_input):

        self.history.append(
            {
                "role": "user",
                "content": user_input,
            }
        )

        messages = [
            {
                "role": "system",
                "content": self.system_prompt,
            }
        ]

        messages.extend(self.history)

        response = self._send_request(
            messages,
            temperature=0.7,
            max_tokens=512,
        )

        self.history.append(
            {
                "role": "assistant",
                "content": response,
            }
        )

        return response

    def clear_history(self):

        self.history.clear()
