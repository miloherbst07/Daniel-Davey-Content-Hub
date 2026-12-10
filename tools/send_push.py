#!/usr/bin/env python3
"""VERUS Content Hub phone notifications sender (Web Push, free).

Runs every 5 minutes on GitHub Actions (.github/workflows/send-push.yml):
  1. `notify` docs with pushed == false → a push to each named person on every device they turned on
     (Settings › Phone notifications, stored in `pushSubs`), unless they switched that kind off
     (settings/main.pushPrefs[name][kind] == False). Older than 2 days → marked done, not sent.
  2. This week: Monday 08:00 and Friday 09:00 (Dublin) → each person gets their open jobs
     (`wtasks` for this week, theirs or "anyone"). Logged in `pushlog` so it only goes once.

Secrets: FIREBASE_SERVICE_ACCOUNT (service account JSON for daniel-davey-content-hub), VAPID_PRIVATE_KEY.
Without them it prints a note and exits 0.   Local test:  python3 tools/send_push.py --dry
"""
import json, os, sys, time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

SITE = 'https://miloherbst07.github.io/Daniel-Davey-Content-Hub/'
DUB = ZoneInfo('Europe/Dublin')


def main():
    dry = '--dry' in sys.argv
    sa, key = os.environ.get('FIREBASE_SERVICE_ACCOUNT'), os.environ.get('VAPID_PRIVATE_KEY')
    if not sa or not key:
        print('Secrets not set yet: nothing to do.'); return
    import firebase_admin
    from firebase_admin import credentials, firestore
    from pywebpush import webpush, WebPushException
    firebase_admin.initialize_app(credentials.Certificate(json.loads(sa)))
    db = firestore.client()
    settings = (db.collection('settings').document('main').get().to_dict() or {})
    prefs = settings.get('pushPrefs') or {}
    subs = [dict(d.to_dict() or {}, id=d.id) for d in db.collection('pushSubs').stream()]
    by_name = {}
    for s in subs:
        by_name.setdefault(s.get('name'), []).append(s)

    def send(name, kind, title, body, url, tag=''):
        if (prefs.get(name) or {}).get(kind) is False and kind != 'general':
            return 0
        n = 0
        for s in by_name.get(name, []):
            payload = {'title': title, 'body': body, 'url': url if url.startswith('http') else SITE + url.lstrip('./'), 'tag': tag}
            if dry:
                print('  would send', name, payload); n += 1; continue
            try:
                webpush(subscription_info=s['sub'], data=json.dumps(payload), ttl=86400,
                        vapid_private_key=key, vapid_claims={'sub': 'https://miloherbst07.github.io'})
                n += 1
            except WebPushException as e:
                code = getattr(e.response, 'status_code', None)
                print('  push failed', name, code)
                if code in (404, 410):
                    db.collection('pushSubs').document(s['id']).delete()
            except Exception as e:
                print('  push failed', name, str(e)[:100])
        return n

    now_ms = int(time.time() * 1000)
    from google.cloud.firestore_v1.base_query import FieldFilter
    pend = [dict(d.to_dict() or {}, id=d.id) for d in db.collection('notify').where(filter=FieldFilter('pushed', '==', False)).stream()]
    for n in pend:
        sent = 0
        if now_ms - int(n.get('at') or 0) < 2 * 86400000:
            for name in n.get('to') or []:
                sent += send(name, n.get('kind') or 'general', n.get('title') or 'Content Hub', n.get('body') or '', n.get('url') or '', n.get('tag') or '')
        print('notify', n['id'], n.get('title'), '→', sent)
        if not dry:
            db.collection('notify').document(n['id']).update({'pushed': True, 'pushedAt': now_ms, 'sent': sent})

    # weekly reminders
    loc = datetime.now(DUB)
    slot = 'mon' if loc.weekday() == 0 and loc.hour == 8 else 'fri' if loc.weekday() == 4 and loc.hour == 9 else ''
    if '--week' in sys.argv: slot = sys.argv[sys.argv.index('--week') + 1]
    if slot:
        week = (loc - timedelta(days=loc.weekday())).strftime('%Y-%m-%d')
        log_id = f'week-{week}-{slot}'
        if not db.collection('pushlog').document(log_id).get().exists:
            tasks = [d.to_dict() or {} for d in db.collection('wtasks').where(filter=FieldFilter('week', '==', week)).stream()]
            names = [m.get('name') for m in settings.get('members') or [] if m.get('name')]
            for name in names:
                mine = [t for t in tasks if not t.get('done') and (t.get('who') in ('', None, name))]
                if not mine and slot == 'fri':
                    continue
                titles = ', '.join(t.get('title', '') for t in mine[:3]) + ('…' if len(mine) > 3 else '')
                if slot == 'mon':
                    send(name, 'week', 'This week in the Content Hub', f'{len(mine)} job{"s" if len(mine) != 1 else ""}: {titles}' if mine else 'No jobs yet: add them in This week.', 'beta/#x_week', 'week')
                else:
                    send(name, 'week', 'Still open this week', f'{len(mine)} left: {titles}', 'beta/#x_week', 'week')
            if not dry:
                db.collection('pushlog').document(log_id).set({'at': now_ms, 'slot': slot})
            print('weekly', slot, 'done')


if __name__ == '__main__':
    main()
