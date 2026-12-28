# Local models

## Find the effective window
Three limits apply, and the smallest one wins: what the model supports, what fits in memory, and where quality drops in your eval. The server also has its own setting, which may be far lower than the model's limit.

The KV cache grows with context length and is often what runs out. Read the values from the model's config:

```bash
python scripts/kv_cache.py --weights-gib "$WEIGHTS" --cache-layers "$LAYERS" --kv-heads "$KV_HEADS" --head-dim "$HEAD_DIM" --context $SIZES
```

For ordinary models, `cache-layers` is the layer count. Hybrid models keep a full cache on only some layers, so count those. The result excludes runtime buffers, so leave headroom.

Then test quality: run the same tasks at 25%, 50% and 75% of what fits, and use the largest size that does not lower the score.

## Server settings
For Ollama:

```bash
OLLAMA_CONTEXT_LENGTH=$WINDOW OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q8_0 OLLAMA_NUM_PARALLEL=1 OLLAMA_KEEP_ALIVE=-1 ollama serve
```

- Set the context explicitly. Defaults can be small, and long prompts are cut without an error.
- Pass the same number to the harness as `context_window`.
- Run `ollama ps`. It should show the intended context and `100% GPU`. If part is on the CPU, lower the context.
- The quantized cache needs flash attention. Test it against `f16` on your eval, because quality can shift.
- If the window is small for the tools and output involved, shrink the tools before the task. Coding and web agents need more room than narrow ones.

## Speed
- Prompt processing dominates long agent runs. Watch `prompt_eval_duration` in Ollama's native API. A jump between similar steps suggests that the cache was missed.
- Hybrid and sliding-window models may reprocess the whole prompt after an edit to earlier messages. For them, masking and compaction cost more, so shrink rarely or prefer a reset.
- Keep one model loaded and one context size. Changing either reloads the model.
- Reserve long reasoning for planning and hard failures, if the model lets you switch it.

## Help a smaller model
- Give one task at a time, with the exact output format and one worked example.
- Use fewer, more specific tools, and validate arguments in code.
- Let the harness manage context. Do not ask the model to track tokens or curate its own memory until an eval shows that it can.
- Expect malformed or empty replies. The template returns errors the model can act on and counts the attempt.
- Check that the chat template supports tool calls by running one real call before building on it.
- Test the prompt before changing the model. Good instructions helped small models as much as large ones.
- Record the quantization with every result. Another quantization is another model.
