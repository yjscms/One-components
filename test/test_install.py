"""Isolated installer orchestration tests; no real Docker, DNS, CF or deployment."""
import json, os, pathlib, subprocess, tempfile, unittest
ROOT = pathlib.Path(__file__).resolve().parents[1]
MOCK = r'''#!/usr/bin/env python3
import sys,os,json,pathlib
p=pathlib.Path(os.environ['FIXTURE']);name=pathlib.Path(sys.argv[0]).name;a=sys.argv[1:]
def out(x):print(x);sys.exit(0)
if name=='sysctl':
 f=p/'kernel-values'
 vals=json.loads(f.read_text()) if f.exists() else {
  'net.core.rmem_max':'212992','net.core.wmem_max':'212992',
  'net.ipv4.tcp_rmem':'4096 131072 6291456','net.ipv4.tcp_wmem':'4096 16384 4194304',
  'net.ipv4.tcp_mtu_probing':'0','net.ipv4.tcp_slow_start_after_idle':'1'}
 if '-n' in a:
  key=a[-1]
  if key=='net.ipv4.tcp_available_congestion_control':out('reno cubic bbr' if os.environ.get('BBR') else 'reno cubic')
  if os.environ.get('MISSING_TUNING') and key=='net.ipv4.tcp_mtu_probing':sys.exit(1)
  if key not in vals:sys.exit(1)
  out(vals[key])
 if os.environ.get('SYSCTL_FAIL'):sys.exit(1)
 for arg in a[1:]:
  key,value=arg.split('=',1);vals[key]=value
 f.write_text(json.dumps(vals));sys.exit(0)
if name=='modprobe':sys.exit(0)
if name=='getent':out('127.0.0.1')
if name in ('ss','sleep','apparmor_parser','flock'):sys.exit(0)
if name=='docker':
 with (p/'calls').open('a') as f:f.write(json.dumps(a)+'\n')
 if a and a[0]=='restart':(p/'restarted').touch();sys.exit(0)
 if a[:1]==['exec'] and '/proc/sys/net/ipv4/tcp_congestion_control' in a:
  if os.environ.get('BAD_BACKEND') and a[1]!='vps-proxy-caddy':out('cubic')
  out('cubic' if a[1]=='vps-proxy-caddy' and os.environ.get('GATEWAY_CUBIC') and not (p/'restarted').exists() else 'bbr')
 if a[:1]==['exec'] and a[-1].startswith('/proc/sys/'):
  vals=json.loads((p/'kernel-values').read_text())
  key=a[-1].removeprefix('/proc/sys/').replace('/','.')
  if os.environ.get('OLD_TUNING') and a[1]=='vps-proxy-caddy' and key=='net.ipv4.tcp_mtu_probing':out('0')
  out(vals.get(key,''))
 if a[:2]==['image','inspect']:out('sha256:fixture')
 if a[:2]==['network','inspect']:
  if '-f' in a:out('gateway')
  sys.exit(0)
 if a[:2]==['container','inspect'] or (a and a[0]=='inspect'):
  target=a[-1]
  if os.environ.get('SAVED_CUBIC') and any('.HostConfig.Sysctls' in x for x in a):out('cubic')
  if target=='vps-proxy-caddy':
   if not (p/'gateway').exists():sys.exit(1)
   out('gateway' if a[0]=='inspect' else 'true')
  if '-f' in a and 'IPAddress' in a[a.index('-f')+1]:out('172.18.0.2')
  if a[0]=='inspect':out(os.environ.get('DIRECT','direct.example.com'))
  sys.exit(0)
 if a and a[0]=='run':
  target=a[a.index('--name')+1]
  if target=='vps-proxy-caddy':(p/'gateway').touch()
  out(target)
 sys.exit(0)
if name=='curl':
 url=next(x for x in a if x.startswith(('http://','https://')));status='400';body='{"error":"missing_key"}'
 if os.environ.get('WORKER'):
  status='200';body='{"error":"missing_link"}'
 if os.environ.get('LIBRARY'):
  status='200';body='{"ok":true,"service":"library"}'
 if '/v/' in url:status='200';body='#EXTM3U\n#EXTINF:4,\nsegment.webp\n'
 if '/real-play' in url:status='200';body='#EXTM3U\n#EXTINF:4,\nhttps://cf.example.com/segment.jpeg\n'
 if os.environ.get('FAIL_CF') and url.startswith('https://cf.example.com'):status='502';body='failed'
 cfg=(p/'state/sites/direct.example.com.caddy')
 content=cfg.read_text() if cfg.exists() else ''
 import re
 release=re.search(r'header @deployment X-VPS-Deploy (\S+)',content)
 if '--dump-header' in a:pathlib.Path(a[a.index('--dump-header')+1]).write_text('X-VPS-Deploy: '+(release.group(1) if release else '')+'\n')
 if '--output' in a:pathlib.Path(a[a.index('--output')+1]).write_text(body)
 print(status,end='');sys.exit(0)
sys.exit(1)
'''
class Install(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.p=pathlib.Path(self.tmp.name);(self.p/'bin').mkdir()
  script=(ROOT/'install.sh').read_text().replace('state=/opt/vps-proxy','state='+str(self.p/'state'))
  script=script.replace('/etc/sysctl.d',str(self.p/'sysctl.d'))
  script=script.replace('/etc/modules-load.d',str(self.p/'modules-load.d'))
  script=script.replace('/proc/meminfo',str(self.p/'meminfo'))
  (self.p/'meminfo').write_text('MemTotal: 2097152 kB\n')
  script=script.replace('[[ $OSTYPE == linux* && $EUID == 0 ]]', '[[ 1 == 1 ]]').replace('SECONDS + 180','SECONDS + 0').replace('SECONDS + 30','SECONDS + 0')
  self.script=self.p/'install.sh';self.script.write_text(script)
  for name in ['docker','curl','getent','ss','sleep','apparmor_parser','flock','sysctl','modprobe']:
   f=self.p/'bin'/name;f.write_text(MOCK);f.chmod(0o700)
  self.env=dict(os.environ,PATH=str(self.p/'bin')+':'+os.environ['PATH'],FIXTURE=str(self.p))
 def tearDown(self):self.tmp.cleanup()
 def run_install(self,dual=True,env=None,extra=(),image='ghcr.io/yjscms/missav-proxy:v1.0.1'):
  args=['direct.example.com']+(['cf.example.com'] if dual else [])+[image,'--local']+list(extra)
  return subprocess.run(['bash',str(self.script),*args],capture_output=True,text=True,env=dict(self.env,**(env or {})))
 def config(self):return (self.p/'state/sites/direct.example.com.caddy').read_text()
 def calls(self):return [json.loads(x) for x in (self.p/'calls').read_text().splitlines()]
 def test_dual_and_upgrade(self):
  r=self.run_install(extra=['--verify-path','/real-play','--verify-body','#EXTM3U']);self.assertEqual(r.returncode,0,r.stderr)
  first=self.config();self.assertIn('http://cf.example.com {',first);self.assertIn('header_up X-Forwarded-Proto https',first)
  upstreams=[x.strip() for x in first.splitlines() if x.strip().startswith('reverse_proxy')];self.assertEqual(upstreams[0],upstreams[1])
  self.assertEqual(len([x for x in self.calls() if x[:1]==['run']]),2) # one business, one gateway
  self.assertIn('https://cf.example.com/',r.stdout)
  r=self.run_install(dual=False);self.assertEqual(r.returncode,0,r.stderr);self.assertIn('http://cf.example.com',self.config());self.assertNotEqual(first,self.config())
  self.assertTrue(any(x[:2]==['rm','-f'] and x[-1]!='vps-proxy-caddy' for x in self.calls()))
 def test_upgrade_rollback(self):
  self.assertEqual(self.run_install().returncode,0);before=self.config();before_calls=len(self.calls())
  r=self.run_install(env={'FAIL_CF':'1'});self.assertNotEqual(r.returncode,0);self.assertIn('CF 入口验收失败',r.stderr);self.assertEqual(self.config(),before)
  old=before.splitlines()[0].split()[1]
  self.assertFalse(any(x[:2]==['rm','-f'] and x[-1]==old for x in self.calls()[before_calls:]))
 def test_new_failure_removes_routes(self):
  r=self.run_install(env={'FAIL_CF':'1'});self.assertNotEqual(r.returncode,0);self.assertFalse((self.p/'state/sites/direct.example.com.caddy').exists())
 def test_existing_other_cf_conflict(self):
  sites=self.p/'state/sites';sites.mkdir(parents=True);(sites/'other.caddy').write_text('cf.example.com {\n}\n')
  r=self.run_install();self.assertNotEqual(r.returncode,0);self.assertIn('其他站点',r.stderr)
 def test_legacy_alias_migration(self):
  self.assertEqual(self.run_install(dual=False).returncode,0);before=self.config();backend=next(x.split()[1] for x in before.splitlines() if 'reverse_proxy' in x)
  alias=self.p/'state/sites/cf.example.com.caddy';old='# CF alias of direct.example.com\nhttp://cf.example.com {\n reverse_proxy '+backend+' {\n }\n}\n';alias.write_text(old)
  self.assertNotEqual(self.run_install(env={'FAIL_CF':'1'}).returncode,0);self.assertEqual(alias.read_text(),old);self.assertEqual(self.config(),before)
  r=self.run_install();self.assertEqual(r.returncode,0,r.stderr);self.assertFalse(alias.exists());self.assertIn('http://cf.example.com',self.config())
 def test_single_compatibility(self):
  r=self.run_install(dual=False);self.assertEqual(r.returncode,0,r.stderr);self.assertNotIn('http://cf.',self.config());self.assertEqual(len(r.stdout.splitlines()),1)
 def test_worker_local(self):
  r=self.run_install(env={'WORKER':'1'},image='ghcr.io/yjscms/worker7m:v1.0.0');self.assertEqual(r.returncode,0,r.stderr)
  self.assertEqual(len(r.stdout.splitlines()),4)
  backendrun=next(x for x in self.calls() if x[:1]==['run'] and x[x.index('--name')+1]!='vps-proxy-caddy');self.assertIn('RESOLVE_API_BASE=',backendrun)
 def test_named_domains(self):
  for flags in [ ['-zl','direct.example.com','-cf','cf.example.com'], ['-cf','cf.example.com','-zl','direct.example.com'] ]:
   r=subprocess.run(['bash',str(self.script),*flags,'ghcr.io/yjscms/missav-proxy:v1.0.1','--local'],capture_output=True,text=True,env=self.env)
   self.assertEqual(r.returncode,0,r.stderr);self.assertIn('http://cf.example.com',self.config())
 def test_bad_named_domains(self):
  for flags in [ ['-zl'], ['-cf','cf.example.com'], ['-zl','direct.example.com','-zl','other.example.com','-cf','cf.example.com'], ['-zl','-cf','cf.example.com'] ]:
   r=subprocess.run(['bash',str(self.script),*flags,'missav:test'],capture_output=True,text=True,env=self.env)
   self.assertNotEqual(r.returncode,0);self.assertFalse((self.p/'calls').exists())
 def test_library_dual_upgrade_and_rollback(self):
  extra=['--service','library','--upstream','https://origin.example.com','--verify-path','/v/k1/fixture/d1/ABF/ABF-001/index.m3u8?x=1']
  r=self.run_install(env={'LIBRARY':'1'},image='caddy:2-alpine',extra=extra);self.assertEqual(r.returncode,0,r.stderr)
  before=self.config();backends=list((self.p/'state/backends').glob('*.caddy'));self.assertEqual(len(backends),1);config=backends[0].read_text()
  for text in ['reverse_proxy https://origin.example.com','header_up Host origin.example.com','identity;q=1, *;q=0','compression off','@failure status 3xx 4xx 5xx','copy_response','handle /v/*']:
   self.assertIn(text,config)
  self.assertNotIn('tls_insecure_skip_verify',config);self.assertNotIn('encode gzip',config)
  r=self.run_install(env={'LIBRARY':'1','FAIL_CF':'1'},image='caddy:2-alpine',extra=extra);self.assertNotEqual(r.returncode,0)
  self.assertEqual(self.config(),before);self.assertEqual(list((self.p/'state/backends').glob('*.caddy')),backends)
  r=self.run_install(env={'LIBRARY':'1'},image='caddy:2-alpine',extra=extra);self.assertEqual(r.returncode,0,r.stderr)
  self.assertFalse(backends[0].exists());self.assertEqual(len(list((self.p/'state/backends').glob('*.caddy'))),1)
 def test_library_rejects_bad_upstream_and_missing_media(self):
  for extra in [ ['--service','library'], ['--service','library','--verify-path','/v/a/index.m3u8'], ['--service','library','--verify-path','/healthz','--upstream','https://origin.example.com'], ['--service','library','--verify-path','/v/a/index.m3u8','--upstream','https://direct.example.com'], ['--service','library','--verify-path','/v/a/index.m3u8','--upstream','https://cf.example.com'], ['--service','library','--verify-path','/v/a/index.m3u8','--upstream','https://bad.example.com/;id'] ]:
   r=self.run_install(env={'LIBRARY':'1'},image='caddy:2-alpine',extra=extra);self.assertNotEqual(r.returncode,0);self.assertFalse((self.p/'calls').exists())
 def test_bbr_supported_and_persisted(self):
  r=self.run_install(env={'BBR':'1'});self.assertEqual(r.returncode,0,r.stderr)
  self.assertIn('Caddy 均为 bbr',r.stderr)
  self.assertIn('tcp_congestion_control = bbr',(self.p/'sysctl.d/99-vps-proxy-bbr.conf').read_text())
  for call in [c for c in self.calls() if c[:1]==['run']]:self.assertIn('net.ipv4.tcp_congestion_control=bbr',call)
  self.assertEqual((self.p/'modules-load.d/vps-proxy-bbr.conf').read_text(),'tcp_bbr\n')
 def test_network_tuning_applies_to_all_services(self):
  for image,env,extra in [
   ('ghcr.io/yjscms/missav-proxy:v1.0.1',{},()),
   ('ghcr.io/yjscms/worker7m:v1.0.0',{'WORKER':'1'},()),
   ('caddy:2-alpine',{'LIBRARY':'1'},('--service','library','--upstream','https://origin.example.com','--verify-path','/v/a/index.m3u8'))]:
   r=self.run_install(image=image,env=env,extra=extra);self.assertEqual(r.returncode,0,r.stderr)
   backend=[c for c in self.calls() if c[:1]==['run'] and c[c.index('--name')+1]!='vps-proxy-caddy'][-1]
   self.assertIn('net.ipv4.tcp_rmem=4096 131072 33554432',backend)
   self.assertIn('net.ipv4.tcp_mtu_probing=1',backend)
   self.assertIn('net.ipv4.tcp_slow_start_after_idle=0',backend)
   self.assertFalse(any('net.core.rmem_max=' in arg for arg in backend))
  gateway=next(c for c in self.calls() if c[:1]==['run'] and c[c.index('--name')+1]=='vps-proxy-caddy')
  self.assertIn('net.ipv4.tcp_wmem=4096 16384 33554432',gateway)
  self.assertIn('net.core.rmem_max = 33554432',(self.p/'sysctl.d/99-vps-proxy-network.conf').read_text())
 def test_network_tuning_small_ram_preserves_existing_and_missing(self):
  (self.p/'meminfo').write_text('MemTotal: 300000 kB\n')
  vals={'net.core.rmem_max':'67108864','net.core.wmem_max':'212992','net.ipv4.tcp_rmem':'4096 131072 67108864','net.ipv4.tcp_wmem':'4096 16384 4194304','net.ipv4.tcp_mtu_probing':'0','net.ipv4.tcp_slow_start_after_idle':'1'}
  (self.p/'kernel-values').write_text(json.dumps(vals))
  r=self.run_install(env={'MISSING_TUNING':'1'});self.assertEqual(r.returncode,0,r.stderr)
  cfg=(self.p/'sysctl.d/99-vps-proxy-network.conf').read_text()
  self.assertIn('net.core.rmem_max = 67108864',cfg);self.assertIn('net.core.wmem_max = 8388608',cfg)
  self.assertIn('net.ipv4.tcp_rmem = 4096 131072 67108864',cfg);self.assertNotIn('tcp_mtu_probing',cfg)
 def test_network_tuning_opt_out_and_gateway_mismatch(self):
  r=self.run_install(extra=['--no-network-tuning']);self.assertEqual(r.returncode,0,r.stderr)
  self.assertFalse((self.p/'sysctl.d/99-vps-proxy-network.conf').exists())
  r=self.run_install(env={'OLD_TUNING':'1'});self.assertEqual(r.returncode,0,r.stderr)
  self.assertIn('vps-proxy-caddy net.ipv4.tcp_mtu_probing 实际值：0',r.stderr)
  self.assertFalse((self.p/'restarted').exists())
 def test_bbr_existing_gateway_not_implicitly_restarted(self):
  self.assertEqual(self.run_install().returncode,0)
  r=self.run_install(env={'BBR':'1','GATEWAY_CUBIC':'1'});self.assertEqual(r.returncode,0,r.stderr)
  self.assertIn('入口 BBR 未生效',r.stderr);self.assertFalse((self.p/'restarted').exists())
  r=self.run_install(env={'BBR':'1','GATEWAY_CUBIC':'1'},extra=['--restart-gateway-for-bbr']);self.assertEqual(r.returncode,0,r.stderr);self.assertTrue((self.p/'restarted').exists());self.assertIn('Caddy 均为 bbr',r.stderr)
 def test_bbr_unavailable_or_denied(self):
  for env in [{},{'BBR':'1','SYSCTL_FAIL':'1'}]:
   r=self.run_install(env=env);self.assertEqual(r.returncode,0,r.stderr)
   self.assertFalse((self.p/'sysctl.d/99-vps-proxy-bbr.conf').exists())
 def test_bbr_backend_verification_failure_rolls_back(self):
  self.assertEqual(self.run_install().returncode,0);before=self.config()
  r=self.run_install(env={'BBR':'1','BAD_BACKEND':'1'});self.assertNotEqual(r.returncode,0);self.assertEqual(self.config(),before)
 def test_bbr_does_not_overwrite_pinned_legacy_gateway(self):
  self.assertEqual(self.run_install().returncode,0);before=self.config()
  r=self.run_install(env={'BBR':'1','SAVED_CUBIC':'1'},extra=['--restart-gateway-for-bbr']);self.assertNotEqual(r.returncode,0);self.assertEqual(self.config(),before);self.assertFalse((self.p/'restarted').exists())
 def test_invalid_domains(self):
  r=subprocess.run(['bash',str(self.script),'same.example.com','same.example.com','missav:test'],capture_output=True,text=True,env=self.env);self.assertNotEqual(r.returncode,0);self.assertFalse((self.p/'calls').exists())
if __name__=='__main__':unittest.main()
