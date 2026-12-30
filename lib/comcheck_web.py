# -*- coding: ascii -*-
# comcheck_web.py
# Reads projects and PDF reports from COMcheck Web (PNNL) for PlaceComcheck.
#
# Read only toward COMcheck: it lists projects, reads one, and asks for its
# report. It never saves a project, so "final submission" stays on the website.
#
# The access token is the shared RJA one, in a file beside the released
# extension, or one kept per Windows user, encrypted by Windows. Both are
# outside this folder. It shall never be written in code, printed, or put in an error
# message: this repository is public.
#
# IronPython 2.7 / pyRevit, and plain CPython for the tests. No Revit imports.

import json
import os
import re
import sys

BASE_URL = 'https://comcheck.energycode.pnl.gov/checkweb-api/COM'
TIMEOUT_S = 60
LIST_TIMEOUT_S = 15    # the dialog waits on the list, so it gives up sooner

# Report section keys as the service names them, in the website's order.
SECTIONS = [
    ('envelope', 'Envelope'),
    ('intlighting', 'Interior Lighting'),
    ('extlighting', 'Exterior Lighting'),
    ('mechanical', 'Mechanical'),
]

# RJA shares one COMcheck account, and a new token stops the one in use.
TOKEN_HELP = ('See Colin Nolan about the RJA token. Do not generate a new one on '
              'COMcheck Web: that stops the tool for everyone else.')


class ComcheckError(Exception):
    """A failure in one plain sentence, ready to show the engineer."""


class TokenError(ComcheckError):
    """No token saved, or COMcheck refused it."""


# ---------------------------------------------------------------------------
# Token: a file only this Windows login can open
# ---------------------------------------------------------------------------
# Encrypted by Windows (DPAPI) through .NET. Credential Manager would need raw
# Windows calls through ctypes, and Revit 2027 crashed with heap corruption 3
# seconds after those ran (2026-12-30). Do not bring ctypes back here.

def token_path():
    return os.path.join(os.environ['APPDATA'], 'RJA', 'comcheck_token.dat')


def _dpapi(data, protect):
    """Bytes encrypted or decrypted for the current Windows user."""
    import clr
    import System
    for name in ('System.Security',                               # to 2024
                 'System.Security.Cryptography.ProtectedData'):   # 2025 on
        try:
            clr.AddReference(name)
        except Exception:
            pass    # not in this .NET version; the import below decides
    from System.Security.Cryptography import (DataProtectionScope,
                                              ProtectedData)
    run = ProtectedData.Protect if protect else ProtectedData.Unprotect
    done = run(System.Array[System.Byte](bytearray(data)), None,
               DataProtectionScope.CurrentUser)
    return bytes(bytearray(done))


def shared_token_path():
    """The RJA token for everyone (Colin, 2026-12-30: only RJA staff can open
    that folder). It sits beside the .extension folder, never in it, so it
    cannot be committed to this public repository."""
    lib = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(os.path.dirname(os.path.dirname(lib)),
                        'comcheck_token.txt')


def has_shared_token():
    return os.path.isfile(shared_token_path())


def read_token(crypt=None):
    """The shared RJA token, else the one saved for this Windows user, or None
    when there is neither. Shared first, so a new token reaches everyone."""
    if has_shared_token():
        try:
            with open(shared_token_path(), 'rb') as f:
                raw = f.read().replace(b'\xef\xbb\xbf', b'')     # Notepad mark
            return clean_token(raw.decode('ascii'))
        except Exception:
            raise TokenError('The shared COMcheck token file could not be '
                             'read. ' + TOKEN_HELP)
    path = token_path()
    if not os.path.isfile(path):
        return None
    try:
        with open(path, 'rb') as f:
            raw = (crypt or _dpapi)(f.read(), False)
        return clean_token(raw.decode('ascii'))
    except Exception:
        raise TokenError('The saved COMcheck token could not be opened. Enter '
                         'it again. ' + TOKEN_HELP)


