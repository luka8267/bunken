# 文献・引用の保存機能を更新する手順

## 利用者向けの変更

- Wordの引用同期が中断された場合、文書を保存してから「未同期の引用を再送」を使えます。競合時はDB側の引用と手元の引用を比較し、どちらを残すか確認してください。同期を取り消したい場合は上書きに同意せず、新しい版の原稿を開きます。
- 「Word（APA）」は著者・年・タイトルに基づいてCSLで文献を並べ、同じ著者の同一年文献に a、b を付けます。従来の「Word」は選択順のままです。団体名などのリテラル表記は維持します。複合姓は姓・名を分けて登録してください。投稿規定、同姓の別人、訳書、特殊な資料の書式は投稿前に確認してください。
- インポートの保存に失敗した行は、ライブラリの登録状況を確認し、対象行だけ再試行できます。再試行時に重複する文献の新規追加はスキップします。追加済みで一部の関連項目が未完了の場合は文献詳細で修正します。
- 「ゴミ箱」→「添付ファイルの容量と未参照ファイル」で、本文・補足資料の合計容量と未参照候補を確認できます。未参照の候補には差し替え前や保存中のファイルも含まれます。復旧するにはリンクからファイルを保存し、文献詳細から再添付します。自動削除は行わないため定期的に容量を確認してください。
- Wordの引用一覧から開くPDFページは先頭を1とする物理ページです。印刷ページは表紙などの分だけずれることがあります。

## 初回反映の順序

1. 両リポジトリを同じ親ディレクトリに置き、変更を含むブランチをチェックアウトします。両方で依存関係を更新し、以下のテストを実行します。
2. [バックアップ手順](DB_BACKUP_RUNBOOK.md)に従い、リポジトリのルートからDBのバックアップを作成します。本番環境の操作を始める前に、復元手順とファイルの保管場所を確認してください。
3. Supabaseの移行履歴を照合し、正規化済みの items、paper_items_view、document_citations が存在する環境で次のSQLを順に適用します。テスト用DBの初期化スクリプトを本番で実行しないでください。

   - [同じDBの非公開スキーマに15テーブルのスナップショットを作成](../supabase/migrations/20270101025225_backup_before_integrity.sql)
   - [Word検索・同期と版管理](../supabase/migrations/20270101025306_word_sync.sql)
   - [文献・著者・添付・コレクションの一括保存と容量確認](../supabase/migrations/20270101025326_library_write.sql)

4. 下記の照会で関数の存在と権限を確認します。先に bunken を反映し、その後 word_addin のVercel APIと静的ファイルを一緒に反映します。新しいAPIは移行済みDBが必要です。新旧Wordクライアントの混在を避けるため、作業中の文書を保存してタスクペインを開き直してください。
5. テストアカウントで文献編集、タグのみの検索、添付、既存原稿の同期を確認してからChrome拡張 0.3.1 を配布します。旧原稿の初回同期では比較を求められる場合があります。別アカウントの文献や添付候補が表示されないことも確認してください。

```sql
select proname, prosecdef,
       has_function_privilege('authenticated', p.oid, 'EXECUTE') as signed_in,
       has_function_privilege('anon', p.oid, 'EXECUTE') as anonymous
from pg_proc p
where pronamespace = 'public'::regnamespace and proname in
('sync_word_document','search_word_library','save_library_item','create_library_item','add_library_file','library_storage_report');
-- 6件。各行は prosecdef=false、signed_in=true、anonymous=false。
```

## 適用済みの環境

2027年1月1日の本番反映では、Supabaseが発行した上記3件の移行番号を使用しました。適用済みのSQLは再実行しません。

復旧用コピーは同じプロジェクトの `bunken_backups.library_before_integrity_20270101` にあります。対象はアプリの15テーブルで、添付ファイルのパスを含みます。AuthとStorageのファイル本体は含みません。DB全体の障害に備える外部バックアップは別途必要です。アプリからのアクセスを防ぐため、権限を剥奪し、RLSの許可ポリシーを設定していません。

復元の際は、管理者が必要なテーブルだけを検証環境で照合し、[復旧手順](DB_BACKUP_RUNBOOK.md) に従って必要な行だけを戻します。以下はデータを書き換えず文献の復元件数を確認する例です。

```sql
select count(*) as recoverable_items
from bunken_backups.library_before_integrity_20270101 b
cross join lateral jsonb_populate_recordset(null::public.items, b.snapshot) i
where b.relation_name = 'items';
```

## テスト

```sh
# bunken ルート
python -m unittest discover -s tests -v

# 空の使い捨てPostgreSQL 16のみ。ロールを作れるユーザーで実行、最後にロールバック。
psql -X -d bunken_disposable_test -f tests/sql/integrity.sql

cd ../word_addin
python scripts/check-library-contract.py ../bunken
python -m unittest discover -s tests -v
npm ci --ignore-scripts
npm test
npm run build
npx playwright install chromium --no-shell
npm run verify:extension-offline
```

## 切り戻し

同期と書き込みを一時停止し、Word API・タスクペインとStreamlitを先に旧版へ戻します。新しい関数はテーブルのデータや列を削除しません。通常は関数を残したままにします。トリガーの解除が必要な場合は再度バックアップを作成し、citation_parent_insert、citation_parent_update、citation_parent_delete（document_citations）、document_style_version（documents）を対象にします。切り戻し前に作成した文献や添付ファイルを個別に確認してください。
