"""Read only the signed-in user's most recent backup report, on demand."""

from datetime import datetime, timedelta
from pathlib import Path

from bunken_backup import JST, timestamp


def messages(report, now):
    if not report:
        return [("info", "まだ保存の記録がありません。端末で初期設定と初回の保存を行ってください。")]
    entries = []
    failure = report.get("error_code")
    last = timestamp(report["succeeded_at"]) if report.get("succeeded_at") else None
    if failure == "missing":
        entries.append(("warning", f"添付ファイルが {report['missing_count']} 件見つかりません。"
                                   "取得できた分を保存し、過去の世代を残しました。"))
    elif failure:
        entries.append(("warning", "前回の処理でエラーが発生しました。実行端末の結果を確認してください。"))
    if last:
        stale = now - last > timedelta(hours=36)
        if stale:
            entries.append(("warning", "36時間以上、正常な保存の報告がありません。"))
        entries.append(("caption" if failure or stale else "success", f"最終成功  \n{last:%Y/%m/%d %H:%M}"))
    else:
        entries.append(("caption", "正常な保存の記録はまだありません。"))
    if report.get("file_count") is not None:
        entries.append(("caption", f"直近の保存ファイル　{report['file_count']:,} 件"))
    if report.get("structure_at"):
        structure = timestamp(report["structure_at"])
        entries.append(("caption", f"DB構造の記録　{structure:%Y/%m/%d}"))
    return entries


def render_backup_status(st, supabase, owner):
    with st.sidebar.expander("バックアップ", icon=":material/cloud_done:",
                             key="backup_status_panel", on_change="rerun") as panel:
        if not panel.open:
            return
        st.caption("Google ドライブへの保存状況（日本時間）")
        try:
            rows = (supabase.table("bunken_backup_status")
                    .select("succeeded_at,structure_at,file_count,missing_count,error_code")
                    .eq("user_id", owner).limit(1).execute().data)
            entries = messages(rows[0] if rows else None, datetime.now(JST))
        except Exception:
            entries = [("info", "状況を取得できません。接続とバックアップ用SQLの設定を確認してください。")]
        for level, message in entries:
            getattr(st, level)(message)
        st.caption("実行端末からの報告です。Word原稿と端末内の研究ノートは別途保存してください。")
        guide = Path(__file__).parent / "docs" / "GOOGLE_DRIVE_BACKUP.md"
        if guide.is_file():
            st.download_button("設定・復元手順", guide.read_bytes(), file_name=guide.name,
                               mime="text/markdown", key="backup_guide", width="stretch",
                               on_click="ignore", icon=":material/download:")
