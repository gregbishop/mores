#!/usr/bin/env python3
"""Operate the local World Workshop without opening the browser.

Print JSON for hand inspection or scripting. Long jobs remain detached in the
application; these commands submit work or read progress and then return.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

LOCAL_HOSTS = {'localhost', '127.0.0.1', '::1', 'studio', 'studio.local'}
MAX_RESPONSE = 16 * 1024 * 1024


def local_origin(value):
    try:
        parsed = urlsplit(value)
        valid = (parsed.scheme in {'http', 'https'} and parsed.hostname in LOCAL_HOSTS
                 and parsed.username is None and parsed.password is None
                 and parsed.path in {'', '/'} and not parsed.query and not parsed.fragment
                 and (parsed.port is None or 1 <= parsed.port <= 65535)
                 and not any(character.isspace() for character in value))
    except ValueError:
        valid = False
    if not valid:
        raise argparse.ArgumentTypeError('Use a local workshop origin without credentials, paths, or query parameters')
    host = '[' + parsed.hostname + ']' if ':' in parsed.hostname else parsed.hostname
    return f'{parsed.scheme}://{host}' + (f':{parsed.port}' if parsed.port is not None else '')


def setting(value):
    key, separator, raw = value.partition('=')
    if not separator or not re.fullmatch(r'[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+', key):
        raise argparse.ArgumentTypeError('A setting must be KEY=JSON, such as weather.regional=true')
    def nonfinite(_):
        raise ValueError('Nonfinite number')
    try:
        decoded = json.loads(raw, parse_constant=nonfinite)
        json.dumps(decoded, allow_nan=False)
    except (ValueError, TypeError):
        raise argparse.ArgumentTypeError('Setting values must be finite JSON') from None
    return key, decoded


def identifier(value):
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,100}', value):
        raise argparse.ArgumentTypeError('Use a saved setup or job ID from the library')
    return value


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, file, code, message, headers, url):
        raise RuntimeError('The workshop returned a redirect; redirects are refused')


def call(origin, path, body=None):
    headers = {'Accept': 'application/json'}
    data = None
    if body is not None:
        data = json.dumps(body, allow_nan=False).encode()
        headers.update({'Content-Type': 'application/json', 'Origin': origin})
    request = Request(origin + '/api/workshop' + path, data=data, headers=headers)
    # A shell's proxy settings must not route local world data elsewhere.
    opener = build_opener(ProxyHandler({}), NoRedirect())
    try:
        with opener.open(request, timeout=30) as response:
            payload = response.read(MAX_RESPONSE + 1)
    except HTTPError as exc:
        if 300 <= exc.code < 400:
            raise RuntimeError('The workshop returned a redirect; redirects are refused') from None
        try:
            detail = json.loads(exc.read(65536)).get('detail')
        except (ValueError, AttributeError):
            detail = None
        if isinstance(detail, list):
            detail = '; '.join(str(item.get('msg', 'Invalid request')) for item in detail if isinstance(item, dict))
        raise RuntimeError(f'Workshop request failed ({exc.code}): {detail or "check the requested operation"}') from None
    except (URLError, TimeoutError, OSError):
        raise RuntimeError('Cannot reach the local World Workshop; check that its application is running') from None
    if len(payload) > MAX_RESPONSE:
        raise RuntimeError('The workshop response is too large; request a smaller history page')
    try:
        return json.loads(payload)
    except ValueError:
        raise RuntimeError('The workshop did not return JSON') from None


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument('--url', type=local_origin, default='http://localhost:8766', help='Local application origin (default: local Workshop)')
    commands = result.add_subparsers(dest='command', required=True)
    commands.add_parser('library', help='List saved setups, worlds, and runs')
    commands.add_parser('autopilots', help='List durable Autopilot plans')
    autopilot_start = commands.add_parser('autopilot-start', help='Start an editable world-to-report JSON specification')
    autopilot_start.add_argument('--spec', type=Path, required=True)
    for name in ('autopilot', 'autopilot-pause', 'autopilot-resume', 'autopilot-report'):
        command = commands.add_parser(name, help='Read or control a saved Autopilot plan')
        command.add_argument('id', type=identifier)
        if name == 'autopilot-resume':
            command.add_argument('--max-minutes', type=float)
            command.add_argument('--max-storage-mb', type=float)
    settings = commands.add_parser('settings', help='Read a saved setup including its world ID')
    settings.add_argument('id', type=identifier)
    generate = commands.add_parser('generate', help='Generate and publish a new terrain bundle')
    generate.add_argument('--name', required=True)
    generate.add_argument('--seed', type=int, default=17)
    generate.add_argument('--size', type=int, choices=(128, 256, 512, 1024), default=1024)
    generate.add_argument('--plates', type=int, default=10)
    generate.add_argument('--scale', type=float, default=10, help='Kilometers per terrain cell')
    generation = commands.add_parser('generation', help='Read generation progress')
    generation.add_argument('id', type=identifier)
    run = commands.add_parser('run', help='Start a new simulation with saved terrain')
    run.add_argument('--world', required=True, help='World ID from library or a completed generation')
    run.add_argument('--name', required=True)
    run.add_argument('--years', type=int, required=True)
    run.add_argument('--config-id', type=identifier, help='Preserve the complete conditions of this saved setup')
    run.add_argument('--setting', type=setting, action='append', default=[], metavar='KEY=JSON')
    for name, help_text in (
        ('job', 'Read simulation progress and output links'),
        ('stop', 'Pause a simulation after saving its checkpoint'),
        ('resume', 'Resume a paused or interrupted simulation'),
        ('keep', 'Record and verify a completed world for stories'),
        ('history-status', 'Read history recording progress'),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument('id', type=identifier)
    continuation = commands.add_parser('continue', help='Continue a completed world into a new saved age')
    continuation.add_argument('id', type=identifier)
    continuation.add_argument('--years', type=int, required=True, help='Additional years')
    continuation.add_argument('--name', default='The next age')
    history = commands.add_parser('history', help='Read a page of verified factual history')
    history.add_argument('id', type=identifier)
    history.add_argument('--offset', type=int, default=0)
    history.add_argument('--limit', type=int, default=100)
    for name, help_text in (
        ('ecology', 'Read the recorded living landscape for a saved world'),
        ('community', 'Read recorded community traditions independently of living landscape data'),
        ('life', 'Read saved households, obligations, leadership, construction and occupation'),
    ):
        recorded = commands.add_parser(name, help=help_text)
        recorded.add_argument('id', type=identifier)
        recorded.add_argument('--year', type=int, help='Requested year (0–100000); defaults to the latest saved year')
    why = commands.add_parser('why', help='Read why an exact recorded event happened in a saved world')
    why.add_argument('id', type=identifier)
    why.add_argument('event_id', type=int, help='Positive event ID from this world’s history')
    return result


def main(argv=None):
    arguments = parser()
    args = arguments.parse_args(argv)
    command = args.command
    body = None
    if command == 'library':
        path = '/library'
    elif command == 'autopilots':
        path = '/autopilot'
    elif command == 'autopilot-start':
        path = '/autopilot'
        try:
            if args.spec.stat().st_size > 32768:
                raise ValueError('too large')
            body = json.loads(args.spec.read_text())
            if not isinstance(body, dict):
                raise ValueError('object required')
            json.dumps(body, allow_nan=False)
        except (OSError, ValueError):
            print('workshop: Use a readable JSON specification object smaller than 32 KiB', file=sys.stderr)
            return 1
    elif command.startswith('autopilot'):
        path = f'/autopilot/{quote(args.id, safe="")}'
        if command != 'autopilot':
            path += '/' + command.removeprefix('autopilot-')
        if command == 'autopilot-pause':
            body = {}
        elif command == 'autopilot-resume':
            limits = {key: getattr(args, key) for key in ('max_minutes', 'max_storage_mb') if getattr(args, key) is not None}
            body = {'limits': limits} if limits else {}
    elif command == 'settings':
        path = f'/configs/{quote(args.id, safe="")}/settings'
    elif command == 'generate':
        path = '/generate'
        body = {'name': args.name, 'seed': args.seed, 'size': args.size, 'plates': args.plates, 'km_per_cell': args.scale}
    elif command == 'generation':
        path = f'/generations/{quote(args.id, safe="")}'
    elif command == 'run':
        path = '/run'
        settings = {'run.years': args.years}
        for key, value in args.setting:
            if key in settings:
                arguments.error(f'Setting {key} was supplied more than once')
            settings[key] = value
        body = {'world': args.world, 'name': args.name, 'settings': settings}
        if args.config_id:
            body['config_id'] = args.config_id
    elif command == 'why':
        if args.event_id < 1:
            arguments.error('Use a positive recorded event ID')
        path = f'/jobs/{quote(args.id, safe="")}/events/{args.event_id}/why'
    else:
        path = f'/jobs/{quote(args.id, safe="")}'
        if command != 'job':
            path += '/' + command
        if command in {'stop', 'resume', 'keep'}:
            body = {}
        elif command == 'continue':
            body = {'name': args.name, 'years': args.years}
        elif command == 'history' and (args.offset or args.limit != 100):
            path += '?' + urlencode({'offset': args.offset, 'limit': args.limit})
        elif command in {'ecology', 'community', 'life'} and args.year is not None:
            if not 0 <= args.year <= 100000:
                arguments.error(f'{command.capitalize()} year must be between 0 and 100000')
            path += '?' + urlencode({'year': args.year})
    try:
        result = call(args.url, path, body)
    except (RuntimeError, ValueError) as exc:
        print(f'workshop: {exc}', file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
