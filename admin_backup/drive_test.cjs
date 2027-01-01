// Run with node --test admin_backup/drive_test.cjs. No live credentials, network or scheduler.
const {test} = require('node:test');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, 'Code.gs'), 'utf8');
const hash = v => crypto.createHash('sha256').update(v).digest('hex');
const credential = '12'.repeat(32), tag = '41'.repeat(8);
const script = source.replace('PROJECT_REF','demo').replace('PRIVATE_ROOT_ID','root')
    .replace('PRIVATE_DATA_ID','data').replace('RECOVERY_KEY_ID',tag).replace('TRANSFER_FINGERPRINT',hash(credential));
const first = hash('first') + '-0', second = hash('second') + '-0';

function fixture() {
  const props = new Map([['BUNKEN_TRANSFER',credential]]);
  const items = new Map();
  const files = new Map([[first,Buffer.alloc(128,1)], [second, Buffer.alloc(130,2)]]);
  const calls = [];
  const logs = [];
  const flags = {at:'2027-01-01T14:59:00.000Z', shared:false, lock:false};
  const attrs = {shared:false, ownedByMe:true, trashed:false};
  const folder = (id,parents) => ({...attrs, id, parents, shared:flags.shared,
    mimeType:'application/vnd.google-apps.folder'});
  function make(source) {
    return {getResponseCode:()=>200,
      getHeaders:()=>({'X-Bunken-Key':tag,'X-Bunken-Sha256':hash(source)}),
      getContentText:()=>source.toString(), getBlob:()=>source};
  }
  const api = {
    get(id) { return items.get(id) || folder(id,id==='data'?['root']:[]); },
    list(opts) {
      assert.ok(opts.q.includes("'data' in parents"));
      const all = Array.from(items.values()).filter(x=>!x.trashed);
      return opts.pageToken === '2' ? {files:all.slice(1)}
          : {files:all.slice(0,1),nextPageToken:all.length>1?'2':null};
    },
    create(meta, blob) {
      const id = 'file-' + items.size;
      const f={...attrs,...meta,id,blob,size:String(blob.length),sha256Checksum:hash(blob),createdTime:flags.at};
      if(flags.corrupt) f.sha256Checksum='wrong';
      items.set(id,f);
      return f;
    },
    update(patch, id) { assert.equal(patch.trashed,true);items.get(id).trashed=true; }
  };
  const context = vm.createContext({
    PropertiesService: {getScriptProperties:()=>({getProperty:k=>props.get(k),setProperty:(k,v)=>props.set(k,v)})},
    LockService: {getScriptLock:()=>({tryLock:()=>!flags.lock,releaseLock:()=>{flags.released=true;}})},
    Drive: {Files:api},
    DriveApp: {getFileById:id=>({getBlob:()=>({getDataAsString:()=>items.get(id).blob.toString()})})},
    Utilities: {DigestAlgorithm:{},Charset:{},computeDigest:(_,v)=>Array.from(Buffer.from(hash(v),'hex'),x=>x>=128?x-256:x)},
    console:{log:v=>logs.push(v)},
    UrlFetchApp: {fetch:(url,opts)=>{
      assert.equal(opts.headers.Authorization,'Bearer '+credential);
      assert.equal(opts.followRedirects,false);
      assert.equal(opts.method,'post');
      assert.ok(url.startsWith("https://demo.supabase.co/functions/v1/bunken-admin-backup/"));
      const op=url.split('/').at(-1);
      calls.push(op);
      if(op===flags.fail) throw new Error('Network error containing ' + credential);
      if(op==='snapshot') {
        return make(Buffer.from(JSON.stringify({
          format:1,tag,at:flags.at,accounts:4,tables:16,rows:10,files:files.size,missing:3,
          bytes:[...files.values()].reduce((a,b)=>a+b.length-28,0),
          chunks:[...files].map(([id,b])=>({id,bytes:b.length})),payload:'X'.repeat(128)
        })));
      }
      return make(files.get(op));
    }}
  });
  vm.runInContext(script,context);
  return {context, items, files, flags, props, calls, logs, run:context.backupDaily};
}