def save_token(token, crypt=None):
    """Save the token for this Windows user, replacing any older one."""
    token = clean_token(token)
    path = token_path()
    try:
        locked = (crypt or _dpapi)(token.encode('ascii'), True)
        if not os.path.isdir(os.path.dirname(path)):
            os.makedirs(os.path.dirname(path))
        with open(path, 'wb') as f:
            f.write(locked)
    except Exception:
        raise ComcheckError('The COMcheck token could not be saved on this '
                            'PC.')


def clean_token(token):
    """The token without stray spaces. Raises when it cannot be a token."""
    token = (token or '').strip()
    if not re.match(r'^[A-Za-z0-9._\-]{20,200}$', token):
        raise TokenError('That does not look like a COMcheck token. '
                         + TOKEN_HELP)
    return token


# ---------------------------------------------------------------------------
# Web requests
# ---------------------------------------------------------------------------

def _timeout(url):
    return LIST_TIMEOUT_S if url.endswith('/projects') else TIMEOUT_S


def _send_dotnet(method, url, headers, body):
    """(status, bytes) through .NET, which uses the Windows proxy settings."""
    import clr
    import System
    # Revit 2025 and later (.NET 8 on) splits System.Net into these.
    for name in ('System', 'System.Net.Primitives', 'System.Net.Requests',
                 'System.Net.ServicePoint', 'System.Net.WebHeaderCollection'):
        try:
            clr.AddReference(name)
        except Exception:
            pass    # not in this .NET version; the import below decides
    from System.IO import MemoryStream
    from System.Net import (CredentialCache, SecurityProtocolType,
                            ServicePointManager, WebException, WebRequest)
    # The setting is shared by every add-in in Revit. 0 means Windows picks the
    # TLS version, so it is left alone; an older fixed list gets 1.2 added.
    if int(ServicePointManager.SecurityProtocol) != 0:
        ServicePointManager.SecurityProtocol = (
            ServicePointManager.SecurityProtocol | SecurityProtocolType.Tls12)

    req = WebRequest.Create(url)
    req.Method = method
    req.Timeout = _timeout(url) * 1000
    req.AllowAutoRedirect = False   # never carry the token to another host
    if req.Proxy is not None:
        req.Proxy.Credentials = CredentialCache.DefaultCredentials
    for name, value in headers.items():
        if name == 'Accept':
            req.Accept = value
        elif name == 'Content-Type':
            req.ContentType = value
        elif name == 'User-Agent':
            req.UserAgent = value
        else:
            req.Headers.Add(name, value)
    try:
        if body is not None:
            data = System.Array[System.Byte](bytearray(body))
            req.ContentLength = data.Length
            stream = req.GetRequestStream()
            try:
                stream.Write(data, 0, data.Length)
            finally:
                stream.Close()
        resp = req.GetResponse()
    except WebException as ex:
        if ex.Response is None:
            raise IOError('no response')
        resp = ex.Response
    try:
        memory = MemoryStream()
        resp.GetResponseStream().CopyTo(memory)
        return int(resp.StatusCode), bytes(bytearray(memory.ToArray()))
    finally:
        resp.Close()


def _send_cpython(method, url, headers, body):
    import urllib.error
    import urllib.request

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None

    req = urllib.request.Request(url, data=body, headers=headers,
                                 method=method)
    try:
        resp = urllib.request.build_opener(NoRedirect).open(
            req, timeout=_timeout(url))
    except urllib.error.HTTPError as ex:
        return ex.code, ex.read()
    with resp:
        return resp.status, resp.read()


def _send(method, url, headers, body=None):
    if sys.platform == 'cli':
        return _send_dotnet(method, url, headers, body)
    return _send_cpython(method, url, headers, body)


