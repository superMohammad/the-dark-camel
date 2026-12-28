import argparse

BYTES = {"f16": 2, "q8_0": 34 / 32, "q4_0": 18 / 32}
GIB = 2**30


def main():
    parser = argparse.ArgumentParser(description="Estimate memory for a local model at several context sizes.")
    parser.add_argument("--weights-gib", type=float, required=True)
    parser.add_argument("--cache-layers", type=int, required=True, help="layers that keep a full KV cache")
    parser.add_argument("--kv-heads", type=int, required=True)
    parser.add_argument("--head-dim", type=int, required=True)
    parser.add_argument("--context", type=int, nargs="+", required=True)
    args = parser.parse_args()
    values_per_token = 2 * args.cache_layers * args.kv_heads * args.head_dim
    print("context  type   cache_gib  total_gib")
    for context in args.context:
        for kind, size in BYTES.items():
            cache = values_per_token * size * context / GIB
            print(f"{context:>7}  {kind:<5}  {cache:>9.1f}  {args.weights_gib + cache:>9.1f}")
    print("Totals exclude runtime buffers and any vision encoder.")


if __name__ == "__main__":
    main()