test('server time in Japan, single daily commit, no duplicate uploads, incremental additions',()=>{
  const v=fixture();
  assert.match(v.run(),/新規転送 2/);
  assert.equal(v.items.size,3);
  assert.match(v.run(),/保存済み/);
  assert.equal(v.items.size,3);
  v.flags.at='2027-01-01T15:01:00.000Z';
  v.files.set(hash('new')+'-0',Buffer.alloc(29));
  assert.match(v.run(),/新規転送 1/);
  assert.equal(v.items.size,5);
  assert.equal(v.calls.filter(c=>c===first).length,1);
  assert.match(v.props.get('BUNKEN_LAST_RESULT'),/元データで欠落 3/);
});

test('missing or wrong credential, shared destination and concurrent invocation never contact exporter',()=>{
  for(const k of ['shared','invalid','lock']) {
    const v=fixture();
    if(k==='shared') v.flags.shared=true;
    if(k==='invalid') v.props.set('BUNKEN_TRANSFER','a'.repeat(64));
    if(k==='lock') { v.flags.lock=true;v.run(); } else assert.throws(v.run);
    assert.equal(v.calls.length,0);
    assert.equal(v.items.size,0);
  }
});

test('interruption leaves no snapshot, retries reuse the uploaded object, logs contain no secrets',()=>{
  const v=fixture();
  v.flags.fail=second;
  assert.throws(v.run, e=>!e.message.includes(credential));
  assert.ok(v.flags.released);
  assert.ok(!v.props.get('BUNKEN_LAST_RESULT').includes(credential));
  assert.equal(v.items.size,1);
  assert.ok([...v.items.values()].every(x=>x.name.endsWith('.bkn')));
  v.flags.fail='';
  assert.match(v.run(),/新規転送 1/);
  assert.equal(v.items.size,3);
});

test('tampered checksum or a changed owner prevents reuse',()=>{
  const v=fixture();
  v.flags.corrupt=true;
  assert.throws(v.run,/検証/);
  assert.throws(v.run,/検証/);
  v.items.get('file-0').ownedByMe=false;
  assert.throws(v.run,/所有者/);
  assert.equal(v.items.size,1);
});

test('last complete backup, 30 days and 12 months stay protected across a long partial period',()=>{
  const v=fixture();
  const rows=Array.from({length:730},(_,i)=>({file:i, at:new Date(Date.UTC(2024,0,i+1)).toISOString(),
    missing:i===0?0:3, ids:['part'+i,'shared']}));
  const plan=v.context.plan_(rows);
  assert.ok(plan.live.has('shared') && plan.live.has('part0'));
  for(let i=700;i<730;i++) assert.ok(plan.live.has('part'+i));
  const months=new Set();
  for(let i=rows.length-1;i>=0 && months.size<12;i--) {
    const key=rows[i].at.slice(0,7);
    if(!months.has(key)) assert.ok(plan.live.has('part'+i));
    months.add(key);
  }
  assert.ok(plan.expired.includes(480));
  assert.ok(!plan.expired.includes(0));
});

test('recreate a missing part of an existing daily snapshot only when the original version is available',()=>{
  const v=fixture();
  v.run();
  v.items.get('file-0').trashed=true;
  assert.match(v.run(), /再転送 1/);
  assert.equal(v.calls.filter(c=>c===first).length,2);
  assert.equal([...v.items.values()].filter(f=>f.name.endsWith('.bks')).length,1);
});

test('rotate verified history, retain shared data and never touch unrelated files',()=>{
  const v=fixture();
  v.items.set('other',{id:'other',ownedByMe:true,shared:false,trashed:false,parents:['data'],name:'personal.pdf'});
  for(let i=0;i<34;i++){
    v.flags.at=new Date(Date.UTC(2020,4,i+1)).toISOString();
    v.run();
  }
  const files=[...v.items.values()];
  assert.equal(files.filter(f=>!f.trashed&&f.name.endsWith('.bks')).length,30);
  assert.equal(files.filter(f=>!f.trashed&&f.name.endsWith('.bkn')).length,2);
  assert.ok(!v.items.get('other').trashed);
});
