---
base_model: unsloth/Qwen3.5-4B
library_name: peft
pipeline_tag: text-generation
tags:
- base_model:adapter:unsloth/Qwen3.5-4B
- lora
- sft
- transformers
- trl
- unsloth
---

# humex-v6: Humo's coach voice (Qwen3.5-4B)

LoRA adapter for Humo's short, hint-only spoken replies. It is **not** used for solving or reviewing: it
lost reasoning skill in training, so those calls go to the v4 adapter in `LLM/humex/` (served next to it
as `solver`).

| | |
|---|---|
| Base | `unsloth/Qwen3.5-4B`, continued from the v4 adapter |
| LoRA | r 32, alpha 32, max sequence 2,048, lr 1e-4 |
| Data | 3,621 rows: 2,304 coaching, 417 reviewer, 900 replay from v2 and v4 |
| Training | 1 epoch, loss 0.37 |
| Held-out reasoning | 75.0% (v4) to **64.1%** (FOLIO 77.3 to 59.1, OpenR1 maths 73.9 to 69.6, ProofWriter 73.7 to 63.2) |

Some training data (SocraTeach, EduMath) is licensed for non-commercial use only. Details:
[`LLM/MODELS.md`](../MODELS.md).
