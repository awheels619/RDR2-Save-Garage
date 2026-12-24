# Copyright (C) 2026 LotteWS. GNU GPL v3; see LICENSE.
# Adapted for Red Dead Redemption 2 (Xbox One / Xbox Series).
"""Find Red Dead Redemption 2 for the account the native Xbox broker verified.

Reads the account's Title Hub history, then falls back to RDR2's own
Title Hub entry (`titles/titleid(591405932)`) for histories that are
hidden, long, or decorated without the SCID/PFN. The final target always
uses RDR2's own ids from common (verified from the Xbox title catalog).
"""
import base64
import json
import re
import uuid
from urllib.parse import urlencode

from .common import (RDR2_NAME, RDR2_PFN, RDR2_SCID, RDR2_TITLE_ID, ToolError,
                     require_rdr2, target_metadata)

TITLEHUB = 'https://titlehub.xboxlive.com/users/xuid(%s)/titles/'
DECORATION = 'decoration/scid,image,detail'
HEADERS = {'x-xbl-contract-version': '2', 'accept-language': 'en-US', 'accept': 'application/json'}
PAGE = 100
PFN_RE = re.compile(r'[A-Za-z0-9.\-]+_[A-Za-z0-9]+')


class Unanswered(ToolError):
    """Title Hub answered, but not with a titles list."""


def history_url(xuid):
    return TITLEHUB % xuid + 'titlehistory/' + DECORATION


def lookup_url(xuid):
    return TITLEHUB % xuid + 'titleid(%s)/' % RDR2_TITLE_ID + DECORATION


def ask(broker, url):
    reply = broker.exchange({'command': 'http', 'method': 'GET', 'url': url,
                             'headers': dict(HEADERS), 'body_base64': ''})
    if reply['status'] != 200:
        raise Unanswered('HTTP ' + str(reply['status']))
    try:
        payload = json.loads(base64.b64decode(reply['body_base64']))
    except ValueError:
        raise Unanswered('not JSON') from None
    if not isinstance(payload, dict) or not isinstance(payload.get('titles'), list):
        raise Unanswered('no titles list')
    return payload


def is_rdr2(raw):
    return isinstance(raw, dict) and str(raw.get('titleId', raw.get('title_id', ''))) == RDR2_TITLE_ID


def first(raw, *keys):
    for key in keys:
        if raw.get(key) not in (None, ''):
            return str(raw[key])
    return ''


def missing_ids(raw):
    """The ids a Title Hub entry for RDR2 lacks or gives wrong: 'scid', 'pfn'."""
    out = []
    scid = first(raw, 'scid', 'serviceConfigId', 'service_config_id')
    try:
        ok = str(uuid.UUID(scid)).lower() == RDR2_SCID
    except ValueError:
        ok = False
    if not ok:
        out.append('scid')
    if not PFN_RE.fullmatch(first(raw, 'pfn', 'packageFamilyName')):
        out.append('pfn')
    return out


def played(raw):
    history = raw.get('titleHistory') if isinstance(raw, dict) else None
    return isinstance(history, dict) and bool(history.get('lastTimePlayed'))


def rdr2_target_from(raw, xuid):
    """RDR2 target from its Title Hub entry (or {}), gaps filled from our known ids."""
    raw = raw if isinstance(raw, dict) else {}
    gaps = missing_ids(raw) if raw else ['scid', 'pfn']
    entry = {'name': first(raw, 'name') or RDR2_NAME, 'titleId': RDR2_TITLE_ID,
             'scid': RDR2_SCID if 'scid' in gaps else first(raw, 'scid', 'serviceConfigId', 'service_config_id'),
             'pfn': RDR2_PFN if 'pfn' in gaps else first(raw, 'pfn', 'packageFamilyName'),
             'raw_titlehub_entry': raw}
    target = require_rdr2(target_metadata(entry))
    target['xuid'] = xuid
    return target, gaps


def discover(broker, report=None):
    """[RDR2 game] with its target from Title Hub or, when the history hides it, our own ids."""
    report = {} if report is None else report
    xuid = broker.state['xuid']
    report.update(titles=0, pages=0, history='ok', inHistory=False, truncated=False, lookup=None,
                  filled=[], hidden='')
    entry = None
    url, seen, continuation = history_url(xuid), set(), None
    try:
        for _ in range(1000):
            query = {'maxItems': PAGE}
            if continuation:
                query['continuationToken'] = continuation
            payload = ask(broker, url + '?' + urlencode(query))
            report['pages'] += 1
            report['titles'] += len(payload['titles'])
            for raw in payload['titles']:
                if is_rdr2(raw):
                    if entry is None:
                        entry = raw
            continuation = (payload.get('pagingInfo') or {}).get('continuationToken') or payload.get('continuationToken')
            if not continuation:
                report['truncated'] = len(payload['titles']) >= PAGE
                break
            if continuation in seen:
                raise Unanswered('repeated continuation token')
            seen.add(continuation)
        else:
            raise Unanswered('pagination limit')
    except Unanswered as e:
        report['history'] = str(e)
    report['inHistory'] = entry is not None
    report['hidden'] = history_hidden(report)
    source = 'history'
    if entry is None or missing_ids(entry):
        try:
            found = next((t for t in ask(broker, lookup_url(xuid))['titles'] if is_rdr2(t)), None)
            gaps = missing_ids(found) if found is not None else None
            report['lookup'] = 'not listed' if found is None else ('without ' + '+'.join(gaps)) if gaps else 'ok'
            if found is not None and (entry is None or len(gaps) < len(missing_ids(entry))):
                entry, source = found, 'lookup'
                report['inHistory'] = report['inHistory'] or played(found)
        except Unanswered as e:
            report['lookup'] = str(e)
        except ToolError:
            report['lookup'] = 'failed'
    target, filled = rdr2_target_from(entry or {}, xuid)
    report['filled'] = filled
    if entry is None:
        source = 'known'
    return [{'id': RDR2_TITLE_ID, 'name': target['name'], 'ready': True, 'target': target, 'source': source,
             'inHistory': report['inHistory'], 'historyHidden': bool(report['hidden']) and not report['inHistory'],
             'devices': entry.get('devices') if isinstance(entry, dict) and isinstance(entry.get('devices'), list) else []}]


def history_hidden(report):
    if report.get('history') in ('HTTP 401', 'HTTP 403'):
        return 'refused'
    if report.get('history', 'ok') == 'ok' and not report.get('titles'):
        return 'empty'
    return ''


HIDDEN = {'empty': 'history looks hidden or empty (Xbox privacy settings can hide it)',
          'refused': 'history looks hidden (Title Hub refused it; Xbox privacy settings can hide it)'}


def summary(report, gamertag=''):
    if not report:
        return ''
    parts = ['account ' + gamertag if gamertag else '',
             'game history: %s titles in %s page(s)%s, RDR2 %s' % (
                 report.get('titles', 0), report.get('pages', 0),
                 '' if report.get('history', 'ok') == 'ok' else ' (%s)' % report['history'],
                 'listed' if report.get('inHistory') else 'not listed'),
             HIDDEN.get(report.get('hidden'), '') if not report.get('inHistory') else '',
             'history may be cut short' if report.get('truncated') and not report.get('inHistory') else '',
             'direct lookup: ' + str(report['lookup']) if report.get('lookup') else '',
             'RDR2 ids filled in: ' + '+'.join(report['filled']) if report.get('filled') else '']
    return '; '.join(p for p in parts if p)
