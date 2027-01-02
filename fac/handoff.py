# -*- coding: utf-8 -*-
"""Case Intel 打开本软件、交来材料(fac-handoff/1,约定见仓库里的《联动协议.md》)。

这里只管登记位置、取任务、报进度,不碰界面。只连 127.0.0.1;口令不写文件、不进日志。
"""
import datetime
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request

from . import VERSION, keep
from .util import long_path

APP = 'file-auto-classifier'
SCHEMA = 'fac-handoff/1'
JOB_FILE = '联动任务.json'
BEAT = 2.0                       # 平时隔几秒报一次
_ID = re.compile(r'[A-Za-z0-9_-]{1,64}')
_COUNTS = ('files', 'skipped', 'people', 'unclassified', 'doubts', 'no_password', 'failed', 'over_limit')


class LinkError(Exception):
    """取不到任务,原因直接给用户看。"""


# ---------- 登记位置 ----------

def where_file():
    base = os.environ.get('LOCALAPPDATA') if os.name == 'nt' else None
    return os.path.join(base or os.path.join(os.path.expanduser('~'), '.local', 'share'), 'FileAutoClassifier', 'where.json')


def register(exe=None):
    """每次打开都记下自己在哪,Case Intel 就能找到。只有打包好的软件才登记;记不成不影响使用。"""
    if exe is None:
        if not getattr(sys, 'frozen', False):
            return False
        exe = sys.executable
    path = where_file()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        _write(path, {'app': APP, 'version': VERSION, 'handoff': 1, 'command': [os.path.abspath(exe)],
                      'updated_at': _now()})
        return True
    except OSError:
        return False


def _now():
    return datetime.datetime.now().isoformat(timespec='seconds')


def _write(path, d):
    tmp = f'{path}.{os.getpid()}.tmp'
    with open(long_path(tmp), 'w', encoding='utf-8') as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(long_path(tmp), long_path(path))


# ---------- 任务 ----------

def _inside(p, d):
    p, d = (os.path.normcase(os.path.realpath(x)) for x in (p, d))
    return p == d or p.startswith(d.rstrip(os.sep) + os.sep)


def check_job(d):
    """任务内容对不对 → 整理好的 dict;不对就说明白哪里不对。"""
    if not isinstance(d, dict) or d.get('schema') != SCHEMA:
        raise LinkError('Case Intel 传来的任务格式不认识,可能要把两个软件都换成新版。')
    jid, back, out = d.get('job_id'), d.get('return_ticket'), d.get('out_dir')
    if not (isinstance(jid, str) and _ID.fullmatch(jid) and isinstance(back, str) and back):
        raise LinkError('Case Intel 传来的任务不完整(没有任务编号或口令)。')
    ins = d.get('inputs')
    if not isinstance(ins, list) or not ins or not all(isinstance(x, str) and os.path.isabs(x) for x in ins):
        raise LinkError('Case Intel 没有说明要整理哪些材料。')
    if not isinstance(out, str) or not os.path.isabs(out):
        raise LinkError('Case Intel 没有说明整理好的放在哪里。')
    ins = list(dict.fromkeys(os.path.normpath(x) for x in ins))
    out = os.path.normpath(out)
    lost = [x for x in ins if not os.path.exists(long_path(x))]
    if lost:
        raise LinkError('找不到这些材料,可能挪动过,或者移动硬盘没插:\n' + '\n'.join(lost[:10]))
    for x in ins:
        if os.path.isdir(long_path(x)) and (_inside(out, x) or _inside(x, out)) or _inside(x, out):
            raise LinkError(f'整理好的不能和材料放在同一个文件夹里,请在 Case Intel 里另选归档位置:\n材料:{x}\n归档位置:{out}')
    people = []
    for p in d.get('people') if isinstance(d.get('people'), list) else []:
        if isinstance(p, dict) and isinstance(p.get('name'), str) and p['name'].strip():
            one = [p['name'], p.get('id_card'), *(p.get('aliases') if isinstance(p.get('aliases'), list) else [])]
            people.append([re.sub(r'[\s,，;；、#]+', '', x) for x in one if isinstance(x, str) and x.strip()])
    return {'job_id': jid, 'case_id': d.get('case_id'), 'case_name': str(d.get('case_name') or '')[:200], 'inputs': ins, 'out_dir': out,
            'return_ticket': back, 'people': [p for p in people if p and p[0]],
            'review': d.get('review') if d.get('review') in ('doubt', 'all', 'none') else 'doubt'}


