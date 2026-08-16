import time

class Telemetry:
    def __init__(self):
        self.reset()

    def reset(self):
        self.request_start = time.perf_counter()
        self.calls = []
        self.llm_calls = 0

    def record_llm(self, subsystem, metrics):
        self.llm_calls += 1
        self.calls.append({
            "subsystem": subsystem,
            **metrics,
        })

    def summary(self):
        total_prompt = sum(c.get("prompt_tokens", 0) for c in self.calls)
        total_completion = sum(c.get("completion_tokens", 0) for c in self.calls)
        total_llm_ms = sum(c.get("total_ms", 0) for c in self.calls)

        return {
            "llm_calls": self.llm_calls,
            "prompt_tokens": total_prompt,
            "completion_tokens": total_completion,
            "llm_time_ms": total_llm_ms,
            "request_time_ms": (time.perf_counter() - self.request_start) * 1000,
        }

telemetry = Telemetry()
