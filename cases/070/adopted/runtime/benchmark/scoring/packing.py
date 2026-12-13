"""Lossless deduplication of complete strings and complete lines only.

This is a serialization transform, not a summary. Event order and every source
character survive expansion. The rubric is left inline for readable grading.
"""
from __future__ import annotations
import copy
import json
from collections import Counter

def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))

def pack_payload(payload):
    whole, line = (Counter(), Counter())

    def visit(value):
        if isinstance(value, str):
            if len(value) >= 160:
                whole[value] += 1
            for part in value.splitlines(keepends=True):
                if len(part) >= 48:
                    line[part] += 1
        elif isinstance(value, list):
            for row in value:
                visit(row)
        elif isinstance(value, dict):
            for key, row in value.items():
                if key != 'criteria':
                    visit(row)
    visit(payload)
    repeated = sorted((text for text in set(whole) | set(line) if max(whole[text], line[text]) >= 2))
    ids = {text: f'T{index:04d}' for index, text in enumerate(repeated, 1)}
    used = set()

    def ref(text):
        used.add(text)
        return {'$text_ref': ids[text]}

    def by_lines(text):
        parts = []
        for part in text.splitlines(keepends=True):
            if part in ids and part != text:
                parts.append(ref(part))
            elif parts and isinstance(parts[-1], str):
                parts[-1] += part
            else:
                parts.append(part)
        return {'$text_parts': parts} if any((isinstance(p, dict) for p in parts)) else text

    def encode(value):
        if isinstance(value, str):
            return ref(value) if value in ids else by_lines(value)
        if isinstance(value, list):
            return [encode(row) for row in value]
        if isinstance(value, dict):
            return {key: copy.deepcopy(row) if key == 'criteria' else encode(row) for key, row in value.items()}
        return value
    packed = encode(payload)
    library = {}
    while set(library) != {ids[text] for text in used}:
        for text in sorted(used, key=lambda text: ids[text]):
            if ids[text] not in library:
                library[ids[text]] = by_lines(text)
    packed['text_library'] = library
    packed['text_encoding'] = {'format': 'exact_text_refs_v1', 'instruction': 'Every $text_ref points to complete text in text_library; $text_parts concatenate in order without separators to recover the full original. This is deterministic deduplication, not summarization or omission. Event order, criteria and quotations are preserved.'}
    if len(_json(packed)) >= len(_json(payload)):
        return copy.deepcopy(payload)
    if expand_payload(packed) != payload:
        raise ValueError('Lossless score-input round-trip failed')
    return packed

def expand_payload(packed):
    if packed.get('text_encoding', {}).get('format') != 'exact_text_refs_v1':
        return copy.deepcopy(packed)
    library = packed['text_library']

    def expand(value, active=()):
        if isinstance(value, dict):
            if set(value) == {'$text_ref'}:
                key = value['$text_ref']
                if key in active:
                    raise ValueError('Text-library reference cycle')
                return expand(library[key], active + (key,))
            if set(value) == {'$text_parts'}:
                return ''.join((expand(part, active) for part in value['$text_parts']))
            return {key: expand(row, active) for key, row in value.items()}
        if isinstance(value, list):
            return [expand(row, active) for row in value]
        return value
    return expand({key: row for key, row in packed.items() if key not in ('text_library', 'text_encoding')})
