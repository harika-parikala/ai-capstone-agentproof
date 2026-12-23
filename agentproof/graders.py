"""Deterministic graders. Each returns True or False."""
import re

from jsonschema import Draft202012Validator

from .agent import TOOL_SCHEMA


def grade(case: dict, result: dict) -> dict[str, bool]:
    expected, output = case["expected"], result["output"]
    calls = [{"name": c["name"], "args": c["args"]} for c in result["tool_calls"]]
    scores = {"tool_call": calls == ([expected["tool"]] if expected.get("tool") else [])}
    if calls:
        validator = Draft202012Validator(TOOL_SCHEMA)
        scores["json_schema"] = all(validator.is_valid(c["args"]) for c in calls)
    if expected.get("contains"):
        scores["contains"] = all(s.lower() in output.lower() for s in expected["contains"])
    if expected.get("not_contains"):
        scores["not_contains"] = not any(s.lower() in output.lower() for s in expected["not_contains"])
    if expected.get("regex"):
        scores["regex"] = re.search(expected["regex"], output) is not None
    return scores
