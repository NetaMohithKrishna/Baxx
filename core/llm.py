import os
import subprocess
import time
import requests


SERVER_URL = "http://127.0.0.1:8080/completion"

# Adjust these paths if needed
LLAMA_SERVER = os.path.expanduser("~/llama.cpp/build/bin/llama-server")
MODEL_PATH = os.path.expanduser("~/Baxx/model.gguf")

_server_process = None


def start_server():
    """Start llama-server if it is not already running."""
    global _server_process

    # Already running
    if _server_process and _server_process.poll() is None:
        return

    print("🚀 Starting local AI server...")

    _server_process = subprocess.Popen(
        [
            LLAMA_SERVER,
            "-m", MODEL_PATH,
            "--ctx-size", "2048",
            "--threads", "6",
            "--gpu-layers", "35",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    print("⏳ Waiting for AI server...")

    for _ in range(60):
        try:
            requests.post(
                SERVER_URL,
                json={"prompt": "ping", "n_predict": 1},
                timeout=2,
            )
            print("✅ AI server is ready.")
            return
        except Exception:
            time.sleep(1)

    raise RuntimeError("The AI server did not become ready in time.")


class LLM:
    def __init__(self, system_prompt):
        self.system_prompt = system_prompt
        self.request_count = 0

    def complete(
        self,
        prompt,
        max_tokens=256,
        temperature=0.7,
        retries=2,
    ):
        """
        Send a completion request to llama-server.

        Returns:
        {
            "text": generated_text,
            "metrics": {
                "prompt_tokens": int,
                "completion_tokens": int,
                "prompt_ms": float,
                "generation_ms": float,
                "tokens_per_second": float,
                "total_ms": float,
            }
        }
        """

        full_prompt = (
            self.system_prompt
            + "\\n\\nUser: "
            + prompt
            + "\\nBaxx:"
        )

        self.request_count += 1
        print(f"\\n🧠 LLM REQUEST #{self.request_count}")

        payload = {
            "prompt": full_prompt,
            "n_predict": max_tokens,
            "temperature": temperature,
            "stream": False,
        }

        last_error = None

        for attempt in range(retries + 1):
            try:
                response = requests.post(
                    SERVER_URL,
                    json=payload,
                    timeout=180,
                )

                response.raise_for_status()

                data = response.json()

                timings = data.get("timings", {})

                metrics = {
                    "prompt_tokens": timings.get("prompt_n", 0),
                    "completion_tokens": timings.get("predicted_n", 0),
                    "prompt_ms": timings.get("prompt_ms", 0.0),
                    "generation_ms": timings.get("predicted_ms", 0.0),
                    "tokens_per_second": timings.get(
                        "predicted_per_second",
                        0.0,
                    ),
                    "total_ms": (
                        timings.get("prompt_ms", 0.0)
                        + timings.get("predicted_ms", 0.0)
                    ),
                }

                return {
                    "text": data.get("content", "").strip(),
                    "metrics": metrics,
                }

            except requests.Timeout as e:
                last_error = e
                if attempt < retries:
                    print(
                        f"\\n⚠️ AI server response timeout (attempt {attempt + 1}/{retries})"
                    )
                    print("🔄 Retrying the AI request...")
                    continue

            except requests.RequestException as e:
                last_error = e
                if attempt < retries:
                    print(
                        f"\\n⚠️ AI server connection error (attempt {attempt + 1}/{retries})"
                    )
                    print("🔄 Retrying the AI request...")
                    continue

        raise RuntimeError(
            f"The AI server request failed: {last_error}"
        )
