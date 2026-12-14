"""CPU ONNX cross-encoder child. Communicates with the API via JSON lines."""

import hashlib
import json
import os
import sys
from pathlib import Path


def send(payload: dict) -> None:
    print(json.dumps(payload, allow_nan=False), flush=True)


def main() -> None:
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer

    root = Path(sys.argv[1])
    model = root / "model_qint8_arm64.onnx"
    tokenizer_file = root / "tokenizer.json"
    options = ort.SessionOptions()
    options.intra_op_num_threads = int(sys.argv[2])
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(str(model), sess_options=options, providers=["CPUExecutionProvider"])
    names = [item.name for item in session.get_inputs()]
    tokenizer = Tokenizer.from_file(str(tokenizer_file))
    with model.open("rb") as handle:
        fingerprint = hashlib.file_digest(handle, "sha256").hexdigest()
    send({"ready": True, "model_sha256": fingerprint,
          "tokenizer_sha256": hashlib.sha256(tokenizer_file.read_bytes()).hexdigest(),
          "runtime": ort.__version__, "provider": session.get_providers()[0]})
    for line in sys.stdin:
        try:
            request = json.loads(line)
            max_length = request["max_length"]
            pairs = [(request["query"], text) for text in request["texts"]]
            traces = None
            if request.get("token_trace"):
                tokenizer.no_padding()
                tokenizer.no_truncation()
                full = tokenizer.encode_batch(pairs)
            tokenizer.enable_truncation(max_length=max_length, strategy="longest_first")
            truncated = tokenizer.encode_batch(pairs)
            if request.get("token_trace"):
                traces = []
                for before, after in zip(full, truncated, strict=True):
                    kept = [{sequence: [offset for s, offset in zip(item.sequence_ids, item.offsets, strict=True)
                                       if s == sequence] for sequence in (0, 1)} for item in (before, after)]
                    traces.append({"query_tokens": len(kept[0][0]), "passage_tokens": len(kept[0][1]),
                                   "query_kept_tokens": len(kept[1][0]), "passage_kept_tokens": len(kept[1][1]),
                                   "passage_first_offset": min((a for a, _ in kept[1][1]), default=None),
                                   "passage_last_offset": max((b for _, b in kept[1][1]), default=None),
                                   "max_length": max_length, "pair_truncated": bool(after.overflowing)})
            inputs = list(pairs)
            windows = []
            if request.get("windows") and traces:
                for index, trace in enumerate(traces):
                    end = trace["passage_last_offset"]
                    if trace["pair_truncated"] and end and end < len(pairs[index][1]):
                        start = max(0, end - min(64, end // 4))
                        inputs.append((request["query"], pairs[index][1][start:]))
                        windows.append({"rank": index + 1, "start": start})
                        if len(windows) == 6:
                            break
            tokenizer.enable_padding(pad_id=tokenizer.token_to_id("<pad>"), pad_token="<pad>")
            scores = []
            for start in range(0, len(inputs), request["batch_size"]):
                batch = tokenizer.encode_batch(inputs[start:start + request["batch_size"]])
                values = {"input_ids": [x.ids for x in batch], "attention_mask": [x.attention_mask for x in batch],
                          "token_type_ids": [x.type_ids for x in batch]}
                result, *_ = session.run(None, {key: np.asarray(values[key], dtype=np.int64) for key in names})
                if result.shape != (len(batch), 1) or not np.isfinite(result).all():
                    raise ValueError("invalid model output")
                scores.extend(result[:, 0].tolist())
            batches = scores[:len(pairs)]
            for window, tail_score in zip(windows, scores[len(pairs):], strict=True):
                index = window["rank"] - 1
                window.update(head_score=batches[index], tail_score=tail_score)
                batches[index] = max(batches[index], tail_score)
            truncated_indices = [index for index, item in enumerate(truncated, 1) if item.overflowing]
            send({"scores": batches, "truncated": len(truncated_indices), "truncated_indices": truncated_indices, "windowed_passages": windows,
                  **({"token_trace": traces} if traces is not None else {}),
                  "peak_rss": __import__("resource").getrusage(__import__("resource").RUSAGE_SELF).ru_maxrss,
                  "rss_unit": "bytes" if sys.platform == "darwin" else "KiB"})
        except (ValueError, KeyError, RuntimeError) as exc:
            send({"error": type(exc).__name__})


if __name__ == "__main__":
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    main()
