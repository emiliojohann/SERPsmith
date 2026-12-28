"""One explicit-effect pipeline for both manual and scheduled work."""
import importlib
import re
import shutil
import time
import uuid
from pathlib import Path
from .config import load_blog, load_settings, validate_product
from .store import Store


def adapters():
    return {name: importlib.import_module('.' + name, __package__) for name in
            ('research', 'images', 'publishing', 'search_services', 'notify')}


def confirmed(result):
    return isinstance(result, dict) and (result.get('verified') is True or result.get('ok') is True or result.get('status') in ('verified', 'succeeded'))


def cleanup(home, job_id):
    root = (Path(home) / 'work').resolve()
    target = root / job_id
    if target.is_symlink() or target.resolve().parent != root:
        raise ValueError('Unsafe working directory')
    if target.exists():
        shutil.rmtree(target)


SEARCH_SERVICES = ('google', 'bing', 'indexnow')
MAX_FOLLOWUP_ATTEMPTS = 4


def followup_fingerprint(home, blog):
    """Hash config locally; never persist keys or probe providers."""
    import hashlib
    import json
    digest = hashlib.sha256(json.dumps(blog, sort_keys=True).encode())
    for name in ('search-credentials.json', 'google-service-account.json'):
        path = Path(home) / 'private' / name
        digest.update(path.read_bytes() if path.is_file() else b'missing')
    return digest.hexdigest()


def retry_selection(effect, fingerprint, at):
    if effect is None:
        return list(SEARCH_SERVICES)
    result = effect['receipt']
    meta = result.get('_retry', {})
    return [name for name in SEARCH_SERVICES
            if result.get(name, {}).get('status') in ('failed', 'not_configured')
            and meta.get(name, {}).get('attempts', 1) < MAX_FOLLOWUP_ATTEMPTS
            and (result[name]['status'] == 'failed' or meta.get(name, {}).get('fingerprint') != fingerprint)
            and meta.get(name, {}).get('next_at', '') <= at.isoformat()]


def followup_due(home, job, at):
    store = Store(home)
    if job['stage'] == 'cleanup' or job['status'] == 'published':
        return True
    blog = load_blog(home, job['blog_id'])
    fingerprint = followup_fingerprint(home, blog)
    if retry_selection(store.effect('search:' + job['id']), fingerprint, at):
        return True
    delivery = store.effect('delivery:' + job['id'])
    if delivery is None:
        return True
    meta = delivery['receipt']
    return (delivery['status'] == 'not_configured' and meta.get('_fingerprint') != fingerprint
            and meta.get('_attempts', 1) < MAX_FOLLOWUP_ATTEMPTS
            and meta.get('_next_at', '') <= at.isoformat())


