#!/usr/bin/env python3
"""Signed desktop Telegram windows; not an off-host or headless boundary."""
from __future__ import annotations
import argparse
import asyncio
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
from datetime import datetime, timezone

# Required trusted private source; no public/default/environment authority paths.
import briar_telegram_site as _private_site
from briar_telegram_site import CORE, GUI, TRANSPORT, RUNTIME, STATE
sys.path.insert(0, str(CORE.parent))
from briar_comms_window import Denied, validate_contract as validate_common

# A trusted private bootstrap may be the signed executor; bind both sources.
EXECUTOR_SOURCE = Path(getattr(_private_site, 'EXECUTOR_SOURCE', __file__))
DEPENDENCY_SOURCES = tuple(getattr(_private_site, 'DEPENDENCY_SOURCES', ()))

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def dependency_hashes():
    paths = [TRANSPORT, GUI, CORE, *DEPENDENCY_SOURCES]
    if EXECUTOR_SOURCE.resolve() != Path(__file__).resolve():
        paths.extend((Path(__file__), Path(_private_site.__file__)))
    try:
        return {str(path): digest(path) for path in paths}
    except OSError as exc:
        raise Denied('frozen dependency unavailable; no send') from exc

def utc():
    return datetime.now(timezone.utc)

def validate_contract(grant, destination, message, now, *, source_hash, dependencies, uid, cwd, document=None):
    if not destination.post_allowed:
        raise Denied('live allowlist denies posting')
    resource = {'transport': 'telegram', 'operation': 'send', 'recipient': destination.alias,
                'chat_id': destination.chat_id, 'message_thread_id': destination.default_message_thread_id}
    if document is not None:
        resource.update(operation='send_document', document=document.binding(),
                        caption_sha256=hashlib.sha256(message.encode('utf-8')).hexdigest())
    expiry, nonce = validate_common(grant, resource, now, executor=str(RUNTIME), source_hash=source_hash,
        dependencies=dependencies, verifier=str(GUI), uid=uid, cwd=cwd)
    if not isinstance(message, str) or not message.strip() or len(message.encode('utf-16-le')) // 2 > (1024 if document is not None else 4096):
        raise Denied('invalid Telegram message')
    if 'Briar' not in message or 'AI assistant' not in message:
        raise Denied('public AI attribution is required')
    return expiry, nonce

