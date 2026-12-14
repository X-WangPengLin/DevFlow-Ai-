"""Shared conservative context accounting for Ollama requests."""
from dataclasses import dataclass
import json


def estimate(text: str) -> int:
    return len(text.encode())


def encode(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


TEMPLATE_RESERVE = 192


@dataclass(frozen=True)
class ContextLimit:
    context: int
    output: int

    def assemble(self, system: str, required: dict, optional: dict[str, list], schema: dict | None = None) -> dict:
        overhead = TEMPLATE_RESERVE + (estimate(encode(schema)) if schema else 0)
        data = {**required}
        fixed = estimate(system) + overhead
        def used():
            return fixed + estimate(encode(data))
        feasible = used() + self.output <= self.context
        admitted, omitted = {}, {}
        if feasible:
            for key, items in optional.items():
                admitted[key] = omitted[key] = 0
                for item in items:
                    previous = data.get(key, [])
                    data[key] = [*previous, item]
                    if used() + self.output > self.context:
                        if previous:
                            data[key] = previous
                        else:
                            del data[key]
                        omitted[key] += 1
                    else:
                        admitted[key] += 1
        return {"data": data, "prompt_estimate": used(), "feasible": feasible,
                "context": self.context, "output_reserve": self.output, "schema_and_template": overhead,
                "estimator": "utf8_bytes", "admitted": admitted, "omitted": omitted}


def usage(response: dict) -> dict:
    return {name: response.get(key) if type(response.get(key)) is int and response[key] >= 0 else None
            for name, key in (("input_tokens", "prompt_eval_count"), ("output_tokens", "eval_count"))}