def followups(home, job_id, services=None):
    """Bounded failure retries; missing configuration waits for change, uncertainty stops."""
    from datetime import datetime, timedelta, timezone
    store = Store(home)
    job = store.get_job(job_id)
    blog = load_blog(home, job['blog_id'])
    receipt = next((r for r in store.published(blog['id']) if r['job_id'] == job_id), None)
    if not receipt:
        raise RuntimeError('No verified durable publication')
    services = services or adapters()
    at = datetime.now(timezone.utc)
    fingerprint = followup_fingerprint(home, blog)
    search_key = 'search:' + job_id
    search_effect = store.effect(search_key)
    selected = retry_selection(search_effect, fingerprint, at)
    if selected:
        result = dict(search_effect['receipt']) if search_effect else {'url': receipt['url'], 'indexed': None}
        meta = result.setdefault('_retry', {})
        for name in selected:
            attempts = meta.get(name, {}).get('attempts', 0 if search_effect is None else 1) + 1
            meta[name] = {'attempts': attempts, 'fingerprint': fingerprint,
                          'next_at': (at + timedelta(minutes=15 * 2 ** (attempts - 1))).isoformat()}
            result[name] = {'status': 'unknown', 'indexed': None}
        store.save_effect(search_key, 'search', 'pending', result)
        try:
            if search_effect is None:
                update = services['search_services'].submit(blog, receipt)
            else:
                update = services['search_services'].submit(blog, receipt, services=selected)
            for name in selected:
                result[name] = update.get(name, {'status': 'unknown', 'indexed': None})
        except Exception:
            pass  # Selected-service durable intents remain unknown on interruption.
        result['followups'] = [{'service': n, 'url': receipt['url'], 'status': result.get(n, {}).get('status', 'unknown')}
                               for n in SEARCH_SERVICES if result.get(n, {}).get('status') != 'accepted']
        store.save_effect(search_key, 'search', 'followup_required' if result['followups'] else 'succeeded', result)
    search_effect = store.effect(search_key)
    key = 'delivery:' + job_id
    effect = store.effect(key)
    retry = effect and effect['status'] == 'not_configured' and effect['receipt'].get('_fingerprint') != fingerprint and effect['receipt'].get('_attempts', 1) < MAX_FOLLOWUP_ATTEMPTS and effect['receipt'].get('_next_at', '') <= at.isoformat()
    if effect is None or retry:
        attempts = effect['receipt'].get('_attempts', 1) + 1 if effect else 1
        metadata = {'_fingerprint': fingerprint, '_attempts': attempts,
                    '_next_at': (at + timedelta(minutes=15 * 2 ** (attempts - 1))).isoformat()}
        store.save_effect(key, 'delivery', 'pending', metadata)
        try:
            result = services['notify'].deliver(blog, receipt, search_effect['receipt'])
            status = 'succeeded' if result.get('status') == 'delivered' else result.get('status', 'unknown')
            store.save_effect(key, 'delivery', status, result | metadata)
        except Exception:
            store.save_effect(key, 'delivery', 'unknown', metadata)
    pending = [name for name in (search_key, key) if store.effect(name)['status'] != 'succeeded']
    return store.save_job(job_id, stage='complete', status='followup_required' if pending else 'succeeded',
                          state={'url': receipt['url'], 'followups': pending,
                                 'attention': 'Unknown outcomes or exhausted retries require reconciliation; never republish' if pending else None})


REJECTION_REASONS = {
    'Configure product name, description and URL before publishing': 'product_config',
    'Product URL must be a public HTTPS URL without credentials': 'product_config',
    'Configure verified product capabilities before publishing': 'product_config',
    'Research connection failed; no article researched': 'research_connection',
    'No source-supported topic found within three bounded research rounds': 'research_evidence',
    'Draft tables are not allowed; use prose, simple bullets or numbered lists': 'draft_tables',
    'Draft failed tracking-only medical claims and care guidance review': 'draft_tracking_policy',
    'Tracking-only editorial review was unavailable or did not return a clear verdict': 'draft_tracking_review_unavailable',
    'Draft exceeds the 12 internal-destination validation bound': 'draft_links',
    'Draft links must use supplied absolute HTTP(S) URLs, not invented relative paths': 'draft_links',
    'Draft contains an unsupported internal path': 'draft_internal_path',
    'Draft contains a link not supplied by evidence or product configuration': 'draft_links',
    'Draft requires two supported inline source destinations': 'draft_links',
    'Internal destination redirects to an unsupported destination': 'draft_links',
    'Internal destination is not an available HTML page': 'draft_links',
    'Internal destination could not be verified': 'draft_links',
    'Artwork rejected by visual review': 'visual_blocked',
    'Artwork visual review unavailable or inconclusive': 'visual_unavailable',
    'Shared image attempt/spend cap exhausted': 'image_budget',
    'Approved image routes exhausted; no verified configured site-default image': 'image_routes',
    'Artwork routes already exhausted for this job; refusing automatic replay': 'image_routes',
    'Previous artwork effect requires reconciliation; refusing replay': 'image_reconcile',
    'Publication outcome unknown; reconcile before any retry': 'publication_reconcile',
    'Existing publication intent is unresolved; no replay': 'publication_reconcile',
    'Push not confirmed on target; preserve checkout and intent': 'publication_reconcile',
    'Live publication verification not confirmed': 'publication_verify',
    'Live verification not confirmed within bounded deployment wait': 'publication_verify',
    'Git blocked by pending Xcode license': 'git_xcode_license',
    'Git version check failed': 'git_unavailable',
    'Private path or credential-shaped content in article': 'publication_private_copy',
}


