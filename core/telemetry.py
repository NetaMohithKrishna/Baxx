import time
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class RequestTelemetry:
    request_id: int
    route: Optional[str] = None

    start_time: float = field(default_factory=time.perf_counter)
    end_time: Optional[float] = None

    llm_calls: int = 0

    prompt_tokens: int = 0
    generated_tokens: int = 0

    prompt_time_ms: float = 0.0
    generation_time_ms: float = 0.0

    error: Optional[str] = None

    def finish(self):
        self.end_time = time.perf_counter()

    @property
    def total_time_ms(self) -> float:
        if self.end_time is None:
            return (time.perf_counter() - self.start_time) * 1000

        return (self.end_time - self.start_time) * 1000

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.generated_tokens

    @property
    def generation_tokens_per_second(self) -> float:
        if self.generation_time_ms <= 0:
            return 0.0

        return self.generated_tokens / (self.generation_time_ms / 1000)

    def summary(self) -> dict:
        return {
            "request_id": self.request_id,
            "route": self.route,
            "llm_calls": self.llm_calls,
            "prompt_tokens": self.prompt_tokens,
            "generated_tokens": self.generated_tokens,
            "total_tokens": self.total_tokens,
            "prompt_time_ms": round(self.prompt_time_ms, 2),
            "generation_time_ms": round(self.generation_time_ms, 2),
            "total_time_ms": round(self.total_time_ms, 2),
            "generation_tokens_per_second": round(
                self.generation_tokens_per_second,
                2,
            ),
            "error": self.error,
        }

    def print_summary(self):
        print("\n----- TELEMETRY -----")
        print(f"Request       : #{self.request_id}")
        print(f"Route         : {self.route or 'unknown'}")
        print(f"LLM calls     : {self.llm_calls}")
        print(f"Prompt tokens : {self.prompt_tokens}")
        print(f"Output tokens : {self.generated_tokens}")
        print(f"Total tokens  : {self.total_tokens}")
        print(f"Prompt time   : {self.prompt_time_ms:.2f} ms")
        print(f"Generation    : {self.generation_time_ms:.2f} ms")
        print(f"Total time    : {self.total_time_ms:.2f} ms")
        print(f"Generation    : {self.generation_tokens_per_second:.2f} tok/s")

        if self.error:
            print(f"Error         : {self.error}")

        print("---------------------")


class TelemetryManager:

    def __init__(self):
        self.request_count = 0
        self.current: Optional[RequestTelemetry] = None

    def start_request(self) -> RequestTelemetry:
        self.request_count += 1

        self.current = RequestTelemetry(
            request_id=self.request_count
        )

        return self.current

    def finish_request(self):
        if self.current is not None:
            self.current.finish()

    def get_current(self) -> Optional[RequestTelemetry]:
        return self.current


# Global telemetry manager.
telemetry = TelemetryManager()


if __name__ == "__main__":
    # Basic standalone test.

    request = telemetry.start_request()

    request.route = "conversation"
    request.llm_calls = 1
    request.prompt_tokens = 50
    request.generated_tokens = 20

    request.prompt_time_ms = 100
    request.generation_time_ms = 500

    time.sleep(0.1)

    telemetry.finish_request()

    request.print_summary()

    print("\nTELEMETRY OK")
