"""Permanent provider/configuration diagnostics take priority over retry advice.

Callers must pass *diagnostic* fields, never prompts or generated answer text.
The result is a category only: raw errors and billing evidence stay unchanged.
Unknown remote failures remain eligible for the separately validated transport
recovery policy; this module does not assert that an unknown failure is free.
"""
from __future__ import annotations

import json
import re

RETRYABLE_CLIENT_STATUSES = frozenset({408, 409, 429})
PERMANENT_SERVER_STATUSES = frozenset({501, 505})
TRANSIENT_HTTP_STATUSES = frozenset({*RETRYABLE_CLIENT_STATUSES,
                                    *(code for code in range(500, 600)
                                      if code not in PERMANENT_SERVER_STATUSES)})

_CATEGORY_PATTERNS = (
    ('account_or_billing',
     r'account[_\s-]?(?:overdue(?:error)?|deactivated|disabled|suspended|terminated|closed|banned)|'
     r'\b(?:account|organization)\b[^\r\n]{0,50}\b(?:deactivated|disabled|suspended|terminated|closed|banned)\b|'
     r'organization[_\s-]?(?:deactivated|disabled|suspended)|'
     r'overdue|insufficient[_\s-]?(?:quota|balance|funds|credits?)|'
     r'(?:balance|credits?|quota)[_\s-]+(?:is[_\s-]+)?(?:exhausted|depleted|exceeded)|'
     r'quota[_\s-]?(?:exhausted|exceeded)|billing|payment[_\s-]?required|credit balance|'
     'past[ -]due'),
    ('authentication_or_permission',
     r'unauthori[sz]ed|unauthenticated|forbidden|authentication|authorization[_\s-]?(?:failed|error|required)|'
     r'permission|access[_\s-]?denied|invalid[_\s-]?(?:api[_\s-]?)?key|'
     r'(?:api[_\s-]?key|credential)[^\r\n]{0,40}(?:invalid|missing|expired|revoked)|'
     r'(?:expired|revoked)[_\s-]?(?:api[_\s-]?)?key|'
     'credential[ -]failure'),
    ('request_configuration',
     r'(?:model|deployment)[_\s-]?(?:not[_\s-]?found|unsupported|unavailable_for_account)|'
     r'model[^\r\n]{0,40}(?:does not exist|not supported)|'
     r'model[^\r\n]{0,40}is not available (?:for|to) (?:your|this) (?:account|project|organization)|'
     r'(?:unsupported|invalid|unknown)[_\s-]?(?:model|deployment|parameter|argument|request|config(?:uration)?|schema)|'
     r'(?:parameter|argument)[^\r\n]{0,60}(?:not supported|not allowed|unrecognized)|'
     r'invalid_request_error|invalid[_ -]?(?:json[_ -]?)?schema|configuration|'
     r'schema[ _-]+validation[ _-]+(?:failed|error)|'
     r'context[_\s-]?(?:length|window)|maximum context|token limit|'
     'unsupported[ -]configuration'),
    ('endpoint_or_certificate',
     r'\bcertificate\b|certificate[_\s-]?(?:verify|verification)|'
     r'\b(?:EAI_NONAME|EAI_NODATA)\b|name or service not known|'
     r'nodename nor servname provided|no address associated with hostname|'
     r'(?:hostname|host|domain)[^\r\n]{0,30}(?:not found|does not exist)|'
     r'unknown[_\s-]?host|invalid[_\s-]?(?:url|endpoint)|'
     'invalid[ -]certificate'),
    ('protocol_or_capability',
     r'(?:invalid|unsupported|malformed)[_\s-]?(?:protocol|feature|operation)|'
     r'protocol[_\s-]?malformed|http[_\s-]?version[_\s-]?not[_\s-]?supported|'
     r'wrong[_\s-]version[_\s-]number|no[_\s-]protocols[_\s-]available|'
     r'\bnot implemented\b|tool[_\s-]?(?:use|call)'),
)
PERMANENT_TEXT = re.compile('|'.join('(?:' + pattern + ')' for _, pattern in _CATEGORY_PATTERNS),
                            re.IGNORECASE)
_PATTERNS = [(reason, re.compile(pattern, re.IGNORECASE))
             for reason, pattern in _CATEGORY_PATTERNS]
