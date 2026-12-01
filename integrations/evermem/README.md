# EverMemBench adapter

Runs the public [EverMemBench](https://github.com/EverMind-AI/EverMemBench)
Add/Search/Answer/Evaluate pipeline against a QuoteMem-team Room. The adapter
is a template: copy it into the EverMemBench checkout and register it there.

## What it does

- `add()` is a no-op: the Room is built in advance by
  `examples/evermem_retrieval.py`.
- `search()` reads the same authoritative store directly: it embeds the
  query, builds an authorized context from the Room, and returns the ten
  passages plus a formatted context string. For temporal (`_TP_`) questions it
  annotates message weekdays and resolves relative dates before returning the
  context; set `annotate_dates: false` to disable this.
- Answer and judge stay inside EverMemBench, so its official prompts and
  metric logic are used unchanged.

## Setup

1. Clone EverMemBench and install its requirements:

   ```sh
   git clone https://github.com/EverMind-AI/EverMemBench.git
   cd EverMemBench
   pip install -r requirements.txt
   ```

2. Copy the adapter and config:

   ```sh
   cp integrations/evermem/quotemem_adapter.py eval/src/adapters/
   cp integrations/evermem/quotemem.yaml eval/config/
   ```

3. Register the system in `eval/cli.py`:

   ```python
   SUPPORTED_SYSTEMS["quotemem"] = []

   elif system_name == "quotemem":
       from eval.src.adapters.quotemem_adapter import QuotememAdapter
       return QuotememAdapter(config, output_dir)
   ```

4. Point `eval/config/pipeline.yaml` at an OpenAI-compatible model and
   remove the OpenRouter-only `provider` blocks:

   ```yaml
   answer:
     model: "qwen4-max"
     max_tokens: 2048
     concurrency: 2
   evaluate:
     model: "qwen4-max"
     concurrency: 2
   ```

5. Convert the Hugging Face files to the framework's expected shape:

   ```python
   import json
   dialogue = json.load(open("01/dialogue.json"))
   json.dump({"dialogues": {
       row["date"]: {group: (messages or []) for group, messages in row["dialogues"].items()}
       for row in dialogue,
   }}, open("/tmp/dataset_01.json", "w"))
   qa = json.load(open("01/qa_01.json"))
   json.dump({"qars": qa}, open("/tmp/qa_01.json", "w"))
   ```

6. Run the pipeline:

   ```sh
   LLM_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1 \
   LLM_API_KEY="$KEY" \
   TEAM_SEMANTIC_EMBED_KEY="$KEY" \
   PYTHONPATH=/path/to/QuoteMem-team:/path/to/EverMemBench \
   python -m eval.cli \
     --dataset /tmp/dataset_01.json --qa /tmp/qa_01.json \
     --system quotemem --user-id 01 \
     --stages search answer evaluate --top-k 10 \
     --output-dir eval/results
   ```

## Smoke results

On topic 01 with Qwen4-Max for answer and judge:

| Sample | Correct / total | Accuracy | MC | OE |
|---|---:|---:|---:|---:|
| First 20 questions (all SH) | 19 / 20 | 95.0% | — | 19/20 |
| 2 per category | 11 / 18 | 61.1% | 9/12 | 2/6 |
| 5 per category | 31 / 45 | 68.9% | 24/30 | 7/15 |

The 45-question stratified sample is the most representative: **68.9%**,
close to the 71.4% from the custom 2,400-question run. This supports the
custom protocol number, but a full 2,400-question official run was not
performed.

## Limitations

- The adapter reads a prebuilt Room; `add()` does not ingest through
  EverMemBench. The `add` stage is therefore not meaningful for this system.
- `pipeline.yaml` must not send OpenRouter-only provider parameters.
- Qwen4-Max is used for both answer and judge; the paper's models differ, so
  numbers are comparable in protocol shape, not in model.
