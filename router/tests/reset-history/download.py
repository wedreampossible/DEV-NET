"""Run a bounded HTTP download and a real nlbwmon-style counter reset in a test network."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import time

CHUNK = b'devnet test data' * 4096
CHUNKS = 64
SERVER = '198.51.100.2'
PORT = 8090


def serve(work):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header('Content-Length', str(CHUNKS * len(CHUNK)))
            self.end_headers()
            for _ in range(CHUNKS):
                self.wfile.write(CHUNK)
                self.wfile.flush()
                time.sleep(0.63)

        def log_message(self, *args):
            pass

    with HTTPServer((SERVER, PORT), Handler) as server:
        (work / 'ready').touch()
        server.handle_request()


def attributes(data):
    result = {}
    pos = 0
    while pos + 4 <= len(data):
        length, kind = struct.unpack_from('=HH', data, pos)
        assert 4 <= length <= len(data) - pos
        result[kind & 0x3fff] = data[pos + 4:pos + length]
        pos += (length + 3) & ~3
    return result


def conntrack(reset=False):
    # NFNL_SUBSYS_CTNETLINK, IPCTNL_MSG_CT_GET (1) or CT_GET_CTRZERO (3).
    # This must only run inside network.sh's isolated forwarding namespace.
    kind = 256 + (3 if reset else 1)
    with socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, 12) as sock:
        sock.settimeout(3)
        sock.bind((0, 0))
        sock.send(struct.pack('=IHHIIBBH', 20, kind, 0x301, 17, 0, socket.AF_INET, 0, 0))
        rows = []
        while True:
            message = sock.recv(65535)
            pos = 0
            while pos < len(message):
                length, event, _, seq, _ = struct.unpack_from('=IHHII', message, pos)
                assert seq == 17 and 16 <= length <= len(message) - pos
                if event == 3:  # NLMSG_DONE
                    return rows
                if event == 2:
                    raise RuntimeError('Netlink error', struct.unpack_from('=i', message, pos + 16))
                fields = attributes(message[pos + 20:pos + length])
                pos += (length + 3) & ~3
                original = attributes(fields[1])
                proto = attributes(original[2])
                if proto[1] == bytes([socket.IPPROTO_TCP]) and int.from_bytes(proto[3], 'big') == PORT:
                    rows.append({
                        'id': int.from_bytes(fields[12], 'big'),
                        'rx': int.from_bytes(attributes(fields[10])[2], 'big'),
                        'tx': int.from_bytes(attributes(fields[9])[2], 'big'),
                        'sport': int.from_bytes(proto[2], 'big'),
                        'closed': attributes(attributes(fields[4])[1])[1][0] in (7, 8),
                    })


def nft(*args):
    return json.loads(subprocess.check_output(['nft', '-jn', 'list', *args]))


def test(work, client_pid):
    if os.readlink('/proc/self/ns/net') == os.environ['DEVNET_TEST_PARENT_NETNS']:
        raise RuntimeError('Run the test through run.py in a private network namespace')
    deadline = time.monotonic() + 8
    while not (work / 'ready').exists():
        if time.monotonic() >= deadline:
            raise RuntimeError('Local HTTP server did not start')
        time.sleep(0.05)

    start = time.monotonic()
    command = ['nsenter', '-t', client_pid, '-n', 'curl', '-fsS', '--noproxy', '*', '--max-time', '55',
               '-o', work / 'payload', f'http://{SERVER}:{PORT}/download']
    samples = []
    drained = None
    with subprocess.Popen(command) as client:
        while client.poll() is None or time.monotonic() - start < 44:
            elapsed = time.monotonic() - start
            if drained is None and elapsed >= 30:
                drained, = conntrack(reset=True)
                assert client.poll() is None and 0 < drained['rx'] < CHUNKS * len(CHUNK)
            samples.append({'t': int(elapsed), 'nft': nft('table', 'ip', 'devnet_history'), 'raw': conntrack()})
            time.sleep(1)
        assert client.wait() == 0
    assert (work / 'payload').read_bytes() == CHUNK * CHUNKS
    final, = conntrack()
    assert final['id'] == drained['id'] and final['sport'] == drained['sport']
    total = {k: drained[k] + final[k] for k in ('rx', 'tx')}
    independent = {k: nft('counter', 'ip', 'lab', name)['nftables'][1]['counter']['bytes']
                   for k, name in [('rx', 'down'), ('tx', 'up')]}
    assert total == independent, (total, independent)
    (work / 'evidence.json').write_text(json.dumps({
        'payload': len(CHUNK) * CHUNKS, 'reset': drained, 'final': final, 'kernel': total, 'samples': samples,
    }))
    print('PASS 4 MiB payload; before-reset plus final kernel counters match independent forwarding counters.', total)


if __name__ == '__main__':
    if sys.argv[1] == 'serve':
        serve(Path(sys.argv[2]))
    else:
        test(Path(sys.argv[2]), sys.argv[3])
