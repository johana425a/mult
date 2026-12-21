# 習熟度学習の制御層の受け入れ確認表

日付：2026-11-26
作業スペース：テスト用ファイル（使い捨て）

## 結論

```text
制御層の主要機能　PASS
学習の流れ　PASS（復習 → 誤答 → 再説明 → ポイント別補習 → 復習）
章末テストからモジュールのまとめまでの一連の操作　NOT RUN
```

## P0 制御層

| 項目 | 結果 | 証拠 |
|---|---|---|
| 状態の定義 | PASS | control_plane.py |
| 遷移表 | PASS | 制御のテスト 23 件 |
| 性質テスト（任意の状態×イベント） | PASS | test_every_state_event_is_legal_or_returns_next_action |
| GET /state | PASS | 実際に動作している API |

## P1 サーバー側

| 項目 | 結果 | 証拠 |
|---|---|---|
| quiz/micro/explain/practice の拒否 | PASS | ツールのガード |
| 誤答 → wrong_reteach | PASS | 実際の画面 + DB |
| 誤答から micro の項目を生成 | PASS | DB covered=false |
| reteach → micro_drill | PASS | 実際のツール |
| micro → review_due | PASS | 実際のツール |
| quiz に正答 → study_restate | PASS | 実際の画面 |
| 言い換え → assess → mastered | PASS | 実際の画面 |
| 実行中の turn の取り消し | PASS | cancel API + DB cancelled |

## P2 フロントエンド

| 項目 | 結果 | 証拠 |
|---|---|---|
| 合格カードが control を読み取る | PASS | コード + モデルを使わない一連の操作 |
| 回答待ちの問題を自動で表示 | PASS | Playwright 2 回 |
| 同じ問題を一度だけ表示 | PASS | Playwright |
| pending のスキップ | PASS | 画面 + DB |
| 再起動後も維持 | PASS | API の前後の値が一致 |
| intent + 所要時間 | PASS | body のテキスト |

## P3

| 項目 | 結果 | 証拠 |
|---|---|---|
| 新しい学習経路での 3 問の診断 | PASS | topic_diag_probe_2 |
| 診断の終了後に study へ移行 | PASS | study_explain |
| 学習の意図 | PASS | control.intent |
| 推奨所要時間 | PASS | estimated_minutes |
| 誤答はその項目だけを補習 | PASS | micro のキュー |
| 類題を状態機械に組み込む | NOT RUN | practice はまだ無効 |

## P4

| 項目 | 結果 | 証拠 |
|---|---|---|
| 制御のテスト | 23/23 PASS | test_control_plane.py |
| 取り決めのテスト | 14/14 PASS | test_question_contract.py |
| review→wrong→reteach→micro→review | PASS | 実際のターン |
| pending-card spec | PASS | 3.7s |
| pending-unique spec | PASS | 8.2s |
| 章末テストからモジュールのまとめまでの単一の spec | NOT RUN | 未作成 |
| chapter_test の入口 | PASS | topic_diag_probe_2 |
| chapter_test→assess→mastered の単体テスト | PASS | test_chapter_test_flows_to_summary |
| 実際の作業スペースでの doctor | PASS | P1=0、読み取りのみ |

## 未完了の項目

```text
1. 章末テストからモジュールのまとめ、次のモジュールへの移行までを一つの Playwright テストにまとめる。
2. 類題の練習を正式な状態と操作に組み込む。
```

どちらも「プログラムが状態と操作を決める」という中心となる目標には影響しません。

## 再現用のコマンド

```powershell
$env:PYTHONPATH = (Resolve-Path -LiteralPath ".\upstream\DeepTutor").ProviderPath
python tests\r11\test_control_plane.py
python tests\r11\test_question_contract.py
```

回答待ちのカードの表示と重複を確認する場合は、次の例を使います。過去の試験と同一のシナリオを再現するものではありません。

```powershell
$env:MASTERY_AUDIT_URL = Read-Host "検証用セッションのローカル URL"
Push-Location -LiteralPath ".\upstream\DeepTutor\web"
try {
    node .\node_modules\@playwright\test\cli.js test tests/mastery-card.audit.ts --project=ui-audit
} finally { Pop-Location }
```
