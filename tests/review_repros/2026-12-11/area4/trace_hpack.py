import io, logging, sys
from franklinwh_cloud.cli_output import configure_logging
# (a) --trace tou / client: which loggers get DEBUG?
configure_logging(verbosity=0, trace_modules=["tou", "client"])
import franklinwh_cloud.mixins.tou as t, franklinwh_cloud.client as cl
print("tou logger:", t.logger.name, "debug enabled:", t.logger.isEnabledFor(logging.DEBUG))
print("client logger:", cl.logger.name, "debug enabled:", cl.logger.isEnabledFor(logging.DEBUG))
print("set instead:", [n for n in logging.root.manager.loggerDict if n.startswith("franklinwh.")])
# (b) -vvv: root DEBUG -> h2/hpack loggers; drive an h2 client connection in memory (no socket)
buf = io.StringIO()
configure_logging(verbosity=3)
logging.getLogger().handlers[:] = [logging.StreamHandler(buf)]
import h2.connection, h2.config
conn = h2.connection.H2Connection(h2.config.H2Configuration(client_side=True))
conn.initiate_connection()
conn.send_headers(1, [(":method", "GET"), (":path", "/x"), (":scheme", "https"), (":authority", "x.invalid"), ("logintoken", "FAKETOKEN-abcdef")], end_stream=True)
hits = [l for l in buf.getvalue().splitlines() if "FAKETOKEN-abcdef" in l]
print("-vvv lines carrying the token:", len(hits)); print(hits[0][:200] if hits else "")
