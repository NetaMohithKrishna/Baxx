# Baxx v3 Architecture

## 1. System Goal

Baxx is a local-first personal assistant designed around:

- Minimal latency
- 0 or 1 LLM call per request
- Local model inference
- Deterministic handling of simple requests
- Conversation-aware intent handling
- Local persistent memory
- Controlled resource usage

---

## 2. High-Level Architecture

```text
                         USER
                           |
                           v
                    +-------------+
                    |  Normalizer |
                    +-------------+
                           |
                           v
                    +-------------+
                    |     BIR     |
                    | Canonical   |
                    |  Request    |
                    +-------------+
                           |
                           v
                    +-------------+
                    | Intent      |
                    | Engine      |
                    +-------------+
                      /         \
                     /           \
                    v             v
          Deterministic        Ambiguous
             request             request
                |                   |
                v                   v
        +---------------+    +--------------+
        | Local Handler |    | Semantic     |
        | Calculator    |    | Router       |
        | Memory        |    +--------------+
        | Facts         |           |
        +---------------+           v
                |             +------------+
                |             | Reranker   |
                |             +------------+
                |                   |
                |                   v
                |              1 LLM call
                |                   |
                |                   v
                |            +-------------+
                |            | llama.cpp   |
                |            | Qwen2.5 7B  |
                |            +-------------+
                |                   |
                +---------+---------+
                          |
                          v
                       RESPONSE
3. BIR

BIR means Baxx Intermediate Representation.

Every input is converted into a canonical request containing:

Raw text
Normalized text
Route
Intent
Operation
Entities
Optional extracted data
Confidence
Classification sources

Example:

Input:
25 times 37

BIR:
route     = calculator
intent    = calculation
operation = calculate
expression = 25 * 37

This separates language understanding from execution.
4. Intent Routing

The intent system uses multiple layers.

Layer 1: Hard rules

High-confidence deterministic patterns handle requests such as:

Greetings
Thanks
Calculations
Date/time
Memory operations
Coding requests
Comparisons
Strong follow-ups
Clarifications
General chat

These are extremely fast and avoid unnecessary model inference.

Layer 2: Semantic Router

Requests that cannot be confidently classified by hard rules can use semantic routing.

The semantic router provides a broader classification fallback using local embeddings.

Layer 3: Reranker

Ambiguous classifications can be reranked with:

sentence-transformers/all-MiniLM-L6-v2

The model is loaded lazily.

Steady-state reranking is approximately 13–17 ms in the current environment.
5. Entity Extraction

The original implementation used spaCy.

The production implementation uses a lightweight deterministic entity layer because Baxx currently requires only a small controlled vocabulary.

Examples:

ESP32
STM32
UART
SPI
CAN
I2C
LoRa
Bluetooth
Python
C
C++
Raspberry Pi
Buildroot
Linux
WSL
Termux
robot
swarm robot
music player

The deterministic layer avoids the approximately 1.9 second spaCy cold-start penalty observed during profiling.

Observed entity extraction time is approximately:

0.03 ms

for the tested request.
6. Memory

Baxx uses local persistent memory.

Memory is divided into:

Long-term memory
Short memory
Very-short memory
Conversation turns

Memory operations are handled locally and do not require an LLM call.

Examples:

remember that my board is an STM32

and:

what do you remember about my robot?

are deterministic memory operations.
7. LLM Runtime

Baxx uses llama.cpp with a local GGUF model.

Current model:

Qwen2.5-7B-Instruct
Q4_K_M

Current runtime configuration:

Context       : 2048
Threads       : 6
GPU layers    : 22
Flash Attention: enabled

The runtime is lazy-started.

The server is not kept permanently alive when Baxx is idle.
8. GPU Configuration

The current environment uses:

NVIDIA RTX 3050 Laptop GPU

The selected configuration offloads:

22 / 29

repeating transformer layers to the GPU.

Observed generation performance:

~17–18 tokens/sec
9. LLM Call Policy

The core policy is:

Simple deterministic request
        -> 0 LLM calls

Natural-language generation request
        -> 1 LLM call

Baxx does not use a planner -> executor -> responder chain.

This keeps latency and compute usage bounded.
10. Runtime Lifecycle
Baxx starts
     |
     v
No LLM server
     |
     v
User asks deterministic request
     |
     +----> Answer locally
     |
     v
User asks generation request
     |
     v
Start llama-server
     |
     v
Generate response
     |
     v
User exits Baxx
     |
     v
Stop llama-server
     |
     v
GPU memory released
11. Current Validation

Production intent evaluation:

Training cases : 51
Unseen cases   : 102
Total cases    : 153

Correct        : 153
Accuracy       : 100%

Observed steady-state routing performance:

Deterministic BIR   : approximately 0–2 ms
Warm reranking      : approximately 13–17 ms

The first semantic/reranker request includes model initialization and should be measured separately from steady-state latency.

12. Design Principle

Baxx does not attempt to compete with large hosted assistants by model size.

Its focus is:

Local
Fast
Predictable
Resource-aware
Minimal inference

