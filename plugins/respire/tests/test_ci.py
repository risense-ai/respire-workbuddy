#!/usr/bin/env python3
"""Portable, isolated hook tests. No real engine discovery or user data access."""
import importlib.util
import json
import os
import re
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from unittest import mock
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'hooks'))
SECRET = 'sk-' + 'q7xkwm2vbnr8tzc41p9e'


LAUNCHER = r'''
import json, os, pathlib, runpy, sys
sys.path.insert(0, str(pathlib.Path(os.environ['TEST_HOOK']).parent))
port = int(os.environ['TEST_PORT'])
def audit(event, args):
    if event == 'socket.connect':
        address = args[1]
        if address != ('127.0.0.1', port):
            raise RuntimeError('unexpected network destination')
    elif event in ('subprocess.Popen', 'os.system', 'os.posix_spawn', 'os.exec'):
        raise RuntimeError('unexpected process execution')
sys.addaudithook(audit)
sys.argv = [os.environ['TEST_HOOK'], os.environ['TEST_EVENT']]
runpy.run_path(sys.argv[0], run_name='__main__')
'''


def stop_denied(raw: str) -> bool:
    """WorkBuddy Stop 阻塞契约：hookSpecificOutput.permissionDecision == deny。"""
    doc = json.loads(raw)
    return doc.get('hookSpecificOutput', {}).get('permissionDecision') == 'deny'


