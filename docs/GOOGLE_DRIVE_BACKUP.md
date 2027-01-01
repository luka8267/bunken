# Google ドライブへの保存と復元

文献やPDFを復元したい場合は、下の「復元する」へ進んでください。普段使うPCと別の端末でも復元できます。**復元鍵となる `recovery.json` は、初回設定後すぐに、バックアップ先とは別の安全な場所に保管してください。** 鍵を失うと運営者も復号できません。

## 保存する内容

| 対象 | 取得頻度 |
|---|---|
| ログインした人の文献、著者、タグ、コレクション、メモ、注釈、統合履歴 | 日次 |
| Wordから同期した文書情報、引用、文脈 | 日次 |
| paper-pdfs 内の本人のPDF・補足資料の本体 | 初回全件、以後は変更分を転送 |
| 15テーブルの列、型、制約、索引、行単位のアクセス制御の有効状態 | 初回、7日ごと、変更前 |
| public スキーマの作成用SQL | 管理者が pg_dump を設定した場合に同じ頻度で取得 |

Word原稿、未同期の引用、ブラウザ内の研究ノート、Supabase Auth、他人のデータは対象外です。原稿はWordの保存先で履歴を管理し、研究ノートは研究画面でJSONを書き出してください。個人用バックアップと運営者のDBバックアップを併用します。

## Windows 用の同梱版を受け取った場合

Windows 10 / 11 x64 では `bunken-Windows-x64.zip` をクラウド同期外の本人専用フォルダに「すべて展開」して、`bunken.cmd` を開きます。Python、restic、rclone は同梱済みです。

1. 初めての場合は「1」で Google と bunken にログインし、保存と全件検証を確認します。既存フォルダへの保存のため、rclone は Google ドライブ全体の読み書き権限を求めます。別の PC で取得済みのデータを復元する場合は「2」から始めます。
2. 「6」で復元鍵の場所を開き、`recovery.json` だけを暗号化した USB メモリなどにコピーします。
3. 「3」で表示される入力例を使い、Windows のタスク スケジューラに初回設定と同じユーザーで登録します。表示だけでは登録されません。
4. 詳しい手順は同梱の「使い方.html」を参照してください。配布担当者向けの[同梱版の作成手順](../scripts/windows/README.md)もあります。

## 個別にインストールする場合の初期設定