def read_state(out_dir):
    try:
        with open(long_path(os.path.join(out_dir, keep.DIR, JOB_FILE)), encoding='utf-8') as f:
            d = json.load(f)
        return d if isinstance(d, dict) and d.get('schema') == SCHEMA else {}
    except (OSError, ValueError):
        return {}


def counts(summary):
    """归档结果 → 报给 Case Intel 的几个数。"""
    st = summary.get('stats') or {}
    from .pipeline import SPECIAL_FOLDERS
    return {'files': summary.get('files', 0), 'skipped': summary.get('reimport_skipped', 0),
            'people': sum(1 for k in st if k not in SPECIAL_FOLDERS), 'unclassified': st.get('未分类', 0),
            'doubts': len(summary.get('doubts') or []), 'no_password': summary.get('skipped_pw', 0),
            'failed': summary.get('failed', 0) + len(summary.get('orphans') or []), 'over_limit': len(summary.get('over_limit') or [])}


class Link:
    """和 Case Intel 的一次联动。take() 取到任务后 start() 开始在后台报进度。"""

    def __init__(self, port, ticket, beat=BEAT):
        if not re.fullmatch(r'\d{1,5}', str(port or '')) or not 0 < int(port) < 65536 or not ticket:
            raise LinkError('请从 Case Intel 里点「用文件分类软件整理」来打开。')
        self._base = f'http://127.0.0.1:{int(port)}/api/file-classifier/'
        self._ticket = ticket
        self._beat = beat
        self._open = urllib.request.build_opener(urllib.request.ProxyHandler({})).open        # 绕开系统代理
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._sending = threading.Lock()
        self._thread = None
        self._stop = False
        self.cut_off = False             # 口令不认了:Case Intel 重开过,或换了任务
        self.importing = False           # Case Intel 正在读数据包,先别重写
        self.on_cancel = None            # Case Intel 让停下来时调用(在后台线程里)
        self._asked = False
        self.job = None
        self.now = {'state': 'running', 'phase': '', 'percent': 0, 'text': '', 'need': '', 'seq': 0, 'summary': None}

    @classmethod
    def from_env(cls):
        """口令读完就从环境变量里拿掉,不传给清洗流水的子进程。"""
        return cls(os.environ.pop('CI_PORT', ''), os.environ.pop('CI_TICKET', ''))

    def _call(self, path, ticket, body=None, timeout=10):
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode('utf-8')
        req = urllib.request.Request(self._base + path, data=data, method='GET' if body is None else 'POST',
                                     headers={'X-CI-Ticket': ticket, 'Content-Type': 'application/json; charset=utf-8'})
        with self._open(req, timeout=timeout) as r:
            return json.loads(r.read(20 * 1024 * 1024) or b'{}')

    def take(self):
        t, self._ticket = self._ticket, ''
        try:
            d = self._call('handoff', t, timeout=30)
        except urllib.error.HTTPError as e:
            raise LinkError({401: '这次打开已经过期,请回到 Case Intel 再点一次。',
                             423: 'Case Intel 的案件库锁着,请先解锁再点一次。',
                             404: '这个版本的 Case Intel 还不支持,请换新版。'}.get(e.code, f'Case Intel 没有给出任务(代码 {e.code}),请再点一次。')) from None
        except (OSError, ValueError):
            raise LinkError('连不上 Case Intel,请确认它还开着,再点一次。') from None
        try:
            self.job = check_job(d)
        except LinkError as e:
            back = d.get('return_ticket') if isinstance(d, dict) else None
            if isinstance(back, str) and back:        # 让 Case Intel 那边也看到原因
                self.job = {'job_id': d.get('job_id'), 'case_id': d.get('case_id'), 'return_ticket': back}
                self.now.update(state='failed', text=str(e))
                self._send(timeout=3)
                self.job = None
            raise
        return self.job

    # ---------- 报进度 ----------

    def start(self):
        old = read_state(self.job['out_dir'])
        if old.get('job_id') == self.job['job_id'] and isinstance(old.get('seq'), int):
            self.now['seq'] = old['seq']          # 接着做:从上次的编号往下加,不会被当成已经导过
        self._save()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def say(self, state=None, **kw):
        """记下最新状态;状态、等用户处理这两样一变就马上报,进度数字按平时的间隔报。"""
        with self._lock:
            old = self.now['state'], self.now['need'], self.now['seq']
            if state:
                self.now['state'] = state
                if state != 'need_user':
                    self.now['need'] = ''
            self.now.update(kw)
            new = self.now['state'], self.now['need'], self.now['seq']
            if new != old and self.now['state'] != 'need_user':
                self._save()                     # 先记下来再报出去:Case Intel 看到做完时,文件里一定也是做完
        if new != old:
            self._wake.set()

    def progress(self, phase, percent, text=''):
        with self._lock:
            self.now.update(phase=phase, text=text, percent=max(self.now['percent'], min(99, int(percent))))

    def begin(self):
        """(又)开始做一遍。"""
        self._asked = False
        self.say('running', phase='', percent=0, text='', summary=None)

    def finish(self, summary):
        self.say('done', seq=self.now['seq'] + 1, percent=100, phase='', text='整理好了', summary=summary)

    def close(self):
        """窗口关了。"""
        if self._stop:
            return
        self._stop = True
        self._wake.set()
        if not self.cut_off and self.job:
            if self.now['state'] in ('running', 'need_user'):      # 还没做完就关了
                self.now['state'] = 'cancelled'
                self._save()
            self.now['state'] = 'closed'
            self._send(timeout=2)

    def _body(self):
        with self._lock:
            d = dict(self.now)
        d.update(schema=SCHEMA, job_id=self.job['job_id'], case_id=self.job['case_id'], version=VERSION)
        if d['summary'] is None:
            del d['summary']
        return d

    def _send(self, timeout=10):
        with self._sending:
            try:
                r = self._call('status', self.job['return_ticket'], self._body(), timeout)
            except urllib.error.HTTPError as e:
                if e.code in (401, 404, 409):        # 手上的活照常做完,结果记在联动任务.json
                    self.cut_off = True
                return
            except (OSError, ValueError):
                self.importing = False
                return                               # 没连上:下次再报
        self.importing = isinstance(r, dict) and r.get('importing') is True
        if isinstance(r, dict) and r.get('cancel') is True and not self._asked and self.now['state'] in ('running', 'need_user'):
            self._asked = True
            if self.on_cancel:
                self.on_cancel()

    def _loop(self):
        while not self._stop and not self.cut_off:
            self._wake.clear()
            self._send()
            self._wake.wait(self._beat)

    def _save(self):
        """断了以后接着做用:归档库的「软件记录」里留一份,Case Intel 再打开时看得到做没做完。"""
        d = {'schema': SCHEMA, 'job_id': self.job['job_id'], 'case_id': self.job['case_id'], 'state': self.now['state'],
             'seq': self.now['seq'], 'version': VERSION, 'updated_at': _now(), 'summary': self.now['summary']}
        try:
            _write(os.path.join(keep.folder(self.job['out_dir']), JOB_FILE), d)
        except OSError:
            pass