_STATUS_TEXT = re.compile(
    r'(?:\bHTTP(?:/\d(?:\.\d)?)?(?:\s+(?:error|status)(?:\s+code)?)?'
    r'|\bunexpected\s+status|\bstatus(?:\s+code)?|\berror\s+code)'
    r'\s*[:=]?\s*[\"\']?([45][0-9]{2})\b', re.IGNORECASE)
_JSON_STATUS_TEXT = re.compile(
    r'[\"\'](?:code|error_?code|status|status_?code|http_?status)[\"\']\s*:\s*[\"\']?([45][0-9]{2})\b',
    re.IGNORECASE)
_DIAGNOSTIC_FIELDS = frozenset({'message', 'error_message', 'description', 'detail', 'details',
                               'reason', 'code', 'type', 'status', 'status_code', 'http_status',
                               'error', 'errors', 'innererror', 'inner_error', 'cause', 'causes',
                               'response', 'body'})
_STATUS_FIELDS = frozenset({'code', 'status', 'status_code', 'http_status'})
_FIELD_ALIASES = {'statuscode': 'status_code', 'httpstatus': 'http_status',
                  'errorcode': 'code', 'errortype': 'type', 'errormessage': 'error_message'}
_PERMANENT_CODES = frozenset({'unauthenticated', 'permission_denied', 'access_denied',
                             'invalid_argument', 'not_found', 'unimplemented',
                             'invalid_request', 'invalid_request_error'})


def _field_name(value):
    lowered = value.lower().replace('-', '_')
    return _FIELD_ALIASES.get(lowered.replace('_', ''), lowered)


def permanent_http_status(value):
    if type(value) is int:
        status = value
    elif isinstance(value, str) and re.fullmatch(r'[45][0-9]{2}', value.strip()):
        status = int(value.strip())
    else:
        return None
    if 400 <= status < 500 and status not in RETRYABLE_CLIENT_STATUSES:
        return 'http_status_' + str(status)
    if status in PERMANENT_SERVER_STATUSES:
        return 'http_status_' + str(status)
    return None


def permanent_failure(value):
    """Inspect bounded error envelopes; return a stop reason, or ``None``.

    Structured status/code is authoritative even when the human-readable error
    says "try again". Nested diagnostic containers are supported, while fields
    such as input/output/content are intentionally not traversed.
    """
    remaining = [512, 65536]

    def inspect(item, depth=0, field=None):
        remaining[0] -= 1
        if remaining[0] < 0 or depth > 8:
            return 'diagnostic_limits_exceeded'
        if field in _STATUS_FIELDS:
            status_reason = permanent_http_status(item)
            if status_reason:
                return status_reason
            if isinstance(item, str) and item.lower().replace('-', '_').replace(' ', '_') in _PERMANENT_CODES:
                return 'permanent_provider_code'
        if isinstance(item, str):
            remaining[1] -= len(item)
            if remaining[1] < 0 or len(item) > 32768:
                return 'diagnostic_limits_exceeded'
            for match in (*_STATUS_TEXT.finditer(item), *_JSON_STATUS_TEXT.finditer(item)):
                reason = permanent_http_status(match[1])
                if reason:
                    return reason
            for reason, pattern in _PATTERNS:
                if pattern.search(item):
                    return reason
            if any("CJK UNIFIED IDEOGRAPH" in __import__("unicodedata").name(ch, "") for ch in item):
                return "unclassified_provider_diagnostic_requires_review"
            # Error bodies can themselves be serialized JSON strings.
            stripped = item.lstrip()
            if stripped.startswith(('{', '[')):
                try:
                    parsed = json.loads(item)
                except (ValueError, RecursionError):
                    return None
                return inspect(parsed, depth + 1)
            return None
        if isinstance(item, dict):
            # Do numeric statuses before free text. Do not inspect arbitrary
            # metadata keys (e.g. a request_id consisting of "401").
            fields = [key for key in item if isinstance(key, str)
                      and _field_name(key) in _DIAGNOSTIC_FIELDS]
            fields.sort(key=lambda key: _field_name(key) not in _STATUS_FIELDS)
            for key in fields:
                reason = inspect(item[key], depth + 1, _field_name(key))
                if reason:
                    return reason
        elif isinstance(item, (list, tuple)):
            for child in item:
                reason = inspect(child, depth + 1, field)
                if reason:
                    return reason
        return None

    return inspect(value)
