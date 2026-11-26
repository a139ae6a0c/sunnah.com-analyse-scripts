"""Execute one bundled research script with network access disabled."""
import os
from pathlib import Path
import runpy
import socket
import sys

import requests


def blocked(*args, **kwargs):
    raise RuntimeError('Network access is disabled for this reproduction. A source cache may be missing.')


if __name__ == '__main__':
    if sys.flags.optimize:
        raise RuntimeError('Run without -O: the original verifiers use assertions.')
    os.environ.pop('HADITH_API_KEY', None)
    requests.sessions.Session.request = blocked
    socket.socket.connect = blocked
    socket.socket.connect_ex = blocked
    socket.create_connection = blocked
    socket.getaddrinfo = blocked
    script = Path(sys.argv[1]).resolve()
    sys.argv = [str(script), *sys.argv[2:]]
    sys.path.insert(0, str(script.parent))
    runpy.run_path(str(script), run_name='__main__')
