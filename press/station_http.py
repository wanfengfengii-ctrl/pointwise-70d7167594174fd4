from contextlib import closing

from handover.close import close_handover
from handover.numbering import reconcile_edition
from issue.intake import receive_bundle
from issue.numbering_station import receive_grant
from paper.trial import record_trial
from press.commit import complete_impression
from press.lookup import get_impression
from press.station_db import initialize_station, open_station, station_write
from workshop_protocol import JsonHandler, Problem, WorkshopServer, label, run_local_service


class StationRequestHandler(JsonHandler):
    def do_GET(self):
        self.respond(self._get)

    def do_POST(self):
        self.respond(self._post)

    def _get(self):
        route = self.route()
        if len(route) != 2 or route[0] != 'impressions' or not route[1]:
            raise Problem('unknown_route', 404)
        with closing(open_station(self.server.database)) as db:
            result = get_impression(db, label(route[1]))
        if result is None:
            raise Problem('unknown_impression', 404)
        return result

    def _post(self):
        route = self.route()
        operations = {('impressions',): complete_impression,
                      ('handover',): close_handover,
                      ('internal', 'edition-closes'): reconcile_edition}
        trial = len(route) == 3 and route[0] == 'sheets' and route[1] and route[2] == 'trials'
        is_receipts = route == ('receipts',)
        operation = operations.get(route)
        if operation is None and not trial and not is_receipts:
            raise Problem('unknown_route', 404)
        value = self.request_json()
        with closing(open_station(self.server.database)) as db, station_write(db):
            if trial:
                return record_trial(db, route[1], value)
            if is_receipts:
                if isinstance(value, dict) and 'grant' in value:
                    return receive_grant(db, value)
                return receive_bundle(db, value)
            return operation(db, value)


def serve_station(database, *, port=0):
    initialize_station(database)
    return WorkshopServer(StationRequestHandler, database, port)


if __name__ == '__main__':
    run_local_service(serve_station, '版画工坊印台和交件服务')
