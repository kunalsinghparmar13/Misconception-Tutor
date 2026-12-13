---
base_model: unsloth/gemma-4-E4B-it-unsloth-bnb-4bit
library_name: peft
pipeline_tag: text-generation
tags:
- base_model:adapter:unsloth/gemma-4-E4B-it-unsloth-bnb-4bit
- lora
- sft
- transformers
- trl
- unsloth
---

# gemma-v2: retrained Misconception Tutor adapter (Gemma 4 E4B)

LoRA adapter for the main tutor (explain, solve, practice, review). It was trained to replace the v1
adapter in `LLM/`, which overfitted (about 11 epochs, loss 0.07, no held-out loss tracked). It passed the
benchmark gate below; until it is made the main adapter, the server loads it next to v1 as `v2`.

| | |
|---|---|
| Base | `unsloth/gemma-4-E4B-it` (4-bit, QLoRA) |
| LoRA | r 16, lr 1e-4, max sequence 1,536 |
| Data | 1,898 tutor rows, 1,138 exact-label skill rows (answers computed with SymPy or by running code), 1,012 general replay rows (UltraChat 200k, GSM8K); 202 rows held out |
| Training | 2 epochs, best checkpoint by held-out loss (checkpoint-900), early stopping; 117 min on a Kaggle GPU |
| Loss | 0.83 train, 0.82 held out |
| Benchmark | 400 questions from 20 public benchmarks: 41.1% (v1) to 51.1% (+10.0, paired SE 2.4); 0% looping replies |

Not measured yet: diagnosis accuracy on real student errors. Details and dataset licences: [`LLM/MODELS.md`](../MODELS.md).
