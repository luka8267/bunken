# Windows x64 用の個人向け ZIP

Windows 10 / 11 x64 で使う人には、作成済みの ZIP と同梱の「使い方.html」を渡します。起動用の `bunken.cmd` はアプリのメニューを開きます。PCへのインストール、タスクの登録、システムの PATH の変更は行いません。メニューの「3」でその PC に合わせた入力例が開きます。

## 配布ファイルの作成

Python 3.11 以降を使い、リポジトリのルートから実行します。作成用の PC は Windows 以外でも構いません。キャッシュ、配布先、個人用の設定ファイルはすべてリポジトリ外に置きます。

`../drive-profile.json` には次の3項目だけを記載します。例の値を対象プロジェクトの URL、公開用 publishable キー、本人だけが使う Google ドライブの保存先フォルダ ID に置き換えてください。

```json
{
  "project": "https://example.supabase.co",
  "public_key": "sb_publishable_example",
  "folder": "example-folder-id"
}
```

```sh
python scripts/windows/build.py --download --cache ../windows-deps --profile ../drive-profile.json --output ../bunken-Windows-x64.zip
```

- 初回は公式配布元から取得し、`windows-lock.json` の SHA-256 と照合します。キャッシュを使って再作成する際は `--download` を省略できます。既存の ZIP は上書きしません。
- パッケージには CPython の組み込み用配布物、Python 依存ライブラリ、restic、rclone、各ライセンス、指定したアプリファイルだけを同梱します。Python のバージョンを変更するときは、組み込み用の検索パスと wheel の対象バージョンも合わせます。
- ZIP には保存先の識別子が含まれます。ZIP と設定ファイルは公開しないでください。パスワード、復元鍵、セッション、管理者キーを配布ファイルに入れないでください。
- ZIP のアップロード後は出力された SHA-256 と配布先の値が一致すること、共有範囲が本人に限定されていることを確認します。ダウンロード後に PowerShell の `Get-FileHash -Algorithm SHA256 .\bunken-Windows-x64.zip` でも確認できます。

## 確認

```sh
python -m unittest discover -s tests -p 'test_backup_windows.py'
```

実データを使わずに保存と復元を検証する手順は[バックアップ手順書](../../docs/GOOGLE_DRIVE_BACKUP.md)を参照してください。配布用 ZIP では日本語と空白を含むパスに展開し、起動、初回保存、重複防止、全件検証、別のユーザー環境での復元を確認します。データを保存する PC は1台だけにしてください。
