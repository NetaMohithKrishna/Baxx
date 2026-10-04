# Baxx

Baxx is a local-first personal AI assistant designed for low latency, controlled LLM usage, persistent local memory, and resource-aware execution.

## Core idea

Baxx does not send every request to an LLM.

```text
User
 |
 v
Normalization
 |
 v
BIR
 |
 v
Intent Engine
 |
 +---- deterministic ----> Local handler ----> 0 LLM
 |
 +---- ambiguous --------> Semantic routing
                              |
                              v
                           Reranker
                              |
                              v
                            1 LLM
                              |
                              v
                         llama.cpp
Features
Local-first execution
0 or 1 LLM call per request
Deterministic calculator
Local persistent memory
Trusted local facts
Conversation-aware follow-ups
Semantic intent routing
Lightweight domain entity extraction
Local llama.cpp inference
CUDA/GPU-aware execution
Automatic LLM runtime startup/shutdown
Latency telemetry
Regression testing
Stack
Assistant
Python
BIR
Intent Engine
Local Memory
NLU
Deterministic rules
semantic-router
FastEmbed
sentence-transformers
LLM
llama.cpp
Qwen2.5-7B-Instruct
Q4_K_M GGUF
Runtime
Local HTTP llama-server
CUDA
NVIDIA RTX 3050
Performance

Production intent evaluation:

Training cases : 51
Unseen cases   : 102
Total cases    : 153

Correct        : 153
Accuracy       : 100%

Observed steady-state performance:

Deterministic BIR : approximately 0–2 ms
Warm reranking    : approximately 13–17 ms
LLM generation    : approximately 17–18 tok/s
LLM calls         : 0 or 1

The first semantic/reranker request includes model initialization and should be measured separately from steady-state latency.

Example
Deterministic request
User:
25 times 37

Baxx:
925

LLM calls:
0
Memory request
User:
what do you remember about my robot?

Baxx:
I remember:
Memory (general): My swarm robot uses ESP32 and LoRa

LLM calls:
0
LLM request
User:
compare CAN and UART

Baxx:
[local Qwen response]

LLM calls:
1
Architecture

See:

Architecture
Benchmarks
Repository structure
Baxx/
├── baxx.py
├── core/
│   ├── intent_engine.py
│   ├── memory.py
│   ├── router.py
│   ├── runtime.py
│   └── nlu/
├── intent/
├── intent-test/
├── docs/
├── BENCHMARKS.md
└── README.md
Design goal

Baxx is not intended to compete with hosted assistants by model size.

The project focuses on:

predictable routing
minimal unnecessary inference
local execution
measurable latency
controlled resource usage
modular runtime components