1. ディスクが暗号化された信頼できるPCを1台選びます。WindowsではBitLocker、MacではFileVaultなどを使えます。作業場所には、クラウドと同期しない個人用のローカルフォルダを指定します。
2. [Python](https://www.python.org/downloads/) 3.11以降、[restic](https://restic.readthedocs.io/en/stable/020_installation.html) 0.18.1以降、[rclone](https://rclone.org/install/) 1.60以降をインストールします。シェルを開き直し、`restic version` と `rclone version` で確認します。
3. 配布ZIPを使う場合はPCにダウンロードして展開します。GitHubのソースを使う場合はリポジトリのルートで作業します。`bunken_backup` フォルダが見える場所で以下を実行します。

### Windows の PowerShell

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r bunken_backup/requirements.txt
.\.venv\Scripts\python.exe -m bunken_backup setup --connect --profile drive-profile.json
```

### Mac と Linux

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r bunken_backup/requirements.txt
.venv/bin/python -m bunken_backup setup --connect --profile drive-profile.json
```

**GitHubのソースだけを使う場合**は `--profile drive-profile.json` を `--folder 保存先のフォルダID` に置き換えます。保存先には共有していない空の専用フォルダを用意し、DriveのURLで `/folders/` の直後にあるIDだけを使います。接続先の Supabase URL と公開キー（publishable または anon）を手元で入力します。管理者キーは使用できません。

4. Googleの認証画面で保存先を所有するアカウントを選びます。`--connect` は、接続名 `bunken` がない場合だけ rclone に接続を追加します。既存のフォルダを開くため、Googleの同意画面では **Drive全体を読み書きできる権限** を求めます。アプリは指定ID直下の `bunken-restic-v1` を使います。フォルダIDはOAuthの権限を制限するものではありません。既存の接続を使う場合は `--connect` を外し、`--remote 接続名` を指定できます。
5. 接続先のURLを確認し、いつも使うbunkenのメールアドレスとパスワードを**手元の端末で**入力します。チャットに貼る必要はありません。端末に保持するのは再認証用のセッション情報です。
6. Windowsは `%USERPROFILE%\.bunken-backup`、MacとLinuxは `~/.bunken-backup` に設定が作られます。`recovery.json` をオフライン媒体やパスワードマネージャーに保管します。`session.json`、`cache.key`、rcloneの設定ファイルは共有しません。このフォルダをDriveやGitに同期しないでください。

## 初回保存と毎日の実行

以下の `python` はWindowsなら `.\.venv\Scripts\python.exe`、MacとLinuxなら `.venv/bin/python` に置き換えます。

```sh
python -m bunken_backup run
python -m bunken_backup list
python -m bunken_backup check
```

最初に3つとも実行します。`check` は暗号化した保存先を全件読み出して検証するため時間がかかります。続けて一度、別のフォルダに復元してPDFを開いてください。

**自動実行の設定は実行端末で行います。** 既存のスケジューラに `run` を1日1回登録します。時刻の例は毎日21時（日本時間）です。PCを使わない日には、次に起動したときの実行も有効にします。同じ日本時間の日付に正常な日次保存があれば重複して作りません。手動で取り直すには `run --force` を使います。

- Windowsのタスク スケジューラでは、同じWindowsユーザーで基本タスクを作成します。「プログラム」に仮想環境の `python.exe` の絶対パス、「引数」に `-m bunken_backup run`、「開始」に展開先フォルダの絶対パスを指定します。「スケジュールされた時刻にタスクを開始できなかった場合、すぐにタスクを実行する」を有効にします。
- MacのlaunchdやLinuxのsystemdタイマーなどでも、同じ利用者、同じ作業場所、仮想環境のPythonを指定します。実行時に `restic`、`rclone` の両方がPATHにあることを確認します。
- 端末を変更するときは古い端末の実行を止め、1つの保存先を複数の端末で同時に更新しないでください。
- 通知先を使う場合は、実行ユーザーの秘密設定に環境変数 `BUNKEN_BACKUP_WEBHOOK` を指定します。HTTPSでJSONの `text` を受け取るURLに、エラーの種類と対処だけを送ります。文献名、メール、鍵は含めません。設定がない場合は終了コード、端末のエラー表示、bunkenの状況欄で確認します。端末が停止している間は通知を送れません。

### 結果の読み方

bunkenのサイドバーで「バックアップ」を開くと、実行端末から届いた最終成功日時、保存件数、構造の取得日を確認できます。36時間以上成功報告がない場合は警告が出ます。認証や回線の障害で報告できなかった場合は端末側の結果も確認してください。

| 終了コード | 対処 |
|---|---|
| 0 | 正常完了、または本日分を保存済み |
| 1 | エラーの箇所を確認します。Google接続は rclone、bunkenの再認証は `python -m bunken_backup login` で確認します |
| 2 | 一部の参照先が見つかりません。取得できた内容を残します。過去の正常な世代と比較してください |

初期化だけが失敗し、既に鍵が作られている場合は接続を確認し `python -m bunken_backup init` で再試行します。既存の鍵を削除したり、新しい鍵で初期化したりしないでください。

## 復元する

1. 別の端末で復元するときは、上記のツールとPython環境を準備し、退避した `recovery.json` を `.bunken-backup` に戻します。MacとLinuxではフォルダを700、ファイルを600にします。新規設定の `setup` は行いません。新しい端末のGoogle認証に `python -m bunken_backup connect` を使います。Supabaseへのログインは不要です。
2. `list` で日時を確認し、目的の時刻以前で一番新しい正常な世代を取り出します。時差を省略した場合は日本時間です。出力先にはまだ存在しないローカルフォルダを使ってください。

```sh
python -m bunken_backup list
python -m bunken_backup restore --at "2027-01-01T21:30:00+09:00" --output ../bunken-restore-01
```

3. `INCOMPLETE` が残っているフォルダは使用しません。検証済みのフォルダでは `index.html` からPDFと補足資料を開けます。`library.json` に文献やメモなどのデータ、`manifest.json` に元のパス、SHA-256、欠落一覧、`structure.json` にテーブル構造があります。欠落を含む世代も候補に入れる場合は `--allow-partial` を指定します。復元済みのファイルは平文です。適切に管理してください。
4. 文献や引用をDBへ戻すときは、管理者が同じ構造の隔離した検証用DBを用意します。復元フォルダでそのDBに対し `psql -X -f review.sql` を実行すると、15テーブルをセッション内に読み込み、件数を表示してロールバックします。検証後、追加の現状バックアップを取り、必要な行とファイルだけを戻します。本番の一括上書きや削除を行う機能はありません。

## 運営者向け

- 別の環境で運用するときは、以前のDBバックアップ手順に従ってから `supabase/migrations/20270101075553_bunken_drive_backup.sql` を一度だけ適用します。SupabaseのRLSと本人IDで取得範囲を制限します。バックアップ状態は利用者本人からの報告で、権限判定には使いません。
- 完全な public スキーマのDDLが必要な場合は、同じプロジェクトに接続する読み取り用のlibpqサービスと、サーバーと同じか新しいメジャー版の `pg_dump` を用意します。接続先とTLS検証を確認し、初期設定に `--pg-service サービス名` を加えます。パスワードはOSの保護された設定に保存してください。DDLには関数の定義も含まれ、復元時に `schema.sql` を出力します。Auth、Storage、拡張などの依存先は別途用意します。
- DB変更の前に `python -m bunken_backup run --before-change` で構造も取り直し、終了コード0を確認します。運営者は全体用DBバックアップも継続します。個人の保存で全ユーザーを保護できるわけではありません。
- 世代管理は正常な日次保存にのみ適用し、日本時間で新しい30日分と12か月分の各最終世代を残します。同じ世代を日次・月次で共有する場合があります。変更前、不完全、検証中の世代は自動整理しません。Driveのゴミ箱を含め、容量を定期的に確認してください。
- 暗号化と重複排除はresticが行います。変更前と同じStorageバージョンは端末の暗号化キャッシュを利用します。64 MiBを超えるファイル、版情報のないファイル、キャッシュの破損時には再取得します。作業用の平文は実行中だけ作成し、通常終了や処理エラー時に片付けます。強制終了後は設定フォルダの `stage-*` を確認してください。
- テスト環境では `BUNKEN_BACKUP_DRILL=1` を付けて `python -m unittest discover -s tests -p test_bunken_backup.py` を実行できます。ローカルの一時領域で暗号化、差分、復元までを試します。実際のDrive接続や利用者情報を使いません。
