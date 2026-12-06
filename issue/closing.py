import json

from issue.numbering import get_edition_limit, list_granted_numbers
from issue.station_client import StationUnavailable, call_station
from workshop_protocol import Problem, fields, json_text, label, write_transaction


class PendingResponse(Problem):
    def __init__(self, payload):
        super().__init__('pending_close', 202)
        self.payload = payload


def initialize_closes(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS edition_closes (
            request TEXT PRIMARY KEY NOT NULL,
            edition TEXT NOT NULL UNIQUE,
            through INTEGER NOT NULL CHECK (through > 0),
            status TEXT NOT NULL,
            formal TEXT
        )
    ''')


def _pending_body(row):
    return {'request': row['request'], 'edition': row['edition'],
            'through': row['through'], 'status': 'pending'}


def _formal_from_reconciliation(row, entries):
    return {'request': row['request'], 'edition': row['edition'],
            'through': row['through'], 'status': 'closed', 'entries': entries}


def _attempt_reconciliation(db, row):
    granted = list_granted_numbers(db, row['edition'], row['through'])
    if not granted:
        entries = [{'number': number, 'status': 'void'}
                   for number in range(1, row['through'] + 1)]
        formal = _formal_from_reconciliation(row, entries)
        with write_transaction(db):
            db.execute('UPDATE edition_closes SET status = ?, formal = ? WHERE request = ?',
                       ('closed', json_text(formal), row['request']))
        return formal
    result = call_station('/internal/edition-closes', {
        'edition': row['edition'], 'through': row['through'], 'granted': granted})
    formal = _formal_from_reconciliation(row, result['entries'])
    with write_transaction(db):
        db.execute('UPDATE edition_closes SET status = ?, formal = ? WHERE request = ?',
                   ('closed', json_text(formal), row['request']))
    return formal


def submit_close(db, value):
    value = fields(value, ('request', 'edition', 'through'))
    request = label(value['request'])
    edition = label(value['edition'])
    through = value['through']
    if type(through) is not int or isinstance(through, bool) or through <= 0:
        raise Problem('invalid_close_through')
    with write_transaction(db):
        limit = get_edition_limit(db, edition)
        if limit is None:
            raise Problem('edition_not_numbered', 409)
        if through > limit:
            raise Problem('close_through_out_of_range', 400)
        row = db.execute('SELECT * FROM edition_closes WHERE request = ?',
                         (request,)).fetchone()
        if row is not None:
            if row['edition'] != edition or row['through'] != through:
                raise Problem('close_request_conflict', 409)
            if row['status'] == 'closed':
                return json.loads(row['formal'])
        else:
            other = db.execute('SELECT 1 FROM edition_closes WHERE edition = ?',
                               (edition,)).fetchone()
            if other is not None:
                raise Problem('edition_close_exists', 409)
            db.execute('''
                INSERT INTO edition_closes (request, edition, through, status)
                VALUES (?, ?, ?, 'pending')
            ''', (request, edition, through))
            row = db.execute('SELECT * FROM edition_closes WHERE request = ?',
                             (request,)).fetchone()
    try:
        return _attempt_reconciliation(db, row)
    except StationUnavailable:
        refreshed = db.execute('SELECT * FROM edition_closes WHERE request = ?',
                               (request,)).fetchone()
        raise PendingResponse(_pending_body(refreshed))


def get_close(db, request):
    label(request)
    row = db.execute('SELECT * FROM edition_closes WHERE request = ?', (request,)).fetchone()
    if row is None:
        raise Problem('unknown_close', 404)
    if row['status'] == 'closed':
        return json.loads(row['formal'])
    raise PendingResponse(_pending_body(row))