def verify_signature(path):
    try:
        subprocess.run([str(GUI), '--verify', str(path)], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
    except (OSError, subprocess.SubprocessError) as exc:
        raise Denied('hardware grant verification failed; no send') from exc

def load_transport():
    spec = importlib.util.spec_from_file_location('telegram_window_transport', TRANSPORT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module

def prepare(grant_path, message_path, document_path=None):
    if EXECUTOR_SOURCE.resolve() != RUNTIME.resolve():
        raise Denied('candidate is not the signed installed executor')
    module = load_transport()
    raw = module._read_private_text(grant_path, 'Telegram window grant')
    message = module._read_private_text(message_path, 'Telegram message')
    document = module.read_document(document_path) if document_path is not None else None
    try:
        grant = json.loads(raw)
    except ValueError as exc:
        raise Denied('invalid grant JSON') from exc
    if not isinstance(grant, dict):
        raise Denied('invalid grant object')
    alias = grant.get('bindings', {}).get('resource', {}).get('recipient')
    if not isinstance(alias, str):
        raise Denied('missing signed recipient')
    destination = module.resolve_send_destination(alias, module.load_allowlist(module.IDENTITY_PATH, module.ALLOWED_GROUPS_PATH))
    expiry, nonce = validate_contract(grant, destination, message, utc(),
        source_hash=digest(EXECUTOR_SOURCE), dependencies=dependency_hashes(),
        uid=os.getuid(), cwd=Path.cwd(), document=document)
    revoked = STATE / (nonce + '.revoked')
    if revoked.exists() or revoked.is_symlink():
        raise Denied('grant revoked locally')
    verify_signature(grant_path)
    if raw != module._read_private_text(grant_path, 'Telegram window grant'):
        raise Denied('grant changed during verification')
    if expiry <= utc() or revoked.exists() or revoked.is_symlink():
        raise Denied('grant expired or revoked during verification')
    return module, grant, destination, message, expiry, nonce

def send(grant_path, message_path, document_path=None):
    module, grant, destination, message, expiry, nonce = prepare(grant_path, message_path, document_path)
    document = module.read_document(document_path) if document_path is not None else None
    if document is not None:
        resource = grant['bindings']['resource']
        if resource.get('document') != document.binding():
            raise Denied('document changed after verification')
        request_hash = hashlib.sha256(module._canonical_json(
            module.telegram_document_request(destination, message, document))).hexdigest()
    else:
        request_hash = module.telegram_request_hash(destination, message)
    # Reuse existing owned, locked, fsynced nonce store: reserve before any network.
    # Same message in the same window is never retried automatically, even on failure.
    ledger = STATE / (nonce + '.json')
    module._consume_nonce(ledger, request_hash, utc())
    operation = hashlib.sha256((nonce + ':' + request_hash).encode()).hexdigest()
    receipt = {'operation_id': operation, 'grant_nonce': nonce,
               'grant_digest': grant['proposal_sha256'], 'request_hash': request_hash,
               'chat_id': destination.chat_id, 'message_thread_id': destination.default_message_thread_id, 'status': 'reserved',
               'authorized_by': 'verified signed window, not a fresh per-message signature'}
    result_path = STATE / (operation + '.receipt.json')
    # No message body or secrets are written to receipts.
    descriptor = os.open(result_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    with os.fdopen(descriptor, 'w') as output:
        json.dump(receipt, output, sort_keys=True)
        output.flush()
        os.fsync(output.fileno())
    token = ''
    try:
        token = module.resolve_token(module.DEFAULT_SECRET_KEY)
        # Recheck signature/epoch/expiry/allowlist after secret resolution, before network.
        second = prepare(grant_path, message_path, document_path)
        if (second[3], second[4], second[5], second[1]) != (message, expiry, nonce, grant):
            raise Denied('request or grant changed before send')
        async def transmit():
            async with module.Bot(token) as bot:
                # Bot initialization may perform network I/O: recheck at action boundary.
                last = prepare(grant_path, message_path, document_path)
                if (last[3], last[4], last[5], last[1]) != (message, expiry, nonce, grant):
                    raise Denied('request changed during transport initialization')
                if document is not None:
                    result = await bot.send_document(chat_id=destination.chat_id,
                        document=document.data, filename=document.filename, caption=message,
                        message_thread_id=destination.default_message_thread_id,
                        disable_content_type_detection=True)
                else:
                    result = await bot.send_message(chat_id=destination.chat_id, text=message,
                        message_thread_id=destination.default_message_thread_id, link_preview_options=module.LinkPreviewOptions(is_disabled=True))
                receipt.update(status='sent', message_id=result.message_id,
                               returned_chat_id=result.chat.id, returned_thread_id=result.message_thread_id)
        asyncio.run(transmit())
    except Exception:
        receipt['status'] = 'failed_or_ambiguous_do_not_retry'
        raise Denied('send failed or is ambiguous; reconcile the operation receipt before another message') from None
    finally:
        # Open pinned owned receipt via no-follow; preserve operation evidence on error.
        fd = os.open(result_path, os.O_WRONLY | os.O_TRUNC | getattr(os, 'O_NOFOLLOW', 0))
        with os.fdopen(fd, 'w') as output:
            json.dump(receipt, output, sort_keys=True)
            output.flush()
            os.fsync(output.fileno())
    print(json.dumps(receipt, sort_keys=True))

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--grant', type=Path, required=True)
    parser.add_argument('--text-file', type=Path, required=True)
    parser.add_argument('--document-file', type=Path, help='owned mode-0600 local document; requires exact signed file and caption binding')
    parser.add_argument('--check', action='store_true', help='verify without sending or consuming')
    args = parser.parse_args()
    try:
        if args.check:
            prepare(args.grant, args.text_file, args.document_file)
            print('VERIFIED: scoped Telegram window; no message sent')
        else:
            send(args.grant, args.text_file, args.document_file)
        return 0
    except Exception as exc:
        # Transport errors might contain secrets; never print arbitrary exceptions.
        print('telegram-window: BLOCKED: ' + (str(exc) if isinstance(exc, Denied) else 'policy/runtime failure; no automatic retry'), file=sys.stderr)
        return 3

if __name__ == '__main__':
    sys.exit(main())