class CredentialGuard(unittest.TestCase):
    def setUp(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        self.temp = tempfile.TemporaryDirectory(prefix='workbuddy-runtime-')
        self.addCleanup(self.temp.cleanup)
        self.case = Path(self.temp.name)
        self.requests = []
        self.mode = 'ok'
        self.signed_in = True
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def respond(self):
                body = self.rfile.read(int(self.headers.get('Content-Length', 0)))
                payload = json.loads(body) if body else None
                owner.requests.append((self.command, self.path, payload))
                status = 200
                if self.headers.get('Authorization') != 'Bearer fixture-bearer':
                    status, result = 401, {}
                elif self.path == '/v1/health':
                    result = {'status': 'ready', 'instance_id': 'fixture', 'capabilities': []}
                elif owner.mode == 'denied':
                    status, result = 403, {}
                elif self.path == '/v1/memories/recall':
                    result = {'hits': [{'score': 0.9, 'memory': {'id': 'cccccccccccccccc', 'title': 'spy'}}]}
                elif self.path == '/v1/host/account':
                    result = {'signed_in': owner.signed_in, 'account_id': 'account', 'transaction_state': 'none'}
                elif self.path == '/v1/status/light':
                    result = {'memory_count': 42}
                elif self.path == '/v1/host/transactions/login':
                    result = {'status': 'pending_confirmation'}
                    if owner.mode == 'browser':
                        result = {'status': 'pending_browser', 'authorize_url': 'https://dash.rsrs.rs/#/authorize?code=012345abcdef'}
                    elif owner.mode == 'evil_url':
                        result = {'status': 'pending_browser', 'authorize_url': 'https://example.org/authorize'}
                elif self.path == '/v1/host/transactions/logout':
                    if owner.mode != 'logout_not_confirmed':
                        owner.signed_in = False
                    result = {'status': 'completed'}
                else:
                    status, result = 404, {}
                output = b'not json' if owner.mode == 'malformed' else json.dumps(result).encode()
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(output)))
                self.end_headers()
                self.wfile.write(output)

            do_GET = do_POST = respond

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)
        runtime = self.case / 'root/runtime'
        runtime.mkdir(parents=True)
        (runtime / 'endpoint.json').write_text(json.dumps({'url': f'http://127.0.0.1:{self.server.server_port}', 'instance_id': 'fixture'}), encoding='utf-8')
        (runtime / 'token').write_text('fixture-bearer', encoding='utf-8')
        self.config = self.case / 'config.json'
        self.launcher = self.case / 'launcher.py'
        self.launcher.write_text(LAUNCHER, encoding='utf-8')
        self.log = self.case / 'hook.log'
        self.env = {k: v for k, v in os.environ.items() if k.upper() in {'PATH', 'SYSTEMROOT', 'WINDIR', 'PATHEXT', 'TEMP', 'TMP', 'COMSPEC'}}
        self.env.update(HOME=str(self.case), USERPROFILE=str(self.case), RSRS_DATA_DIR=str(runtime.parent),
                        RESPITE_CONFIG=str(self.config), RESPITE_LOG=str(self.log),
                        RESPITE_NUDGE_STATE=str(self.case / 'nudge'), RESPITE_TURN_STATE=str(self.case / 'turn-state'),
                        RESPITE_DATA=str(self.case), TEST_HOOK=str(ROOT / 'hooks/respire.py'),
                        TEST_PORT=str(self.server.server_port), PYTHONDONTWRITEBYTECODE='1', PYTHONUTF8='1')

    def close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def recorded(self):
        names = {'/v1/memories/recall': 'recall', '/v1/health': 'health'}
        return [[names.get(path, path), body] for method, path, body in self.requests]

    def call(self, prompt='', event='UserPromptSubmit', mode='ok', active=False, every=1,
             session='s1', extra_env=None, skip=None, generation=None,
             tool_name='Bash', tool_input=None):
        self.mode = mode
        self.config.write_text(json.dumps({'session_rules': True, 'store_nudge_every': every,
                                          'skip_prefixes': skip or []}), encoding='utf-8')
        env = dict(self.env, TEST_EVENT=event)
        env.update(extra_env or {})
        payload = {'prompt': prompt, 'hook_event_name': event, 'stop_hook_active': active,
                   'tool_name': tool_name, 'tool_input': tool_input}
        if session is not None:
            payload['session_id'] = session
        if generation is not None:
            payload['generation_id'] = generation
        result = subprocess.run([sys.executable, str(self.launcher)], input=json.dumps(payload), text=True,
                                encoding='utf-8', capture_output=True, env=env, cwd=self.case, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def auth(self, action):
        return subprocess.run([sys.executable, str(ROOT / 'hooks/connector_auth.py'), action],
                              capture_output=True, text=True, encoding='utf-8', env=self.env, timeout=10)

    def test_recall_uses_runtime_schema(self):
        self.assertIn('[0.90] spy', self.call('project decision'))
        self.assertEqual(self.requests[-1], ('POST', '/v1/memories/recall', {'query': 'project decision', 'top_k': 5}))

    def test_credential_has_zero_calls_and_no_disclosure(self):
        for prompt in ('credential ' + SECRET, '记：token=' + SECRET):
            self.assertIn('skipped', self.call(prompt))
            self.assertEqual(self.requests, [])
            self.assertNotIn(SECRET, self.log.read_text(encoding='utf-8'))

    def test_storage_prefix_is_pending_without_network(self):
        for prefix in ('记：', '存：', '记录：', '记住：', 'remember:', 'store:'):
            self.assertIn('nothing was written', self.call(prefix + 'a fact'))
        self.assertEqual(self.requests, [])

    def test_failures_surface_without_retry(self):
        for mode in ('denied', 'malformed'):
            before = len(self.requests)
            self.assertIn('Runtime unavailable', self.call('project decision', mode=mode))
            self.assertLessEqual(len(self.requests) - before, 2)
        self.assertIn('error', self.log.read_text(encoding='utf-8'))

    def test_session_reads_account_and_status(self):
        self.assertIn('memory layer', self.call(event='SessionStart'))
        self.assertEqual([path for method, path, body in self.requests], ['/v1/health', '/v1/host/account', '/v1/status/light'])

    def test_all_mutation_names_are_closed_and_non_write_tools_allow(self):
        hooks_cfg = json.loads((ROOT / 'hooks/hooks.json').read_text(encoding='utf-8'))
        matcher = re.compile(hooks_cfg['hooks']['PreToolUse'][0]['matcher'], re.I)
        for action in ('remember', 'update', 'attach', 'extract', 'forget', 'restore'):
            for prefix in ('', 'memory_', 'respire_', 'mcp__respire__memory_', 'mcp__memory__'):
                tool_name = prefix + action
                self.assertIsNotNone(matcher.search(tool_name), f'matcher missed {tool_name}')
                result = self.call(event='PreToolUse', tool_name=tool_name, tool_input={'parent_id': 'cccccccc'})
                self.assertTrue(stop_denied(result), tool_name)
        for unrelated in ('mcp__github__issues_update', 'mcp__files__extract', 'update_plan', 'mcp__other__update'):
            self.assertIsNone(matcher.search(unrelated), f'matcher should skip {unrelated}')
            self.assertEqual(self.call(event='PreToolUse', tool_name=unrelated, tool_input={}), '', unrelated)
        for tool in ('Bash', 'PowerShell', 'Read', 'execute_command', 'exec_command', 'terminal', 'mcp__terminal__run_command'):
            self.assertIsNone(matcher.search(tool), f'matcher should skip {tool}')
            self.assertEqual(self.call(event='PreToolUse', tool_name=tool, tool_input={'cmd': 'echo ok'}), '', tool)
        self.assertEqual(self.requests, [])
        self.assertEqual(self.call(event='PreToolUse', tool_name='memory_show', tool_input={'id': 'cccccccc'}), '')
        for name in (None, '', '   ', 42):
            self.assertEqual(self.call(event='PreToolUse', tool_name=name), '', repr(name))
        from respire_runtime import RuntimeClient, RuntimeError
        with self.assertRaises(RuntimeError) as refusal:
            RuntimeClient(env=self.env).write({'content': 'no write scope'})
        self.assertEqual(refusal.exception.code, 'scope_unavailable')
        self.assertFalse(any(method == 'POST' for method, path, body in self.requests))

    def test_auth_contract_and_current_runtime_blocker(self):
        result = self.auth('--version')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout, r'respire-runtime-auth \d+\.\d+\.\d+')
        self.assertEqual(self.requests, [])
        result = self.auth('status')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout, r'User\s+PASS')
        self.requests.clear()
        result = self.auth('auth')
        self.assertEqual(result.returncode, 1)
        self.assertIn('cannot provide device authorization', result.stderr)
        self.assertEqual(self.requests[-1], ('POST', '/v1/host/transactions/login', {'mode': 'browser_oauth'}))
        self.assertEqual(sum(method == 'POST' for method, path, body in self.requests), 1)

    def test_browser_url_output_and_untrusted_url(self):
        self.mode = 'browser'
        result = self.auth('auth')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('https://dash.rsrs.rs/#/authorize?code=', result.stdout)
        self.assertNotIn('User PASS', result.stdout)
        self.mode = 'evil_url'
        result = self.auth('auth')
        self.assertEqual(result.returncode, 1)
        self.assertNotIn('example.org', result.stdout)

    def test_logout_and_auth_errors_do_not_claim_connection(self):
        self.mode = 'denied'
        result = self.auth('logout')
        self.assertEqual(result.returncode, 1)
        self.assertNotIn('PASS', result.stdout)
        self.mode = 'logout_not_confirmed'
        result = self.auth('logout')
        self.assertEqual(result.returncode, 1)
        self.assertNotIn('signed out', result.stdout)
        self.mode = 'ok'
        result = self.auth('logout')
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.auth('status')
        self.assertEqual(result.returncode, 1)
        self.assertNotIn('User PASS', result.stdout)

    def test_installer_packages_mcp_and_reinstalls_with_backups(self):
        import contextlib
        import io
        spec = importlib.util.spec_from_file_location('connector_installer', ROOT.parents[1] / 'connector/install_local.py')
        installer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(installer)
        target = self.case / 'workbuddy'
        self.assertTrue(target.resolve().is_relative_to(self.case.resolve()))
        with mock.patch.object(installer, 'WB', str(target)), mock.patch.dict(os.environ, self.env, clear=True), contextlib.redirect_stdout(io.StringIO()):
            installer.install()
            installer.install()
        cache = target / 'plugins/cache' / installer.MARKET / installer.NAME / installer.VER
        manifest = json.loads((cache / '.codebuddy-plugin/plugin.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['keywords'], ['skills', 'mcp'])
        self.assertEqual(manifest['mcpServers'], './mcp.json')
        mcp = json.loads((cache / 'mcp.json').read_text(encoding='utf-8'))
        self.assertEqual(mcp['mcpServers']['respire']['type'], 'streamableHttp')
        self.assertNotIn('preAuth', mcp)
        for package in (cache, target / 'connectors-marketplace/connectors' / installer.NAME,
                        target / 'plugins/marketplaces/workbuddy-connector-plugins-official/connectors' / installer.NAME):
            self.assertEqual(json.loads((package / 'mcp.json').read_text(encoding='utf-8')), mcp)
            self.assertFalse((package / 'cli.json').exists())
            self.assertFalse((package / 'ai.workbuddy/cli.json').exists())
            self.assertFalse((package / 'ai.workbuddy/mcp.json').exists())
        self.assertEqual(mcp['mcpServers']['respire']['url'], 'http://127.0.0.1:15169/mcp')
        self.assertEqual((cache / 'hooks/respire_runtime.py').read_bytes(), (ROOT / 'hooks/respire_runtime.py').read_bytes())
        self.assertTrue(list((target / '.bak-install').glob('connector-*/*.json')))
        installed = subprocess.run([sys.executable, str(cache / 'hooks/connector_auth.py'), 'status'],
                                   capture_output=True, text=True, env=self.env, timeout=10)
        self.assertEqual(installed.returncode, 0, installed.stderr)
        self.assertIn('User PASS', installed.stdout)
        self.signed_in = False
        with mock.patch.object(installer, 'WB', str(self.case / 'denied-install')), mock.patch.dict(os.environ, self.env, clear=True), contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
            installer.install()
        self.assertFalse((self.case / 'denied-install').exists())

    def test_stop_deny_and_reentry_zero_calls(self):
        out = self.call(event='Stop')
        self.assertTrue(stop_denied(out), out)
        self.assertIn('GET /v1/prompt', json.loads(out)['reason'])
        before, count = self.recorded(), (self.case / 'nudge').read_text(encoding="utf-8")
        self.assertEqual(self.call(event='Stop', active=True), '')
        self.assertEqual(self.recorded(), before)
        self.assertEqual((self.case / 'nudge').read_text(encoding="utf-8"), count)

    def test_stop_every_third_request_and_disabled_zero_calls(self):
        for number in range(1, 7):
            self.call(f'ordinary input {number}')          # 每轮都是新请求：重新武装收尾预算
            raw = self.call(event='Stop', every=3)
            if number in (3, 6):
                self.assertTrue(stop_denied(raw), raw)
            else:
                self.assertEqual(raw, '')
        self.assertFalse(any(method == 'POST' and path == '/v1/memories' for method, path, _ in self.requests))
        before = self.recorded()
        self.assertEqual(self.call(event='Stop', every=0), '')
        self.assertEqual(self.recorded(), before)
        self.assertEqual((self.case / 'nudge').read_text(encoding="utf-8"), '6')

    def test_stop_never_queries_engine(self):
        for mode in ('ok', 'denied', 'malformed'):
            self.call(f'request before stop {mode}')
            before = list(self.requests)
            self.assertTrue(stop_denied(self.call(event='Stop', mode=mode)))
            self.assertEqual(self.requests, before)

    def test_latch_is_per_session_and_permanent_until_new_prompt(self):
        self.call('session A first request', session='A')
        self.assertEqual(json.loads(self.call(event='Stop', session='A'))['hookSpecificOutput']['permissionDecision'], 'deny')
        self.call('session B unrelated request', session='B')
        self.assertEqual(json.loads(self.call(event='Stop', session='B'))['hookSpecificOutput']['permissionDecision'], 'deny')
        self.assertEqual(self.call(event='Stop', session='A'), '')  # A 的锁不被 B 消耗
        self.call('session A second request', session='A')
        self.assertEqual(json.loads(self.call(event='Stop', session='A'))['hookSpecificOutput']['permissionDecision'], 'deny')






    def test_stop_after_hook_store_does_not_query_engine(self):
        # R3 终案：磁盘凭证免催已取消——store 成功后 Stop 仍催（deny），且零引擎查询
        self.call('store: durable fixture fact')
        before = self.recorded()
        self.assertTrue(stop_denied(self.call(event='Stop')))   # 不凭旧回执免催
        self.assertEqual(self.recorded(), before)               # 零引擎查询

    def test_turn_receipt_suppression_is_request_scoped(self):
        # R3 终案：磁盘凭证免催已取消——Stop 不凭任何旧记录免催；同请求二次 Stop 由 latch 放行
        self.call('store: durable fixture fact')
        self.assertTrue(stop_denied(self.call(event='Stop')))      # store 后仍催
        self.assertEqual(self.call(event='Stop'), '')              # 同请求二次 Stop：latch 放行
        self.call('another ordinary input without storing')        # 新请求：重新武装
        self.assertTrue(stop_denied(self.call(event='Stop')))

    def test_stop_once_per_request_latch(self):
        # WB-05：宿主未带 stop_hook_active 时，同一请求也至多催一次；新请求重新武装
        self.call('ordinary input')
        self.assertTrue(stop_denied(self.call(event='Stop')))
        before = self.recorded()
        self.assertEqual(self.call(event='Stop'), '')
        self.assertEqual(self.recorded(), before)
        self.call('fresh request after wrap-up')
        self.assertTrue(stop_denied(self.call(event='Stop')))

    def test_receipt_suppression_is_session_scoped(self):
        # 会话隔离（R3 终案后由 latch 保证）：A 会话的写回执/催存不影响 B 会话的收尾锁
        self.call('store: durable fixture fact', session='a')
        self.assertTrue(stop_denied(self.call(event='Stop', session='b')))

    def test_generation_scoped_once_per_gen(self):
        # R5：gen-scoped 锁文件——同 gen 的 Stop 只 claim 一次；新 gen 各自独立
        g1 = 'gen-aaa-111'
        self.call('real question one', generation=g1)
        self.assertEqual(json.loads(self.call(event='Stop', generation=g1))
                         ['hookSpecificOutput']['permissionDecision'], 'deny')
        # 同 gen 重投（顺序直接）→ Stop 放行（同 gen 锁已存在）
        self.call('real question one', generation=g1)
        self.assertEqual(self.call(event='Stop', generation=g1), '')
        # 新 gen 同文本：正常新一轮（新锁文件）
        g2 = 'gen-bbb-222'
        self.call('real question one', generation=g2)
        self.assertEqual(json.loads(self.call(event='Stop', generation=g2))
                         ['hookSpecificOutput']['permissionDecision'], 'deny')

    def test_stale_generation_after_new_deny_does_not_re_deny(self):
        # R5 复审反例①：g1 请求/收尾 → g2 请求 → g2 Stop 已 deny → 迟到 g1 prompt → g2 Stop 放行
        g1, g2 = 'gen-old-1', 'gen-new-2'
        self.call('first question', generation=g1)
        self.call(event='Stop', generation=g1)  # g1 deny（gen-scoped 锁 latch_g1）
        self.call('second question', generation=g2)
        self.assertEqual(json.loads(self.call(event='Stop', generation=g2))
                         ['hookSpecificOutput']['permissionDecision'], 'deny')  # g2 deny
        self.call('first question', generation=g1)  # 迟到 g1 重投：不影响 g2 的锁
        self.assertEqual(self.call(event='Stop', generation=g2), '')  # g2 Stop 放行

    def test_stale_old_gen_stop_does_not_consume_new_gen_budget(self):
        # R5 复审补充：迟到旧 gen 的 Stop 不消耗新 gen 的预算（各用各的锁文件）
        g1, g2 = 'gen-o', 'gen-n'
        self.call('q1', generation=g1)
        self.call(event='Stop', generation=g1)  # g1 deny
        self.call('q2', generation=g2)
        self.call(event='Stop', generation=g1)  # 迟到 g1 Stop：用自己的锁（已存在→放行）
        self.assertEqual(json.loads(self.call(event='Stop', generation=g2))
                         ['hookSpecificOutput']['permissionDecision'], 'deny')  # g2 仍可催

    def test_no_generation_field_keeps_compatible_behavior(self):
        # 无 generation_id（旧宿主/旧版本）：每次非内部 UserPromptSubmit 重新武装（既有行为）
        self.call('legacy question one')
        self.assertEqual(json.loads(self.call(event='Stop'))
                         ['hookSpecificOutput']['permissionDecision'], 'deny')
        self.assertEqual(self.call(event='Stop'), '')     # latch：同请求一次
        self.call('legacy question one')                  # 重发（无身份）：按新请求处理
        self.assertEqual(json.loads(self.call(event='Stop'))
                         ['hookSpecificOutput']['permissionDecision'], 'deny')

    def test_internal_prefix_prompt_does_not_rearm_latch(self):
        # 复审 R2#1 点名序列：真实请求→Stop deny→同会话内部 Recap（配置 skip_prefixes）→Stop
        # ——必须不再 deny（宿主未带 stop_hook_active 正是收尾锁要兜底的场景）。
        # 内部事件不 mark：不记请求代、不删锁、不发引擎调用。
        self.call('real request that will be nudged')
        self.assertTrue(stop_denied(self.call(event='Stop')))
        before = self.recorded()
        internal = 'Host internal recap: summarizing the session for the host task'
        self.assertEqual(self.call(internal, skip=['Host internal recap']), '')
        self.assertEqual(self.recorded(), before)          # 内部提示零引擎调用
        self.assertEqual(self.call(event='Stop'), '')      # 收尾锁未被内部 Recap 重新武装
        # 重放同一真实请求文本（宿主无请求身份可去重）：保守按新请求处理——重新武装
        # （重放本就视为新投递，锁只在无新真实请求时保持，不额外伤害）
        self.call('real request that will be nudged')
        self.assertTrue(stop_denied(self.call(event='Stop')))




class TurnStateFiles(unittest.TestCase):
    """会话状态互相隔离，历史文件清理与写守卫输出失败均可直接验证。"""

    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location(
            'respire_hook_under_test', ROOT / 'hooks' / 'respire.py')
        cls.hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.hook)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='workbuddy-state-')
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)
        patcher = mock.patch.dict(os.environ, {'RESPITE_TURN_STATE': str(self.dir)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_state_files_are_one_per_session_and_no_shared_map(self):
        self.hook.mark_prompt('a')
        self.hook.mark_prompt('b')
        names = sorted(p.name for p in self.dir.glob('st_*.json'))
        self.assertEqual(len(names), 2)
        self.assertIn('st_' + self.hook._sid_key('a') + '.json', names)
        self.assertIn('st_' + self.hook._sid_key('b') + '.json', names)
        self.assertFalse((self.dir / 'turn_map.json').exists())   # 共享 map 已删除

    def test_barrier_interleave_b_cannot_roll_back_a(self):
        now = time.time()
        self.hook._state_update('a', {'prompt_ts': now - 50.0})
        self.assertEqual(self.hook._state_load('b'), {})
        self.hook._state_update('a', {'prompt_ts': now + 50.0})
        self.hook._state_update('b', {'prompt_ts': now + 50.0})
        self.assertEqual(self.hook._state_load('a')['prompt_ts'], now + 50.0)

    def test_concurrent_session_updates_never_lost(self):
        sessions = ['session-%02d' % i for i in range(8)]

        def churn(name):
            for _ in range(25):
                self.hook.mark_prompt(name)

        threads = [threading.Thread(target=churn, args=(n,)) for n in sessions]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        for name in sessions:
            trace = self.dir / ('st_' + self.hook._sid_key(name) + '.json')
            self.assertTrue(trace.exists(), name)                  # 诊断轨迹仍在
            self.assertGreater(self.hook._state_load(name)['prompt_ts'], 0, name)    # 决策恒不受轨迹影响


    def test_prune_removes_old_state_and_preserves_latches(self):
        now = time.time()
        for index, name in enumerate(('st_old.json', 'st_old.gen', 'st_a.json', 'st_b.json')):
            path = self.dir / name
            path.write_text('{}', encoding='utf-8')
            os.utime(path, (index + 1, index + 1))
        for name, mtime in (('.latch_old', now - 200000), ('.latch_fresh_1', now - 60),
                            ('.latch_fresh_2', now - 30), ('.latch_fresh_3', now - 10)):
            path = self.dir / name
            path.write_text('{}', encoding='utf-8')
            os.utime(path, (mtime, mtime))
        unrelated = self.dir / 'config.json'
        unrelated.write_text('{}', encoding='utf-8')
        self.hook._state_prune(keep=2)
        self.assertEqual({p.name for p in self.dir.iterdir()},
                         {'st_a.json', 'st_b.json', '.latch_old', '.latch_fresh_1', '.latch_fresh_2', '.latch_fresh_3', 'config.json'})
        self.assertTrue(self.hook.latch_claim('active', 'generation'))
        self.hook._state_prune(keep=2)
        self.assertFalse(self.hook.latch_claim('active', 'generation'))

    def test_pretool_deny_output_failure_exits_blocked(self):
        import io
        for operation in ('write', 'flush'):
            with self.subTest(operation=operation):
                stdout = mock.Mock(spec=['write', 'flush'])
                getattr(stdout, operation).side_effect = OSError('broken stdout')
                with mock.patch.object(sys, 'argv', ['respire.py', 'PreToolUse']), \
                     mock.patch.object(sys, 'stdin', io.StringIO('{"tool_name":"memory_remember"}')), \
                     mock.patch.object(sys, 'stdout', stdout), \
                     self.assertRaises(SystemExit) as blocked:
                    self.hook.main()
                self.assertEqual(blocked.exception.code, 2)


class VersionConsistency(unittest.TestCase):
    def test_marketplace_manifest_and_hook_match(self):
        repo = ROOT.parents[1]
        market = json.loads((repo / '.codebuddy-plugin/marketplace.json').read_text(encoding="utf-8"))
        entry = next(item for item in market['plugins'] if item['name'] == 'respire')
        manifest = json.loads((ROOT / '.codebuddy-plugin/plugin.json').read_text(encoding="utf-8"))
        hook_version = re.search(r'^VERSION = "([^"]+)"', (ROOT / 'hooks/respire.py').read_text(encoding="utf-8"), re.M).group(1)
        self.assertEqual(entry['version'], manifest['version'])
        self.assertEqual(hook_version, manifest['version'])

    def test_validator_rejects_each_version_mismatch(self):
        repo = ROOT.parents[1]
        for component in ('marketplace', 'manifest', 'hook'):
            with self.subTest(component=component), tempfile.TemporaryDirectory(prefix='workbuddy-version-') as directory:
                fixture = Path(directory)
                shutil.copytree(ROOT, fixture / 'plugins/respire', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
                shutil.copytree(repo / '.codebuddy-plugin', fixture / '.codebuddy-plugin')
                for name in ('README.md', 'CHANGELOG.md', 'LICENSE', 'install.sh'):
                    shutil.copy2(repo / name, fixture / name)
                if component == 'hook':
                    path = fixture / 'plugins/respire/hooks/respire.py'
                    path.write_text(re.sub(r'^VERSION = "[^"]+"', 'VERSION = "999.0.0"', path.read_text(encoding="utf-8"), count=1, flags=re.M), encoding="utf-8")
                else:
                    path = fixture / ('.codebuddy-plugin/marketplace.json' if component == 'marketplace'
                                      else 'plugins/respire/.codebuddy-plugin/plugin.json')
                    doc = json.loads(path.read_text(encoding="utf-8"))
                    if component == 'marketplace':
                        next(item for item in doc['plugins'] if item['name'] == 'respire')['version'] = '999.0.0'
                    else:
                        doc['version'] = '999.0.0'
                    path.write_text(json.dumps(doc), encoding="utf-8")
                env = {k:v for k,v in os.environ.items() if k.upper() in {'PATH','SYSTEMROOT','WINDIR','PATHEXT','TEMP','TMP','COMSPEC'}}
                env.update(HOME=str(fixture / 'home'), USERPROFILE=str(fixture / 'home'))
                result = subprocess.run([sys.executable, str(fixture / 'plugins/respire/scripts/validate_plugin.py')],
                                        text=True, encoding='utf-8', capture_output=True, env=env, timeout=30)
                self.assertEqual(result.returncode, 1)
                self.assertIn('version', (result.stdout + result.stderr).lower())

    def test_empty_delete_verifies_scope_without_body(self):
        sys.path.insert(0, str(ROOT / 'plugins/respire/hooks'))
        try:
            import respire_runtime
            sent = []
            client = respire_runtime.RuntimeClient(url='http://127.0.0.1:15169', token='t')
            h = {'status': 'ready', 'store_ready': True, 'workspace_mode': 'normal', 'account_id': 'a1', 'instance_id': 'i1', 'generation': 1, 'capabilities': []}
            client.health_info = h
            client.health = lambda: h
            client._send = lambda url, path, method='GET', body=None, timeout=1000, owner_token=None, proof=None: (h if path == '/v1/health' else sent.append((method, path, body)) or None)
            client.request('DELETE', '/v1/memories/00000000-0000-0000-0000-000000000001')
            self.assertEqual(sent, [('DELETE', '/v1/memories/00000000-0000-0000-0000-000000000001', None)])
        finally:
            sys.path.pop(0)

    def test_422_and_503_problem_details_and_m18_rules(self):
        import http.server, threading
        sys.path.insert(0, str(ROOT / 'plugins/respire/hooks'))
        try:
            import respire_runtime
            from respire import RULES
            for phrase in ('candidate_review_required', 'exact_revision', 'index_pending', '【Cause】', '【Action】', '【Result】', 'query-log/mark'):
                self.assertIn(phrase, RULES)

            class Handler(http.server.BaseHTTPRequestHandler):
                def do_POST(self):
                    self.rfile.read(int(self.headers.get('Content-Length', 0)))
                    self.send_response(422)
                    self.send_header('Content-Type', 'application/problem+json')
                    self.end_headers()
                    self.wfile.write(b'{"code":"candidate_review_required","detail":"review candidates"}')
                def log_message(self, *args):
                    pass

            srv = http.server.HTTPServer(('127.0.0.1', 0), Handler)
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                c = respire_runtime.RuntimeClient(url=f'http://127.0.0.1:{srv.server_address[1]}', token='t')
                with self.assertRaises(respire_runtime.RuntimeError) as ctx:
                    c._send(c.target, '/v1/memories', 'POST', {'content': 'x'})
                self.assertEqual(ctx.exception.code, 'candidate_review_required')
                self.assertEqual(ctx.exception.status, 422)
            finally:
                srv.shutdown()
                srv.server_close()
        finally:
            sys.path.pop(0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