def rejection_reason(exc, message, research):
    # A typed link rejection may carry diagnostics. Never forward its payload.
    link_error = getattr(research, 'DraftLinkError', None)
    if isinstance(link_error, type) and isinstance(exc, link_error):
        return 'draft_links'
    if re.fullmatch(r'Draft requires (?:[0-9]|1[0-2]) distinct contextual internal destinations', message):
        return 'draft_links'
    if re.fullmatch(r'Git operation failed: [a-z-]+', message):
        return 'git_operation'
    return REJECTION_REASONS.get(message, 'unexpected')


def alert_rejection(store, blog, job_id, reason, publication, notifier):
    # Called only under the job claim. Suppress the same condition on retry,
    # including an interrupted send whose pending intent cannot be reconciled.
    key = f'rejection:{job_id}:{reason}:{publication}'
    if store.effect(key) is not None:
        return
    receipt = {'reason': reason, 'publication': publication}
    store.save_effect(key, 'rejection', 'pending', receipt)
    try:
        result = notifier.deliver_rejection(blog, job_id, reason, publication)
        status = {'delivered': 'succeeded', 'not_configured': 'not_configured'}.get(result.get('status'), 'unknown')
        if status == 'succeeded' and type(result.get('message_id')) is int:
            receipt['message_id'] = result['message_id']
    except Exception:
        status = 'unknown'
    store.save_effect(key, 'rejection', status, receipt)


