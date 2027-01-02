# -*- coding: utf-8 -*-
"""模拟 Case Intel 的一侧,联调和测试用(见 联动协议.md)。

手工试:python tests/fake_case_intel.py 归档位置 材料1 [材料2 …]
会打开分类工具的界面,把收到的进度打印出来。
"""
import json
import os
import secrets
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeCaseIntel:
    def __init__(self, inputs, out_dir, people=(), review='doubt', job_id='job-1', **more):
        self.ticket, self.back = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        self.job = dict({'schema': 'fac-handoff/1', 'job_id': job_id, 'case_id': 12, 'case_name': '编造案', 'inputs': [str(x) for x in inputs],
                         'out_dir': str(out_dir), 'return_ticket': self.back, 'people': list(people), 'review': review}, **more)
        self.got, self.reply, self.code = [], {'ok': True, 'cancel': False}, 200
        me = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _out(self, code, d):
                b = json.dumps(d, ensure_ascii=False).encode('utf-8')
                self.send_response(code)
                self.send_header('Content-Length', str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                if self.path != '/api/file-classifier/handoff' or not me.ticket or self.headers.get('X-CI-Ticket') != me.ticket or self.headers.get('Origin'):
                    return self._out(401, {})
                me.ticket = ''
                self._out(200, me.job)

            def do_POST(self):
                b = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                if self.headers.get('X-CI-Ticket') != me.back:
                    return self._out(401, {})
                me.got.append(b)
                self._out(me.code, me.reply)
        self.srv = ThreadingHTTPServer(('127.0.0.1', 0), H)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def states(self):
        out = []
        for g in self.got:
            if not out or out[-1] != g['state']:
                out.append(g['state'])
        return out

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


if __name__ == '__main__':
    ci = FakeCaseIntel([os.path.abspath(x) for x in sys.argv[2:]], os.path.abspath(sys.argv[1]))
    env = dict(os.environ, CI_PORT=str(ci.port), CI_TICKET=ci.ticket)
    top = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    p = subprocess.Popen([sys.executable, os.path.join(top, '文件自动分类工具.py'), '--handoff'], env=env)
    n = 0
    while p.poll() is None or n < len(ci.got):
        for g in ci.got[n:]:
            n += 1
            print(g['state'], g['seq'], g['percent'], g['text'], g.get('summary') or '', flush=True)
        time.sleep(0.2)
