from handover.eligibility import require_eligible_impression
from handover.inspection import inspect_impression
from handover.lookup import get_closed_handover
from handover.numbering import (
    bind_numbered_handover, find_binding_for_sheet, require_numbered_handover,
)
from workshop_protocol import Problem, fields, json_text, label


def initialize_handovers(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS handovers (
            request TEXT PRIMARY KEY NOT NULL,
            sheet TEXT NOT NULL REFERENCES sheets(sheet),
            impression TEXT NOT NULL REFERENCES impressions(request),
            snapshot TEXT NOT NULL
        )
    ''')


def edition_known_numbered(db, edition):
    row = db.execute(
        'SELECT 1 FROM received_grants WHERE edition = ? LIMIT 1', (edition,)).fetchone()
    if row is not None:
        return True
    return db.execute(
        'SELECT 1 FROM void_numbers WHERE edition = ? LIMIT 1', (edition,)).fetchone() is not None


def close_handover(db, value):
    value = fields(value, ('request', 'sheet'), ('number',))
    request = label(value['request'])
    sheet = label(value['sheet'])
    number = value.get('number')
    if number is not None and (type(number) is not int or isinstance(number, bool)
                               or number <= 0):
        raise Problem('invalid_handover_number')
    previous = get_closed_handover(db, request)
    if previous is not None:
        if previous['sheet'] != sheet or previous.get('number') != number:
            raise Problem('handover_request_conflict', 409)
        return previous

    impression = require_eligible_impression(db, sheet)
    inspection = inspect_impression(impression)
    edition = impression['edition']
    if number is None:
        if edition_known_numbered(db, edition):
            raise Problem('number_required', 409)
    else:
        if find_binding_for_sheet(db, sheet) is not None:
            raise Problem('sheet_already_bound', 409)
        require_numbered_handover(db, edition, number)
    snapshot = {'request': request, **inspection.as_json()}
    if number is not None:
        snapshot['number'] = number
    db.execute('INSERT INTO handovers (request, sheet, impression, snapshot) VALUES (?, ?, ?, ?)',
               (request, sheet, inspection.impression, json_text(snapshot)))
    if number is not None:
        bind_numbered_handover(db, edition, number, sheet, request)
    return snapshot
