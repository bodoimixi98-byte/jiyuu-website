import {unstable_dev} from 'wrangler';
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
const py = spawn('python', ['-X','utf8','-u','-c',`
from pathlib import Path
import tempfile,zipfile
from http.server import ThreadingHTTPServer
from payos_core import Config
from server import JiyuApp,make_handler
from dataclasses import replace
with tempfile.TemporaryDirectory() as d:
    p=Path(d)
    with zipfile.ZipFile(p/'demo.zip','w') as z: z.writestr('demo.txt','demo')
    cfg=replace(Config.from_env(p),base_dir=Path.cwd(),app_base_url="http://127.0.0.1",
                payment_mode="payos",payos_mock=True,mod_file_path=p/'demo.zip',db_path=p/'test.db',smtp_host='')
    app=JiyuApp(cfg)
    with ThreadingHTTPServer(('127.0.0.1',0),make_handler(app)) as server:
        print(server.server_port)
        server.serve_forever()
`], {stdio:['ignore','pipe','inherit'],windowsHide:true});
let worker;
try {
  const [ready] = await Promise.race([once(py.stdout, 'data'), once(py, 'exit').then(()=>{throw Error('Test API stopped')})]);
  const port = ready.toString().trim();
  assert.match(port, /^[0-9]+$/);
  worker = await unstable_dev('cloudflare/worker.mjs', {
    config:'wrangler.jsonc', ip:'127.0.0.1', local:true, port:0, persist:false,
    vars:{TEST_API_PORT:port},
    experimental:{disableExperimentalWarning:true},
  });
  const base='http://127.0.0.1:'+worker.port;
  const api=(path,init)=>fetch(base+path,init);
  const html=await (await api('/')).text();
  assert.match(html,/id="buy"/);
  console.log('Storefront OK');
  for(const path of ['/.env','/data/orders.db','/server.py','/storage/demo.zip','/mock-payos']){
    assert.equal((await api(path)).status,404,path);
  }
  const h=await api('/api/health');
  console.log('Health',h.status);
  assert.equal((await h.json()).payosMock,true);
  const checkout=await api('/api/checkout',{method:'POST',body:JSON.stringify({email:'test@example.com'}),headers:{'Content-Type':'application/json'}});
  assert.equal(checkout.status,200);
  assert.match(checkout.headers.get('set-cookie'),/jiyu_order_/);
  const {orderCode}=await checkout.json();
  const confirm=await fetch('http://127.0.0.1:'+port+'/mock-payos/confirm',{method:'POST',body:'orderCode='+orderCode,redirect:'manual'});
  assert.equal(confirm.status,303);
  const status=await api('/api/order-status?orderCode='+orderCode);
  const {ticket}=await status.json();
  assert.ok(ticket);
  const dl=await api('/api/download',{method:'POST',body:new URLSearchParams({ticket})});
  assert.equal(dl.status,200);
  assert.match(dl.headers.get('set-cookie'),/jiyu_dl_/);
  assert.equal((await dl.bytes()).slice(0,2).toString(),'80,75');
  console.log('Mock checkout, proxy, download and cookies OK');
  const stopped = once(py,'exit');
  py.kill();
  await stopped;
  assert.equal((await api('/api/health')).status,503);
  assert.equal((await api('/')).status,200);
  console.log('Offline fallback OK');
} finally {
  if (!py.killed) py.kill();
  if (worker) await worker.stop();
}
