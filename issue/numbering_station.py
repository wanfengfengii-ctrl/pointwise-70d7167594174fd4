import json

from handover.numbering import is_void
from issue.numbering import decode_grant
from workshop_protocol import Problem, fields, json_text


def receive_grant(db, value):
    value = fields(value, ('grant',))
    edition, number = decode_grant(value['grant'])
    row = db.execute('SELECT 1 FROM receipts WHERE edition = ?', (edition,)).fetchone()
    if row is None:
        raise Problem('unknown_receipt', 404)
    if is_void(db, edition, number):
        raise Problem('number_void', 409)
    row = db.execute('SELECT grant FROM received_grants WHERE edition = ? AND number = ?',
                     (edition, number)).fetchone()
    if row is not None:
        stored = json.loads(row['grant'])
        if stored != value['grant']:
            raise Problem('grant_conflict', 409)
        return {'edition': edition, 'number': number}
    db.execute('INSERT INTO received_grants (edition, number, grant) VALUES (?, ?, ?)',
               (edition, number, json_text(value['grant'])))
    return {'edition': edition, 'number': number}
