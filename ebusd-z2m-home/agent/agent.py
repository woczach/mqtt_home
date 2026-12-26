#!/usr/bin/env python3
"""Local LLM agent for the heating system (Ollama).

The agent does exactly what the `frontend` container does: it reads/writes the
heating config through the frontend REST API. It exposes a set of tools
(get_status, turn_boiler_off, set_water_temp, ...) to a local Ollama model and
lets you talk to the boiler in Polish.

Usage:
  python3 agent.py                        # interactive chat
  python3 agent.py "wyłącz piec na 30 minut"
  python3 agent.py --help

Env:
  MODEL         Ollama model (default qwen2.5:3b)
  OLLAMA_URL    Ollama base URL (default http://127.0.0.1:11434)
  FRONTEND_URL  frontend REST base URL (default http://192.168.0.230:5002)
"""

import argparse
import json
import os
import sys

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from tools import TOOL_REGISTRY  # noqa: E402
from tools_schema import TOOLS  # noqa: E402

MODEL = os.environ.get('MODEL', 'qwen2.5:3b')
OLLAMA_URL = os.environ.get('OLLAMA_URL', 'http://127.0.0.1:11434').rstrip('/')
MAX_TOOL_ROUNDS = int(os.environ.get('MAX_TOOL_ROUNDS', '6'))


def load_system_prompt():
    with open(os.path.join(HERE, 'system_prompt.md'), encoding='utf-8') as handle:
        return handle.read()


def chat(messages):
    resp = requests.post(
        f'{OLLAMA_URL}/api/chat',
        json={'model': MODEL, 'messages': messages, 'tools': TOOLS,
              'stream': False},
        timeout=180,
    )
    resp.raise_for_status()
    return resp.json()


def run_command(user_text, system_prompt):
    messages = [
        {'role': 'system', 'content': system_prompt},
        {'role': 'user', 'content': user_text},
    ]
    for _ in range(MAX_TOOL_ROUNDS):
        data = chat(messages)
        message = data.get('message') or {}
        messages.append(message)
        tool_calls = message.get('tool_calls') or []
        if not tool_calls:
            return message.get('content') or ''
        for call in tool_calls:
            fn = call.get('function') or {}
            name = fn.get('name')
            args = fn.get('arguments') or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {}
            if not isinstance(args, dict):
                args = {}
            if name in TOOL_REGISTRY:
                try:
                    result = TOOL_REGISTRY[name](**args)
                except Exception as exc:  # noqa: BLE001
                    result = {'ok': False, 'error': f'{type(exc).__name__}: {exc}'}
            else:
                result = {'ok': False, 'error': f'unknown tool {name!r}'}
            messages.append({
                'role': 'tool',
                'content': json.dumps(result, ensure_ascii=False, default=str),
            })
    return '(agent) zbyt wiele rund wywołań narzędzi; sprawdź logi.'


def main():
    parser = argparse.ArgumentParser(description='Heating agent (Ollama + frontend REST).')
    parser.add_argument('command', nargs='*',
                        help='Pojedyncze polecenie po polsku; bez argumentów = tryb interaktywny.')
    args = parser.parse_args()

    system_prompt = load_system_prompt()
    print(f'model: {MODEL} | ollama: {OLLAMA_URL}')

    if args.command:
        print(run_command(' '.join(args.command), system_prompt))
        return

    print('Tryb interaktywny. Wpisz polecenie po polsku (np. "wyłącz piec na 20 minut").')
    print('Wpisz "exit" / "quit" / "koniec" aby zakończyć.\n')
    while True:
        try:
            text = input('Ty > ')
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not text.strip():
            continue
        if text.strip().lower() in ('exit', 'quit', 'q', 'koniec', 'wyjście'):
            break
        print(run_command(text.strip(), system_prompt))
        print()


if __name__ == '__main__':
    main()
