// Copy the private configured version to a standalone Apps Script owned by the administrator.
// Enable the advanced Drive service v3. Keep the project private. A clock trigger is set in the UI.
const CONFIG = Object.freeze({
  endpoint: 'https://PROJECT_REF.supabase.co/functions/v1/bunken-admin-backup/',
  root: 'PRIVATE_ROOT_ID',
  folder: 'PRIVATE_DATA_ID',
  tag: 'RECOVERY_KEY_ID',
  transferHash: 'TRANSFER_FINGERPRINT'
});
const FIELDS = 'id,name,parents,mimeType,ownedByMe,shared,trashed,sha256Checksum,size,createdTime';
const PART_NAME = /^object-([a-f0-9]{16})-([a-f0-9]{64}-\d{1,4})-([a-f0-9]{64})\.bkn$/;
const SNAP_NAME = /^snapshot-(\d{17})-([a-f0-9]{16})-([a-f0-9]{64})\.bks$/;

function require_(condition, reason) {
  if (!condition) throw new Error('bunken / ' + reason);
}

function digest_(value) {
  const bytes = Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, value, Utilities.Charset.UTF_8);
  return bytes.map(function (v) { return ('0' + (v & 255).toString(16)).slice(-2); }).join('');
}

function day_(time) {
  return new Date(new Date(time).getTime() + 9 * 3600000).toISOString().slice(0, 10);
}

function private_(file, parent) {
  require_(file.ownedByMe === true && file.shared === false && file.trashed === false &&
    (!parent || (file.parents || []).indexOf(parent) !== -1), 'フォルダやファイルの共有設定と所有者を確認してください。');
}

function folders_() {
  const root = Drive.Files.get(CONFIG.root, {fields: FIELDS});
  const dir = Drive.Files.get(CONFIG.folder, {fields: FIELDS});
  private_(root);
  private_(dir, CONFIG.root);
  require_(root.mimeType === 'application/vnd.google-apps.folder' && root.mimeType === dir.mimeType,
           '保存先フォルダを確認してください。');
}

function files_() {
  const objects = new Map(), snapshots = [];
  let page;
  do {
    const options = {q: "'" + CONFIG.folder + "' in parents and trashed = false",
      pageSize: 1000, fields: 'nextPageToken,incompleteSearch,files(' + FIELDS + ')'};
    if (page) options.pageToken = page;
    const list = Drive.Files.list(options);
    require_(!list.incompleteSearch, '保存先の一覧を取得し直してください。');
    (list.files || []).forEach(function (f) {
      private_(f, CONFIG.folder);
      const o = PART_NAME.exec(f.name), s = SNAP_NAME.exec(f.name);
      if (!o && !s) return;
      require_((o ? o[1] : s[2]) === CONFIG.tag, '鍵の異なる保存先です。');
      require_((o || s)[3] === f.sha256Checksum, '保存済みデータの検証に失敗しました。');
      if (o) {
        require_(!objects.has(o[2]), '重複ファイルを確認してください。');
        objects.set(o[2], f);
      } else {
        snapshots.push(f);
      }
    });
    page = list.nextPageToken;
  } while (page);
  snapshots.sort(function (a, b) { return b.name.localeCompare(a.name); });
  return {objects: objects, snapshots: snapshots};
}

function request_(token, operation) {
  require_(/^(snapshot|[a-f0-9]{64}-\d{1,4})$/.test(operation), '取得対象が不正です。');
  let r, code;
  for (let i = 0; i < 2; i++) {
    r = UrlFetchApp.fetch(CONFIG.endpoint + operation, {
      method: 'post', payload: '', headers: {Authorization: 'Bearer ' + token},
      muteHttpExceptions: true, followRedirects: false, validateHttpsCertificates: true
    });
    code = r.getResponseCode();
    if ([502, 503, 504].indexOf(code) === -1) break;
  }
  require_(code === 200, '暗号化データを取得できません。HTTP ' + code + '。転送用の鍵と接続を確認してください。');
  const headers = r.getHeaders(), lower = {};
  Object.keys(headers).forEach(function (k) { lower[k.toLowerCase()] = String(headers[k]); });
  const sha = lower['x-bunken-sha256'];
  require_(lower['x-bunken-key'] === CONFIG.tag && /^[a-f0-9]{64}$/.test(sha),
           '復元鍵または応答が一致しません。');
  return {response: r, sha: sha};
}

function parse_(text, sha) {
  require_(digest_(text) === sha, '一覧のチェックサムが一致しません。');
  const v = JSON.parse(text);
  require_(v.format === 1 && v.tag === CONFIG.tag && v.tables === 16 && v.accounts > 0 &&
    typeof v.payload === 'string' && v.payload.length > 32 && Array.isArray(v.chunks) &&
    new Date(v.at).toISOString() === v.at, 'バックアップの形式を確認してください。');
  const seen = new Set(), files = new Set();
  let bytes = 0;
  v.chunks.forEach(function (piece) {
    require_(/^[a-f0-9]{64}-\d{1,4}$/.test(piece.id) && !seen.has(piece.id) &&
      Number.isInteger(piece.bytes) && piece.bytes >= 28 && piece.bytes <= 8388636, 'ファイルの一覧が不正です。');
    seen.add(piece.id);
    files.add(piece.id.split('-')[0]);
    bytes += piece.bytes - 28;
  });
  require_(files.size === v.files && bytes === v.bytes, '保存件数または容量が一致しません。');
  return v;
}

