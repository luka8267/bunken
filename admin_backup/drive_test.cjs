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
  let nextId = 0;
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
      const id = 'file-' + nextId++;
      const f={...attrs,...meta,id,blob,size:String(blob.length),sha256Checksum:hash(blob),createdTime:flags.at};
      if(flags.corrupt) f.sha256Checksum='wrong';
      items.set(id,f);
      return f;
    },
    update(patch, id) {
      assert.equal(props.get('BUNKEN_EXPIRY_MODE'),'TRASH');
      assert.equal(patch.trashed,true);
      items.get(id).trashed=true;
      return {id,trashed:true};
    },
    remove(id) {
      assert.equal(props.get('BUNKEN_EXPIRY_MODE') ?? 'PERMANENT','PERMANENT');
      assert.ok(items.delete(id));
    }
  };
  const context = vm.createContext({
    PropertiesService: {getScriptProperties:()=>({getProperty:k=>props.get(k) ?? null,setProperty:(k,v)=>props.set(k,v)})},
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

test('one month is a JST calendar month, clamped to the final day including leap years',()=>{
  const {expiresOn_} = fixture().context;
  for(const [at,expected] of [
    ['2026-12-31T14:59:59.999Z','2027-01-31'],
    ['2026-12-31T15:00:00.000Z','2027-02-01'],
    ['2027-01-01T10:16:44.695Z','2027-02-01'],
    ['2027-01-29T00:00:00.000Z','2027-02-28'],
    ['2027-01-31T12:00:00.000Z','2027-02-28'],
    ['2028-01-31T00:00:00.000Z','2028-02-29'],
    ['2028-02-29T00:00:00.000Z','2028-03-29'],
    ['2027-03-31T00:00:00.000Z','2027-04-30'],
    ['2027-05-31T15:00:00.000Z','2027-07-01']
  ]) assert.equal(expiresOn_(at),expected,at);
});

test('expire an old monthly or complete point even after a gap and keep every referenced part',()=>{
  const {plan_}=fixture().context;
  const at='2027-01-31T15:00:00.000Z'; // Feb 1 in Japan
  const rows=[
    {at:'2026-10-31T00:00:00.000Z',file:'monthly',missing:3,ids:['old','shared']},
    {at:'2027-01-01T14:59:59.999Z',file:'last-clean',missing:0,ids:['clean','shared']},
    {at:'2027-01-01T15:00:00.000Z',file:'january-2',missing:3,ids:['needed','shared']},
    {at,file:'today',missing:3,ids:['current']}
  ];
  const plan=plan_(rows,at);
  assert.deepEqual([...plan.expired],['monthly','last-clean']);
  assert.deepEqual([...plan.retained],['january-2','today']);
  assert.deepEqual([...plan.live].sort(),['current','needed','shared']);
  assert.throws(()=>plan_(rows.slice(0,3),at),/本日分/);
  assert.throws(()=>plan_(rows,'2027-01-31T14:59:59.999Z'),/未来/);
});

test('day 31 of a long month is retained, and Feb 28 clears Jan 28 through 31',()=>{
  const v=fixture();
  const active=()=>[...v.items.values()].filter(f=>f.name.endsWith('.bks')&&!f.trashed);
  for(let day=1;day<=31;day++){
    v.flags.at=new Date(Date.UTC(2027,0,day)).toISOString();
    v.run();
  }
  assert.equal(active().length,31);
  v.flags.at='2027-02-27T00:00:00.000Z';
  v.run();
  assert.equal(active().length,5);
  v.flags.at='2027-02-28T00:00:00.000Z';
  assert.match(v.run(),/期限切れ 4世代/);
  assert.equal(active().length,2);
  assert.ok(active().every(f=>f.name.startsWith('snapshot-202702')));
});

test('rotate on successful save even with just two dates, respecting the JST day boundary',()=>{
  const v=fixture();
  assert.ok(!v.props.has('BUNKEN_EXPIRY_MODE'));
  assert.match(v.run(),/期限時の処理 完全削除　今回の対象 0件/);
  v.files.delete(first);
  v.flags.at='2027-01-31T14:59:59.999Z';
  v.run();
  assert.ok(!v.items.get('file-0').trashed && !v.items.get('file-2').trashed);
  v.flags.at='2027-01-31T15:00:00.000Z';
  assert.match(v.run(),/期限切れ 1世代　未使用 1パーツ　完全削除/);
  assert.ok(!v.items.has('file-0') && !v.items.has('file-2'));
  assert.ok(!v.items.get('file-1').trashed);
  assert.match(v.run(),/保存済み/);
  assert.match(v.props.get('BUNKEN_LAST_RESULT'),/期限時の処理 完全削除　今回の対象 0件/);
  assert.equal([...v.items.values()].filter(x=>x.trashed).length,0);
});

test('failed daily upload never discards an old backup and retries clean up only after success',()=>{
  const v=fixture();
  v.run();
  v.files.delete(first);
  v.flags.at='2027-04-15T01:00:00.000Z';
  v.flags.fail=hash('third')+'-0';
  v.files.set(v.flags.fail,Buffer.alloc(32));
  assert.throws(v.run);
  assert.deepEqual([...v.items.keys()],['file-0','file-1','file-2']);
  assert.ok([...v.items.values()].every(f=>!f.trashed));
  v.flags.fail='';
  v.run();
  assert.ok(!v.items.has('file-0') && !v.items.has('file-2'));
  assert.ok(!v.items.get('file-1').trashed);
});

test('cleanup defers when a referenced file is missing, time runs out or history changed',()=>{
  for(const failure of ['missing','timeout','new manifest','renamed']){
    const v=fixture();
    v.run();
    v.files.delete(first);
    v.flags.at='2027-01-30T00:00:00.000Z';
    v.run();
    v.flags.at='2027-02-01T00:00:00.000Z';
    const old=v.items.get('file-0'), firstSnap=v.items.get('file-2');
    if(failure==='missing') old.trashed=true;
    if(failure==='timeout'){
      const realRotate=v.context.rotate_;
      v.context.rotate_=(inv,deadline,at)=>realRotate(inv,0,at);
    }
    if(failure==='new manifest'){
      const api=v.context.Drive.Files;
      const remove=api.remove;
      api.remove=id=>{
        remove(id);
        if(id===firstSnap.id) v.items.set('external',{...firstSnap,id:'external',trashed:false});
      };
    }
    if(failure==='renamed'){
      const api=v.context.Drive.Files;
      const get=api.get;
      api.get=id=>id===firstSnap.id?{...get(id),name:'changed'}:get(id);
    }
    assert.throws(v.run);
    if(failure!=='missing') assert.ok(v.items.has(old.id) && !old.trashed);
    if(failure!=='new manifest') assert.ok(v.items.has(firstSnap.id) && !firstSnap.trashed);
    assert.ok(!v.items.get('file-1').trashed);
    if(failure==='timeout'){
      assert.match(v.props.get('BUNKEN_LAST_RESULT'),/未完了/);
    }
  }
});

test('clean interrupted and never-committed uploads only after their own calendar month',()=>{
  const v=fixture();
  v.flags.fail=second;
  assert.throws(v.run);
  v.files.delete(first);
  v.flags.fail='';
  v.flags.at='2027-01-31T04:00:00.000Z';
  v.run();
  assert.ok(!v.items.get('file-0').trashed);
  v.flags.at='2027-02-01T03:00:00.000Z';
  v.run();
  assert.ok(!v.items.has('file-0'));
  assert.ok(!v.items.get('file-1').trashed);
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
  assert.equal(files.filter(f=>!f.trashed&&f.name.endsWith('.bks')).length,31);
  assert.equal(files.filter(f=>!f.trashed&&f.name.endsWith('.bkn')).length,2);
  assert.ok(!v.items.get('other').trashed);
});

test('a failed trash call or an unrecognized manifest does not orphan any retained data',()=>{
  for(const failure of ['unconfirmed','unrecognized']){
    const v=fixture();
    v.run();
    v.files.delete(first);
    v.flags.at='2027-02-01T00:00:00.000Z';
    if(failure==='unconfirmed'){
      v.props.set('BUNKEN_EXPIRY_MODE','TRASH');
      v.context.Drive.Files.update=(patch,id)=>({id,trashed:false});
      assert.throws(v.run,/ゴミ箱/);
    } else {
      v.items.get('file-2').name='renamed.bks';
      assert.throws(v.run,/ファイル名/);
    }
    assert.ok([...v.items.values()].every(f=>!f.trashed));
  }
});

test('a recently repaired part exclusive to an expired snapshot expires with the snapshot',()=>{
  const v=fixture();
  v.run();
  v.items.get('file-0').createdTime='2027-01-31T01:00:00.000Z';
  v.files.delete(first);
  v.flags.at='2027-02-01T00:00:00.000Z';
  v.run();
  assert.ok(!v.items.has('file-0'));
  assert.ok(!v.items.get('file-1').trashed);
});

test('explicit permanent expiry deletes only expired snapshots and their unused parts',()=>{
  const v=fixture();
  v.props.set('BUNKEN_EXPIRY_MODE','PERMANENT');
  v.run();
  const unrelated={ownedByMe:true,shared:false,parents:['data'],name:'notes.txt'};
  v.items.set('other',{...unrelated,id:'other',trashed:false});
  v.items.set('bin',{...unrelated,id:'bin',trashed:true});
  v.files.delete(first);
  v.flags.at='2027-01-31T14:59:59.999Z';
  v.run();
  assert.ok(v.items.has('file-0') && v.items.has('file-2'));
  v.flags.at='2027-01-31T15:00:00.000Z';
  assert.match(v.run(),/期限切れ 1世代　未使用 1パーツ　完全削除/);
  assert.deepEqual([...v.items.keys()],['file-1','other','bin','file-3','file-4']);
  assert.ok(!v.items.get('file-1').trashed && !v.items.get('other').trashed && v.items.get('bin').trashed);
  assert.match(v.run(),/保存済み/);
  v.flags.at='2027-02-28T01:00:00.000Z';
  assert.match(v.run(),/期限切れ 1世代　未使用 0パーツ　完全削除/);
  assert.deepEqual([...v.items.keys()],['file-1','other','bin','file-4','file-5']);
});

test('invalid expiry setting leaves the completed daily backup and all history untouched',()=>{
  const v=fixture();
  v.run();
  v.flags.at='2027-03-01T00:00:00.000Z';
  for (const mode of ['permanent','',' PERMANENT','false']) {
    v.props.set('BUNKEN_EXPIRY_MODE',mode);
    assert.throws(v.run,/BUNKEN_EXPIRY_MODE/);
    assert.equal(v.items.size,4);
    assert.ok([...v.items.values()].every(f=>!f.trashed));
  }
  v.props.set('BUNKEN_EXPIRY_MODE','TRASH');
  assert.match(v.run(),/ゴミ箱へ移動/);
  assert.equal(v.items.size,4);
  assert.ok(v.items.get('file-2').trashed);
});

test('permanent cleanup validates inventory, file metadata and the result of each deletion phase',()=>{
  for(const failure of ['new history','retained part changed','moved','manifest remains','part remains']){
    const v=fixture();
    v.props.set('BUNKEN_EXPIRY_MODE','PERMANENT');
    v.run();
    v.files.delete(first);
    v.flags.at='2027-02-01T01:00:00.000Z';
    const api=v.context.Drive.Files;
    const {list,get,remove}=api;
    let pass=0;
    api.list=opts=>{
      if(!opts.pageToken && ++pass===3){
        if(failure==='new history') v.items.set('other',{...v.items.get('file-2'),id:'other'});
        if(failure==='retained part changed') v.items.set('file-1',{...v.items.get('file-1'),id:'other'});
      }
      return list(opts);
    };
    api.get=id=>failure==='moved' && id==='file-2' ? {...get(id),parents:['elsewhere']} : get(id);
    api.remove=id=>{
      if(failure==='manifest remains' && id==='file-2') return;
      if(failure==='part remains' && id==='file-0') return;
      remove(id);
    };
    assert.throws(v.run,/一覧が変わった|変更されました|所有者|削除を確認/);
    assert.ok(v.items.has('file-0') && v.items.has('file-1') && v.items.has('file-3'));
    assert.equal(v.items.has('file-2'),failure!=='part remains');
    assert.ok([...v.items.values()].every(f=>!f.trashed));
  }
});

test('default cleanup protects other Drive files, earlier trash and any still needed copy',()=>{
  const v=fixture();
  v.run();
  const old=v.items.get('file-2');
  v.items.set('bin',{...old,id:'bin',trashed:true});
  v.items.set('notes',{...old,id:'notes',name:'notes.txt',mimeType:'text/plain'});
  v.flags.at='2027-01-15T01:00:00.000Z';
  v.run();
  v.files.delete(first);
  v.flags.at='2027-02-01T01:00:00.000Z';
  assert.match(v.run(),/期限切れ 1世代　未使用 0パーツ　完全削除/);
  assert.ok(!v.items.has(old.id) && v.items.has('file-0'));
  v.flags.at='2027-02-15T01:00:00.000Z';
  assert.match(v.run(),/期限切れ 1世代　未使用 1パーツ　完全削除/);
  assert.deepEqual([...v.items.keys()],['file-1','bin','notes','file-4','file-5']);
  assert.ok(v.items.get('bin').trashed && !v.items.get('notes').trashed);
});

test('default permanent cleanup stops on an ambiguous list or a changed target',()=>{
  for (const failure of ['duplicate','type','size','owner','time','parent','shared','checksum']) {
    const v=fixture();
    v.run();
    v.files.delete(first);
    v.flags.at='2027-02-01T01:00:00.000Z';
    const api=v.context.Drive.Files;
    const {get,list}=api;
    const changes={
      type:{mimeType:'application/vnd.google-apps.folder'}, size:{size:'0'}, owner:{ownedByMe:false},
      time:{createdTime:v.flags.at}, parent:{parents:['other']}, shared:{shared:true}, checksum:{sha256Checksum:'changed'}
    };
    api.get=id=>id==='file-2'?{...get(id),...changes[failure]}:get(id);
    api.list=opts=>{
      const result=list(opts);
      if(failure==='duplicate' && opts.pageToken) result.files.push(v.items.get('file-2'));
      return result;
    };
    assert.throws(v.run,/重複|所有者|変更されました/);
    assert.ok(['file-0','file-1','file-2'].every(id=>v.items.has(id) && !v.items.get(id).trashed));
  }
});
