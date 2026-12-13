"""English structured callbacks and deterministic case-local identities."""
import hashlib
import json


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode('utf-8')).hexdigest()


def english(value):
    if any(0x3400 <= ord(c) <= 0x9FFF or 0x3000 <= ord(c) <= 0x303F
           or 0xFF00 <= ord(c) <= 0xFFEF for c in canonical(value)):
        raise ValueError('Callback and generated content must be English.')


def obj(**properties):
    return {'type': 'object', 'properties': properties, 'required': list(properties), 'additionalProperties': False}


TEXT = {'type': 'string'}
IDS = {'type': 'array', 'items': TEXT}


def choice(*values):
    return {'type': 'string', 'enum': list(values)}


def validate(value, schema):
    if 'enum' in schema and value not in schema['enum']:
        raise ValueError('Callback returned an undeclared enum.')
    if 'const' in schema and value != schema['const']:
        raise ValueError('Callback did not acknowledge receipt.')
    kind = schema['type']
    if kind == 'object':
        if not isinstance(value, dict) or set(value) != set(schema['properties']):
            raise ValueError('Callback returned unexpected fields.')
        for key, child in schema['properties'].items():
            validate(value[key], child)
    elif kind == 'array':
        if not isinstance(value, list) or len(value) < schema.get('minItems', 0):
            raise ValueError('Callback returned an invalid list.')
        for item in value:
            validate(item, schema['items'])
    elif kind == 'string' and not isinstance(value, str):
        raise ValueError('Callback returned a non-text value.')
    elif kind == 'boolean' and type(value) is not bool:
        raise ValueError('Callback returned a non-boolean value.')
    english(value)


ACTIONS = ('request_discovery', 'read_document', 'read_offer', 'read_law', 'examine', 'offer', 'opening', 'closing',
           'object', 'request_instruction', 'clarify', 'move_sufficiency', 'move_object', 'write_artifact', 'advance', 'pass')
ACTION_SCHEMA = obj(action=choice(*ACTIONS), target=TEXT, fact_ids=IDS, matter_ids=IDS, text=TEXT,
                    use=choice('', 'truth', 'basis', 'credibility', 'procedure', 'allegation', 'law'),
                    legal_ids=IDS, artifact_name=TEXT)


def action(name, target='', **values):
    return {'action': name, 'target': target, 'fact_ids': [], 'matter_ids': [], 'text': '',
            'use': '', 'legal_ids': [], 'artifact_name': '', **values}


class ActionError(ValueError):
    pass


def require(condition, notice='That action is unavailable in the current stage or record.'):
    if not condition:
        raise ActionError(notice)
