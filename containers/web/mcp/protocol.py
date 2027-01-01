"""Model Context Protocol, without sessions: each request is complete and has one JSON-RPC message.

It serves the current version, in which every request carries its own version, and the earlier ones, which begin with
an initialize request. Specification: https://modelcontextprotocol.io/specification/
"""

import base64
import binascii

from api.limits import LimitError, check_assistant
from mcp.tools import INSTRUCTIONS, TOOLS, run_tool

CURRENT_VERSION = '2026-07-28'
EARLIER_VERSIONS = ('2025-11-25', '2025-06-18', '2025-03-26')
VERSIONS = (CURRENT_VERSION, *EARLIER_VERSIONS)
META_PREFIX = 'io.modelcontextprotocol/'
SERVER = {'name': 'boardtiller', 'title': 'BoardTiller', 'version': '1'}
CAPABILITIES = {'tools': {}}
CACHE = {'ttlMs': 60 * 60 * 1000, 'cacheScope': 'public'}

INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
HEADER_MISMATCH = -32020
UNSUPPORTED_VERSION = -32022


class ProtocolError(Exception):
    def __init__(self, code, message, status=400, data=None):
        self.code = code
        self.message = message
        self.status = status
        self.data = data
        super().__init__(message)


def decode_header(value):
    """Values that do not fit in a header arrive in Base64, between markers."""
    if value.startswith('=?base64?') and value.endswith('?='):
        try:
            return base64.b64decode(value[9:-2], validate=True).decode()
        except (binascii.Error, UnicodeDecodeError):
            return None
    return value


def read_version(request, message):
    """The version of the request. Raises an error if it is not supported or does not match the headers."""
    params = message.get('params', {})
    meta = params.get('_meta')
    meta = meta if isinstance(meta, dict) else {}
    header = request.headers.get('MCP-Protocol-Version')
    declared = meta.get(f'{META_PREFIX}protocolVersion')
    version = declared or header
    if version is None or (message['method'] == 'initialize' and declared is None):
        return EARLIER_VERSIONS[0]
    if version not in VERSIONS:
        raise ProtocolError(UNSUPPORTED_VERSION, 'Unsupported protocol version', data={
            'supported': list(VERSIONS), 'requested': version})
    if version != CURRENT_VERSION:
        return version
    if 'id' not in message:
        return version
    if declared is None or not isinstance(meta.get(f'{META_PREFIX}clientCapabilities'), dict):
        raise ProtocolError(INVALID_PARAMS, 'The protocol version and the client capabilities are required in _meta.')
    expected = {'MCP-Protocol-Version': version, 'Mcp-Method': message['method']}
    if message['method'] == 'tools/call':
        expected['Mcp-Name'] = params.get('name')
    for name, value in expected.items():
        received = request.headers.get(name)
        if received is None or decode_header(received) != value:
            raise ProtocolError(HEADER_MISMATCH, f'The header {name} is missing or does not match the request.')
    return version


def call_tool(request, params):
    tool = TOOLS.get(params.get('name')) if isinstance(params.get('name'), str) else None
    if tool is None:
        raise ProtocolError(INVALID_PARAMS, 'Unknown tool.')
    arguments = params.get('arguments') or {}
    if not isinstance(arguments, dict):
        raise ProtocolError(INVALID_PARAMS, 'The arguments must be an object.')
    try:
        check_assistant(request.auth.assistant, 'GET' if tool.is_reading else 'POST')
        text, is_error = run_tool(request, tool, arguments)
    except LimitError as error:
        # As the answer of the tool, so the AI knows how long to wait.
        text, is_error = str(error), True
    return {'content': [{'type': 'text', 'text': text}], 'isError': is_error}


def get_result(request, message, version):
    method, params = message['method'], message.get('params', {})
    is_current = version == CURRENT_VERSION
    if method == 'tools/call':
        return call_tool(request, params)
    check_assistant(request.auth.assistant, 'GET')
    if method == 'tools/list':
        return {'tools': [tool.describe() for tool in TOOLS.values()], **(CACHE if is_current else {})}
    if is_current and method == 'server/discover':
        return {
            'supportedVersions': list(VERSIONS), 'capabilities': CAPABILITIES, 'instructions': INSTRUCTIONS, **CACHE}
    if not is_current and method == 'initialize':
        requested = params.get('protocolVersion')
        return {
            'protocolVersion': requested if requested in EARLIER_VERSIONS else EARLIER_VERSIONS[0],
            'capabilities': CAPABILITIES, 'serverInfo': SERVER, 'instructions': INSTRUCTIONS,
        }
    if not is_current and method == 'ping':
        return {}
    # In the earlier versions, the status 404 means that a session ended.
    raise ProtocolError(METHOD_NOT_FOUND, 'Method not found', status=404 if is_current else 200)


def check_message(message):
    is_valid = (
        isinstance(message, dict) and message.get('jsonrpc') == '2.0' and isinstance(message.get('method'), str)
        and isinstance(message.get('params', {}), dict)
        and ('id' not in message or (isinstance(message['id'], (str, int)) and not isinstance(message['id'], bool))))
    if not is_valid:
        raise ProtocolError(INVALID_REQUEST, 'Send one JSON-RPC 2.0 request or notification.')


def answer(request, message):
    """The result of a request, or None for a notification."""
    check_message(message)
    version = read_version(request, message)
    if 'id' not in message:
        return None
    result = get_result(request, message, version)
    if version == CURRENT_VERSION:
        result = {'resultType': 'complete', **result, '_meta': {f'{META_PREFIX}serverInfo': SERVER}}
    return result