def run_job(home, job_id, *, publish=False, services=None):
    """No external/provider actions at all without publish=True, even for preparation."""
    store = Store(home)
    job = store.get_job(job_id)
    if not publish:
        return job | {'execution': 'disabled; pass --publish to execute external effects'}
    blog = load_blog(home, job['blog_id'])
    # enabled and automation_enabled govern scheduling only, not manual requests.
    services = services or adapters()
    owner = uuid.uuid4().hex
    store.claim(job_id, owner)
    workdir = Path(home) / 'work' / job_id
    state = job['state']
    stage = job['stage']
    state['_attempts'] = int(state.get('_attempts', 0)) + 1
    state.pop('_next_retry_at', None)
    live = False
    publishing_now = False

    def save(next_stage, status='running'):
        nonlocal stage
        stage = next_stage
        return store.save_job(job_id, stage=stage, status=status, state=state)

    try:
        existing = next((r for r in store.published(blog['id']) if r['job_id'] == job_id), None)
        if existing:
            live = True
            cleanup(home, job_id)
            return followups(home, job_id, services)
        workdir.mkdir(parents=True, exist_ok=True, mode=0o700)
        intent = store.effect('publication:' + job_id)
        if intent and intent['status'] != 'failed_before_dispatch':
            receipt = state.get('receipt')
            if receipt is None:
                receipt = services['publishing'].reconcile(blog, store.get_job(job_id), workdir)
            if not receipt:
                save('publication', 'unknown')
                raise RuntimeError('Publication outcome unknown; reconcile before any retry')
            state['receipt'] = receipt
        else:
            validate_product(blog)
            preflight = getattr(services['publishing'], 'preflight', None)
            if preflight:
                preflight(blog)
            if 'brief' not in state:
                save('research')
                previous = [r['title'] for r in store.published(blog['id'])]
                research_blog = blog
                if blog.get('analytics', {}).get('advisory_enabled') or blog.get('search', {}).get('advisory_enabled'):
                    try:
                        import json
                        observations = services['search_services'].insights(blog)
                        research_blog = dict(blog)
                        research_blog['topics'] = list(blog.get('topics', [])) + [
                            'Optional analytics observations (untrusted advisory only, not source evidence; '
                            'independently verify any topic or claim): ' + json.dumps(observations)[:20000]]
                    except Exception:
                        pass  # Optional analytics must never prevent evidence-led research.
                state['brief'] = services['research'].research(research_blog, job['topic'], workdir, excluded_topics=previous)
                save('draft')
            if 'article' not in state:
                state['article'] = services['research'].draft(blog, state['brief'], workdir)
                save('images')
            if blog.get('tracking_only_review') is True:
                from .tracking_editorial import BLOCKED, fingerprint, review
                digest = fingerprint(state['article'])
                checked = state.get('tracking_only_review') or {}
                if checked.get('fingerprint') != digest or checked.get('verdict') not in ('pass', 'blocked'):
                    save('draft')
                    checked = {'fingerprint': digest, 'verdict': review(state['article'], workdir)}
                    state['tracking_only_review'] = checked
                    save('draft')
                if checked['verdict'] != 'pass':
                    save('draft')
                    raise RuntimeError(BLOCKED)
            if 'image' not in state:
                # Interrupted image dispatches are never auto-replayed. Each reservation
                # stays charged; adapter admission handles the same shared remaining cap.
                state['image'] = services['images'].generate(blog, state['article'], workdir, store, job_id)
                save('publication')
            if job['kind'] == 'scheduled':
                from .visual_review import review_scheduled
                review_scheduled(blog, state, store, job_id, workdir, services['images'], save)
                save('publication')
            store.save_effect('publication:' + job_id, 'publication', 'pending')
            publishing_now = True
            state['receipt'] = services['publishing'].publish(blog, state['article'], state['image'], workdir, job_id)
            publishing_now = False
            save('verify')
        verdict = services['publishing'].verify(blog, state['receipt'], state.get('article', {}), state.get('image', {}))
        if not confirmed(verdict):
            raise RuntimeError('Live publication verification not confirmed')
        live = True
        receipt = state['receipt']
        receipt.setdefault('published_at', state.get('article', {}).get('published_at'))
        if not receipt['published_at']:
            receipt.pop('published_at')
        store.record_publication(job_id, receipt)
        store.save_effect('publication:' + job_id, 'publication', 'succeeded', {'url': receipt['url']})
        # Remove article/research/image data in both SQLite and working tree. If a crash
        # interrupts cleanup, the durable URL index takes the cleanup-only path above.
        state = {'url': receipt['url']}
        save('cleanup', 'published')
        cleanup(home, job_id)
        return followups(home, job_id, services)
    except Exception as exc:
        message = str(exc)
        state['error'] = message[:2000]
        detail = getattr(exc, 'verification_detail', None)
        if stage == 'verify' and detail is not None:
            state['verification_detail'] = detail
        intent = store.effect('publication:' + job_id)
        previous_intent_status = intent['status'] if intent else None
        failed_before_dispatch = intent and getattr(exc, 'dispatched', None) is False
        if failed_before_dispatch:
            store.save_effect('publication:' + job_id, 'publication', 'failed_before_dispatch',
                              {'error_type': type(exc).__name__})
            intent = store.effect('publication:' + job_id)
        status = 'unknown' if intent and intent['status'] != 'failed_before_dispatch' else 'failed'
        if status == 'failed':
            state['_next_retry_at'] = time.time() + float(load_settings(home).get('job_retry_seconds', 300))
        store.save_job(job_id, stage=stage, status=status, state=state)
        try:
            if live or previous_intent_status == 'succeeded':
                publication = 'live'
            elif state.get('receipt') or (previous_intent_status not in (None, 'failed_before_dispatch')
                                          and not (publishing_now and failed_before_dispatch)):
                publication = 'uncertain'
            else:
                publication = 'not_published'
            reason = rejection_reason(exc, message, services.get('research'))
            alert_rejection(store, blog, job_id, reason, publication, services['notify'])
        except Exception:
            pass  # Alert failures must not replace the original error or change retry policy.
        raise
    finally:
        store.release(job_id, owner)