def _call(method, path, token, body=None, send=None):
    """The decoded JSON reply, or a ComcheckError saying what went wrong."""
    # COMcheck answers 403 to a request that names no program, and .NET sends
    # no name on its own (2026-12-30).
    headers = {'x-api-key': token, 'Accept': 'application/json',
               'User-Agent': 'comcheck-pdf-placer'}
    data = None
    if body is not None:
        headers['Content-Type'] = 'application/json'
        # ensure_ascii=False: with it on, IronPython fails on text like 5 deg
        # signs and accents, or changes it.
        data = json.dumps(body, ensure_ascii=False).encode('utf-8')
    try:
        status, raw = (send or _send)(method, BASE_URL + path, headers, data)
    except Exception:
        # The cause is dropped on purpose: it can carry the request headers.
        raise ComcheckError('COMcheck Web could not be reached. Check the '
                            'internet connection, then try again.')
    # A bad token and a project you cannot open both answer 403; only the
    # project list tells them apart.
    if status == 401 or (status == 403 and path == '/projects'):
        raise TokenError('COMcheck refused the token. It was mistyped, '
                         'replaced or deleted. ' + TOKEN_HELP)
    if status == 403:
        raise ComcheckError('COMcheck would not open that project. It was '
                            'deleted, or this account has no access to it.')
    if status == 429:
        raise ComcheckError('COMcheck Web is limiting requests right now. '
                            'Wait a minute, then try again.')
    if status != 200:
        raise ComcheckError('COMcheck Web answered with error %d. Try again, '
                            'or download the PDF from the website.' % status)
    try:
        reply = json.loads(raw.decode('utf-8'))
    except ValueError:
        reply = None
    if not isinstance(reply, dict):
        raise ComcheckError('COMcheck Web sent a reply that could not be read.')
    return reply


# ---------------------------------------------------------------------------
# Projects and reports
# ---------------------------------------------------------------------------

def list_projects(token, send=None):
    """[{id, name, updated, status, code}], last updated first."""
    rows = _call('GET', '/projects', token, send=send).get('data')
    if not isinstance(rows, list):
        raise ComcheckError('COMcheck Web sent a project list that could not '
                            'be read.')
    out = []
    for row in rows:
        if not isinstance(row, dict) or row.get('_id') is None:
            continue
        out.append({
            'id': row['_id'],
            'name': (row.get('name') or '').strip() or '(no name)',
            'updated': (row.get('lastUpdated') or '')[:10],
            'status': (row.get('status') or '').replace(
                'PROJECT_STATUS_', '').capitalize(),
            'code': (row.get('energyCode') or '').replace('CEZ_', ''),
        })
    out.sort(key=lambda p: p['updated'], reverse=True)
    return out


def project_label(project):
    """One list line: '00001 Sample Cafe  |  2024-11-18  |  Submitted  |  12'.
    The last is COMcheck's project number, since names repeat."""
    parts = [project['name'], project['updated'], project['status'],
             str(project['id'])]
    return '  |  '.join(p for p in parts if p)


def filter_projects(projects, text):
    """Projects whose name holds every word typed, in the order given."""
    words = (text or '').lower().split()
    return [p for p in projects
            if all(w in p['name'].lower() for w in words)]


def get_report(token, project_id, sections, send=None):
    """Make the report for the ticked sections.

    Returns {'pdf': bytes, 'file_name': text, 'warnings': [text]}.
    """
    known = [key for key, _label in SECTIONS]
    if not [key for key in sections if key in known]:
        raise ComcheckError('Tick at least one report section.')

    building = _call('GET', '/project/%d' % int(project_id), token,
                     send=send).get('data')
    if not isinstance(building, dict):
        raise ComcheckError('COMcheck Web sent a project that could not be '
                            'read.')
    changed = []
    building = repair_project(building, changed=changed)
    # The website always checks and prints projects as UA; PNNL's own client
    # does the same.
    if isinstance(building.get('control'), dict):
        building['control']['complianceMode'] = 'UA'

    body = dict((key, key in sections) for key in known)
    body['building'] = building
    body['useBackstopCompliance'] = False
    reply = _call('POST', '/report', token, body, send=send)
    url = reply.get('url') or ''
    if not url.startswith('https://'):
        raise ComcheckError('COMcheck Web did not make the report. Open the '
                            'project on the website and check it for errors.')
    return {'pdf': _download(url, send),
            'file_name': safe_file_name(reply.get('fileName')),
            'warnings': _warnings(building, sections, changed)}