function save_(name, response, sha, bytes) {
  const fields = {name: name, parents: [CONFIG.folder], mimeType: 'application/octet-stream'};
  const saved = Drive.Files.create(fields, response.getBlob(), {fields: FIELDS});
  private_(saved, CONFIG.folder);
  require_(saved.name === name && saved.sha256Checksum === sha && (bytes == null || Number(saved.size) === bytes),
           'Google ドライブへの転送を検証できません。');
  return saved;
}

function confirm_(v, inventory) {
  v.chunks.forEach(function (p) {
    const file = inventory.objects.get(p.id);
    require_(file && Number(file.size) === p.bytes, 'ファイルが見つからないか、容量が一致しません。');
  });
}

function manifest_(f) {
  const text = DriveApp.getFileById(f.id).getBlob().getDataAsString('UTF-8');
  const v = parse_(text, f.sha256Checksum);
  require_(v.at.replace(/\D/g, '') === SNAP_NAME.exec(f.name)[1], '保存日時が一致しません。');
  return v;
}

function inspect_(f, inventory) {
  const v = manifest_(f);
  confirm_(v, inventory);
  return {file: f, at: v.at, missing: v.missing, ids: v.chunks.map(function (p) { return p.id; })};
}

// Retain the last restore point on 30 days and in 12 months (JST), plus the most recent clean one.
// Nothing moves to trash before all restore points have been accounted for.
function plan_(history) {
  const days = new Set(), months = new Set(), live = new Set(), expired = [];
  let clean = false;
  history.slice().sort(function (a,b) { return b.at.localeCompare(a.at); }).forEach(function (h) {
    const day = day_(h.at), month = day.slice(0,7);
    const keep = (!days.has(day) && days.size < 30) || (!months.has(month) && months.size < 12) ||
      (!clean && h.missing === 0);
    if (h.missing === 0) clean = true;
    days.add(day);
    months.add(month);
    if (keep) h.ids.forEach(function (id) { live.add(id); });
    else expired.push(h.file);
  });
  return {live: live, expired: expired};
}

function rotate_(inventory, deadline) {
  if (inventory.snapshots.length <= 30) return;
  const history = [];
  for (const f of inventory.snapshots) {
    if (Date.now() > deadline) return;
    history.push(inspect_(f, inventory));
  }
  if (Date.now() > deadline) return;
  const plan = plan_(history);
  folders_();
  function trash(f) {
    const actual = Drive.Files.get(f.id, {fields: FIELDS});
    private_(actual, CONFIG.folder);
    require_(actual.name === f.name && actual.sha256Checksum === f.sha256Checksum, '世代管理中に変更されました。');
    Drive.Files.update({trashed: true}, f.id, null, {fields: 'id,trashed'});
  }
  for (const f of plan.expired) {
    if (Date.now() > deadline) return;
    trash(f);
  }
  for (const [id, f] of inventory.objects) {
    if (Date.now() > deadline) return;
    if (!plan.live.has(id) && Date.parse(f.createdTime) < Date.now() - 35 * 86400000) trash(f);
  }
}

function backupDaily() {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(1000)) return;
  const props = PropertiesService.getScriptProperties();
  const deadline = Date.now() + 270000;
  let status = '処理中';
  try {
    const token = (props.getProperty('BUNKEN_TRANSFER') || '').trim();
    require_(/^[0-9a-f]{64}$/.test(token) && digest_(token) === CONFIG.transferHash,
             'スクリプト プロパティに正しい転送用の鍵を設定してください。');
    require_(/^https:\/\/[a-z0-9-]+\.supabase\.co\/functions\/v1\/bunken-admin-backup\/$/.test(CONFIG.endpoint),
             '接続先が正しくありません。');
    folders_();
    let inventory = files_();
    const source = request_(token, 'snapshot');
    const v = parse_(source.response.getContentText('UTF-8'), source.sha);
    const previous = inventory.snapshots[0];
    const old = previous && manifest_(previous);
    const sameDay = old && day_(old.at) === day_(v.at);
    const current = sameDay ? old : v;
    let uploaded = 0;
    for (const p of current.chunks) {
      if (inventory.objects.has(p.id)) continue;
      require_(Date.now() < deadline, '制限時間に近づきました。再実行で未転送分から続けられます。');
      const part = request_(token, p.id);
      const name = 'object-' + CONFIG.tag + '-' + p.id + '-' + part.sha + '.bkn';
      save_(name, part.response, part.sha, p.bytes);
      uploaded++;
    }
    folders_();
    inventory = files_();
    confirm_(current, inventory);
    require_((inventory.snapshots[0] || {}).id === (previous || {}).id, '別の実行が先に完了しました。再確認してください。');
    if (sameDay) {
      status = '本日分は保存済み　アカウント ' + old.accounts + '　ファイル ' + old.files +
        '　再転送 ' + uploaded + '　元データで欠落 ' + old.missing;
      rotate_(inventory, deadline);
      console.log(status);
      return status;
    }
    const name = 'snapshot-' + v.at.replace(/\D/g,'') + '-' + CONFIG.tag + '-' + source.sha + '.bks';
    const f = save_(name, source.response, source.sha);
    inspect_(f, inventory);
    inventory.snapshots.unshift(f);
    status = '保存と検証が完了　アカウント ' + v.accounts +
      '　ファイル ' + v.files + '　新規転送 ' + uploaded + '　元データで欠落 ' + v.missing;
    rotate_(inventory, deadline);
    console.log(status);
    return status;
  } catch (err) {
    status = String(err.message || '').startsWith('bunken / ') ? err.message :
      'bunken / 処理に失敗しました。Drive API、アクセス権、容量と接続を確認してください。';
    throw new Error(status);
  } finally {
    try { props.setProperty('BUNKEN_LAST_RESULT', new Date().toISOString() + ' ' + status); }
    finally { lock.releaseLock(); }
  }
}
