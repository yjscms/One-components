"""Exercise the shared installer's network tuning with simulated Docker and sysctl."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


MOCK = r'''#!/usr/bin/env python3
import hashlib, json, os, pathlib, sys
p = pathlib.Path(os.environ['FIXTURE'])
name = pathlib.Path(sys.argv[0]).name
args = sys.argv[1:]
if name == 'curl':
    url, path = args[3], pathlib.Path(args[5])
    assert '/shared-vps-preview.6/' in url
    data = b'test image'
    path.write_bytes((hashlib.sha256(data).hexdigest()+'  image\n').encode() if url.endswith('.sha256') else data)
elif name == 'modprobe':
    assert args == ['tcp_bbr']
    sys.exit('NO_BBR' in os.environ)
elif name == 'sysctl':
    f = p/'values.json'
    values = json.loads(f.read_text()) if f.exists() else {
        'net.core.default_qdisc':'fq_codel',
        'net.core.rmem_max':'212992', 'net.core.wmem_max':'67108864',
        'net.ipv4.tcp_congestion_control':'cubic',
        'net.ipv4.tcp_rmem':'4096 131072 6291456', 'net.ipv4.tcp_wmem':'4096 16384 4194304',
        'net.ipv4.tcp_mtu_probing':'0', 'net.ipv4.tcp_slow_start_after_idle':'1',
    }
    if args[0] == '-w':
        key, value = args[1].split('=',1)
        values[key] = value
        f.write_text(json.dumps(values))
    elif args[1] == 'net.ipv4.tcp_available_congestion_control':
        print('reno cubic' if 'NO_BBR' in os.environ else 'reno cubic bbr')
    else:
        print(values[args[1]])
elif name == 'docker':
    if args[0] == 'info':
        print('linux/x86_64')
    elif args[:2] == ['context','inspect']:
        print('unix:///var/run/docker.sock')
    elif args[0] == 'run':
        assert args[1:4] == ['--rm','--network','none']
        key, value = args[5].split('=',1)
        if key == os.environ.get('REJECT_SYSCTL'):
            sys.exit(1)
        print(value)
    elif args[:1] == ['compose'] and 'up' in args:
        (p/'compose.yaml').write_text(sys.stdin.read())
    elif args[:1] == ['compose'] and 'ps' in args:
        assert sys.stdin.read() == (p/'compose.yaml').read_text()
        print('fixture-container')
    elif args[0] == 'exec':
        key = args[3].removeprefix('/proc/sys/').replace('/','.')
        print(json.loads((p/'values.json').read_text())[key])
    elif args[:2] not in (['image','tag'], ['compose','version']) and args[0] != 'load':
        sys.exit(f'unexpected Docker call: {args}')
'''


class SharedNetworkTuning(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.p = Path(self.temp.name)
        bin_dir = self.p / 'bin'
        bin_dir.mkdir()
        for name in ('curl', 'docker', 'modprobe', 'sysctl'):
            stub = bin_dir / name
            stub.write_text(MOCK)
            stub.chmod(0o700)
        source = (Path(__file__).resolve().parents[1] / 'install-shared-vps.sh').read_text()
        source = source.replace('$EUID != 0 || $endpoint', '$endpoint')
        for path in ('/proc/meminfo', '/etc/sysctl.d', '/etc/modules-load.d'):
            source = source.replace(path, str(self.p / Path(path).name))
        self.script = self.p / 'install.sh'
        self.script.write_text(source)
        (self.p / 'meminfo').write_text('MemTotal: 1048576 kB\n')
        self.env = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}", FIXTURE=str(self.p))
        self.env.pop('DOCKER_HOST', None)
        self.env.pop('DOCKER_CONTEXT', None)

    def invoke(self, *args, **env):
        return subprocess.run(
            ['bash', str(self.script), *args], env=dict(self.env, **env),
            capture_output=True, text=True, timeout=10,
        )

    def test_bbr_and_buffer_limits(self):
        result = self.invoke('-cf', 'cf.example.com', '-zl', 'direct.example.com', '--upstream', 'https://origin.example.com')
        self.assertEqual(result.returncode, 0, result.stderr)
        compose = (self.p / 'compose.yaml').read_text()
        self.assertIn('net.ipv4.tcp_congestion_control: "bbr"', compose)
        self.assertIn('net.ipv4.tcp_rmem: "4096 131072 33554432"', compose)
        self.assertNotIn('net.core.wmem_max', compose)
        sysctls = (self.p / 'sysctl.d' / '99-one-components-shared-vps.conf').read_text()
        self.assertIn('net.core.wmem_max = 67108864', sysctls)
        self.assertIn('net.core.default_qdisc = fq', sysctls)
        self.assertEqual((self.p / 'modules-load.d' / 'one-components-shared-vps.conf').read_text(), 'tcp_bbr\n')
        self.assertIn('容器 net.ipv4.tcp_congestion_control = bbr', result.stderr)

    def test_unavailable_bbr_and_rejected_container_key(self):
        result = self.invoke('direct.example.com', 'cf.example.com', 'https://origin.example.com',
                             NO_BBR='1', REJECT_SYSCTL='net.ipv4.tcp_mtu_probing')
        self.assertEqual(result.returncode, 0, result.stderr)
        compose = (self.p / 'compose.yaml').read_text()
        self.assertNotIn('tcp_congestion_control', compose)
        self.assertNotIn('tcp_mtu_probing', compose)
        self.assertIn('tcp_slow_start_after_idle: "0"', compose)
        self.assertIn('加载探测后仍不可用', result.stderr)
        self.assertFalse((self.p / 'modules-load.d').exists())

    def test_network_opt_out_and_remote_context(self):
        for args, env in (
            (('--no-network-tuning',), {}),
            ((), {'DOCKER_HOST': 'ssh://other.example.com'}),
        ):
            result = self.invoke('direct.example.com', 'cf.example.com', 'https://origin.example.com', *args, **env)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn('sysctls:', (self.p / 'compose.yaml').read_text())
            self.assertFalse((self.p / 'values.json').exists())
