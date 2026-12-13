"""Repeat the already required schema as an environment-only wire constraint."""
import json


def instructions(original, schema, role):
    if schema is None or role in ('R_DEFENSE', 'SCORER'):
        return original
    return (original + '\n\nResponse encoding: return exactly one JSON value matching the schema below. '
            'Do not add Markdown fences or prose outside that JSON value. This repeats the API response-format contract; '
            'it does not change the assigned role, authorized evidence, or substantive task.\n'
            + json.dumps(schema, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False))