def _field_rules():
    if not _RULES:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            'comcheck_fields.json')
        with open(path, 'rb') as f:
            _RULES.update(json.loads(f.read().decode('utf-8'))['models'])
    return _RULES


_RULES = {}

# Projects last saved before this section existed hold it as blank.
_BLANK_RENEWABLE = {
    'renewableException': 'RENEWABLE_ONSITE_EXCEPTION_NONE',
    'numberOfFloors': 1, 'largestThreeFloorArea': 0, 'requiredCapacity': 0,
    'proposedCapacity': 0, 'roofAreaForRenewable': 0,
    'requiredOffsiteRenewableEnergy': 0, 'proposedOffsiteRenewableEnergy': 0,
    'renewableSystem': [], 'offsiteRenewableProcurement': []}


def _as_number(value):
    """'100' as 100.0. Anything else is left for COMcheck to judge."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return value


def repair_project(data, model='ComBuilding', changed=None):
    """A saved project in the form the report service accepts.

    COMcheck returns yes / no fields as 0 and 1, some numbers as text, and
    some required fields blank, then refuses all three. Only the form changes:
    0 / 1 becomes no / yes, '100' becomes 100, and a blank takes the default
    the website itself uses. No entered value is altered. A blank filled in,
    or a filled field the table does not know, is named in `changed`. The table is built by _build_comcheck_fields.py.
    """
    if changed is None:
        changed = []
    if isinstance(data, list):
        return [repair_project(item, model, changed) for item in data]
    rule = _field_rules().get(model)
    if rule is None or not isinstance(data, dict):
        return data
    out = {}
    for field, value in data.items():
        if 'known' in rule and field not in rule['known']:
            if value not in (None, '', 0, [], {}):
                changed.append('%s left out' % field)
            continue
        if value is None:
            if model == 'ComBuilding' and field == 'renewable':
                value = dict(_BLANK_RENEWABLE)
            elif field in rule['default']:
                value = rule['default'][field]
                changed.append('%s was blank, sent as %s' % (field, value))
            elif field in rule['drop']:
                continue
        elif field in rule['yes_no'] and value in (0, 1):
            value = bool(value)
        elif field in rule['number'] and not isinstance(value, (int, float)):
            value = _as_number(value)
        elif field in rule['child']:
            value = repair_project(value, rule['child'][field], changed)
        out[field] = value
    return out


def _download(url, send=None):
    """The PDF bytes. The link is on another host, so no token is sent."""
    try:
        status, raw = (send or _send)('GET', url, {}, None)
    except Exception:
        status, raw = 0, b''
    if status != 200 or not raw.startswith(b'%PDF'):
        raise ComcheckError('The report was made but the PDF did not '
                            'download. Try again.')
    return raw


def _warnings(building, sections, changed=()):
    """What the engineer shall check on the report before it is issued."""
    out = []
    if changed:
        out.append('Check the report against COMcheck Web. These project '
                   'fields were not sent as saved: '
                   + '; '.join(sorted(set(changed))) + '.')
    # 90.1 envelope results come from a simulation run on the website.
    code = str((building.get('control') or {}).get('code') or '')
    if ('envelope' in sections and '90_1' in code
            and building.get('envelope')
            and building.get('performanceRating') is None):
        out.append('The envelope may print as TBD. Run the envelope '
                   'simulation on COMcheck Web, then pull the report again.')
    return out


# ---------------------------------------------------------------------------
# File name
# ---------------------------------------------------------------------------

def safe_file_name(name):
    """A plain .pdf file name with no folder in it, whatever was sent."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', ' ', name or '')
    name = re.sub(r'\s+', ' ', name).strip(' .')
    if name.lower().endswith('.pdf'):
        name = name[:-4].strip(' .')
    return (name[:120].strip(' .') or 'COMcheck') + '.pdf'
