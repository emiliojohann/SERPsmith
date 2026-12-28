"""Concise Hermes-native reports. Pipeline owns durable intent/delivery deduplication."""
from __future__ import annotations
from datetime import date
import json
import subprocess


def render(blog: dict, receipt: dict, search: dict) -> str:
    labels = {'google': 'Google Search Console', 'bing': 'Bing', 'indexnow': 'IndexNow'}
    wording = {'accepted': 'Submitted (indexing not confirmed)', 'not_configured': 'Not configured', 'failed': 'Submission failed', 'unknown': 'Submission unconfirmed'}
    lines = [receipt['title'].replace('\n', ' '), receipt['url'], '']
    for key, label in labels.items():
        status = search.get(key, {}).get('status', 'unknown')
        lines.append(label + ': ' + wording.get(status, 'Submission unconfirmed'))
    return '\n'.join(lines)


def _send(blog, text):
    cfg = blog.get('notifications', blog.get('notification', {}))
    target = cfg.get('target')
    if not target:
        return {'status': 'not_configured'}
    command = [cfg.get('hermes_command', 'hermes')]
    if cfg.get('profile'):
        command += ['-p', cfg['profile']]
    command += ['send', '--to', target, '--file', '-', '--json']
    try:
        p = subprocess.run(command, input=text, text=True, capture_output=True, timeout=60)
    except (subprocess.TimeoutExpired, OSError):
        return {'status': 'unknown'}
    # Do not expose CLI stdout/stderr: provider errors may contain credentials.
    if p.returncode:
        return {'status': 'unknown'}
    try:
        data = json.loads(p.stdout)
    except ValueError:
        return {'status': 'unknown'}
    if data.get('success') is True and not data.get('error') and not data.get('skipped'):
        return {'status': 'delivered', 'message_id': data.get('message_id'), 'verification': 'hermes-provider-ack'}
    return {'status': 'unknown'}


def deliver(blog: dict, receipt: dict, search: dict) -> dict:
    return _send(blog, render(blog, receipt, search))


def deliver_rejection(blog: dict, job_id: str, reason: str, publication: str) -> dict:
    cfg = blog.get('notifications', blog.get('notification', {}))
    target = cfg.get('target')
    platform, _, destination = target.partition(':') if isinstance(target, str) else ('', '', '')
    if platform != 'telegram' or not destination.strip():
        return {'status': 'not_configured'}
    reasons = {
        'product_config': 'The product configuration is incomplete or invalid.',
        'research_connection': 'The research provider could not be reached.',
        'research_evidence': 'Research did not find a topic supported by the retrieved sources.',
        'draft_tables': 'The draft used a table; use prose or lists instead.',
        'draft_tracking_policy': 'The draft failed the tracking-only review for medical claims or care-seeking advice.',
        'draft_tracking_review_unavailable': 'The tracking-only review did not return a clear pass; no publication was attempted.',
        'draft_internal_path': 'The draft linked to an internal page that was not among the verified or configured destinations.',
        'draft_links': 'The draft did not meet the link requirements (approved destinations and required supporting links).',
        'visual_blocked': 'Visual review rejected the artwork. Automatic replacements stopped; a new image is needed.',
        'visual_unavailable': 'Visual review could not confirm both images. Check vision access before retrying.',
        'image_budget': 'The shared artwork attempt or spending limit was reached.',
        'image_routes': 'No approved artwork route or verified fallback was available.',
        'image_reconcile': 'A previous artwork attempt needs reconciliation.',
        'publication_reconcile': 'Publication dispatch could not be confirmed.',
        'publication_verify': 'The live article could not be verified.',
        'git_xcode_license': 'macOS Git is blocked by the pending Xcode license and no working standalone Git was found.',
        'git_unavailable': 'The publisher could not verify that Git was working.',
        'git_operation': 'A Git operation failed. Check the local job record for the step.',
        'publication_private_copy': 'The publication safety check flagged a private path or credential-shaped text.',
    }
    headings = {
        'not_published': 'Article job rejected — no article published by this job.',
        'uncertain': 'Article job stopped — it may already be live. Reconcile before retrying.',
        'live': 'Article is already live — a later job step failed. Do not republish.',
    }
    heading = headings.get(publication, headings['uncertain'])
    explanation = reasons.get(reason, 'An unexpected error stopped the job. Check the local job record.')
    return _send(blog, f"{heading}\nBlog: {blog['id']}\nJob: {job_id}\nReason: {explanation}")


def reminder_items(publications: list[dict], today: date | None = None, days=(30, 60, 90)) -> list[dict]:
    """Pure metadata-only selection; caller persists sent dedupe keys in Store."""
    today = today or date.today()
    items = []
    for p in publications:
        published = date.fromisoformat(str(p.get('published_at', p.get('date', '')))[:10])
        age = (today - published).days
        if age in days:
            items.append({'url': p['url'], 'title': p['title'], 'days': age, 'dedupe_key': f"{p['url']}:{age}"})
    return items


def deliver_reminders(blog: dict, items: list[dict]) -> dict:
    if not items:
        return {'status': 'nothing_due'}
    text = 'Article check-ins\n' + '\n'.join(f"{p['days']} days: {p['title']}\n{p['url']}" for p in items)
    return _send(blog, text)
