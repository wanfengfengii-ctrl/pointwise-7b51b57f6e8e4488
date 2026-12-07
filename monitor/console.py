from contextlib import closing
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path

from monitor.intake import receive_package
from monitor.playback import listen_window
from monitor.receipts import ReceiptStore
from production.console import JsonHandler, connect_database, run_main


class MonitorHandler(JsonHandler):
    post_routes = {'/receive': receive_package, '/listen': listen_window}


def build_monitor_server(db_path: str | Path, port: int = 0) -> ThreadingHTTPServer:
    with closing(connect_database(db_path)) as db, db:
        ReceiptStore(db).setup()
    return ThreadingHTTPServer(('127.0.0.1', port), partial(MonitorHandler, db_path=db_path))


def main() -> None:
    run_main(build_monitor_server, '柳桥社区电台独立返听端')


if __name__ == '__main__':
    main()
