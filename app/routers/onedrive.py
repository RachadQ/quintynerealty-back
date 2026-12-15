from datetime import timedelta
import base64
import hashlib
import secrets
import time
import logging
from urllib.parse import urlencode
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse

from app.audit import write_audit
from app.config import get_settings
from app.database import get_database
from app.security import get_current_user
from app.models import utcnow
from app.services import onedrive, receipt_sync

router = APIRouter(tags=['OneDrive storage'])


class RedactCallbackQuery(logging.Filter):
    def filter(self, record):
        if isinstance(record.args, tuple) and len(record.args) >= 3:
            args = list(record.args)
            if isinstance(args[2], str) and args[2].split('?')[0] == '/auth/microsoft/callback':
                args[2] = '/auth/microsoft/callback'
                record.args = tuple(args)
        return True


logging.getLogger('uvicorn.access').addFilter(RedactCallbackQuery())


async def admin(user: dict = Depends(get_current_user)) -> dict:
    if not user.get('is_super_admin'):
        raise HTTPException(403, 'Only a super administrator can connect company storage')
    return user


@router.get('/storage/onedrive/status')
async def status(user: dict = Depends(get_current_user)):
    settings = get_settings()
    configured = bool(settings.microsoft_client_id and settings.microsoft_client_secret and settings.microsoft_redirect_uri)
    url = None
    configuration_error = None
    if configured:
        try:
            origin = onedrive.callback_origin()
            onedrive.authority()
            if user.get('is_super_admin'):
                url = origin + '/storage/onedrive/connect'
        except HTTPException as exc:
            configured = False
            if user.get('is_super_admin'):
                configuration_error = exc.detail
    return {'configured': configured, 'connected': await onedrive.connected(), 'connect_url': url,
            'configuration_error': configuration_error}


@router.get('/storage/onedrive/connect')
async def connect(request: Request, user: dict = Depends(admin), via_app: bool = False):
    onedrive.callback_origin()
    state = secrets.token_urlsafe(32)
    if via_app:
        # Microsoft returns to the registered API host. The browser session
        # belongs to the app host, so bridge only this pending PKCE exchange.
        state = 'app.' + state
        await get_database().onedrive_callbacks.insert_one({
            '_id': hashlib.sha256(state.encode()).hexdigest(), 'user_id': user['_id'],
            'expires_at': utcnow() + timedelta(minutes=10),
        })
    verifier = secrets.token_urlsafe(64)
    request.session['onedrive_oauth'] = {'state': state, 'verifier': verifier, 'created': time.time(), 'user_id': str(user['_id'])}
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
    return RedirectResponse(onedrive.authority() + '/authorize?' + urlencode({
        'client_id': get_settings().microsoft_client_id, 'redirect_uri': get_settings().microsoft_redirect_uri,
        'response_type': 'code', 'response_mode': 'query', 'scope': onedrive.SCOPES,
        'state': state, 'code_challenge': challenge, 'code_challenge_method': 'S256', 'prompt': 'select_account',
    }), status_code=303)


@router.get('/auth/microsoft/callback')
async def callback(request: Request, background: BackgroundTasks, state: str = '', code: str = '', error: str = ''):
    if state.startswith('app.'):
        key = hashlib.sha256(state.encode()).hexdigest()
        saved = await get_database().onedrive_callbacks.update_one(
            {'_id': key, 'expires_at': {'$gt': utcnow()}, 'response': {'$exists': False}},
            {'$set': {'response': onedrive.encrypt_tokens({'code': code, 'error': error})}},
        )
        if not saved.modified_count:
            raise HTTPException(400, 'OneDrive request expired or already completed')
        return RedirectResponse(get_settings().frontend_url.rstrip('/') + '/api/auth/microsoft/finish', status_code=303)
    return await finish_connection(request, background, state, code, error)


@router.get('/auth/microsoft/finish')
async def finish_app_connection(request: Request, background: BackgroundTasks, user: dict = Depends(admin)):
    pending = request.session.get('onedrive_oauth', {})
    state = pending.get('state', '')
    if not state.startswith('app.') or pending.get('user_id') != str(user['_id']):
        raise HTTPException(400, 'OneDrive request does not match this session')
    saved = await get_database().onedrive_callbacks.find_one_and_delete({
        '_id': hashlib.sha256(state.encode()).hexdigest(), 'user_id': user['_id'],
        'expires_at': {'$gt': utcnow()}, 'response': {'$exists': True},
    })
    if not saved:
        raise HTTPException(400, 'OneDrive request expired or already completed')
    result = onedrive.decrypt_tokens(saved['response'])
    return await finish_connection(request, background, state, result['code'], result['error'])


async def finish_connection(request, background, state, code, error):
    pending = request.session.pop('onedrive_oauth', None)
    if not pending or not state or not secrets.compare_digest(state, pending['state']) or time.time() - pending['created'] > 600:
        raise HTTPException(400, 'OneDrive connection expired or could not be verified. Start again from Receipts')
    settings = get_settings()
    if error or not code:
        return RedirectResponse(settings.frontend_url + '/?onedrive=cancelled', status_code=303)
    user_id = UUID(pending['user_id'])
    local_admin = settings.app_env == 'development' and settings.dev_auth_bypass and str(user_id) == '00000000-0000-4000-8000-000000000001'
    if not local_admin and await get_database().users.find_one({'_id': user_id, 'is_super_admin': True, 'is_active': True, 'deleted_at': None}) is None:
        raise HTTPException(403, 'Administrator access is no longer available')
    tokens = await onedrive.token_request({'grant_type': 'authorization_code', 'code': code,
        'redirect_uri': settings.microsoft_redirect_uri, 'code_verifier': pending['verifier'], 'scope': onedrive.SCOPES})
    await onedrive.establish(tokens, user_id)
    background.add_task(receipt_sync.reconnect)
    await write_audit('ONEDRIVE_CONNECTED', user_id, 'cloud_storage')
    return RedirectResponse(settings.frontend_url + '/?onedrive=connected', status_code=303)


@router.post('/storage/onedrive/sync')
async def sync_receipts(user: dict = Depends(admin)):
    return {'uploaded': await receipt_sync.drain()}
