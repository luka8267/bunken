// Copy the private configured version to a standalone Apps Script owned by the administrator.
// Enable the advanced Drive service v3. Keep the project private. A clock trigger is set in the UI.
// Expired backups are permanently deleted after one calendar month unless explicitly set to TRASH.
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
  const objects = new Map(), snapshots = [], seen = new Set();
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
      require_(s || !/\.bks$/i.test(f.name), '保存一覧のファイル名を確認してください。');
      if (!o && !s) return;
      require_(f.id && !seen.has(f.id) && f.mimeType === 'application/octet-stream',
        '保存先のファイルの重複と種類を確認してください。');
      seen.add(f.id);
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

// One calendar month in Japan. A Jan 31 snapshot expires on Feb 28 (Feb 29 in a leap year).
function expiresOn_(at) {
  const [year, month, day] = day_(at).split('-').map(Number);
  // month is one-based here, so it already indexes the next month in Date.UTC.
  const last = new Date(Date.UTC(year, month + 1, 0)).getUTCDate();
  return new Date(Date.UTC(year, month, Math.min(day, last))).toISOString().slice(0, 10);
}

function plan_(history, asOf) {
  const today = day_(asOf);
  const live = new Set(), past = new Set(), expired = [], retained = [];
  history.forEach(function (h) {
    require_(day_(h.at) <= today, '保存一覧に未来の日付があります。時刻を確認してください。');
    if (expiresOn_(h.at) <= today) {
      expired.push(h.file);
      h.ids.forEach(function (id) { past.add(id); });
    } else {
      retained.push(h.file);
      h.ids.forEach(function (id) { live.add(id); });
    }
  });
  require_(history.some(h => day_(h.at) === today), '本日分の保存を確認できないため整理を中止しました。');
  return {live: live, past: past, expired: expired, retained: retained};
}

function rotate_(inventory, deadline, asOf) {
  const setting = PropertiesService.getScriptProperties().getProperty('BUNKEN_EXPIRY_MODE');
  const mode = setting == null ? 'PERMANENT' : setting;
  require_(mode === 'TRASH' || mode === 'PERMANENT',
    '保存済みですが整理を中止しました。BUNKEN_EXPIRY_MODE の値を確認してください。');
  const action = mode === 'PERMANENT' ? '完全削除' : 'ゴミ箱へ移動';
  function checkTime() {
    require_(Date.now() < deadline, '保存済みですが整理が未完了です。再実行してください。');
  }
  const history = [];
  for (const f of inventory.snapshots) {
    checkTime();
    history.push(inspect_(f, inventory));
  }
  const plan = plan_(history, asOf);
  const today = day_(asOf);
  const unused = [];
  for (const [id, f] of inventory.objects) {
    if (plan.live.has(id)) continue;
    // Parts exclusive to expired snapshots go with them. Give incomplete uploads a month to finish.
    if (plan.past.has(id) || (Number.isFinite(Date.parse(f.createdTime)) &&
        expiresOn_(f.createdTime) <= today)) unused.push(f);
  }
  if (!plan.expired.length && !unused.length) return '　期限時の処理 ' + action + '　今回の対象 0件';
  folders_();
  function discard(f) {
    checkTime();
    const actual = Drive.Files.get(f.id, {fields: FIELDS});
    private_(actual, CONFIG.folder);
    require_(actual.id === f.id && actual.name === f.name && actual.sha256Checksum === f.sha256Checksum &&
      actual.mimeType === 'application/octet-stream' && actual.size === f.size && actual.createdTime === f.createdTime,
      '世代管理中に変更されました。');
    if (mode === 'PERMANENT') {
      // Drive v3 files.delete is named remove in Apps Script. Never empty the account's trash.
      Drive.Files.remove(f.id);
      return;
    }
    const result = Drive.Files.update({trashed: true}, f.id, null, {fields: 'id,trashed'});
    require_(result && result.id === f.id && result.trashed === true, 'ゴミ箱への移動を確認できません。');
  }
  function verifyRemaining(expected) {
    checkTime();
    const remaining = files_();
    require_(remaining.snapshots.length === expected.length && remaining.snapshots.every(f =>
      expected.some(g => g.id === f.id && g.name === f.name && g.sha256Checksum === f.sha256Checksum)),
      '整理中に保存一覧が変わったため、整理を中止しました。再実行してください。');
    plan.live.forEach(id => {
      const f = remaining.objects.get(id), before = inventory.objects.get(id);
      require_(f && f.id === before.id && f.name === before.name, '使用中のパーツが変更されました。');
    });
    return remaining;
  }
  if (mode === 'PERMANENT' && plan.expired.length) verifyRemaining(inventory.snapshots);
  plan.expired.forEach(discard);
  // Never remove a part if a manifest survived deletion or another writer added a new one.
  if (unused.length || mode === 'PERMANENT') verifyRemaining(plan.retained);
  if (unused.length) {
    unused.forEach(discard);
    if (mode === 'PERMANENT') {
      const remaining = verifyRemaining(plan.retained);
      const ids = new Set(Array.from(remaining.objects.values(), f => f.id));
      require_(unused.every(f => !ids.has(f.id)), '不要なパーツの削除を確認できません。');
    }
  }
  return '　期限切れ ' + plan.expired.length + '世代　未使用 ' + unused.length + 'パーツ　' + action;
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
      status += rotate_(inventory, deadline, v.at);
      console.log(status);
      return status;
    }
    const name = 'snapshot-' + v.at.replace(/\D/g,'') + '-' + CONFIG.tag + '-' + source.sha + '.bks';
    const f = save_(name, source.response, source.sha);
    inspect_(f, inventory);
    inventory.snapshots.unshift(f);
    status = '保存と検証が完了　アカウント ' + v.accounts +
      '　ファイル ' + v.files + '　新規転送 ' + uploaded + '　元データで欠落 ' + v.missing;
    status += rotate_(inventory, deadline, v.at);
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
