import sqlite3
from contextlib import closing

from art.proof import get_or_record_proof, initialize_proofs
from art.revisions import initialize_revisions, register_revision
from issue.approval import initialize_editions, release_edition
from issue.closing import PendingResponse, get_close, initialize_closes, submit_close
from issue.numbering import initialize_grants, issue_grant
from workshop_protocol import (
    JsonHandler, Problem, WorkshopServer, json_text, open_database, run_local_service,
    write_transaction,
)


class SourceRequestHandler(JsonHandler):
    def do_GET(self):
        self.respond(self._get)

    def do_POST(self):
        self.respond(self._post)

    def respond(self, operation):
        try:
            result = operation()
        except PendingResponse as error:
            status, result = error.status, error.payload
        except Problem as error:
            status, result = error.status, {'error': error.code}
        except sqlite3.Error:
            status, result = 500, {'error': 'storage_failure'}
        else:
            status = 200
        data = json_text(result).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _get(self):
        route = self.route()
        if len(route) == 2 and route[0] == 'proofs' and route[1]:
            with closing(open_database(self.server.database)) as db, write_transaction(db):
                return get_or_record_proof(db, route[1])
        if len(route) == 2 and route[0] == 'edition-closes' and route[1]:
            with closing(open_database(self.server.database)) as db:
                return get_close(db, route[1])
        raise Problem('unknown_route', 404)

    def _post(self):
        route = self.route()
        if route == ('edition-closes',):
            with closing(open_database(self.server.database)) as db:
                return submit_close(db, self.request_json())
        operations = {('revisions',): register_revision, ('editions',): release_edition,
                      ('number-grants',): issue_grant}
        operation = operations.get(route)
        if operation is None:
            raise Problem('unknown_route', 404)
        value = self.request_json()
        with closing(open_database(self.server.database)) as db, write_transaction(db):
            return operation(db, value)


def serve_source(database, *, port=0):
    with closing(open_database(database)) as db, write_transaction(db):
        initialize_revisions(db)
        initialize_proofs(db)
        initialize_editions(db)
        initialize_grants(db)
        initialize_closes(db)
    return WorkshopServer(SourceRequestHandler, database, port)


if __name__ == '__main__':
    run_local_service(serve_source, '版画工坊发行服务')
