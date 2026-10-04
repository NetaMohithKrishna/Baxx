# Baxx v3 Benchmarks

## Intent Engine

Dataset:
- Training: 51 cases
- Unseen: 102 cases
- Total: 153 cases

Accuracy:
- Training: 51/51 = 100%
- Unseen: 102/102 = 100%
- Overall: 153/153 = 100%

Warm latency:
- Deterministic BIR: approximately 0–2 ms
- Semantic/reranker path: approximately 13–17 ms

Cold-start note:
The first semantic/reranker request includes model initialization and should be reported separately from steady-state inference.

## Local LLM Runtime

Model:
- Qwen2.5-7B-Instruct
- Q4_K_M GGUF
- llama.cpp

GPU:
- NVIDIA RTX 3050 Laptop GPU
- 22 transformer layers offloaded
- Flash Attention enabled

Observed:
- LLM startup: approximately 1.6 s
- Generation: approximately 17.7 tok/s
- LLM calls per request: 0 or 1
- llama-server shuts down at /exit
- GPU memory is released after shutdown
